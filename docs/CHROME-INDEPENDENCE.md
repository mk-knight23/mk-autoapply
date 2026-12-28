# Chrome Independence Report

Generated: 2026-12-25T09:11:23+0530  
Mode: `auto` — allow Google Chrome: True, allow Chromium family: True

## Operations

| Operation | Current engine | Qualified alternatives | Chrome-free alternatives | Chrome required | Chromium required | Verified | Remaining blocker |
|---|---|---|---|---|---|---|---|
| public_job_discovery | official_ats | lightpanda, moli, obscura, playwright_chromium, webkit | lightpanda, moli, obscura, webkit | no | no | yes (lightpanda) | - |
| ats_board_discovery | official_ats | lightpanda, moli, obscura, playwright_chromium, webkit | lightpanda, moli, obscura, webkit | no | no | yes (official_ats) | - |
| job_description_extraction | httpx | lightpanda, moli, obscura, playwright_chromium, webkit | lightpanda, moli, obscura, webkit | no | no | yes (httpx) | - |
| career_page_resolution | scrapling | lightpanda, moli, obscura, playwright_chromium, webkit | lightpanda, moli, obscura, webkit | no | no | no | needs a verified non-Chrome static resolver; currently static miss falls back to Lightpanda |
| javascript_rendering | lightpanda | moli, obscura, playwright_chromium, webkit | moli, obscura, webkit | no | no | yes (lightpanda) | - |
| screenshot_generation | playwright_cdp | obscura, playwright_chromium, webkit | obscura, webkit | no | no | yes (obscura) | - |
| application_form_inspection | playwright_cdp | playwright_chromium, webkit | webkit | no | no | yes (webkit, playwright_chromium) | no live-portal form inspection yet; scope limited to form_preparation |
| document_upload | playwright_cdp | playwright_chromium, webkit | webkit | no | no | yes (webkit, playwright_chromium) | synthetic file only |
| dynamic_question_completion | playwright_cdp | playwright_chromium, webkit | webkit | no | no | yes (webkit, playwright_chromium) | synthetic conditional fixture only — no live portal dynamic-question run, no answer-mapping verification |
| authenticated_workflow | playwright_cdp | - | - | yes | yes | no | candidate sessions live in Google Chrome over CDP 9222; no session import to other engines by policy (webkit/playwright_chromium are form_preparation scope only) |
| application_preparation | playwright_cdp | playwright_chromium, webkit | webkit | no | no | yes (webkit, playwright_chromium) | synthetic fixture only; no live portal and no submission authority |
| final_submission | playwright_cdp | - | - | yes | yes | no | no non-Chrome engine qualified; submission stays on Chrome over CDP |
| confirmation_verification | playwright_cdp | - | - | yes | yes | no | depends on final_submission |

## Measured workload percentages

| Metric | Value | Measurement basis |
|---|---|---|
| Google Chrome-free task percentage | 100.0% | 101/101 measured tasks |
| Chromium-family-free task percentage | 100.0% | 101/101 measured tasks |
| Browserless discovery percentage | 100.0% | 101 discovery tasks in engine_metrics.jsonl |
| Lightweight engine utilization | 100.0% | discovery tasks executed by lightweight engines |

Percentages are computed from measured execution rows only. Applications (submission,
form filling, authenticated workflows) still run Google Chrome over CDP, so they count
against Chrome freedom until a non-Chrome engine is qualified for them.
