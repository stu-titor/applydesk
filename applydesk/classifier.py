"""Decides what a form question is asking for.

A small quantised sentence encoder (runs on CPU) is combined with word features and a
logistic-regression head. The head retrains in seconds, which is what lets corrections
take effect straight away without a GPU.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .rules import rule_intent

HERE = Path(__file__).parent
MODEL_REPO = "Xenova/bge-small-en-v1.5"
MODEL_REV = "ea104dacec62c0de699686887e3f920caeb4f3e3"
MODEL_FILES = {
    "model.onnx": ("onnx/model_quantized.onnx", "6c9c6101a956d62dfb5e7190c538226c0c5bb9cb27b651234b6df063ee7dbfe4"),
    "tokenizer.json": ("tokenizer.json", "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66"),
}
USER_WEIGHT = 6.0
CPU_THREADS = 2  # keep the machine responsive: this runs next to the user's own work

# Follow-ups and credential fields look like a known question but are not asking it.
FOLLOW_UP = re.compile(r"^\W*(if|for those who)\b(?!.*\b(located|based|reside)\b)|password|passcode", re.I)
# Text aimed at automated tools rather than at the applicant.
BOT_TRAP = re.compile(r"\b(if you are|if you're|as) an? (ai|llm|bot|language model|automated)\b|large language model|\bLLM\b.*\b(answer|select|type|write)\b.*\bword\b|ignore (all |any )?(previous|prior) instructions", re.I)


def normalise(text: str, company: str = "") -> str:
    """Canonical form of a question, with the company name abstracted away."""
    t = re.sub(r"\s+", " ", text).strip().lower()
    if len(company) > 2:
        t = re.sub(rf"\b{re.escape(company.lower())}\b", "{company}", t)
    return re.sub(r"[\s*:?.✱]+$", "", t)


def fetch_model(folder: Path) -> None:
    """Download the pinned encoder once and verify its checksum."""
    import httpx

    folder.mkdir(parents=True, exist_ok=True)
    if (folder / "custom").exists():  # installed by the user with --use-model
        return
    for name, (remote, sha) in MODEL_FILES.items():
        dest = folder / name
        if dest.exists() and hashlib.sha256(dest.read_bytes()).hexdigest() == sha:
            continue
        r = httpx.get(f"https://huggingface.co/{MODEL_REPO}/resolve/{MODEL_REV}/{remote}", follow_redirects=True, timeout=120)
        r.raise_for_status()
        if hashlib.sha256(r.content).hexdigest() != sha:
            raise RuntimeError(f"Checksum mismatch for {name}; refusing to use it.")
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(r.content)
        tmp.replace(dest)


def install_model(archive: Path, folder: Path) -> None:
    """Install an encoder exported by the training notebook, after checking that it loads and works."""
    import shutil
    import tempfile
    import zipfile

    with tempfile.TemporaryDirectory(dir=folder.parent) as t, zipfile.ZipFile(archive) as z:
        for name in MODEL_FILES:
            if z.getinfo(name).file_size > 500_000_000:
                raise ValueError("The model file is unexpectedly large.")
            (Path(t) / name).write_bytes(z.read(name))
        x = Encoder(Path(t))(["Are you authorized to work in the US?", "Do you have the right to work in the United States?", "Upload your resume"])
        if not np.isfinite(x).all() or x[0] @ x[1] <= x[0] @ x[2]:
            raise ValueError("The model does not give sensible results.")
        folder.mkdir(parents=True, exist_ok=True)
        for name in MODEL_FILES:
            shutil.copy(Path(t) / name, folder / name)
        (folder / "custom").touch()


def reset_model(folder: Path) -> None:
    (folder / "custom").unlink(missing_ok=True)
    fetch_model(folder)


class Encoder:
    def __init__(self, folder: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tag = hashlib.sha256((folder / "model.onnx").read_bytes()).hexdigest()
        self.tok = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tok.enable_truncation(96)
        self.tok.enable_padding()
        so = ort.SessionOptions()
        so.intra_op_num_threads = CPU_THREADS
        so.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.sess = ort.InferenceSession(str(folder / "model.onnx"), so)
        self._inputs = {i.name for i in self.sess.get_inputs()}
        self._cache: dict[str, np.ndarray] = {}

    def __call__(self, texts: list[str]) -> np.ndarray:
        """Unit vectors, one per text. Texts seen before are not computed again."""
        known = self._cache
        new = sorted({t for t in texts if t not in known}, key=len)  # similar lengths together waste less padding
        fresh = dict(zip(new, self._run(new)))
        out = np.array([fresh[t] if t in fresh else known[t] for t in texts], dtype=np.float32) if texts else np.zeros((0, 384), np.float32)
        if len(known) + len(fresh) > 20_000:
            self._cache = known = {}
        known.update(fresh)
        return out

    def _run(self, texts: list[str]) -> np.ndarray:
        out = []
        for i in range(0, len(texts), 32):
            e = self.tok.encode_batch(texts[i : i + 32])
            ids = np.array([x.ids for x in e])
            feed = {"input_ids": ids, "attention_mask": np.array([x.attention_mask for x in e]), "token_type_ids": np.zeros_like(ids)}
            v = self.sess.run(None, {k: a for k, a in feed.items() if k in self._inputs})[0][:, 0]
            out.append(v / np.linalg.norm(v, axis=1, keepdims=True))
        return np.vstack(out) if out else np.zeros((0, 384))


@dataclass
class Prediction:
    intent: str
    confidence: float
    agreed: bool  # the pattern rules independently reached the same answer

    @property
    def trusted(self) -> bool:
        return self.intent != "other" and ((self.agreed and self.confidence >= 0.6) or self.confidence >= 0.9)


def _text(question: str, options: list[str]) -> str:
    return question + (" | " + " ; ".join(options[:4]) if options else "")


class Classifier:
    def __init__(self, encoder: Encoder, base: list[dict] | None = None):
        self.encode = encoder
        self.base = base if base is not None else json.loads((HERE / "data" / "questions.json").read_text())
        self._base_x: np.ndarray | None = None
        self._overrides: dict[str, str] = {}
        self._lock = threading.Lock()
        self._fitted: tuple | None = None

    def fit(self, user_examples: list[dict] = ()) -> None:
        """user_examples: [{"q": question, "o": options, "i": intent}] from corrections."""
        from scipy.sparse import csr_matrix, hstack
        from sklearn.feature_extraction.text import TfidfVectorizer
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_union
        from threadpoolctl import threadpool_limits

        with self._lock:
            user = list(user_examples)
            self._overrides = {normalise(e["q"]): e["i"] for e in user}
            rows = self.base + user
            texts = [_text(r["q"], r["o"]) for r in rows]
            if self._base_x is None:
                self._base_x = self.encode(texts[: len(self.base)])
            dense = np.vstack([self._base_x, self.encode(texts[len(self.base):])]) if user else self._base_x
            # Word features come from the built-in questions only, so retraining can start from the last result.
            old = self._fitted
            tfidf = old[0] if old else make_union(
                TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True),
                TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True),
            ).fit(texts[: len(self.base)])
            clf = LogisticRegression(alpha=0.05, max_iter=600, class_weight="balanced", warm_start=True)
            if old:
                clf.classes_, clf.coef_, clf.intercept_ = old[1].classes_, old[1].coef_.copy(), old[1].intercept_.copy()
            with threadpool_limits(CPU_THREADS):
                clf.fit(
                    hstack([csr_matrix(dense), tfidf.transform(texts) * 0.7]).tocsr(),
                    [r["i"] for r in rows],
                    sample_weight=[1.0] * len(self.base) + [USER_WEIGHT] * len(user),
                )
            self._fitted = (tfidf, clf)

    def load_or_fit(self, cache: Path, user_examples: list[dict] = ()) -> None:
        """Reuse the head trained last time unless the examples or library changed."""
        import joblib
        import sklearn

        user = list(user_examples)
        tag = hashlib.sha256(json.dumps([self.base, user, sklearn.__version__, self.encode.tag], ensure_ascii=False).encode()).hexdigest()
        base = hashlib.sha256(json.dumps([self.base, sklearn.__version__, self.encode.tag]).encode()).hexdigest()
        try:
            saved = joblib.load(cache)  # written by this app inside the user's own private folder
            if saved["base"] == base:
                self._base_x, self._fitted = saved["base_x"], saved["fitted"]
            if saved["tag"] == tag:
                self._overrides = {normalise(e["q"]): e["i"] for e in user}
                return
        except Exception:
            pass
        self.fit(user)
        joblib.dump({"tag": tag, "base": base, "base_x": self._base_x, "fitted": self._fitted}, cache)

    def predict(self, questions: list[tuple[str, list[str]]]) -> list[Prediction]:
        from scipy.sparse import csr_matrix, hstack

        if not questions:
            return []
        assert self._fitted, "call fit() first"
        tfidf, clf = self._fitted
        texts = [_text(q, o) for q, o in questions]
        p = clf.predict_proba(hstack([csr_matrix(self.encode(texts)), tfidf.transform(texts) * 0.7]).tocsr())
        out = []
        for (q, o), row in zip(questions, p):
            taught = self._overrides.get(normalise(q))
            if taught:
                out.append(Prediction(taught, 1.0, True))
                continue
            if BOT_TRAP.search(q) or FOLLOW_UP.search(q):
                out.append(Prediction("other", 1.0, True))
                continue
            intent = str(clf.classes_[row.argmax()])
            out.append(Prediction(intent, float(row.max()), rule_intent(q, o) == intent))
        return out
