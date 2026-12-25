"""Pulls contact details out of a resume so the applicant can check them. Only literal matches, no inference."""
from __future__ import annotations

import re
from pathlib import Path


def read_contact(path: Path) -> dict[str, str]:
    if path.suffix.lower() != ".pdf":
        return {}
    import logging

    from pypdf import PdfReader

    logging.getLogger("pypdf").setLevel(logging.CRITICAL)

    try:
        r = PdfReader(path)
        text = "\n".join((p.extract_text() or "") for p in r.pages[:3])
    except Exception:
        return {}
    links = []
    for p in r.pages[:3]:
        try:
            for a in p["/Annots"].get_object() if "/Annots" in p else []:
                act = a.get_object().get("/A")
                links.append(act.get_object().get("/URI", "") if act else "")
        except Exception:
            continue  # a malformed link must not lose the rest
    blob = text + "\n" + "\n".join(str(x) for x in links)
    out: dict[str, str] = {}

    def take(key, pat):
        m = re.search(pat, blob, re.I)
        if m:
            out[key] = m.group(0).strip().rstrip("/.,")

    take("email", r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
    take("phone", r"(?:\+\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
    take("linkedin", r"(?:https?://)?(?:www\.)?linkedin\.com/in/[\w%-]+")
    take("github", r"(?:https?://)?(?:www\.)?github\.com/[\w-]+")
    for k in ("linkedin", "github"):
        if k in out and not out[k].startswith("http"):
            out[k] = "https://" + out[k]
    first = next((x.strip() for x in text.splitlines() if x.strip()), "")
    if re.fullmatch(r"[^\W\d_][\w.'-]*(?: [^\W\d_][\w.'-]*){1,3}", first):
        w = first.split()
        out["first_name"], out["last_name"] = w[0], w[-1]
    return out
