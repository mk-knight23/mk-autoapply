# Security Policy

## What this software touches

- **Browser sessions** — it drives a Chrome profile in `user_data/`. That profile holds your
  logged-in sessions for job platforms and must be treated as a credential.
- **Personal data** — `profile.json`, `answers.json`, `applications.csv` and `resumes/`
  contain your identity, contact details, work history and application records.
- **No remote services** — the engine runs locally. It does not phone home, and there is no
  telemetry endpoint.

## Never commit

`profile.json`, `answers.json`, `applications.csv`, `queue_state.json`, `queue/*.jsonl`,
`logs/`, `user_data/`, `resumes/`, `.env*`, `*.pem`, `*.key`.

All of these are in `.gitignore`. If you fork this and change the ignore rules, you are on
your own — a leaked `applications.csv` exposes every employer you applied to, and a leaked
`user_data/` exposes live sessions.

Check before your first push:

```bash
git status --porcelain | grep -Ei 'profile.json|answers.json|applications.csv|user_data|\.env'
```

## Reporting a vulnerability

Open a private report through GitHub Security Advisories, or email the maintainer listed in
the repository profile. Please do not file a public issue for anything involving credential
handling, data leakage or session exposure.

Include: affected version (`VERSION`), platform, reproduction steps, and the impact you
believe it has. Expect an acknowledgement within a few days.

## Scope

In scope:

- personal data or session material written to a tracked file;
- a code path that submits an application without user intent (`--send`) or without
  confirmation;
- dedupe bypass leading to duplicate submissions;
- answer-bank resolution that returns an invented value for a protected-class question.

Out of scope:

- bypassing CAPTCHAs or anti-bot controls — this project will not do it;
- platform rate limits or account restrictions resulting from normal use;
- anything requiring a platform's private API or credentials not supplied by the user.
