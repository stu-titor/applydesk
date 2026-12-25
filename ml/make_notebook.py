"""Writes colab_train.ipynb with the training and test questions embedded, so it is one file to upload."""
import base64, json, pathlib, zlib
R = pathlib.Path(__file__).parents[1]
D = {"train": json.load(open(R / "applydesk/data/questions.json"))}
for n, f in (("greenhouse", "test.json"), ("lever", "test_lever.json")):
    D[n] = [{"q": r["label"], "o": (r.get("options") or [])[:4], "i": r["intent"]} for r in json.load(open(R / "ml/data" / f))]
blob = base64.b85encode(zlib.compress(json.dumps(D).encode(), 9)).decode()
md = lambda s: {"cell_type": "markdown", "metadata": {}, "source": s}
code = lambda s: {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [], "source": s.strip()}
cells = [
md("# Applydesk: fine-tune the question encoder\nPick **Runtime → Change runtime type → T4 GPU**, then **Runtime → Run all**. The cheapest GPU is enough.\n\nIt trains two candidates, picks one using questions set aside from training, then compares it once with the current model on questions from companies it never saw. A file downloads **only if it is better**. The runtime disconnects itself at the end so it stops using compute units."),
code("!pip -q install onnx onnxscript onnxruntime 'transformers>=4.44' 'scikit-learn>=1.5' scipy\nimport torch; assert torch.cuda.is_available(), 'Choose a GPU runtime first'; print(torch.cuda.get_device_name(0))"),
code(f"import base64, json, zlib\nD = json.loads(zlib.decompress(base64.b85decode('''{blob}''')))\nprint({{k: len(v) for k, v in D.items()}})".replace("\\", "\\\\") if "\\" in blob else f"import base64, json, zlib\nD = json.loads(zlib.decompress(base64.b85decode(r'''{blob}''')))\nprint({{k: len(v) for k, v in D.items()}})"),
code('''
import copy, random, numpy as np, torch, torch.nn.functional as F
from collections import defaultdict
from transformers import AutoModel, AutoTokenizer
from scipy.sparse import csr_matrix, hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split
from sklearn.pipeline import make_union
BASE = "BAAI/bge-small-en-v1.5"
tok = AutoTokenizer.from_pretrained(BASE)
txt = lambda r: r["q"] + (" | " + " ; ".join(r["o"][:4]) if r["o"] else "")
def embed(model, T, grad=False):
    b = tok(T, padding=True, truncation=True, max_length=96, return_tensors="pt").to("cuda")
    with torch.set_grad_enabled(grad): return F.normalize(model(**b).last_hidden_state[:, 0].float(), dim=1)
def vec(model, T):
    model.eval(); return np.vstack([embed(model, T[i:i+128]).cpu().numpy() for i in range(0, len(T), 128)])
def head(model, train, tests):
    """Same head as the app: encoder + word features + logistic regression."""
    X = [txt(r) for r in train]
    tf = make_union(TfidfVectorizer(ngram_range=(1,2), sublinear_tf=True), TfidfVectorizer(analyzer="char_wb", ngram_range=(3,5), sublinear_tf=True)).fit(X)
    f = lambda T: hstack([csr_matrix(vec(model, T)), tf.transform(T) * .7]).tocsr()
    clf = LogisticRegression(C=20, max_iter=600, class_weight="balanced").fit(f(X), [r["i"] for r in train])
    out = {}
    for n, t in tests.items():
        p = clf.predict_proba(f([txt(r) for r in t])); g = clf.classes_[p.argmax(1)]; y = np.array([r["i"] for r in t]); c = p.max(1)
        s = (c >= .7) & (g != "other"); out[n] = dict(acc=float((g == y).mean()), covered=float(s.sum() / max(1, (y != "other").sum())), wrong=int((s & (g != y)).sum()))
    return out
random.seed(0)
rare = {k for k in {r["i"] for r in D["train"]} if sum(r["i"] == k for r in D["train"]) < 3}
common = [r for r in D["train"] if r["i"] not in rare]
fit, dev = train_test_split(common, test_size=.15, random_state=0, stratify=[r["i"] for r in common])
fit += [r for r in D["train"] if r["i"] in rare]
base = AutoModel.from_pretrained(BASE).cuda()
print("current model, dev:", head(base, fit, {"dev": dev}))
'''),
code('''
def tune(data, epochs, lr, temp=.07, per=4, classes=16):
    """Supervised contrastive training: pull questions with the same meaning together."""
    torch.manual_seed(0); rng = random.Random(0); m = copy.deepcopy(base).train()
    by = defaultdict(list)
    for r in data: by[r["i"]].append(txt(r))
    steps = max(1, len(data) // (per * classes)) * epochs
    opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=.01)
    sch = torch.optim.lr_scheduler.OneCycleLR(opt, lr, total_steps=steps, pct_start=.1)
    names = list(by)
    for s in range(steps):
        T, Y = [], []
        for k in rng.sample(names, min(classes, len(names))):
            if k == "other": T += rng.sample(by[k], min(per * 2, len(by[k]))); Y += [-1 - len(Y) - j for j in range(len(T) - len(Y))]
            else: pick = rng.choices(by[k], k=per); T += pick; Y += [names.index(k)] * per
        z = embed(m, T, True); y = torch.tensor(Y, device="cuda"); sim = z @ z.T / temp
        eye = torch.eye(len(T), dtype=torch.bool, device="cuda"); pos = (y[:, None] == y[None]) & ~eye
        lp = sim.masked_fill(eye, -1e4).log_softmax(1); ok = pos.any(1)
        loss = -(lp * pos).sum(1)[ok].div(pos.sum(1)[ok]).mean()
        opt.zero_grad(); loss.backward(); torch.nn.utils.clip_grad_norm_(m.parameters(), 1.); opt.step(); sch.step()
    print(f"epochs {epochs} lr {lr} final loss {loss.item():.3f}"); return m.eval()
scores = {}
for cfg in ((4, 2e-5), (10, 3e-5)):
    m = tune(fit, *cfg); scores[cfg] = head(m, fit, {"dev": dev})["dev"]; print(cfg, scores[cfg]); del m
best = max(scores, key=lambda c: (scores[c]["acc"], -scores[c]["wrong"])); print("chosen:", best)
'''),
code('''
tests = {k: D[k] for k in ("greenhouse", "lever")}
before = head(base, D["train"], tests); model = tune(D["train"], *best); after = head(model, D["train"], tests)
for n in tests: print(n, "\\n  now  ", before[n], "\\n  tuned", after[n])
n = {k: len(v) for k, v in tests.items()}
right = lambda s: sum(s[k]["acc"] * n[k] for k in n); wrong = lambda s: sum(s[k]["wrong"] for k in n)
better = right(after) >= right(before) + 5 and wrong(after) <= wrong(before)   # 5 questions is about 1 percent: less is noise
print("BETTER: exporting" if better else "NOT BETTER: keep the current model, nothing to download")
'''),
code('''
if better:
    import onnxruntime as ort, zipfile
    from onnxruntime.quantization import QuantType, quantize_dynamic
    class Wrap(torch.nn.Module):
        def __init__(s, m): super().__init__(); s.m = m
        def forward(s, input_ids, attention_mask, token_type_ids): return s.m(input_ids=input_ids, attention_mask=attention_mask, token_type_ids=token_type_ids).last_hidden_state
    w = Wrap(model.cpu().eval()); e = tok(["Are you authorized to work in the US?", "Resume"], padding=True, return_tensors="pt")
    names = ["input_ids", "attention_mask", "token_type_ids"]; args = tuple(e[k] for k in names)
    kw = dict(input_names=names, output_names=["last_hidden_state"], dynamic_axes={k: {0: "b", 1: "s"} for k in names + ["last_hidden_state"]}, opset_version=17)
    try: torch.onnx.export(w, args, "full.onnx", dynamo=False, **kw)
    except Exception as err: print("retrying export:", err); torch.onnx.export(w, args, "full.onnx", **kw)
    quantize_dynamic("full.onnx", "model.onnx", weight_type=QuantType.QInt8)
    s = ort.InferenceSession("model.onnx"); T = [r["q"] for r in D["lever"]][:64]; b = tok(T, padding=True, truncation=True, max_length=96, return_tensors="np")
    a = s.run(None, {k: b[k].astype("int64") for k in names})[0][:, 0]; a /= np.linalg.norm(a, axis=1, keepdims=True)
    model.cuda(); agree = float((a * vec(model, T)).sum(1).mean()); print("agreement after compression:", round(agree, 3)); assert agree > .95, "Export lost too much accuracy"
    tok.save_pretrained("t")
    with zipfile.ZipFile("applydesk_model.zip", "w", zipfile.ZIP_DEFLATED) as z: z.write("model.onnx"); z.write("t/tokenizer.json", "tokenizer.json"); z.writestr("results.json", json.dumps(dict(before=before, after=after)))
    from google.colab import files; files.download("applydesk_model.zip")
'''),
code('''
import time; from google.colab import runtime
time.sleep(60 if better else 5)   # lets the download finish
runtime.unassign()
'''),
]
json.dump({"nbformat": 4, "nbformat_minor": 5, "metadata": {"accelerator": "GPU", "colab": {"gpuType": "T4"}, "kernelspec": {"name": "python3", "display_name": "Python 3"}}, "cells": [c | {"id": f"c{i}"} for i, c in enumerate(cells)]}, open(R / "ml/colab_train.ipynb", "w"), ensure_ascii=False, indent=1)
