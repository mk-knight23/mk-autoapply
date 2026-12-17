# International platform matrix — research 2026-12-18

Categories: A = Native job applications · B = Discovery + external redirects · C = Direct employer ATS · D = Freelance marketplace · E = Consulting marketplace · F = Client discovery directory · G = Manual / assisted · H = Unsupported / externally restricted

| Platform | Categories | Countries | Languages | Status | Adapter | Evidence |
|---|---|---|---|---|---|---|
| Glassdoor (UK / NZ / FR + existing regions) | B, A | US, GB, CA, AU, IE, DE… | en, fr, de | `implemented` | core/platforms/aggregator/driver.py + scripts/tools/portal_submit.py | config.yaml portals.glassdoor entries for GB/US/CA/AU/IE/DE/IN/SG/NZ/FR; queue/portal_glassdoor_{gb,nz,fr,...}.jsonl populated (77/55/48 rows). |
| Indeed (IN / AE / SG / GB + US/CA/AU/DE) | A, B | IN, AE, SG, GB, US, CA… | en | `implemented` | core/platforms/indeed/driver.py + config.yaml indeed_regions | indeed_regions entries IN/AE/SG/GB/US/CA/AU/DE; queues portal_indeed_{in,ae,sg,gb,ca,us}.jsonl populated (137/11/106/151/163/201 rows). |
| SimplyHired (CA / US) | B | US, CA | en | `implemented` | core/platforms/simplyhired/driver.py | queue/portal_simplyhired_{us,ca}.jsonl (20/20 rows); driver emits apply_destination 'indeed' or 'employer_or_ats'. |
| NaukriGulf (Gulf / UAE) | B | AE, SA, QA, KW, OM, BH | en, ar | `discovery_adapter_pending` | — | curl_cffi chrome124: GET /ai-engineer-jobs → 200 (43.6 KB) but job cards are JS-rendered (0 job links in raw HTML); plain curl timed out. |
| Jobsora (AE aggregator) | B | AE, +40 regional Jobsora sites | en, ar | `discovery_adapter_pending` | — | curl: 200 (40 KB); homepage lists regions/companies, job links live on regional search pages. |
| AllLocalJobs (AE) | B | AE | en, ar | `discovery_adapter_pending` | — | curl: 200 (43 KB); homepage static, job content on search path. |
| InfoJobs (Spain) | B | ES | es | `discovery_adapter_pending` | — | curl_cffi chrome124: /ofertas-trabajo/ai-engineer → 200 (29.7 KB); page references Distil captcha component; listings JS-driven. |
| Malt (freelance consulting, FR/EU) | D, E | FR, ES, DE, BE, NL, UK | fr, en, es, de | `directory_only` | — | curl: 403 plain; curl_cffi chrome124: 200 (658 KB Nuxt page). No auto-proposals built (no auto-bid without explicit authorization). |
| Just Join IT (Poland) | B, A | PL, EU remote | en, pl | `discovery_adapter_pending` | — | curl_cffi chrome124: /job-offers/all-locations/ai → 200 (1.4 MB, ~1330 AI offers named in JSON-LD CollectionPage); /api/offers now 404; offer data embedded in Next.js RSC flight payload (not __NEXT_DATA__). |
| Useme (Poland freelance) | D | PL, EU | pl, en | `externally_blocked` | — | curl: 403; curl_cffi chrome124: 403 (6 KB Cloudflare). |
| Hoofdkraan (Netherlands freelance) | D | NL | nl | `directory_only` | — | plain curl: 200 (81 KB) reachable. |
| Freelancer.nl (NL freelancer directory) | F | NL | nl | `directory_only` | — | plain curl: 200 (140 KB). |
| Airtasker (AU gig tasks) | D | AU, NZ | en | `externally_blocked` | — | curl: 403; curl_cffi chrome124: 403 (6 KB). |
| SEEK (Australia / NZ) | B, A, H | AU, NZ | en | `externally_blocked` | — | curl: 403 (4.5 KB); curl_cffi chrome124: 403 (50 KB bot page). Official developer API is partner/credentials-gated (no individual-applicant search key). |
| The Hub (Nordic/European startup jobs) | B | DK, SE, NO, FI, DE, NL… | en | `live_discovery_verified` | core/platforms/thehub/client.py + scripts/tools/discover_thehub.py | 2026-12-18 live run: GET /jobs?search=… 200, cards parsed, 2 AI roles queued to queue/portal_thehub.jsonl ('Senior AI Engineer, AI Enablement…' @ Shine, 'AI Applied Engineer (LLM)' @ Framna); funnel fetched=13 unique=11 role-matched=2 new=2. |
| Glints (SEA: SG/ID/MY/VN/TW) | B, A | SG, ID, MY, VN, TW | en, id | `discovery_adapter_pending` | — | curl: 403; curl_cffi chrome124: POST /api/graphql → 200 unauthenticated ({"data":{"__typename":"Query"},"isAuthenticated":false}); schema not yet mapped. |
| Tech in Asia (Asia startup jobs) | B | SG, ID, MY, PH, VN, TH | en | `discovery_adapter_pending` | — | plain curl: https://www.techinasia.com/jobs → 200 (337 KB); curl_cffi attempt timed out once. |
| 99Freelas (Brazil freelance) | D | BR | pt | `directory_only` | — | plain curl: https://www.99freelas.com.br/projects → 200 (113 KB). |
| Workana (LatAm freelance) | D | BR, AR, MX, CO, + LatAm | es, pt | `directory_only` | — | curl: 403; curl_cffi chrome124: 200 (144 KB). |
| Clutch (B2B agency directory) | F | global | en | `directory_only` | — | curl: 403; curl_cffi chrome124: 200 (2.5 MB). |

