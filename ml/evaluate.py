"""Compare encoders and heads. Usage: python ml/evaluate.py name=model_dir ..."""
import json, sys, pathlib
import numpy as np, onnxruntime as ort
from tokenizers import Tokenizer
from sklearn.linear_model import LogisticRegression
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import make_union
H = pathlib.Path(__file__).parent; sys.path[:0] = [str(H), str(H.parent)]
from applydesk.rules import rule_intent as weak
load = lambda n: json.load(open(H / "data" / n))
def text(r, opts): 
    o = r.get("options") or []
    return r["label"] + (" | " + " ; ".join(o[:4]) if opts and o else "")
def enc(d, pool):
    tk = Tokenizer.from_file(d + "/tokenizer.json"); tk.enable_truncation(96); tk.enable_padding()
    s = ort.InferenceSession(d + "/model.onnx"); names = {i.name for i in s.get_inputs()}
    def f(T):
        out = []
        for i in range(0, len(T), 32):
            e = tk.encode_batch(T[i:i+32]); ids = np.array([x.ids for x in e]); m = np.array([x.attention_mask for x in e])
            h = s.run(None, {k: v for k, v in dict(input_ids=ids, attention_mask=m, token_type_ids=np.zeros_like(ids)).items() if k in names})[0]
            v = h[:, 0] if pool == "cls" else (h * m[..., None]).sum(1) / m.sum(1, keepdims=True)
            out.append(v / np.linalg.norm(v, axis=1, keepdims=True))
        return np.vstack(out)
    return f
def report(tag, y, p, c):
    ok = p == y; r = f"{tag:34s} acc {ok.mean():.3f}"
    for t in (.5, .7, .85):
        s = (c >= t) & (p != "other"); r += f" | t{t}: cover {s.sum()/(y!='other').sum():.2f} wrong {(s&~ok).sum()}/{s.sum()}"
    print(r)
if __name__ == "__main__":
    tr = [dict(label=r["q"], options=r["o"], intent=r["i"]) for r in json.load(open(H.parent / "applydesk/data/questions.json"))]
    tests = {"greenhouse": load("test.json"), "lever": load("test_lever.json")}
    Y = np.array([r["intent"] for r in tr])
    for n, t in tests.items(): 
        y = np.array([r["intent"] for r in t]); p = np.array([weak(r["label"], r.get("options") or ()) for r in t]); print(f"{'rules only':22s}{n:12s} acc {(p==y).mean():.3f}")
    for opts in (False, True):
        X = [text(r, opts) for r in tr]
        tf = make_union(TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True), TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True)).fit(X)
        feats = {"tfidf": lambda T: tf.transform(T)}
        for a in sys.argv[1:]:
            n, d = a.split("="); e = enc(d, "cls" if "bge" in n else "mean"); feats[n] = e
            from scipy.sparse import csr_matrix, hstack
            feats[n + "+tfidf"] = lambda T, e=e: hstack([csr_matrix(e(T)), tf.transform(T) * .7]).tocsr()
        for n, f in feats.items():
            clf = LogisticRegression(C=20, max_iter=600, class_weight="balanced").fit(f(X), Y)
            for tn, t in tests.items():
                q = clf.predict_proba(f([text(r, opts) for r in t])); report(f"{n}{' +opts' if opts else ''} {tn}", np.array([r['intent'] for r in t]), clf.classes_[q.argmax(1)], q.max(1))
