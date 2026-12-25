"""Drives real browser tabs: read each form, fill it, verify it, and submit only when told to.

One persistent Chrome profile is used so the applicant can sign in to portals themselves.
No attempt is made to hide automation or get around CAPTCHAs; those are left to the applicant.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, urlunsplit

from playwright.async_api import Error as PWError
from playwright.async_api import Frame, Page, async_playwright

from .answers import Answerer, Field, JobInfo, as_record
from .options import match
from .places import country_name
from .store import Store

log = logging.getLogger("applydesk")
PAGE_JS = (Path(__file__).parent / "web" / "page.js").read_text()
BLOCKED = {"linkedin.com": "LinkedIn", "indeed.com": "Indeed", "glassdoor.com": "Glassdoor", "ziprecruiter.com": "ZipRecruiter"}
DONE = re.compile(r"thank(s| you) for (applying|your (application|interest|submission))|application (has been |was )?(successfully )?(submitted|received)|we('ve| have) received your application|successfully submitted", re.I)
READY_STATES = ("review", "attention")


class PageProblem(Exception):
    """A problem worth showing to the applicant as is."""


def clean_url(raw: str) -> str:
    """Validate a job link and point it at the application form where the pattern is known."""
    u = urlsplit(raw.strip() if "://" in raw else "https://" + raw.strip())
    if u.scheme not in ("http", "https") or not u.hostname or ("." not in u.hostname and u.hostname != "localhost"):
        raise PageProblem("That is not a web link.")
    for dom, name in BLOCKED.items():
        if u.hostname == dom or u.hostname.endswith("." + dom):
            raise PageProblem(f"{name} does not allow automated applications. Open the job and paste the employer's own application link instead.")
    path = u.path.rstrip("/")
    if u.hostname in ("jobs.lever.co", "jobs.eu.lever.co") and re.fullmatch(r"/[^/]+/[0-9a-f-]{36}", path):
        path += "/apply"
    if u.hostname == "jobs.ashbyhq.com" and re.fullmatch(r"/[^/]+/[0-9a-f-]{36}", path):
        path += "/application"
    return urlunsplit((u.scheme, u.netloc, path, u.query, u.fragment if u.fragment.startswith(("/", "!/")) else ""))  # some sites route with "#/"


def company_from_url(url: str) -> str:
    u = urlsplit(url)
    if any(h in (u.hostname or "") for h in ("greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com")):
        seg = [s for s in u.path.split("/") if s and s not in ("embed", "job_app")]
        name = parse_qs(u.query).get("for", [""])[0] or (seg[0] if seg else "")
        return re.sub(r"[-_]+", " ", name).title()
    parts = (u.hostname or "").split(".")
    if len(parts) > 2 and parts[-2] in ("myworkdayjobs", "icims", "bamboohr", "breezy", "recruitee", "teamtailor", "applytojob"):
        return re.sub(r"^(careers|jobs)-", "", parts[0]).replace("-", " ").title()
    if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net", "ac"):
        parts.pop()
    return parts[-2].title() if len(parts) >= 2 and not parts[-1].isdigit() else ""


def _only_reads(req) -> bool:
    """GET requests, and GraphQL calls that are queries. Mutations and form posts are not reads."""
    if req.method in ("GET", "HEAD", "OPTIONS"):
        return True
    try:
        body = req.post_data_json
        return "graphql" in req.url and isinstance(body, dict) and str(body.get("query", "")).lstrip().startswith("query")
    except Exception:
        return False


def holds(f: dict, now) -> bool:
    """The page still shows what was put there, allowing for controls that display a short form."""
    return same(now, f["value"]) or bool(f.get("shown")) and now == f["shown"]


def same_words(value: str, opts: list[str]) -> str | None:
    """The one option made of exactly the same words, ignoring punctuation and "at"/"the"."""
    words = lambda t: sorted(w for w in re.findall(r"\w+", t.lower()) if w not in ("at", "the"))
    hits = [o for o in opts if words(o) == words(value)]
    return hits[0] if len(hits) == 1 else None


def same(a, b) -> bool:
    if isinstance(a, list) or isinstance(b, list):
        f = lambda x: sorted(x) if isinstance(x, list) else [x] if x else []
        return f(a) == f(b)
    n = lambda s: re.sub(r"\s+", " ", str(s)).strip()
    if n(a) == n(b):
        return True
    da, db = re.sub(r"\D", "", str(a)), re.sub(r"\D", "", str(b))  # phone inputs reformat what is typed
    return len(da) >= 7 and len(db) >= 7 and not re.search(r"[A-Za-z]", str(a) + str(b)) and (da.endswith(db) or db.endswith(da))


class Tab:
    def __init__(self, page: Page):
        self.page = page
        self.lock = asyncio.Lock()
        self.frame: Frame = page.main_frame
        self.uploads = 0  # requests sending data that have not finished
        page.on("request", lambda r: self._count(r, 1))
        page.on("requestfinished", lambda r: self._count(r, -1))
        page.on("requestfailed", lambda r: self._count(r, -1))

    def _count(self, r, n: int) -> None:
        if r.method in ("POST", "PUT"):
            self.uploads = max(0, self.uploads + n)

    async def quiet(self) -> None:
        """Wait for an upload, and the resume reading that may follow it, to finish."""
        idle = 0
        for _ in range(100):
            await asyncio.sleep(0.1)
            idle = 0 if self.uploads else idle + 1
            if idle >= 6:
                return


class Runner:
    def __init__(self, store: Store, answerer: Answerer, data_dir: Path, *, headless=False, parallel=3, on_change=lambda: None, block_writes=False):
        self.store, self.answerer, self.dir = store, answerer, data_dir
        self.headless, self.on_change, self.block_writes = headless, on_change, block_writes
        self.sem = asyncio.Semaphore(parallel)
        self.tabs: dict[int, Tab] = {}
        self.tasks: dict[int, asyncio.Task] = {}
        self._pw = self._ctx = None
        self._start = asyncio.Lock()

    async def context(self):
        async with self._start:
            if self._ctx is None:
                self._pw = self._pw or await async_playwright().start()
                kw = dict(headless=self.headless, accept_downloads=False, viewport={"width": 1280, "height": 900})
                folder = str(self.dir / "browser")
                try:
                    ctx = await self._pw.chromium.launch_persistent_context(folder, channel="chrome", **kw)
                except PWError as e:
                    if "is not found" not in str(e) and "Executable doesn't exist" not in str(e):
                        raise
                    ctx = await self._pw.chromium.launch_persistent_context(folder, **kw)
                await ctx.add_init_script(PAGE_JS)
                if self.block_writes:  # used by the live check: nothing can leave the machine
                    await ctx.route("**/*", lambda r: r.continue_() if _only_reads(r.request) else r.abort())
                ctx.on("close", self._closed)
                self._ctx = ctx
            return self._ctx

    def _closed(self, *_):
        self._ctx = None
        for i in list(self.tabs):
            self._lost(i)

    def _lost(self, app_id: int):
        self.tabs.pop(app_id, None)
        a = self.store.app(app_id)
        if a and a["status"] in READY_STATES:
            self.store.update_app(app_id, status="closed", note="The browser tab was closed. Reopen to fill it again; your edits are remembered.")
            self.on_change()

    async def close(self):
        for t in self.tasks.values():
            t.cancel()
        if self._ctx:
            await self._ctx.close()
        if self._pw:
            await self._pw.stop()
            self._pw = None

    # ---- queue ----
    def enqueue(self, app_id: int) -> None:
        old = self.tasks.get(app_id)
        if old and not old.done():
            return
        self.store.update_app(app_id, status="queued", note="")
        t = asyncio.create_task(self._run(app_id))
        self.tasks[app_id] = t
        t.add_done_callback(lambda done: self.tasks.pop(app_id) if self.tasks.get(app_id) is done else None)

    async def _run(self, app_id: int) -> None:
        async with self.sem:
            try:
                self._set(app_id, "filling")
                await self._fill_application(app_id)
            except asyncio.CancelledError:
                raise
            except PageProblem as e:
                self._set(app_id, "error", str(e))
            except PWError as e:
                log.warning("application %s: %s", app_id, e)
                self._set(app_id, "error", "The page could not be loaded or changed while it was being filled. Try again.")
            except Exception:
                log.exception("application %s failed", app_id)
                self._set(app_id, "error", "Something unexpected went wrong. Details are in the terminal window.")

    def _set(self, app_id: int, status: str, note: str = "") -> None:
        self.store.update_app(app_id, status=status, note=note)
        self.on_change()

    # ---- reading ----
    async def _open(self, app_id: int, url: str) -> Tab:
        old = self.tabs.pop(app_id, None)
        if old and not old.page.is_closed():
            await old.page.close()
        page = await (await self.context()).new_page()
        page.set_default_timeout(8000)
        tab = self.tabs[app_id] = Tab(page)
        page.on("close", lambda *_: self._lost(app_id) if self.tabs.get(app_id) is tab else None)
        resp = await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        if resp and resp.status >= 400:
            raise PageProblem(f"The site answered with error {resp.status}. The job may be closed.")
        return tab

    async def _scan(self, tab: Tab) -> list[dict]:
        """Fields from whichever frame holds the form (career sites often embed it)."""
        best: list[dict] = []
        for fr in tab.page.frames:
            try:
                got = await fr.evaluate("window.__applydesk ? __applydesk.scan() : null")
                if got is None:
                    await fr.evaluate(PAGE_JS)
                    got = await fr.evaluate("__applydesk.scan()")
            except PWError:
                continue
            if len(got) > len(best):
                best, tab.frame = got, fr
        return best

    async def _wait_form(self, tab: Tab) -> list[dict]:
        """Wait until the form has appeared and stopped growing."""
        last, still, clicked = -1, 0, False
        for i in range(40):
            f = await self._scan(tab)
            still = still + 1 if len(f) == last else 0
            last = len(f)
            if len(f) >= 3 and still >= 3:
                return f
            if i == 10 and len(f) < 3 and not clicked:
                clicked = True
                b = tab.page.get_by_role("link", name=re.compile(r"^apply( now| here| for this (job|role|position))?$", re.I)).or_(
                    tab.page.get_by_role("button", name=re.compile(r"^apply( now| for this (job|role|position))?$", re.I)))
                if await b.count():
                    href = await b.first.evaluate("e => e.closest('a')?.href || ''")
                    if href.startswith("http"):  # follow links here: a click could open a tab we are not watching
                        await tab.page.goto(clean_url(href), wait_until="domcontentloaded", timeout=45000)
                    else:
                        await b.first.evaluate("e => e.click()")
            await asyncio.sleep(0.25)
        if last >= 1:
            return f
        raise PageProblem("No application form was found on this page. If it needs a sign-in, do that in the browser tab and press “Read page again”.")

    async def _handle(self, tab: Tab, key: str, index: int = 0):
        h = (await tab.frame.evaluate_handle("([k,i]) => __applydesk.el(k,i)", [key, index])).as_element()
        if not h:
            raise PageProblem("This field is no longer on the page.")
        return h

    @staticmethod
    async def _press(tab: Tab, key: str, index: int = 0) -> None:
        if not await tab.frame.evaluate("([k,i]) => __applydesk.press(k,i)", [key, index]):
            raise PageProblem("This field is no longer on the page.")

    async def _load_options(self, tab: Tab, f: dict) -> None:
        """Dropdowns built with scripts only list their options once opened."""
        if f["type"] != "combobox" or f["options"]:
            return
        try:
            h = await self._handle(tab, f["key"])
            await self._press(tab, f["key"])
            for _ in range(6):
                o = await tab.frame.evaluate("k => __applydesk.openOptions(k).map(__applydesk.text)", f["key"])
                if o:
                    break
                await asyncio.sleep(0.08)
            f["options"] = [x for x in o if not re.match(r"(no options|loading|start typing)", x, re.I)]
            await h.press("Escape")
        except (PWError, PageProblem):
            f["options"] = []

    # ---- writing ----
    async def _write(self, tab: Tab, f: dict, value) -> str:
        """Put a value in a field, then read it back. Returns "" on success, else a message."""
        key, kind = f["key"], f["type"]
        try:
            if kind == "file":
                path = Path(str(value)).expanduser()
                if not path.is_file():
                    return f"The file {path.name} could not be found."
                await (await self._handle(tab, key)).set_input_files(str(path))
                return ""
            if kind in ("radio", "checkboxes", "buttons", "checkbox"):
                await self._toggle(tab, f, value)
            elif kind == "select":
                h = await self._handle(tab, key)
                if value and value not in f["options"]:
                    return "That is not one of the choices on this form."
                if value:
                    await h.select_option(label=await tab.frame.evaluate("([k,v]) => [...__applydesk.el(k).options].find(o => __applydesk.clean(o.text) === v)?.text ?? v", [key, value]))
                else:
                    await h.evaluate("e => { e.value=''; e.dispatchEvent(new Event('change',{bubbles:true})) }")
            elif kind == "combobox":
                if isinstance(value, list):  # a dropdown that takes several choices
                    have = await self._current(tab, key)
                    for v in value:
                        if v not in (have if isinstance(have, list) else [have]) and (err := await self._pick(tab, f, v)):
                            return err
                    f["value"] = value
                else:
                    got = await self._pick(tab, f, str(value))
                    if got is not None:
                        return got
            else:
                h = await self._handle(tab, key)
                if kind == "number" and (m := re.fullmatch(r"\D?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:usd)?", str(value).strip(), re.I)):
                    value = f["value"] = m[1].replace(",", "")
                await h.fill(str(value))
                if f.get("intent") == "location" and "location-input" in f.get("hints", []):
                    return await self._suggested(tab, f, h, str(value))
            await asyncio.sleep(0.03)
            now = await self._current(tab, key)
            return "" if same(now, value) else "The page did not keep this answer. Please set it in the browser tab."
        except PageProblem as e:
            return str(e)
        except PWError as e:
            log.info("write %s failed: %s", f["label"][:60], str(e).splitlines()[0])
            return "This field could not be filled automatically. Please set it in the browser tab."

    async def _toggle(self, tab: Tab, f: dict, value) -> None:
        if f["type"] == "checkbox":
            want = [0] if value in ("Yes", True) else []
        else:
            vals = value if isinstance(value, list) else [value] if value else []
            if any(v not in f["options"] for v in vals):
                raise PageProblem("That is not one of the choices on this form.")
            want = [f["options"].index(v) for v in vals]
        n = 1 if f["type"] == "checkbox" else len(f["options"])
        for i in range(n):
            h = await self._handle(tab, f["key"], i)
            if f["type"] == "buttons":
                if i in want and f.get("current") != f["options"][i]:
                    await self._press(tab, f["key"], i)
                continue
            on = await h.is_checked()
            if on == (i in want) or (f["type"] == "radio" and i not in want):
                continue
            await h.evaluate("e => (e.labels && e.labels[0] && e.labels[0].htmlFor ? e.labels[0] : e).click()")

    async def _pick(self, tab: Tab, f: dict, value: str) -> str | None:
        """Choose from a scripted dropdown. A message means failure; None means "now verify"."""
        h = await self._handle(tab, f["key"])
        if not value:
            await h.press("Backspace")
            return None
        was = await self._current(tab, f["key"])
        await self._press(tab, f["key"])
        listed = value in f["options"]
        queries = [value if listed else value.split(",")[0]]
        if not listed and re.search(r" at | - ", value):  # "University of Texas at Austin" may be listed as "University of Texas - Austin"
            queries.append(re.split(r" at | - ", value)[0])
        for query in queries:
            await h.fill(query)
            for n in range(16 if listed else 22):
                await asyncio.sleep(0.03 if n < 4 else 0.12)
                opts = await tab.frame.evaluate("k => __applydesk.openOptions(k).map(__applydesk.text)", f["key"])
                if not opts:
                    continue
                pick, exact = (value, True) if value in opts else (None, True)
                if not pick and not listed:
                    m = match(value, opts, f.get("intent", ""))
                    pick = m[0] if m and m[1] else self._same_place(value, opts)
                    if not pick:
                        pick, exact = same_words(value, opts), False
                if not pick:
                    continue
                if not await tab.frame.evaluate("([k,v]) => __applydesk.pickOption(k,v)", [f["key"], pick]):
                    continue  # the list refreshed under us
                await asyncio.sleep(0.05)
                now = await self._current(tab, f["key"])
                if not same(now, pick) and not (now and str(now) in pick and (now != was or str(now).startswith("+"))):  # a country list may show just "+1" afterwards
                    return "The page did not keep this answer. Please set it in the browser tab."
                f["value"], f["shown"] = pick, now
                if not exact and f.get("source") == "profile":
                    f.update(status="check", confirmed=False, reason=f"Listed on this form as “{pick}”.")
                return ""
        await h.fill("")
        await h.press("Escape")
        await h.evaluate("e => e.blur()")
        return "No matching choice was offered. Please pick one in the browser tab."

    async def _suggested(self, tab: Tab, f: dict, h, value: str) -> str:
        """A text box that only counts once one of its suggestions is clicked."""
        await h.fill("")
        await h.type(value.split(",")[0], delay=40)
        for _ in range(25):
            await asyncio.sleep(0.15)
            opts = await tab.frame.evaluate("k => __applydesk.suggestions(k).map(__applydesk.text)", f["key"])
            pick = value if value in opts else self._same_place(value, opts)
            if pick:
                await tab.frame.evaluate("([k,v]) => __applydesk.pickSuggestion(k,v)", [f["key"], pick])
                await asyncio.sleep(0.1)
                f["value"] = await self._current(tab, f["key"])
                return "" if f["value"] else "The page did not keep this answer. Please set it in the browser tab."
        await h.fill("")
        return "No matching place was suggested. Please pick one in the browser tab."

    @staticmethod
    def _same_place(value: str, opts: list[str]) -> str | None:
        """"Austin, TX, United States" matches "Austin, Texas, United States" but not "Austin, Minnesota"."""
        from .places import state_forms
        parts = [p.strip() for p in value.split(",")]
        if len(parts) < 2:
            return None
        def ok(o: str) -> bool:
            q = [x.strip().lower() for x in o.split(",")]
            return len(q) > 1 and q[0] == parts[0].lower() and all(
                any(s.lower() in q for s in state_forms(p)) or any(country_name(x) == country_name(p) for x in q) for p in parts[1:])
        hits = [o for o in opts if ok(o)]
        return hits[0] if len(hits) == 1 else None

    async def _current(self, tab: Tab, key: str):
        return await tab.frame.evaluate("k => __applydesk.current(k)", key)

    # ---- the main flow ----
    async def _fill_application(self, app_id: int, reload: bool = True) -> None:
        app = self.store.app(app_id)
        tab = self.tabs.get(app_id)
        if reload or not tab or tab.page.is_closed():
            tab = await self._open(app_id, app["url"])
        async with tab.lock:
            raw = await self._wait_form(tab)
            j = await tab.page.evaluate("window.__applydesk ? __applydesk.job() : {company:'',title:'',location:''}")
            job = JobInfo(app["company"] or j["company"] or company_from_url(tab.page.url), j["title"] or app["title"], j["location"] or app["location"])
            self.store.update_app(app_id, company=job.company, title=job.title, location=job.location)
            self.on_change()
            records: dict[str, dict] = {}
            mine = {f["key"]: f for f in app["fields"] if f["source"] == "you" and f["value"]}
            if not reload:  # same page read again: what is on it now stands, including edits made there
                old = {f["key"]: f for f in app["fields"]}
                for f in raw:
                    o = old.get(f["key"])
                    if not o or o["label"] != f["label"] or not (o["value"] or f["current"]):
                        continue
                    if f["type"] != "file" and not holds(o, f["current"]):
                        o.update(value=f["current"], **_changed(o, f["current"]))
                    records[f["key"]] = o
                raw = [f for f in raw if f["key"] not in records]
            await self._pass(tab, raw, records, job, mine)
            for _ in range(3):  # answers can reveal more questions
                raw = await tab.frame.evaluate("__applydesk.scan()")
                fresh = [f for f in raw if f["key"] not in records]
                if not fresh:
                    break
                await self._pass(tab, fresh, records, job, mine)
            await self._settle(tab, records)
            order = {f["key"]: i for i, f in enumerate(await tab.frame.evaluate("__applydesk.scan()"))}
            fields = sorted((r for k, r in records.items() if k in order or r["type"] == "file"), key=lambda r: order.get(r["key"], 999))
            more = await tab.frame.evaluate("__applydesk.nextButton() && !__applydesk.submitButton()")
        note = "This form has more than one page. After reviewing, press Next in the browser tab, then “Read page again” here." if more else ""
        self.store.update_app(app_id, fields=fields, status="review", note=note)
        self.on_change()

    async def _pass(self, tab: Tab, raw: list[dict], records: dict, job: JobInfo, mine: dict | None = None) -> None:
        for f in raw:
            await self._load_options(tab, f)
        fields = [Field(**f) for f in raw]
        props = await asyncio.to_thread(self.answerer.propose, fields, self.store.profile(), job, self.store.memories(job.company))
        recs = [as_record(f, p) for f, p in zip(fields, props)]
        for r in recs:
            old = (mine or {}).get(r["key"])
            if old and old["label"] == r["label"] and (r["type"] != "file" or Path(old["value"]).is_file()):  # keep edits made before the tab was reopened
                again = r["intent"] == "consent"  # agreements are confirmed afresh
                r.update(value=old["value"], status="check" if again else "ready", source="you", reason="", confirmed=not again)
            records[r["key"]] = r
        # The resume goes first: some sites read it and overwrite other fields.
        files = [r for r in recs if r["type"] == "file" and r["value"]]
        for r in files:
            self._note(r, await self._write(tab, r, r["value"]))
        if files:
            await tab.quiet()
        for r in recs:
            if r["type"] == "file":
                continue
            if r["value"]:
                self._note(r, await self._write(tab, r, r["value"]))
                if not r["error"]:
                    r["proposed"] = r["value"]
            elif r["current"]:  # filled by the site itself, for example from the resume
                r["value"] = r["current"]
                r.update(status="check", source="the site", reason="The site filled this in. Please check it.", confirmed=False)

    @staticmethod
    def _note(r: dict, err: str) -> None:
        r["error"] = err
        if err:
            r.update(value="", status="needs" if r["required"] else "skip", confirmed=not r["required"], reason=err)

    async def _settle(self, tab: Tab, records: dict) -> None:
        """Final check that the page still holds what was written."""
        now = {f["key"]: f["current"] for f in await tab.frame.evaluate("__applydesk.scan()")}
        for k, r in records.items():
            if r["type"] != "file" and r["value"] and k in now and not holds(r, now[k]):
                self._note(r, await self._write(tab, r, r["value"]))

    # ---- actions from the review screen ----
    def _tab(self, app_id: int) -> Tab:
        t = self.tabs.get(app_id)
        if not t or t.page.is_closed():
            raise PageProblem("The browser tab for this application is closed. Reopen it first.")
        return t

    async def show(self, app_id: int) -> None:
        await self._tab(app_id).page.bring_to_front()

    async def reread(self, app_id: int) -> None:
        self._tab(app_id)
        if self.store.app(app_id)["status"] not in (*READY_STATES, "error"):
            raise PageProblem("This application cannot be read again right now.")
        self._set(app_id, "filling")
        try:
            await self._fill_application(app_id, reload=False)
        except Exception as e:
            if not isinstance(e, (PageProblem, PWError)):
                log.exception("rereading application %s failed", app_id)
            self._set(app_id, "attention", str(e) if isinstance(e, PageProblem) else "The page could not be read. Try again.")

    async def set_value(self, app_id: int, key: str, value) -> dict:
        tab = self._tab(app_id)
        async with tab.lock:
            if self.store.app(app_id)["status"] not in READY_STATES:
                raise PageProblem("This application cannot be edited right now.")
            fields = self.store.app(app_id)["fields"]
            f = next((x for x in fields if x["key"] == key), None)
            if not f:
                raise PageProblem("That field is not part of this application.")
            f["current"] = await self._current(tab, key)
            f["value"] = value
            f.pop("shown", None)
            err = await self._write(tab, f, value)
            if err:
                raise PageProblem(err)
            value = f["value"]
            f.update(status="ready" if value else "needs" if f["required"] else "skip", confirmed=bool(value) or not f["required"], source="you" if value else "", reason="", error="")
            known = {x["key"] for x in fields}
            page = await tab.frame.evaluate("__applydesk.scan()")
            extra, records = [x for x in page if x["key"] not in known], {}
            if extra:
                a = self.store.app(app_id)
                await self._pass(tab, extra, records, JobInfo(a["company"], a["title"], a["location"]))
            # Merge into the latest copy: other answers may have been confirmed while this one was written.
            here, merged = {x["key"] for x in page} | {key}, []
            for x in self.store.app(app_id)["fields"]:
                if x["key"] == key:
                    merged += [f, *records.values()]
                elif x["key"] in here or x["type"] == "file":  # questions that went away are dropped
                    merged.append(x)
            self.store.update_app(app_id, fields=merged)
            return f

    async def sync(self, app_id: int, tab: Tab) -> list[str]:
        """Bring in edits made directly in the browser. Returns the labels that changed."""
        fields = self.store.app(app_id)["fields"]
        now = {f["key"]: f for f in await self._scan(tab)}
        if not now:
            raise PageProblem("The form is no longer on the page. Look at the browser tab.")
        changed = []
        fields = [f for f in fields if f["key"] in now or f["type"] == "file"]
        for f in fields:
            if f["key"] in now and f["type"] != "file" and not holds(f, now[f["key"]]["current"]):
                f.update(value=now[f["key"]]["current"], **_changed(f, now[f["key"]]["current"]))
                changed.append(f["label"])
        known = {f["key"] for f in fields}
        for k, n in now.items():
            if k not in known:
                await self._load_options(tab, n)
                r = as_record(Field(**n), self.answerer.propose([Field(**n)], self.store.profile(), JobInfo(), [])[0])
                r.update(value=n["current"], proposed="", source="the browser tab" if n["current"] else "", confirmed=False, status="check" if n["current"] else "needs" if n["required"] else "skip", reason="New on the page since your review.")
                r["confirmed"] = r["status"] == "skip"
                fields.append(r)
                if r["status"] != "skip":
                    changed.append(r["label"])
        self.store.update_app(app_id, fields=fields)
        return changed

    async def submit(self, app_id: int) -> str:
        """Press the site's submit button once, after checking the page equals what was reviewed."""
        tab = self._tab(app_id)
        async with tab.lock:
            if self.store.app(app_id)["status"] not in READY_STATES:
                raise PageProblem("This application is not ready to submit.")
            changed = await self.sync(app_id, tab)
            if changed:
                raise PageProblem("The page differs from what you reviewed: " + ", ".join(c[:60] for c in changed[:4]) + ". Check the marked answers, then submit again.")
            open_ = blockers(self.store.app(app_id)["fields"])
            if open_:
                raise PageProblem(f"{len(open_)} answer(s) still need you: " + ", ".join(b[:60] for b in open_[:4]))
            b = (await tab.frame.evaluate_handle("__applydesk.submitButton()")).as_element()
            if not b:
                raise PageProblem("No submit button was found. Finish this one in the browser tab.")
            before, cap, errs = tab.page.url, False, []
            old_errs = set(await tab.frame.evaluate("__applydesk.errors()"))  # hints that were there all along
            seen = {m.group(0).lower() for t in await self._texts(tab) for m in DONE.finditer(t)}  # wording already on the page proves nothing
            self._set(app_id, "submitting")
            try:
                await tab.page.bring_to_front()
                await b.click()
                for n in range(60):
                    await asyncio.sleep(0.5)
                    if await self._finished(tab, before, seen):
                        self.store.update_app(app_id, status="submitted", note="", submitted=time.time())
                        self.store.record_outcomes(app_id, self.store.app(app_id)["fields"])
                        self.on_change()
                        return "submitted"
                    try:
                        cap = any([await fr.evaluate("window.__applydesk ? __applydesk.captcha() : false") for fr in tab.page.frames])
                        errs = [x for x in await tab.frame.evaluate("window.__applydesk ? __applydesk.errors() : []") if x not in old_errs]
                    except PWError:
                        continue  # mid-navigation
                    if cap or errs and n >= 3:
                        break
            except PWError as e:
                log.warning("submit %s: %s", app_id, e)
            note = "The site wants a human check (CAPTCHA). Complete it in the browser tab, then mark this as submitted." if cap else (
                "The site reported: " + "; ".join(errs)[:300] if errs else "The site did not confirm the submission. Look at the browser tab before trying again, to avoid applying twice.")
            self._set(app_id, "attention", note)
            if not tab.page.is_closed():
                await tab.page.bring_to_front()
            return "attention"

    @staticmethod
    async def _texts(tab: Tab) -> list[str]:
        return [await fr.evaluate("document.body ? document.body.innerText.slice(0,40000) : ''") for fr in tab.page.frames]

    async def _finished(self, tab: Tab, before: str, seen: set[str]) -> bool:
        try:
            if any(m.group(0).lower() not in seen for t in await self._texts(tab) for m in DONE.finditer(t)):
                return True
            return tab.page.url != before and bool(re.search(r"confirmation|thank|submitted", tab.page.url, re.I))
        except PWError:
            return False


def _changed(f: dict, value) -> dict:
    """How a field is marked after its value was changed in the browser tab."""
    status = "check" if value else "needs" if f["required"] else "skip"
    return dict(source="the browser tab" if value else "", reason="Changed in the browser tab.", error="", status=status, confirmed=status == "skip")


def blockers(fields: list[dict]) -> list[str]:
    """Labels that stop a submission: required blanks and unconfirmed answers."""
    return [f["label"] for f in fields if f["required"] and not f["value"] or f["value"] and not f["confirmed"]]
