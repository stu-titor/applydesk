import asyncio, http.server, json, time, threading, functools
from pathlib import Path
from urllib.parse import parse_qs
import pytest
from applydesk.answers import Answerer
from applydesk.browser import PageProblem, Runner, blockers, clean_url
from applydesk.store import Store

@pytest.fixture
def site():
    posts = []
    class H(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            posts.append(self.rfile.read(int(self.headers["Content-Length"])).decode())
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(b"<h1>Application submitted</h1>")
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=str(Path(__file__).parent / "forms")))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://localhost:{s.server_port}", posts
    s.shutdown()

@pytest.fixture
async def rig(clf, profile, tmp_path):
    cv = tmp_path / "cv.pdf"; cv.write_bytes(b"%PDF-1.4 test"); profile.resume_path = str(cv)
    st = Store(tmp_path / "t.db"); st.save_profile(profile)
    r = Runner(st, Answerer(clf), tmp_path, headless=True)
    yield st, r
    await r.close()

async def fill(st, r, *urls):
    ids = [st.add_app(u)[0] for u in urls]
    for i in ids: r.enqueue(i)
    await asyncio.gather(*list(r.tasks.values()))
    return ids if len(ids) > 1 else ids[0]

def by(st, i): return {f["label"]: f for f in st.app(i)["fields"]}

async def test_greenhouse_style_full_cycle(site, rig):
    (base, posts), (st, r) = site, rig
    i = await fill(st, r, base + "/greenhouse.html"); a = st.app(i); f = by(st, i)
    assert a["status"] == "review" and (a["company"], a["title"], a["location"]) == ("Acme", "Platform Engineer", "Austin, TX"), a["note"]
    assert "Email confirm" not in f                                    # decoy ignored
    assert f["First Name"]["value"] == "Jordan"                        # restored after the resume parser overwrote it
    assert f["Are you legally authorized to work in the United States?"]["value"] == "Yes"
    assert f["Will you now or in the future require sponsorship to work in the United States?"]["value"] == "No"
    assert f["Which U.S. state do you live in?"]["value"] == "Texas"
    assert f["I acknowledge the candidate privacy notice"]["value"] == "" and f["Gender"]["value"] == ""
    assert f["Country"]["value"] == "United States +1"
    assert f["School"]["value"] == "University of Texas - Austin" and f["School"]["status"] == "check" and "Resume" in f      # only listed after typing
    assert "Which team interests you most?" in f                       # appeared after another answer
    with pytest.raises(PageProblem): await r.submit(i)                 # blocked while answers are missing
    assert not posts
    for q, v in {"I acknowledge the candidate privacy notice": "I acknowledge", "Why do you want to work at Acme?": "Real reason.", "Which team interests you most?": "Infra"}.items():
        await r.set_value(i, f[q]["key"], v)
    fs = st.app(i)["fields"]
    for x in fs: x["confirmed"] = True
    st.update_app(i, fields=fs)
    page = r.tabs[i].page
    await page.fill("#why", "Edited in the tab")                       # an edit made in the browser needs a second look
    with pytest.raises(PageProblem, match="differs"): await r.submit(i)
    assert not posts and by(st, i)["Why do you want to work at Acme?"]["value"] == "Edited in the tab"
    fs = st.app(i)["fields"]
    for x in fs: x["confirmed"] = True
    st.update_app(i, fields=fs)
    assert await r.submit(i) == "submitted"
    sent = json.loads(posts[0])
    assert len(posts) == 1 and sent["first_name"] == "Jordan" and sent["auth"] == "Yes" and sent["visa"] == "No" and sent["state"] == "Texas" and sent["country"] == "United States +1" and sent["resume"] == "cv.pdf" and sent["fax"] == ""
    with pytest.raises(PageProblem): await r.submit(i)                 # never twice

async def test_parallel_lever_ashby_embedded_closed(site, rig):
    (base, posts), (st, r) = site, rig
    t = time.time()
    g, l, a, e, c = await fill(st, r, *(f"{base}/{n}.html" for n in ("greenhouse", "lever", "ashby", "embedded", "closed")))
    assert time.time() - t < 25                                        # hidden tabs must not stall
    assert by(st, g)["Are you legally authorized to work in the United States?"]["value"] == "Yes" and by(st, g)["Country"]["value"] == "United States +1"
    for i in (l, e):
        f = by(st, i)
        assert f["Full name"]["value"] == "Jordan Avery" and f["Are you at least 18 years of age?"]["value"] == "Yes" and f["Country"]["value"] == "United States"
        assert f["Which tools do you use?"]["options"] == ["SQL", "Python", "Excel"] and not f["Which tools do you use?"]["value"] and f["Which tools do you use?"]["required"]
        assert not f["Contact me about future jobs"]["value"]
    f = by(st, a)
    assert f["Legal Name"]["value"] == "Jordan Avery" and f["Are you able to work from our office three days a week?"]["value"] == "Yes" and f["Are you able to work from our office three days a week?"]["required"]
    assert st.app(c)["status"] == "error"
    # multi-select edit, then a real submit on the lever form
    k = by(st, l)["Which tools do you use?"]["key"]
    await r.set_value(l, k, ["SQL", "Excel"]); await r.set_value(l, k, ["Python", "Excel"])
    assert await r.submit(l) == "submitted" and parse_qs(posts[0])["tools"] == ["Python", "Excel"] and "marketing" not in posts[0]
    # a refused submission is reported, not counted as sent
    fs = st.app(a)["fields"]
    for x in fs: x["confirmed"] = True
    st.update_app(a, fields=fs)
    assert await r.submit(a) == "attention" and "verify your email" in st.app(a)["note"]
    # closing a tab is noticed; reopening keeps manual edits
    await r.set_value(e, by(st, e)["LinkedIn URL"]["key"], "https://linkedin.com/in/other")
    await r.tabs[e].page.close(); await asyncio.sleep(0.2)
    assert st.app(e)["status"] == "closed"
    r.enqueue(e); await asyncio.gather(*list(r.tasks.values()))
    assert by(st, e)["LinkedIn URL"]["value"] == "https://linkedin.com/in/other"

@pytest.mark.parametrize("u,out", [("jobs.lever.co/acme/6ed76ce8-4156-4b60-b120-403538bd66cd", "https://jobs.lever.co/acme/6ed76ce8-4156-4b60-b120-403538bd66cd/apply"), ("https://www.linkedin.com/jobs/view/1", None), ("file:///etc/passwd", None), ("javascript:alert(1)", None)])
def test_links(u, out):
    if out: assert clean_url(u) == out
    else:
        with pytest.raises((PageProblem, ValueError)): clean_url(u)
