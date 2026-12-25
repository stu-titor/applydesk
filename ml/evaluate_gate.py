"""Measures the shipped classifier and its trust gate on both held-out test sets."""
import json, pathlib, sys
R = pathlib.Path(__file__).parents[1]; sys.path.insert(0, str(R))
from applydesk.classifier import Classifier, Encoder
c = Classifier(Encoder(pathlib.Path(sys.argv[1]))); c.fit()
for n in ("test.json", "test_lever.json"):
    t = json.load(open(R / "ml/data" / n)); p = c.predict([(r["label"], r.get("options") or []) for r in t])
    known = sum(r["intent"] != "other" for r in t); tr = [(r, q) for r, q in zip(t, p) if q.trusted]; bad = [(r, q) for r, q in tr if q.intent != r["intent"]]
    print(f"{n}: n={len(t)} accuracy {sum(q.intent==r['intent'] for r,q in zip(t,p))/len(t):.3f} | trusted {len(tr)} covers {len([1 for r,q in tr if r['intent']!='other'])/known:.2f} of known, precision {1-len(bad)/len(tr):.3f}")
    for r, q in bad: print("   wrong:", r["label"][:90], "| said", q.intent, f"{q.confidence:.2f}", "| true", r["intent"])