## Workflow notes

- **Glassdoor (UK / NZ / FR + existing regions)** — Aggregator: listings redirect to Indeed Apply or the employer ATS; driven through the shared Indeed engine. Regional queues exist; portal_batch tops them via the Indeed handoff.
- **Indeed (IN / AE / SG / GB + US/CA/AU/DE)** — Native Indeed Apply with offsite redirects recorded to the ATS overflow queue. Live submissions ongoing (63 confirmed all-time, capped by auth wall after repeated applies).
- **SimplyHired (CA / US)** — Aggregator of Indeed listings; apply links route to Indeed or the employer ATS. Mostly duplicates of Indeed; incremental unique opportunities are small.
- **NaukriGulf (Gulf / UAE)** — Gulf job board; applications either native (Naukri account) or redirect to employer. Needs browser-rendered listing or the internal search API; the user-profile URL alone is not useful without login.
- **Jobsora (AE aggregator)** — Aggregator of listings from many boards; outbound to source/employer. Low incremental value (aggregator duplicates); needs a listing-endpoint probe before coding.
- **AllLocalJobs (AE)** — Small UAE regional board; outbound apply links. Thin inventory; low priority.
- **InfoJobs (Spain)** — Spanish board with native apply for registered candidates and external redirects. Spanish-language answers only if truthful (candidate is English-fluent — never claim Spanish).
- **Malt (freelance consulting, FR/EU)** — Freelance consulting marketplace — discover missions, respond to client briefs. NOT a job-application form. Freelance proposals must never be auto-sent; track separately from application milestone.
- **Just Join IT (Poland)** — IT job board; native apply plus employer redirects. High inventory; parser needs the RSC payload or detail pages.
- **Useme (Poland freelance)** — Freelance project marketplace (bids). Cloudflare; no auto-bids by policy.
- **Hoofdkraan (Netherlands freelance)** — Dutch freelance assignments (bids). Dutch-only; candidate is not Dutch-fluent — discovery only, no auto-proposals.
- **Freelancer.nl (NL freelancer directory)** — Directory of freelancers for clients (profile listing), not a job board. Client-discovery directory; a saved prospect is not an application.
- **Airtasker (AU gig tasks)** — Gig/task marketplace (local tasks, not remote AI engineering roles). Low relevance to AI engineering roles.
- **SEEK (Australia / NZ)** — Large AU/NZ board; native apply or employer ATS redirect. Needs an authenticated browser session; not started.
- **The Hub (Nordic/European startup jobs)** — Startup job board; listings link to employer application pages (often ATS). Discovery works with curl_cffi chrome124. Detail pages carry schema.org JobPosting JSON-LD.
- **Glints (SEA: SG/ID/MY/VN/TW)** — SEA job board with GraphQL API (/api/graphql). GraphQL endpoint is reachable; needs query introspection to list jobs.
- **Tech in Asia (Asia startup jobs)** — Asia startup job board; outbound to employer/ATS. Listing page reachable; structure not mapped yet.
- **99Freelas (Brazil freelance)** — Brazilian freelance projects (bids). Portuguese-only; candidate is not Portuguese-fluent — no auto-proposals.
- **Workana (LatAm freelance)** — Freelance project marketplace (bids). Spanish/Portuguese; proposals must not be auto-sent.
- **Clutch (B2B agency directory)** — Directory of agencies/consultants for buyers — client-discovery, not job applications. Separate prospect metric; never counted as an application.
