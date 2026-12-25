import os
from pathlib import Path
import pytest
from applydesk.classifier import Classifier, Encoder, fetch_model
from applydesk.profile import Profile

MODEL = Path(os.environ.get("APPLYDESK_TEST_MODEL", Path.home() / ".local/share/applydesk/model"))

@pytest.fixture(scope="session")
def clf():
    fetch_model(MODEL)
    cache = Path(__file__).parent / ".cache"; cache.mkdir(exist_ok=True)
    c = Classifier(Encoder(MODEL)); c.load_or_fit(cache / "head.joblib"); return c

@pytest.fixture
def profile():
    return Profile.model_validate(dict(
        first_name="Jordan", last_name="Avery", email="jordan@example.com", phone="+1 512 555 0142", city="Austin", state="TX", zip="78701", country="United States",
        linkedin="https://linkedin.com/in/example", github="https://github.com/example", website="https://example.com",
        jobs=[dict(company="Example Labs", title="Software Engineer", start="2023-01")], job_history_complete=True,
        education=[dict(school="University of Texas at Austin", degree="Bachelor's", major="Computer Science", gpa="3.7", grad_date="May 2023")],
        work_rights=[dict(country="United States", authorized=True, sponsorship_now=False, sponsorship_future=False)],
        over_18=True, salary="120000", start_date="Two weeks after an offer", relocate=False, onsite=True, total_years=3, hear_about="LinkedIn",
        skills=[dict(name="Python", years=4)], languages=[dict(name="Spanish", level="Conversational")]))
