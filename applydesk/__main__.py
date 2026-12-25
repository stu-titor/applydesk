from __future__ import annotations

import argparse
import logging
import os
import secrets
import sys
import webbrowser
from pathlib import Path


def data_dir() -> Path:
    base = os.environ.get("APPLYDESK_HOME") or Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "applydesk"
    d = Path(base)
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(d, 0o700)
    return d


def main() -> None:
    ap = argparse.ArgumentParser(prog="applydesk", description="Fill job applications in parallel, review, then submit.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--parallel", type=int, default=3, help="applications filled at the same time (default 3)")
    ap.add_argument("--headless", action="store_true", help="hide the browser (for testing; CAPTCHAs need a visible one)")
    ap.add_argument("--no-open", action="store_true", help="do not open the dashboard automatically")
    ap.add_argument("--use-model", type=Path, metavar="ZIP", help="install an encoder exported by the training notebook, then exit")
    ap.add_argument("--reset-model", action="store_true", help="go back to the standard encoder, then exit")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    os.environ.setdefault("OMP_NUM_THREADS", "2")
    try:
        os.nice(5)  # stay out of the way of whatever else is running
    except (AttributeError, OSError):
        pass

    if a.use_model or a.reset_model:
        from .classifier import install_model, reset_model

        try:
            install_model(a.use_model, data_dir() / "model") if a.use_model else reset_model(data_dir() / "model")
        except Exception as e:
            sys.exit(f"The model was not changed: {e}")
        print("Model installed. Start Applydesk as usual." if a.use_model else "Standard model restored.")
        return

    import socket

    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", a.port)) == 0:
            sys.exit(f"Port {a.port} is in use. Applydesk may already be running; close it, or add --port {a.port + 1}.")

    import uvicorn

    from .answers import Answerer
    from .browser import Runner
    from .classifier import Classifier, Encoder, fetch_model
    from .server import create_app
    from .store import Store

    d = data_dir()
    print("Loading the question model…", flush=True)
    try:
        fetch_model(d / "model")
    except Exception as e:
        sys.exit(f"The question model could not be downloaded ({e}). Check your connection and try again.")
    store = Store(d / "applydesk.db")
    clf = Classifier(Encoder(d / "model"))
    clf.load_or_fit(d / "head.joblib", store.lessons())
    runner = Runner(store, Answerer(clf), d, headless=a.headless, parallel=max(1, min(a.parallel, 6)))
    tok = d / "token"
    if not tok.exists():
        tok.touch(mode=0o600)
        tok.write_text(secrets.token_urlsafe(32))
    token = tok.read_text()
    url = f"http://127.0.0.1:{a.port}/?token={token}"
    print(f"\nApplydesk is running. Open:\n  {url}\n\nPress Ctrl+C to stop.\n", flush=True)
    if not a.no_open:
        webbrowser.open(url)
    uvicorn.run(create_app(store, clf, runner, d, token, a.port), host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
