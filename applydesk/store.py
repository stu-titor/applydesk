"""Local SQLite storage. Everything the app knows lives in this one file on the user's machine."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

from .classifier import normalise
from .profile import Profile

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS applications(
  id INTEGER PRIMARY KEY, url TEXT NOT NULL UNIQUE, company TEXT DEFAULT '', title TEXT DEFAULT '', location TEXT DEFAULT '',
  status TEXT NOT NULL, note TEXT DEFAULT '', fields TEXT DEFAULT '[]', created REAL NOT NULL, updated REAL NOT NULL, submitted REAL);
CREATE TABLE IF NOT EXISTS memory(
  id INTEGER PRIMARY KEY, question TEXT NOT NULL, norm TEXT NOT NULL, options TEXT NOT NULL, answer TEXT NOT NULL,
  company TEXT NOT NULL DEFAULT '', uses INTEGER DEFAULT 0, updated REAL NOT NULL, UNIQUE(norm, company));
CREATE TABLE IF NOT EXISTS lessons(norm TEXT PRIMARY KEY, question TEXT NOT NULL, options TEXT NOT NULL, intent TEXT NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS outcomes(
  id INTEGER PRIMARY KEY, app_id INTEGER, intent TEXT, source TEXT, status TEXT, kept INTEGER, at REAL);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(path, check_same_thread=False)
        if path.name != ":memory:":
            os.chmod(path, 0o600)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    def _x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self.lock, self.db:
            return self.db.execute(sql, args)

    # profile
    def profile(self) -> Profile:
        r = self._x("SELECT v FROM kv WHERE k='profile'").fetchone()
        return Profile.model_validate_json(r["v"]) if r else Profile()

    def save_profile(self, p: Profile) -> None:
        self._x("INSERT INTO kv VALUES('profile',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (p.model_dump_json(),))

    # applications
    def add_app(self, url: str) -> tuple[int, bool]:
        now = time.time()
        r = self._x("SELECT id FROM applications WHERE url=?", (url,)).fetchone()
        if r:
            return r["id"], False
        return self._x("INSERT INTO applications(url,status,created,updated) VALUES(?,?,?,?)", (url, "queued", now, now)).lastrowid, True

    def app(self, app_id: int) -> dict | None:
        r = self._x("SELECT * FROM applications WHERE id=?", (app_id,)).fetchone()
        return self._app(r) if r else None

    def apps(self) -> list[dict]:
        return [self._app(r) for r in self._x("SELECT * FROM applications ORDER BY created DESC, id DESC").fetchall()]

    @staticmethod
    def _app(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["fields"] = json.loads(d["fields"])
        return d

    def update_app(self, app_id: int, **kw) -> None:
        allowed = {"company", "title", "location", "status", "note", "fields", "submitted"}
        assert set(kw) <= allowed
        if "fields" in kw:
            kw["fields"] = json.dumps(kw["fields"], ensure_ascii=False)
        cols = ",".join(f"{k}=?" for k in kw)
        self._x(f"UPDATE applications SET {cols},updated=? WHERE id=?", (*kw.values(), time.time(), app_id))

    def delete_app(self, app_id: int) -> None:
        self._x("DELETE FROM applications WHERE id=?", (app_id,))

    # remembered answers
    def remember(self, question: str, options: list[str], answer, company: str, only_here: bool) -> None:
        if only_here and not company:
            return  # nowhere to file it, and it must not be used everywhere
        scope = company.lower() if only_here else ""
        self._x(
            "INSERT INTO memory(question,norm,options,answer,company,updated) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(norm,company) DO UPDATE SET answer=excluded.answer,options=excluded.options,updated=excluded.updated",
            (question, normalise(question, company), json.dumps(options), json.dumps(answer), scope, time.time()),
        )

    def memories(self, company: str | None = None) -> list[dict]:
        q = "SELECT * FROM memory" + ("" if company is None else " WHERE company IN ('', ?)") + " ORDER BY updated DESC"
        rows = self._x(q, () if company is None else (company.lower(),)).fetchall()
        return [dict(r) | {"answer": json.loads(r["answer"]), "options": json.loads(r["options"])} for r in rows]

    def forget(self, mem_id: int) -> None:
        self._x("DELETE FROM memory WHERE id=?", (mem_id,))

    # taught question meanings
    def teach(self, question: str, options: list[str], intent: str) -> None:
        self._x("INSERT INTO lessons VALUES(?,?,?,?,?) ON CONFLICT(norm) DO UPDATE SET intent=excluded.intent,updated=excluded.updated",
                (normalise(question), question, json.dumps(options[:4]), intent, time.time()))

    def lessons(self) -> list[dict]:
        return [{"q": r["question"], "o": json.loads(r["options"]), "i": r["intent"]} for r in self._x("SELECT * FROM lessons ORDER BY norm").fetchall()]

    # accuracy tracking
    def record_outcomes(self, app_id: int, fields: list[dict]) -> None:
        for f in fields:
            if f.get("proposed") not in (None, "", []):
                self._x("INSERT INTO outcomes(app_id,intent,source,status,kept,at) VALUES(?,?,?,?,?,?)",
                        (app_id, f["intent"], f["source"], f["proposed_status"], int(f["value"] == f["proposed"]), time.time()))

    def accuracy(self) -> dict:
        return {r["status"]: {"n": r["n"], "kept": r["k"]} for r in self._x("SELECT status,COUNT(*) n,SUM(kept) k FROM outcomes GROUP BY status")}
