"""The local review dashboard. Listens on this computer only."""
from __future__ import annotations

import asyncio
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError

from .answers import PLAIN_FACTS, Answerer
from .browser import PageProblem, Runner, blockers, clean_url
from .classifier import Classifier, normalise
from .intents import INTENTS, kind
from .places import find_countries
from .profile import Profile
from .resume import read_contact
from .store import Store

WEB = Path(__file__).parent / "web"
COOKIE = "applydesk"


class Urls(BaseModel):
    urls: list[str]


class Edit(BaseModel):
    key: str
    value: str | list[str]
    remember: str = "auto"  # auto, everywhere, company, no


class Keys(BaseModel):
    keys: list[str]


class Meaning(BaseModel):
    key: str
    intent: str


def create_app(store: Store, clf: Classifier, runner: Runner, data_dir: Path, token: str, port: int) -> FastAPI:
    state = {"v": int(time.time() * 1000)}  # never repeats a number from an earlier run

    def bump():
        state["v"] += 1

    def same_token(given: str) -> bool:
        return secrets.compare_digest(given.encode(), token.encode())

    runner.on_change = bump

    @asynccontextmanager
    async def life(_):
        for a in store.apps():  # work interrupted by the last shutdown
            if a["status"] in ("queued", "filling", "review", "attention"):
                store.update_app(a["id"], status="closed", note="Reopen to fill it again.")
            elif a["status"] == "submitting":
                store.update_app(a["id"], status="attention", note="The app closed while this was being submitted. Check your email for a confirmation before trying again.")
        yield
        await runner.close()

    app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(req: Request, call_next):
        """Only this computer's own dashboard page may talk to the app."""
        if req.headers.get("host") not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return JSONResponse({"detail": "Wrong host"}, 403)
        if req.url.path == "/" and same_token(req.query_params.get("token", "")):
            r = RedirectResponse("/", 303)
            r.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=86400 * 30)
            return r
        if not same_token(req.cookies.get(COOKIE, "")):
            return JSONResponse({"detail": "Open the dashboard with the link printed in the terminal."}, 403)
        if req.method != "GET" and req.headers.get("x-applydesk") != "1":
            return JSONResponse({"detail": "Request blocked"}, 403)
        r = await call_next(req)
        r.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.exception_handler(PageProblem)
    async def problem(_, e: PageProblem):
        bump()
        return JSONResponse({"detail": str(e)}, 409)

    def need(app_id: int) -> dict:
        a = store.app(app_id)
        if not a:
            raise HTTPException(404, "That application no longer exists.")
        return a

    def field_of(a: dict, key: str) -> dict:
        f = next((x for x in a["fields"] if x["key"] == key), None)
        if not f:
            raise HTTPException(404, "That question is no longer on the form.")
        return f

    @app.get("/api/state")
    async def get_state(v: int = 0):
        if v == state["v"]:
            return {"v": v}
        apps = [a | {"blockers": len(blockers(a["fields"])), "open": a["id"] in runner.tabs} for a in store.apps()]
        return {"v": state["v"], "apps": apps, "accuracy": store.accuracy()}

    @app.get("/api/intents")
    async def intents():
        return [{"id": k, "title": t, "kind": kd} for k, (kd, t) in INTENTS.items()]

    @app.post("/api/apps")
    async def add(body: Urls):
        out = [{"url": u[:200], "error": "Add at most 50 at a time."} for u in body.urls[50:]]
        have = {link_key(a["url"]) for a in store.apps()}
        for raw in body.urls[:50]:
            if not raw.strip():
                continue
            try:
                url = clean_url(raw)
            except (PageProblem, ValueError) as e:
                out.append({"url": raw[:200], "error": str(e) or "That is not a web link."})
                continue
            if link_key(url) not in have:
                have.add(link_key(url))
                runner.enqueue(store.add_app(url)[0])
            else:
                out.append({"url": raw[:200], "error": "Already in your list."})
        bump()
        return {"problems": out}

    @app.post("/api/apps/{app_id}/{action}")
    async def act(app_id: int, action: str):
        a = need(app_id)
        if action == "retry":
            if a["status"] in ("submitted", "submitting"):
                raise PageProblem("This application was already submitted.")
            runner.enqueue(app_id)
        elif action == "reread":
            await runner.reread(app_id)
        elif action == "show":
            await runner.show(app_id)
        elif action == "submit":
            return {"result": await runner.submit(app_id)}
        elif action == "submitted":
            store.update_app(app_id, status="submitted", note="Marked as submitted by you.", submitted=time.time())
            store.record_outcomes(app_id, a["fields"])
        else:
            raise HTTPException(404)
        bump()
        return {}

    @app.delete("/api/apps/{app_id}")
    async def remove(app_id: int):
        need(app_id)
        if app_id in runner.tasks:
            runner.tasks[app_id].cancel()
        t = runner.tabs.pop(app_id, None)
        store.delete_app(app_id)
        if t and not t.page.is_closed():
            await t.page.close()
        bump()
        return {}

    @app.put("/api/apps/{app_id}/field")
    async def edit(app_id: int, body: Edit):
        a = need(app_id)
        f = await runner.set_value(app_id, body.key, body.value)
        if body.value and f["type"] != "file" and kind(f["intent"]) != "consent" and body.remember != "no":
            here = body.remember == "company" or body.remember == "auto" and _only_here(f, a["company"])
            store.remember(f["label"], f["options"], f["value"], a["company"], here)
        bump()
        return f

    @app.post("/api/apps/{app_id}/fields/confirm")
    async def confirm(app_id: int, body: Keys):
        a = need(app_id)
        for f in a["fields"]:
            if f["key"] in body.keys and f["value"]:
                f["confirmed"] = True
        store.update_app(app_id, fields=a["fields"])
        bump()
        return {}

    @app.post("/api/apps/{app_id}/fields/meaning")
    async def meaning(app_id: int, body: Meaning):
        if body.intent not in INTENTS:
            raise HTTPException(422, "Unknown meaning")
        a = need(app_id)
        f = field_of(a, body.key)
        store.teach(f["label"], f["options"], body.intent)
        await asyncio.to_thread(clf.load_or_fit, data_dir / "head.joblib", store.lessons())
        from .answers import Field, JobInfo
        keep = {k: f[k] for k in ("key", "label", "type", "required", "options", "hints", "current")} | {"hints": []}
        pr = runner.answerer.propose([Field(**keep)], store.profile(), JobInfo(a["company"], a["title"], a["location"]), [])[0]
        if pr.value:
            await runner.set_value(app_id, f["key"], pr.value)
        a = need(app_id)
        f = field_of(a, body.key)
        f.update(intent=pr.intent, reason=pr.reason, value=pr.value or f["value"], source=pr.source or f["source"])
        if pr.value:
            f.update(status=pr.status, confirmed=pr.status == "ready")
        elif f["value"]:  # it was filled in under the old reading
            f.update(status="check", confirmed=False)
        store.update_app(app_id, fields=a["fields"])
        bump()
        return f

    @app.get("/api/profile")
    async def get_profile():
        return store.profile()

    @app.put("/api/profile")
    async def put_profile(req: Request):
        try:
            p = Profile.model_validate(await req.json())
        except ValidationError as e:
            x = e.errors()[0]
            raise HTTPException(422, f"{' '.join(str(l) for l in x['loc'])}: {x['msg']}")
        store.save_profile(p)
        return p

    @app.post("/api/upload")
    async def upload(file: UploadFile):
        name = re.sub(r"[^\w .()-]", "_", Path(file.filename or "file").name)[-120:]
        if Path(name).suffix.lower() not in (".pdf", ".doc", ".docx", ".txt", ".rtf"):
            raise HTTPException(422, "Use a PDF, Word, RTF or text file.")
        data = await file.read(15_000_001)
        if len(data) > 15_000_000:
            raise HTTPException(422, "The file is larger than 15 MB.")
        folder = data_dir / "files" / secrets.token_hex(4)  # keeps the original file name for employers
        folder.mkdir(parents=True, mode=0o700)
        dest = folder / name
        dest.write_bytes(data)
        return {"path": str(dest), "name": name, "found": await asyncio.to_thread(read_contact, dest)}

    @app.get("/api/memory")
    async def memory():
        return {"answers": store.memories(), "lessons": store.lessons()}

    @app.delete("/api/memory/{mem_id}")
    async def forget(mem_id: int):
        store.forget(mem_id)
        return {}

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html")

    app.mount("/", StaticFiles(directory=WEB))
    return app


def link_key(url: str) -> str:
    """Identifies a job regardless of tracking tags, so the same one is not applied to twice."""
    u = urlsplit(url)
    q = sorted((k, v) for k, v in parse_qsl(u.query) if not re.match(r"utm_|gh_src$|lever-|source$|src$|ref$", k))
    return f"{u.netloc.lower()}{u.path}?{urlencode(q)}#{u.fragment}"


def _only_here(f: dict, company: str) -> bool:
    """Answers about one employer, and long written answers that name it, should not follow you elsewhere."""
    if f["intent"] in ("prev_employed", "prev_applied", "referral", "hear_about", "location", "located_in", "relocate"):
        return True
    if f["intent"] in PLAIN_FACTS or f["intent"] in ("work_auth", "sponsorship") and not find_countries(f["label"]):
        return True
    text = f["label"] + " " + (f["value"] if isinstance(f["value"], str) else "")
    return bool(company) and company.lower() in text.lower() or f["type"] == "textarea" or "{company}" in normalise(f["label"], company) or bool(re.search(r"\b(this|the) (role|position|job|team|company)\b|\bjoin(ing)? us\b", f["label"], re.I))
