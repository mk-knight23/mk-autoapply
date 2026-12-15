# Contributing

Thanks for considering a contribution. This project automates real job applications, so
correctness matters more than cleverness — a wrong answer submitted to an employer cannot be
taken back.

## Scope: one product, nine platforms

This repository is **MK AutoApply** only — job discovery, platform/ATS integrations,
application form filling, screening-question resolution, submission, confirmation and the
application ledger. Post-application recruitment email (Gmail monitoring, recruiter
replies, follow-ups, interview scheduling, email analytics) belongs to the separate
**MK Gmail Handler** product: do not add it here — document the requirement and stop.
The authorized platform scope is Wellfound, Indeed, ZipRecruiter, SimplyHired, HiringCafe,
Google Jobs, Greenhouse (incl. MyGreenhouse), Lever and Ashby; do not add platforms or
job-scoring/resume-generation features without approval. Full rules:
**[docs/PRODUCT_BOUNDARIES.md](docs/PRODUCT_BOUNDARIES.md)**.

## Two non-negotiables

1. **No CAPTCHA or anti-bot bypass.** No solver integrations, no headless evasion, no proxy
   rotation to dodge rate limits. A challenge means the run stops.
2. **No fabricated answers.** Never invent experience, employers, dates, clearances or
   self-identification data. If the bank lacks an answer, log it and skip.

PRs that violate either will be closed regardless of how many applications they enable.

## Driver contract

Every platform module lives in `core/platforms/<name>/driver.py` and exposes:

```python
def apply_to_job(page, job_url: str, answer_bank: dict[str, str], profile: dict, *, send: bool = False) -> dict:
    """Return {"status": "submitted"|"skipped"|"failed"|"blocked",
               "reason": "<machine_readable_snake_case>",
               "url": job_url, "filled": <int>}"""
```

Rules for drivers:

- Use `core.common.form_filler.fill_form_fields` rather than writing your own field loop.
- Use `goto_with_retry`, never a bare `page.goto`.
- Use `is_visible_captcha` before submitting and return `blocked`.
- Return `submitted` **only** with evidence: a confirmation string, URL change, or a
  state transition. Otherwise `failed` with reason `*_unknown_result_after_submit`.
- Never call `browser.close()`.

## Adding answers

`answers.json` is a flat map. Add the question exactly as the form renders it, then run the
test suite — `tests/` covers matching behaviour. For families of reworded questions, add an
intent rule in `core/common/answers.py` **and** its canonical key in the example bank.

## Development

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
python -m compileall -q core scripts
python -m unittest discover -s tests
```

Tests must pass without a live browser. Anything requiring a real session belongs in
`scripts/tools/` as a diagnostic, not in `tests/`.

## Pull requests

- One concern per PR; explain the failure it fixes with the actual symptom.
- Include the reason string and, where possible, the log line that proves it.
- Update `docs/` when behaviour changes; update `CHANGELOG.md` under "Unreleased".
- Never commit `profile.json`, `answers.json`, `applications.csv`, `logs/`, `user_data/` or
  any `.env*` file.

## Code of conduct

Be direct and be kind. Critique the code, not the person. Harassment of any kind is not
tolerated.
