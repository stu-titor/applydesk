from fastapi.testclient import TestClient
import pytest
from applydesk.answers import Answerer
from applydesk.browser import Runner
from applydesk.server import create_app
from applydesk.store import Store
H = {"X-Applydesk": "1"}

@pytest.fixture
def web(clf, tmp_path):
    st = Store(tmp_path / "s.db"); r = Runner(st, Answerer(clf), tmp_path, headless=True)
    with TestClient(create_app(st, clf, r, tmp_path, "tok", 8765), base_url="http://127.0.0.1:8765") as c: yield c

def test_locked_without_token(web):
    assert web.get("/api/profile").status_code == 403 and web.get("/").status_code == 403 and web.get("/?token=bad").status_code == 403

def test_session_csrf_and_host(web):
    assert web.get("/?token=tok").status_code == 200 and web.get("/api/profile").status_code == 200
    assert web.put("/api/profile", json={}).status_code == 403
    assert web.put("/api/profile", json={"first_name": "Jo"}, headers=H).json()["first_name"] == "Jo"
    assert web.put("/api/profile", json={"nope": 1}, headers=H).status_code == 422
    assert web.get("/api/profile", headers={"Host": "evil.example"}).status_code == 403

def test_links_and_upload(web):
    web.get("/?token=tok")
    p = web.post("/api/apps", json={"urls": ["https://www.linkedin.com/jobs/view/1", "nonsense"]}, headers=H).json()["problems"]
    assert len(p) == 2 and "LinkedIn" in p[0]["error"]
    assert web.post("/api/upload", files={"file": ("../../x.sh", b"x")}, headers=H).status_code == 422
    r = web.post("/api/upload", files={"file": ("../../cv.txt", b"x")}, headers=H).json()
    assert r["name"] == "cv.txt" and "/files/" in r["path"]

def test_custom_model_install(tmp_path):
    import zipfile
    from conftest import MODEL
    from applydesk.classifier import fetch_model, install_model
    with zipfile.ZipFile(tmp_path / "m.zip", "w") as z:
        for n in ("model.onnx", "tokenizer.json"): z.write(MODEL / n, n)
    install_model(tmp_path / "m.zip", tmp_path / "model")
    assert (tmp_path / "model/custom").exists(); fetch_model(tmp_path / "model")
    (tmp_path / "bad.zip").write_bytes(b"no")
    with pytest.raises(Exception): install_model(tmp_path / "bad.zip", tmp_path / "other")
    assert not (tmp_path / "other").exists()
