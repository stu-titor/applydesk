"""Maps an answer onto the choices a form actually offers. Returns None rather than a poor match."""
from __future__ import annotations

import re

from .places import COUNTRIES, country_name, state_forms

DECLINE = re.compile(r"\b(decline|prefer not|don'?t wish|do not wish|do not want|don'?t want|choose not|rather not|not to (say|answer|disclose)|wish not)\b", re.I)
SYNONYMS = {
    "gender": [{"male", "man", "cis man", "cisgender male", "cisgender man", "cis-man"}, {"female", "woman", "cis woman", "cisgender female", "cisgender woman", "cis-woman"}, {"non-binary", "nonbinary", "non binary", "non-binary / third gender"}],
    "degree": [
        {"bachelor", "bachelors", "bachelor's", "bachelor's degree", "bachelors degree", "bachelor of science", "bachelor of arts", "bs", "ba", "b.s.", "b.a.", "bsc", "undergraduate degree"},
        {"master", "masters", "master's", "master's degree", "masters degree", "master of science", "master of arts", "ms", "ma", "m.s.", "msc"},
        {"phd", "ph.d.", "doctorate", "doctoral degree", "doctor of philosophy", "doctor of philosophy (ph.d.)"},
        {"associate", "associates", "associate's degree", "associate degree"}, {"high school", "high school diploma", "ged", "high school diploma or ged"},
        {"mba", "master of business administration", "master of business administration (m.b.a.)"},
    ],
    "race": [{"white", "white / caucasian", "caucasian", "white (not hispanic or latino)", "white or caucasian"}, {"black", "black or african american", "african american", "black / of african descent"}, {"asian", "asian (not hispanic or latino)"}, {"hispanic or latino", "hispanic, latinx or of spanish origin", "latinx", "hispanic or latinx"}, {"two or more races", "two or more races (not hispanic or latino)", "multiracial"}],
    "orientation": [{"straight", "heterosexual", "heterosexual/straight", "straight / heterosexual"}],
}


def norm(s: str) -> str:
    s = s.replace("\u2019", "'").replace("\u2018", "'").lower()
    return re.sub(r"\s+", " ", re.sub(r"[*✱]+$", "", s)).strip(" .:")


def polarity(option: str) -> bool | None:
    """True for a yes-type option, False for no, None if it is neither."""
    o = norm(option)
    if DECLINE.search(o):
        return None
    m = re.match(r"(yes|no|true|false)\b", o)
    if m:
        return m[1] in ("yes", "true")
    return None


def match_bool(value: bool, options: list[str]) -> str | None:
    hits = [o for o in options if polarity(o) is value]
    if len(hits) == 1:
        return hits[0]
    plain = [o for o in hits if norm(o) in ("yes", "no", "true", "false")]
    return plain[0] if len(plain) == 1 else None  # several kinds of "yes": the applicant must choose


def match(value: str, options: list[str], intent: str = "") -> tuple[str, bool] | None:
    """Best option and whether the match is exact (True) or only equivalent (False)."""
    if not value or not options:
        return None
    v = norm(value)
    by = {norm(o): o for o in options}
    if v in by:
        return by[v], True
    if DECLINE.search(v):
        hits = [o for o in options if DECLINE.search(norm(o))]
        return (hits[0], True) if len(hits) == 1 else None
    if v in ("yes", "no"):
        hit = match_bool(v == "yes", options)
        return (hit, True) if hit else None
    if intent == "country":
        canon = country_name(value)
        for o in options:
            if norm(o) in {norm(canon), *COUNTRIES.get(canon, [])}:
                return o, True
        hits = [o for o in options if re.match(rf"{re.escape(norm(canon))}\s*(\+?\d|\()", norm(o))]
        return (hits[0], True) if len(hits) == 1 else None
    if intent == "state":
        forms = {norm(f) for f in state_forms(value)}
        for o in options:
            if norm(re.sub(r"^\(\w+\)\s*|\s*\(\w+\)$", "", o)) in forms:
                return o, True
        return None
    for group in SYNONYMS.get(intent, []):
        if v in group:
            hits = [o for o in options if norm(o) in group]
            if len(hits) == 1:
                return hits[0], True
    if intent in ("veteran", "disability", "hispanic", "transgender"):
        return None  # legal wording varies: only an exact or yes/no match is safe
    # The answer is the leading or whole-word part of exactly one option
    hits = [o for o in options if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", norm(o)) and not re.search(r"\b(not|non|other than|less than|no)\b", norm(o))]
    if len(hits) == 1 and len(v) >= 3:
        return hits[0], False
    return None


def match_embedding(value: str, options: list[str], encode) -> str | None:
    """Closest option by meaning; demands both a high score and a clear lead over the runner-up."""
    if not value or not options or len(options) > 300:
        return None
    x = encode([value] + options)
    sim = x[1:] @ x[0]
    order = sim.argsort()[::-1]
    top = float(sim[order[0]])
    lead = top - (float(sim[order[1]]) if len(options) > 1 else 0)
    return options[int(order[0])] if top >= 0.86 and lead >= 0.06 else None
