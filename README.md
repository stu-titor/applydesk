# Applydesk

Fills several job applications at once in real browser tabs, shows you every answer for review, and submits only when you press Submit. It runs on your computer and uses no paid services.

## Start

```bash
./start.sh
```

Your dashboard opens in your browser. The first start downloads a 34 MB model. Needs Python 3.11+ and Google Chrome.

1. **Profile**: add your resume and details. Work authorization is per country.
2. **Applications**: paste application links, one per line.
3. Review each one, answer what is marked, then press **Submit application**.

## How it decides

| | What happens |
|---|---|
| Clear fact from your profile | Filled in |
| Worked out from your profile, or unusual wording | Filled in, and you must confirm it |
| Not in your profile, unfamiliar, or two questions in one | Left blank for you |
| Agreements, consents, certifications | Never accepted for you |
| Gender, race, disability and similar | Only what you saved, otherwise blank |
| Citizenship | Plain questions are answered from your profile; legal wording needs your confirmation or answer |

Nothing in the app writes text. Every value is copied from your profile, worked out from it by a fixed rule, or reused from an answer you gave earlier.

Submitting is blocked while a required answer is missing or unconfirmed, or if the page no longer matches what you reviewed. The submit button is pressed once and never retried by itself.

## How it learns

- **Your answers** are reused when the same question comes up, and suggested for you to check when a similar one does. Answers about one employer stay with that employer.
- **"Understood as"** corrects what a question means. The model retrains on your computer in a few seconds.

## Accuracy

Measured on real questions from employers that were not used for training:

| Test set | Questions | Right meaning | Precision when it answers without asking |
|---|---|---|---|
| Greenhouse | 295 | 93% | 100% (148 of 148) |
| Lever | 229 | 83% | 99% (105 of 106) |

These are for understanding the question. The labels were made by the AI that built the app, and one rule (treating "If yes…" follow-ups as unknown) was added after looking at mistakes in these sets, so expect somewhat lower numbers in use. The one Lever miss is caught by a later check and comes to you instead. Reproduce with `python ml/evaluate_gate.py ~/.local/share/applydesk/model`.

## Optional: train a better model on Colab

Open `ml/colab_train.ipynb` in Colab with a T4 GPU and choose **Run all**. It downloads `applydesk_model.zip` only if the result beats the current model. Then:

```bash
./start.sh --use-model ~/Downloads/applydesk_model.zip
```

`./start.sh --reset-model` goes back.

## Limits

- Tried on live Greenhouse, Lever and Ashby forms up to, but not including, submission. Submission was tested on mock forms only.
- Workday and other portals that need an account: sign in yourself in the tab, then press **Read page again** on each page. Not tested on a live portal.
- LinkedIn, Indeed, Glassdoor and ZipRecruiter links are refused, because those sites prohibit automation.
- CAPTCHAs are left to you.

## Your data

Everything is in `~/.local/share/applydesk`, readable only by your user account but not encrypted. Delete that folder to erase it. Your details leave the computer only by being typed into the application forms you add. Some sites save a form while it is being filled in, before you submit.

## Code

| File | Role |
|---|---|
| `classifier.py`, `rules.py`, `intents.py` | What is this question asking? |
| `answers.py`, `options.py`, `places.py` | What is the safe answer, if any? |
| `browser.py`, `web/page.js` | Read, fill, verify and submit pages |
| `server.py`, `web/` | Local dashboard |
| `store.py`, `profile.py` | Storage |

`web/page.js` has no Python dependency, so it can be reused in a browser extension. For a hosted product, `Store` is the only place that touches storage.

Tests: `.venv/bin/pip install -e '.[dev]' && .venv/bin/python -m pytest`
