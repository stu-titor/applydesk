"""Turns a form field into a proposed answer, or into a question for the applicant.

Nothing here generates text. Every value is copied from the profile, computed from it by a
stated rule, or reused from an answer the applicant gave before.

status   ready  confident and factual
         check  filled in, but the applicant must confirm it
         needs  no safe answer; a required field is left blank for the applicant
         skip   optional and unknown; left blank
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

import numpy as np

from .classifier import BOT_TRAP, Classifier, Prediction, normalise
from .intents import kind, title
from .options import match, match_bool, match_embedding
from .places import EU, find_countries, job_country, state_forms
from .profile import Profile

CHOICE = {"select", "combobox", "radio", "buttons", "checkboxes"}
PLAIN_FACTS = {"first_name", "last_name", "full_name", "preferred_name", "email", "phone", "address", "city", "state", "zip", "country", "location", "linkedin", "github", "website", "twitter", "pronunciation", "time_zone"}
SEARCHED = {"school", "location", "city", "major"}
HINTS = {  # exact field names used by common application systems, and HTML autocomplete values
    "first_name": "first_name", "last_name": "last_name", "given-name": "first_name", "family-name": "last_name",
    "_systemfield_name": "full_name", "_systemfield_email": "email", "_systemfield_resume": "resume", "email": "email", "tel": "phone", "phone": "phone",
    "resume": "resume", "cover_letter": "cover_letter", "candidate-location": "location", "org": "current_company",
    "urls[linkedin]": "linkedin", "urls[github]": "github", "urls[portfolio]": "website", "postal-code": "zip",
    "school--0": "school", "degree--0": "degree", "discipline--0": "major", "hispanic_ethnicity": "hispanic",
}


@dataclass
class Field:
    key: str
    label: str
    type: str
    required: bool = False
    options: list[str] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    current: str | list[str] = ""


@dataclass
class Proposal:
    value: str | list[str] = ""
    status: str = "needs"
    source: str = ""
    reason: str = ""
    intent: str = "other"
    confidence: float = 0.0
    company: str = ""  # set when the answer was saved for this employer only


@dataclass
class JobInfo:
    company: str = ""
    title: str = ""
    location: str = ""


class Unknown(Exception):
    """Raised when the profile cannot answer; the message tells the applicant why."""


def _yes_no(v: bool) -> str:
    return "Yes" if v else "No"


def _need(value, what: str):
    if value in ("", None):
        raise Unknown(f"{what} is not in your profile yet.")
    return value


class Answerer:
    def __init__(self, classifier: Classifier):
        self.clf = classifier

    def propose(self, fields: list[Field], p: Profile, job: JobInfo, memories: list[dict]) -> list[Proposal]:
        preds = self.clf.predict([(f.label, f.options) for f in fields])
        near = np.zeros((len(fields), 0))
        if memories and fields:
            mem = self.clf.encode([m["norm"] for m in memories])
            near = self.clf.encode([normalise(f.label, job.company) for f in fields]) @ mem.T
        return [self._one(f, pr, p, job, memories, s) for f, pr, s in zip(fields, preds, near)]

    def _one(self, f: Field, pred: Prediction, p: Profile, job: JobInfo, memories: list[dict], near) -> Proposal:
        if BOT_TRAP.search(f.label):
            return Proposal(status="needs" if f.required else "skip", reason="This question is aimed at automated tools. Please read and answer it yourself.")
        intent, trusted, conf = pred.intent, pred.trusted, pred.confidence
        hinted = next((HINTS[h.lower()] for h in f.hints if h.lower() in HINTS), None)
        if hinted and (not trusted or hinted == intent):
            intent, trusted, conf = hinted, True, 0.99
        # A file box can only take a file, and a file can only go in a file box.
        if f.type == "file" and intent not in ("resume", "cover_letter") or f.type != "file" and intent in ("resume", "cover_letter"):
            intent, trusted = "other", False

        blank = Proposal(status="needs" if f.required else "skip", intent=intent, confidence=conf)
        if kind(intent) == "consent" or f.type == "checkbox":
            blank.intent = "consent"
            blank.reason = "Agreements are always yours to accept."
            return blank

        if intent in ("work_auth", "sponsorship") and not find_countries(f.label):
            # "the country of this job" means something different at every employer
            keep = [i for i, m in enumerate(memories) if m["company"]]
            memories, near = [memories[i] for i in keep], near[keep]
        remembered = self._recall(f, job, memories, near)
        if remembered and trusted and intent in PLAIN_FACTS and not remembered.company:
            remembered = None if getattr(p, intent, "") else remembered  # the profile is the current source for these
        if remembered and remembered.status == "ready":
            remembered.intent, remembered.confidence = intent, 0.98
            return remembered
        if kind(intent) != "open":
            try:
                return self._from_profile(f, intent, trusted, conf, p, job)
            except Unknown as e:
                blank.reason = str(e)
        else:
            blank.reason = "New question: your answer will be remembered."
        if remembered:
            remembered.intent, remembered.confidence = intent, conf
            return remembered
        return blank

    # ---- reuse of the applicant's own earlier answers ----
    def _recall(self, f: Field, job: JobInfo, memories: list[dict], sim) -> Proposal | None:
        if not memories:
            return None
        n = normalise(f.label, job.company)
        exact = [m for m in memories if m["norm"] == n]
        exact.sort(key=lambda m: m["company"] == "")  # an answer saved for this company wins
        for m in exact:
            v = self._fit(f, m["answer"])
            if v:
                return Proposal(v, "ready", "saved answer", "You answered this exact question before.", company=m["company"])
        for i in sim.argsort()[::-1][:3]:
            if sim[i] < 0.9:
                break
            if _same_details(n, memories[i]["norm"]):
                v = self._fit(f, memories[i]["answer"])
                if v:
                    return Proposal(v, "check", "similar answer", f"From a similar question: “{memories[i]['question'][:140]}”")
        return None

    @staticmethod
    def _fit(f: Field, answer) -> str | list[str] | None:
        if f.type == "file":
            return None
        items = answer if isinstance(answer, list) else [answer]
        if f.type not in CHOICE or not f.options:
            return None if len(items) != 1 else items[0]
        hits = [match(a, f.options) for a in items]
        if f.type == "combobox" and len(f.options) >= 50 and hits == [None]:
            return items[0]  # partial list: the browser searches it and accepts only an exact entry
        if any(h is None or not h[1] for h in hits):
            return None  # the choices changed since: ask again
        vals = [h[0] for h in hits]
        return vals if f.type == "checkboxes" else vals[0] if len(vals) == 1 else None

    # ---- profile ----
    def _from_profile(self, f: Field, intent: str, trusted: bool, conf: float, p: Profile, job: JobInfo) -> Proposal:
        value, sure, reason = self._lookup(f, intent, p, job)
        status = "ready" if trusted and sure and kind(intent) in ("fact", "sensitive") else "check"
        if not trusted:
            reason = f"Read as “{title(intent)}”, but the wording is unusual. " + reason
        if f.type in CHOICE and f.options:
            m = match(value, f.options, intent)
            if m:
                value, exact = m
                if not exact:
                    status, reason = "check", reason + " Matched to the closest choice."
            else:
                if f.type == "combobox" and intent in SEARCHED:  # long lists load only as you type; the browser must find an exact entry
                    return Proposal(value, status, "profile", reason.strip(), intent, conf)
                near = None if kind(intent) == "sensitive" or value in ("Yes", "No") else match_embedding(value, f.options, self.clf.encode)
                if not near:
                    raise Unknown(f"None of the choices clearly matches your profile ({value}).")
                value, status, reason = near, "check", reason + f" Closest choice to “{value}”."
            if f.type == "checkboxes":
                value = [value]
        return Proposal(value, status, "profile", reason.strip(), intent, conf)

    def _lookup(self, f: Field, intent: str, p: Profile, job: JobInfo) -> tuple[str, bool, str]:
        """(value, certain, explanation). Raises Unknown instead of guessing."""
        q, low = f.label, f.label.lower()
        yes_no_field = f.type in CHOICE and any(o.lower().startswith(("yes", "no")) for o in f.options)
        if intent in ("first_name", "last_name", "preferred_name", "email", "phone", "address", "city", "state", "zip", "country", "linkedin", "github", "website", "pronunciation", "twitter", "time_zone"):
            return _need(getattr(p, intent), title(intent)), True, ""
        if intent in ("full_name", "location"):
            if intent == "location" and yes_no_field:
                raise Unknown("This asks about a specific place.")
            return _need(getattr(p, intent), title(intent)), True, ""
        if intent in ("resume", "cover_letter"):
            return _need(getattr(p, intent + "_path"), title(intent)), True, ""
        if intent in ("current_company", "current_title"):
            if yes_no_field:
                raise Unknown("This asks something about your job rather than its name.")
            j = p.latest_job
            return _need(j and (j.company if intent == "current_company" else j.title), title(intent)), True, ""
        if intent in ("school", "degree", "major", "gpa", "grad_date"):
            e = p.latest_school
            v = _need(e and getattr(e, intent), title(intent))
            if intent in ("degree", "gpa") and yes_no_field:
                raise Unknown("This asks whether you meet a requirement.")
            several = len(p.education) > 1
            return v, not several, "Uses the first school in your profile." if several else ""
        if intent in ("work_auth", "sponsorship"):
            return self._work_right(q, low, intent, p, job, f)
        if intent == "citizenship":
            return self._citizenship(q, low, p, f, yes_no_field)
        if intent == "driver_license":
            if not re.search(r"valid|have|hold|possess|^driver|current", low):
                raise Unknown("This asks for details about your license.")
            return _yes_no(_need(p.driver_license, "Driver's license")), True, ""
        if intent == "over_18":
            if re.search(r"\b(16|19|2\d)\b", low):
                raise Unknown("This asks about a different age.")
            return _yes_no(_need(p.over_18, "Whether you are 18 or older")), True, ""
        if kind(intent) == "sensitive":
            v = getattr(p.demographics, intent)
            if not v:
                raise Unknown("Voluntary question. No answer is saved in your profile.")
            return v, True, ""
        return self._derived(q, low, intent, p, job, yes_no_field)

    def _work_right(self, q, low, intent, p: Profile, job: JobInfo, f: Field):
        named = find_countries(q)
        sure, why = True, ""
        if len(named) > 1:
            raise Unknown("This covers more than one country.")
        if named:
            country = named[0]
        else:
            country = job_country(job.location)
            if not country:
                raise Unknown("The question does not say which country, and the job location is unclear.")
            sure, why = False, f"Assumes {country}, from the job location."
        w = next((w for w in p.work_rights if find_countries(w.country)[:1] == [country] or w.country == country), None)
        if not w:
            raise Unknown(f"Your profile does not cover working in {country}.")
        asks_auth = bool(re.search(r"authori[sz]ed|eligible|entitled|right to work|legally|permitted", low))
        asks_visa = bool(re.search(r"sponsor|visa", low))
        spons = None if w.sponsorship_now is None or w.sponsorship_future is None else (w.sponsorship_now or w.sponsorship_future)
        if intent == "work_auth" and (re.search(r"without\b.{0,40}(sponsor|restrict|visa)|any employer|permanent|unrestricted", low)):
            _need(w.authorized, f"Work authorization for {country}"); _need(spons, f"Sponsorship need for {country}")
            return _yes_no(w.authorized and not spons), False, why + " Combines your authorization and sponsorship answers."
        if intent == "work_auth":
            if asks_visa and re.search(r"\b(or|and)\b.*sponsor", low):
                raise Unknown("This combines authorization and sponsorship in one question.")
            return _yes_no(_need(w.authorized, f"Work authorization for {country}")), sure, why
        if re.search(r"\bcitizen|permanent resident|green card", low):
            raise Unknown("This combines citizenship and sponsorship in one question.")
        if asks_auth and re.search(r"(authori[sz]ed|eligible|legally).{0,60}\bwithout\b", low):
            raise Unknown("This combines authorization and sponsorship in one question.")
        _need(spons, f"Sponsorship need for {country}")
        if not re.search(r"future|\bwill\b|would", low) and w.sponsorship_now != w.sponsorship_future:
            return _yes_no(w.sponsorship_now), False, why + " Answers for today only; the question does not mention the future."
        return _yes_no(spons), sure, why

    @staticmethod
    def _citizenship(q, low, p: Profile, f: Field, yes_no_field: bool):
        """Citizenship and permanent residency are different facts, and legal wording varies, so
        anything beyond a plain question goes to the applicant or needs confirmation."""
        if re.search(r"sponsor|visa|\bopt\b|authori[sz]ed|renounc|additional|other country|since obtaining|most recent|\bfirst\b|refugee|asyl|deemed|license requirement", low) and not (f.options and not yes_no_field):
            raise Unknown("This has a specific legal meaning. Please answer it yourself.")
        mine = set(find_countries(p.citizenships)) | ({"United States"} if p.us_citizen else set())
        if p.us_citizen is False:
            mine.discard("United States")
        status = [o for o in f.options if re.search(r"\b(citizen|permanent resident)", o, re.I)]
        if status and not yes_no_field:  # a list of immigration statuses
            _need(p.us_citizen, "Whether you are a U.S. citizen")
            pat = r"(u\.?s\.?|united states|american) citizen|citizens?( or national)? of the (u\.?s\.?|united states)" if p.us_citizen else r"permanent resident" if p.us_permanent_resident else None
            hits = [o for o in f.options if pat and re.search(pat, o, re.I) and not re.search(r"\b(not|neither|none|non)\b", o, re.I)]
            if len(hits) != 1:
                raise Unknown("No choice clearly matches the citizenship in your profile.")
            return hits[0], False, "Chosen from your citizenship. Please confirm the legal wording."
        if not yes_no_field and not re.match(r"\W*(are|do|have|is) (you|your)\b", low):
            if not mine:
                raise Unknown("Your citizenship is not in your profile yet.")
            plain = len(mine) == 1 and not re.search(r"residen|export|licens", low)
            return ", ".join(sorted(mine)), plain, "" if plain else "Please confirm this covers everything the question asks."
        named, resident = set(find_countries(q)), bool(re.search(r"permanent resid|green card|\bresident\b|residency", low))
        citizen = bool(re.search(r"citizen|national", low))
        if named == {"United States"} or not named and re.search(r"\bu\.?s\.? person", low):
            if re.search(r"\bu\.?s\.? person", low):
                if p.us_citizen or p.us_permanent_resident:
                    return "Yes", False, "Citizens and permanent residents are U.S. persons. Please confirm."
                raise Unknown("“U.S. person” is a legal term that your profile does not settle.")
            if citizen and resident:
                if p.us_citizen or p.us_permanent_resident:
                    return "Yes", True, ""
                _need(p.us_citizen, "Whether you are a U.S. citizen"); _need(p.us_permanent_resident, "Whether you are a U.S. permanent resident")
                return "No", True, ""
            if resident:
                return _yes_no(_need(p.us_permanent_resident, "Whether you are a U.S. permanent resident")), False, "Please confirm."
            return _yes_no(_need(p.us_citizen, "Whether you are a U.S. citizen")), True, ""
        if re.search(r"\beu\b|european union", low):
            named |= EU
        if not named:
            raise Unknown("The question does not say which country.")
        if citizen and mine & named:
            return "Yes", False, f"Your citizenship: {', '.join(sorted(mine))}."
        if resident or not p.citizenships:
            raise Unknown("Your profile does not settle this. List all your citizenships there to answer more of these.")
        return "No", False, f"Your citizenship: {', '.join(sorted(mine))}."

    def _derived(self, q, low, intent, p: Profile, job: JobInfo, yes_no_field: bool):
        confirm = "Worked out from your profile. Please confirm."
        home = [x for x in ([p.city] + state_forms(p.state)[:1]) if x]
        if intent == "salary":
            if yes_no_field or "current" in low:
                raise Unknown("Not a question about your desired salary.")
            return _need(p.salary, "Salary expectation"), False, confirm
        if intent == "clearance":
            c = _need(p.clearance, "Security clearance")
            if re.search(r"eligib|obtain|past|ever|previous|willing|interest", low):
                raise Unknown("This asks about more than the clearance you hold now.")
            none = c.strip().lower() in ("none", "no", "n/a")
            return (_yes_no(not none) if yes_no_field or re.match(r"do you", low) else c), False, confirm
        if intent == "noncompete":
            return _yes_no(_need(p.noncompete, "Whether a non-compete binds you")), False, confirm
        if intent == "conviction":
            _need(p.convicted, "Whether you have been convicted of a crime")
            if p.convicted or re.search(r"indict|charged|pending|arrest|sanction|military", low):
                raise Unknown("Please read and answer this one yourself.")
            return "No", False, confirm
        if intent == "employed_now":
            j = p.latest_job
            if not j or "this company" in low:
                raise Unknown("Your profile does not settle this.")
            return _yes_no(not j.end), False, f"Your latest job, {j.company}, has {'an' if j.end else 'no'} end date."
        if intent == "contact_employer":
            return _yes_no(_need(p.contact_employer, "Whether your employer may be contacted")), False, confirm
        if intent == "current_salary":
            return _need(p.current_salary, "Current salary"), False, "You can choose not to share this. Please confirm."
        if intent == "employment_type":
            return _need(p.employment_type, "Employment type"), False, confirm
        if intent == "start_date":
            return _need(p.start_date, "Start date"), False, confirm
        if intent == "hear_about":
            return _need(p.hear_about, "How you usually hear about jobs"), False, confirm
        if intent == "referral":
            raise Unknown("Add a name if someone referred you.")
        if intent in ("located_in", "relocate"):
            at_home = any(re.search(rf"(?<!\w){re.escape(h)}(?!\w)", q, re.I) for h in home)
            state = "|".join(re.escape(s) for s in state_forms(p.state))
            town = re.search(rf"([A-Z][\w.'-]+),\s*(?:{state})\b", q) if state else None
            if town and p.city and not p.city.lower().endswith(town[1].lower()):
                at_home = False  # another city in the same state
                if intent == "located_in":
                    raise Unknown("This names another city in your state.")
            if at_home:
                if not yes_no_field:
                    return _need(p.location, "Location"), False, confirm
                return "Yes", False, f"You live in {p.location}."
            if intent == "relocate":
                return _yes_no(_need(p.relocate, "Willingness to relocate")), False, confirm
            if not yes_no_field:
                return _need(p.location, "Location"), False, confirm
            named, mine = find_countries(q), find_countries(p.country)[:1]
            if named and mine and not re.search(r"commut|within|miles|city|area", low):
                return _yes_no(mine[0] in named), False, f"You live in {mine[0]}."
            raise Unknown("Your profile does not settle whether you live there.")
        if intent in ("onsite", "travel"):
            return _yes_no(_need(getattr(p, intent), title(intent))), False, confirm
        if intent == "prev_employed":
            if not job.company or job.company.lower() not in low and not re.search(r"\b(here|us|our company|this company)\b", low):
                raise Unknown("This asks about a company other than the one hiring.")
            if any(j.company and (_names(j.company, job.company) or _names(job.company, j.company)) for j in p.jobs):
                return "Yes", False, f"{job.company} is in your job history."
            if not p.job_history_complete:
                raise Unknown("Your profile's job history is not marked complete.")
            return "No", False, f"{job.company} is not in your job history."
        if intent == "years_experience":
            hits = [s for s in p.skills if re.search(rf"(?<!\w){re.escape(s.name)}(?!\w)", q, re.I)]
            if len(hits) == 1:
                return f"{hits[0].years:g}", False, f"From your {hits[0].name} experience."
            if re.fullmatch(r"\W*(how many )?(total )?(years|yrs)( of)?( total| relevant| professional| work| working| full.time)*( experience)?( do you have| have you had)?\W*", low):
                return f"{_need(p.total_years, 'Total years of experience'):g}", False, confirm
            raise Unknown("No matching skill with years of experience in your profile.")
        if intent == "language":
            hits = [x for x in p.languages if re.search(rf"\b{re.escape(x.name)}\b", q, re.I)]
            if len(hits) == 1 and hits[0].level and not re.search(r"\b(and|or|&)\b", low):
                if yes_no_field or "fluent" in low:
                    return _yes_no(hits[0].level.lower() in ("fluent", "native")), False, f"You listed {hits[0].name} as {hits[0].level}."
                return hits[0].level, False, confirm
            raise Unknown("Your profile does not settle this language question.")
        raise Unknown("Only you can answer this.")


def _names(a: str, b: str) -> bool:
    """Whether company name a appears in b as whole words: Meta is not Metabase."""
    return bool(re.search(rf"(?<!\w){re.escape(a)}(?!\w)", b, re.I))


_COMMON = set("a an the to of in on at for is are you your do does did have has had been be will would this that with or and any as by it if we our us i my me from please what which how when where why who can could".split())


def _same_details(a: str, b: str) -> bool:
    """Similar wording is not enough: "3 years of Java" and "5 years of Go" read alike but differ.
    Requires equal numbers and negations, and no unmatched content word on both sides."""
    def parts(s):
        w = set(re.findall(r"[a-z0-9+#.'{}]+", s)) - _COMMON
        return {x for x in w if any(c.isdigit() for c in x)}, {x for x in w if x in ("not", "no", "without", "never") or x.endswith("n't")}, w
    na, ga, wa = parts(a)
    nb, gb, wb = parts(b)
    if na != nb or ga != gb or find_countries(a) != find_countries(b):
        return False
    return len(wa & wb) / max(1, len(wa | wb)) >= 0.5 and not ((wa - wb) and (wb - wa) and min(len(wa), len(wb)) <= 4)


def as_record(f: Field, pr: Proposal) -> dict:
    r = asdict(f) | asdict(pr)
    r.pop("company")
    return r | {"proposed": pr.value, "proposed_status": pr.status, "confirmed": pr.status in ("ready", "skip"), "error": "",
        "search": f.type == "combobox" and (pr.intent in SEARCHED or not f.options)}
