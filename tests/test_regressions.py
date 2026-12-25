"""One test per bug found in review."""
import asyncio
import pytest
from applydesk.answers import JobInfo
from applydesk.browser import PageProblem, blockers, company_from_url, clean_url
from applydesk.server import _only_here, link_key
from applydesk.store import Store
from test_answers import YN, ask
from test_browser import by, fill, rig, site  # noqa: F401

def confirm(st, i):
    fs = st.app(i)["fields"]
    for x in fs: x["confirmed"] = True
    st.update_app(i, fields=fs)

async def test_tricky_form(site, rig):
    (base, _), (st, r) = site, rig
    p = st.profile(); p.salary = "$120,000"; st.save_profile(p)
    i = await fill(st, r, base + "/tricky.html"); f = by(st, i)
    assert f["Salary expectations"]["value"] == "120000"                       # number boxes reject "$" and ","
    assert {"I agree to the terms", "I agree to receive news"} <= set(f)       # separate agreements stay separate
    # an edit made in the tab, and a confirmation, both survive "Read page again"
    fs = st.app(i)["fields"]
    next(x for x in fs if x["label"] == "Salary expectations")["confirmed"] = True
    st.update_app(i, fields=fs)
    await r.tabs[i].page.fill("#email", "typed@example.com"); await r.reread(i); f = by(st, i)
    assert f["Email"]["value"] == "typed@example.com" and not f["Email"]["confirmed"] and f["Salary expectations"]["confirmed"]
    # a question that goes away again must not block submission
    k = f["Do you have a portfolio to share?"]["key"]
    await r.set_value(i, k, "Yes"); assert "Describe the portfolio" in by(st, i)
    await r.set_value(i, k, "No"); assert "Describe the portfolio" not in by(st, i)
    # confirming one answer while another is being saved is not lost
    async def slow(): await r.set_value(i, by(st, i)["Email"]["key"], "x@example.com")
    t = asyncio.create_task(slow()); await asyncio.sleep(0.01)
    fs = st.app(i)["fields"]; next(x for x in fs if x["key"] == k)["reason"] = "marker"; st.update_app(i, fields=fs); await t
    assert next(x for x in st.app(i)["fields"] if x["key"] == k)["reason"] == "marker"
    await r.set_value(i, by(st, i)["I agree to the terms"]["key"], "Yes"); confirm(st, i)
    # a permanent hint styled as an error is not a failed submission
    assert await r.submit(i) == "submitted"
    for act in (r.reread(i), r.set_value(i, k, "Yes"), r.submit(i)):
        with pytest.raises(PageProblem): await act
    assert st.app(i)["status"] == "submitted"

async def test_bad_choice_is_reported(site, rig):
    (base, _), (st, r) = site, rig
    i = await fill(st, r, base + "/lever.html"); f = by(st, i)
    for q in ("Country", "Are you at least 18 years of age?"):
        with pytest.raises(PageProblem): await r.set_value(i, f[q]["key"], "Atlantis")

def test_location_dependent_answers_do_not_travel(clf, profile, tmp_path):
    q = "Are you legally authorized to work in the country where this job is located?"
    s = Store(tmp_path / "a.db"); s.remember(q, YN, "Yes", "Acme", False)
    assert ask(clf, profile, q, YN, job=JobInfo("Beta", "", "Berlin, Germany"), mem=s.memories("Beta")).value == ""

def test_profile_beats_old_edit_of_a_plain_fact(clf, profile, tmp_path):
    s = Store(tmp_path / "a.db"); s.remember("Email", [], "old@example.com", "Acme", False)
    assert ask(clf, profile, "Email", job=JobInfo("Beta"), mem=s.memories("Beta")).value == profile.email

def test_unknown_company_answers_are_not_shared(tmp_path):
    s = Store(tmp_path / "a.db"); s.remember("Why us?", [], "Because", "", True)
    assert s.memories("Other") == []

def test_similar_company_names_and_cities(clf, profile):
    profile.jobs[0].company = "Meta"
    assert ask(clf, profile, "Have you ever worked for Metabase before?", YN, job=JobInfo("Metabase")).value == "No"
    assert ask(clf, profile, "Are you currently located in Dallas, Texas?", YN).value == ""
    assert ask(clf, profile, "Do you live in Texas?", YN).value == "Yes"

@pytest.mark.parametrize("u,c", [("https://acme.wd5.myworkdayjobs.com/en-US/x", "Acme"), ("https://boards.greenhouse.io/embed/job_app?for=acme&token=1", "Acme"), ("https://careers.acme.co.uk/1", "Acme"), ("https://jobs.lever.co/acme/1", "Acme")])
def test_company_from_link(u, c): assert company_from_url(u) == c

def test_links_with_tracking_are_the_same_job():
    a = "https://boards.greenhouse.io/acme/jobs/1"
    assert link_key(a) == link_key(a + "?gh_src=abc&utm_source=x") != link_key(a + "?gh_jid=2")
    assert clean_url("https://x.example.com/careers#/job/5").endswith("#/job/5")

def test_resume_links_in_indirect_objects(tmp_path):
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject
    from applydesk.resume import read_contact
    w = PdfWriter(); p = w.add_blank_page(200, 200)
    act = w._add_object(DictionaryObject({NameObject("/URI"): TextStringObject("https://github.com/example")}))
    an = w._add_object(DictionaryObject({NameObject("/A"): act}))
    p[NameObject("/Annots")] = w._add_object(ArrayObject([an])); w.write(tmp_path / "r.pdf")
    assert read_contact(tmp_path / "r.pdf").get("github") == "https://github.com/example"
