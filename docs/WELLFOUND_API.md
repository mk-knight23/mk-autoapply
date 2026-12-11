# Wellfound GraphQL API Reference (Live Verified)

Wellfound runs Rails + React + Apollo Persisted Queries. Automated GraphQL requests run inside the authenticated browser context (`page.evaluate` + `fetch(..., { credentials: "include" })`) or via `WellfoundExternalClient` (`curl_cffi` Chrome TLS impersonation). Every request MUST include `X-Requested-With: XMLHttpRequest` alongside CSRF/session cookies.

---

## 1. `JobApplicationModal` (Persisted Query)

- `operationName`: `"JobApplicationModal"`
- `extensions.operationId`: `"tfe/b5d2e1bc45b331c5ec8e67c37dbae4a9af4cb71cb99c3a6b76c5aef9a3e3e3e5"`
- `variables`: `{"jobListingId": "<id>"}`

Returns `data.jobListing` containing:
- `id`, `startup { id name }`, `offsiteListingUrl`, `currentUserApplied`, `aiAssessmentRequired`
- `currentUserQualificationReport { errors { message } }` (red visa/location blockers)
- `questions`: array of screening questions (`id`, `question` / `text`, `required`, `type`, `options` as strings or `{label, value}` objects).

> Full qualification/red-blocker gating inspects `currentUserQualificationReport.errors` and `offsiteListingUrl` before attempting submission.

---

## 2. `CreateJobApplication` (Persisted Mutation)

- `operationName`: `"CreateJobApplication"`
- `extensions.operationId`: `"tfe/e1130b525b8df982304eb2bc22f4a538ec6a8d4ba5cab1eb3908ba6317931d69"`

Variables:
```json
{
  "input": {
    "jobListingId": "1234567",
    "startupId": "98765",
    "userNote": "Tailored cover note from core/cover_letters.py",
    "customQuestionAnswers": [
      { "jobListingQuestionId": "55555", "answer": "3" },
      { "jobListingQuestionId": "55556", "answer": "Yes", "jobListingQuestionOptionId": "237214" }
    ],
    "questionResponseSets": []
  }
}
```

---

## 3. `OngoingApplicationList` (Persisted Query)

- `operationName`: `"OngoingApplicationList"`
- `extensions.operationId`: `"tfe/7ccab2c69b73e366a6fe6ca6f33c0c3d1c011f7fe0e75cb0c40e48c98ac9c72b"`
- `variables`: `{"page": 1}` (paginated ~35 items/page across `data.talent.ongoingJobApplications.edges`).
- Note on Wellfound Mutations: Submitted applications show a brief **~3-minute `Scheduled / Undo`** grace window; once transitioned to `Pending` or `Status Updates Offsite`, Wellfound does **not** expose a self-service `Withdraw` or `Archive` mutation — slots reopen automatically when startups respond/archive or after Wellfound's **14-day expiry window**.

---

## 4. Hard Runtime Rules

1. **Red & Offsite Gate**: Skip automatically (`red_qualification_blocker`, `unavailable_offsite_ats`, `already_applied`, `ai_assessment_required`).
2. **`cover_letter_only: true`**: Skip listings with unanswered required custom questions (`has_custom_questions_cover_letter_only`), while filling optional/eligible ones and attaching `userNote`.
3. **Unknown Required Questions**: Appended to `answers.json` with `""` and skipped without submitting incomplete forms.
4. **DataDome Check**: Inspects visible DOM text + CAPTCHA iframes (`captcha-delivery.com`, `challenges.cloudflare.com`) — never uses naive raw HTML comment checks and never bypasses CAPTCHAs.
