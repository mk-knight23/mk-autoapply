"""International platform capability registry (research + implementation status).

Every platform URL from the international-expansion brief is listed here with what was
actually verified on 2026-12-17/18 (live HTTP probe result + code state), never assumed.

Categories (a platform can carry several):
  A native job applications             E consulting marketplace
  B job discovery + external redirects  F client discovery directory
  C direct employer ATS                 G manual / assisted applications
  D freelance marketplace               H unsupported or externally restricted

Status values describe **verified evidence**, not intent:
  live_discovery_verified   adapter implemented and ran against the live site
  implemented               code exists and is wired into the routine/portal flow
  discovery_adapter_pending reachable, no adapter written yet
  externally_blocked        anti-bot / login / credentials required for any access
  manual_or_assisted        no compliant automation surface; human-driven workflow
  directory_only            not a job-application target (freelance / agency directory)
"""

from __future__ import annotations

RESEARCH_DATE = "2026-12-18"

PRIMARY_ECOSYSTEMS: tuple[str, ...] = (
    "wellfound",
    "indeed",
    "ziprecruiter",
    "simplyhired",
    "hiringcafe",
    "google_jobs",
    "greenhouse",
    "lever",
    "ashby",
)

CAMPAIGN_DISABLED_PLATFORMS: tuple[str, ...] = (
    "naukrigulf",
    "linkedin",
    "dice",
    "builtin",
    "glassdoor",
)


def apply_campaign_platform_scope(
    selected: list[str],
    *,
    allow_disabled: bool = False,
) -> list[str]:
    """Filter selected platforms to the nine authorized ecosystems unless explicitly overridden."""
    disabled = set(CAMPAIGN_DISABLED_PLATFORMS)
    out = list(selected)
    if not allow_disabled:
        blocked = [p for p in out if p in disabled]
        if blocked:
            print(f"[campaign-scope] disabled platform(s) excluded: {sorted(blocked)}", flush=True)
            out = [p for p in out if p not in disabled]
    if "google_jobs" in out:
        print("[campaign-scope] google_jobs is manual/disabled without authorized access — skipping.", flush=True)
        out = [p for p in out if p != "google_jobs"]
    return out

CATEGORY_LABELS = {
    "A": "Native job applications",
    "B": "Discovery + external redirects",
    "C": "Direct employer ATS",
    "D": "Freelance marketplace",
    "E": "Consulting marketplace",
    "F": "Client discovery directory",
    "G": "Manual / assisted",
    "H": "Unsupported / externally restricted",
}

VALID_STATUSES = {
    "live_discovery_verified",
    "implemented",
    "discovery_adapter_pending",
    "externally_blocked",
    "manual_or_assisted",
    "directory_only",
}

# Evidence from the 2026-12-18 probe: plain curl + curl_cffi (Chrome 124 TLS).
PLATFORMS: dict[str, dict] = {
    "glassdoor": {
        "name": "Glassdoor (UK / NZ / FR + existing regions)",
        "urls": [
            "https://www.glassdoor.co.uk/Job/index.htm",
            "https://www.glassdoor.co.nz/Job/index.htm",
            "https://www.glassdoor.fr/Job/index.htm",
        ],
        "categories": ["B", "A"],
        "countries": ["US", "GB", "CA", "AU", "IE", "DE", "IN", "SG", "NZ", "FR"],
        "languages": ["en", "fr", "de"],
        "auth": "employer-agnostic browsing; sign-in needed to apply",
        "workflow": "Aggregator: listings redirect to Indeed Apply or the employer ATS; driven through the shared Indeed engine.",
        "adapter": "core/platforms/aggregator/driver.py + scripts/tools/portal_submit.py",
        "status": "implemented",
        "evidence": "config.yaml portals.glassdoor entries for GB/US/CA/AU/IE/DE/IN/SG/NZ/FR; queue/portal_glassdoor_{gb,nz,fr,...}.jsonl populated (77/55/48 rows).",
        "target": 500,
        "notes": "Regional queues exist; portal_batch tops them via the Indeed handoff.",
    },
    "indeed_regions": {
        "name": "Indeed (IN / AE / SG / GB + US/CA/AU/DE)",
        "urls": [
            "https://in.indeed.com/",
            "https://ae.indeed.com/",
            "https://sg.indeed.com/",
            "https://uk.indeed.com/",
        ],
        "categories": ["A", "B"],
        "countries": ["IN", "AE", "SG", "GB", "US", "CA", "AU", "DE"],
        "languages": ["en"],
        "auth": "account required for Smart Apply (session in user_data/)",
        "workflow": "Native Indeed Apply with offsite redirects recorded to the ATS overflow queue.",
        "adapter": "core/platforms/indeed/driver.py + config.yaml indeed_regions",
        "status": "implemented",
        "evidence": "indeed_regions entries IN/AE/SG/GB/US/CA/AU/DE; queues portal_indeed_{in,ae,sg,gb,ca,us}.jsonl populated (137/11/106/151/163/201 rows).",
        "target": 500,
        "notes": "Live submissions ongoing (63 confirmed all-time, capped by auth wall after repeated applies).",
    },
    "simplyhired": {
        "name": "SimplyHired (CA / US)",
        "urls": ["https://www.simplyhired.ca/", "https://www.simplyhired.com/"],
        "categories": ["B"],
        "countries": ["US", "CA"],
        "languages": ["en"],
        "auth": "none for browsing",
        "workflow": "Aggregator of Indeed listings; apply links route to Indeed or the employer ATS.",
        "adapter": "core/platforms/simplyhired/driver.py",
        "status": "implemented",
        "evidence": "queue/portal_simplyhired_{us,ca}.jsonl (20/20 rows); driver emits apply_destination 'indeed' or 'employer_or_ats'.",
        "target": 500,
        "notes": "Mostly duplicates of Indeed; incremental unique opportunities are small.",
    },
    "naukrigulf": {
        "name": "NaukriGulf (Gulf / UAE)",
        "urls": ["https://www.naukrigulf.com/mnj/userProfile/myHome"],
        "categories": ["B", "A"],
        "countries": ["AE", "SA", "QA", "KW", "OM", "BH"],
        "languages": ["en", "ar"],
        "auth": "candidate profile page requires an account",
        "workflow": "Gulf job board; API-first Easy Apply driver implemented (disabled for primary 9-ecosystem campaign).",
        "adapter": "core/platforms/naukrigulf/driver.py + scripts/tools/discover_naukrigulf.py",
        "status": "implemented",
        "campaign_enabled": False,
        "evidence": "API-first driver with strict layerCode=200 receipt check implemented (v1.0.35-v1.0.39); disabled by default under the 9-ecosystem campaign policy.",
        "target": 500,
        "notes": "Preserved safely; disabled in default campaign CLI/UI/queue/scheduler.",
    },
    "jobsora": {
        "name": "Jobsora (AE aggregator)",
        "urls": ["https://ae.jobsora.com/"],
        "categories": ["B"],
        "countries": ["AE", "+40 regional Jobsora sites"],
        "languages": ["en", "ar"],
        "auth": "none for browsing",
        "workflow": "Aggregator of listings from many boards; outbound to source/employer.",
        "adapter": "",
        "status": "discovery_adapter_pending",
        "evidence": "curl: 200 (40 KB); homepage lists regions/companies, job links live on regional search pages.",
        "target": 500,
        "notes": "Low incremental value (aggregator duplicates); needs a listing-endpoint probe before coding.",
    },
    "alllocaljobs": {
        "name": "AllLocalJobs (AE)",
        "urls": ["https://ae.alllocaljobs.com/"],
        "categories": ["B"],
        "countries": ["AE"],
        "languages": ["en", "ar"],
        "auth": "none for browsing",
        "workflow": "Small UAE regional board; outbound apply links.",
        "adapter": "",
        "status": "discovery_adapter_pending",
        "evidence": "curl: 200 (43 KB); homepage static, job content on search path.",
        "target": 500,
        "notes": "Thin inventory; low priority.",
    },
    "infojobs": {
        "name": "InfoJobs (Spain)",
        "urls": ["https://www.infojobs.net/"],
        "categories": ["B"],
        "countries": ["ES"],
        "languages": ["es"],
        "auth": "account required to apply; official API needs partner credentials",
        "workflow": "Spanish board with native apply for registered candidates and external redirects.",
        "adapter": "",
        "status": "discovery_adapter_pending",
        "evidence": "curl_cffi chrome124: /ofertas-trabajo/ai-engineer → 200 (29.7 KB); page references Distil captcha component; listings JS-driven.",
        "target": 500,
        "notes": "Spanish-language answers only if truthful (candidate is English-fluent — never claim Spanish).",
    },
    "malt": {
        "name": "Malt (freelance consulting, FR/EU)",
        "urls": ["https://www.malt.com/freelancer"],
        "categories": ["D", "E"],
        "countries": ["FR", "ES", "DE", "BE", "NL", "UK"],
        "languages": ["fr", "en", "es", "de"],
        "auth": "account + verified freelancer profile required; proposals are client-initiated or require credits",
        "workflow": "Freelance consulting marketplace — discover missions, respond to client briefs. NOT a job-application form.",
        "adapter": "",
        "status": "directory_only",
        "evidence": "curl: 403 plain; curl_cffi chrome124: 200 (658 KB Nuxt page). No auto-proposals built (no auto-bid without explicit authorization).",
        "target": "proposals (separate metric)",
        "notes": "Freelance proposals must never be auto-sent; track separately from application milestone.",
    },
    "justjoin": {
        "name": "Just Join IT (Poland)",
        "urls": ["https://justjoin.it/"],
        "categories": ["B", "A"],
        "countries": ["PL", "EU remote"],
        "languages": ["en", "pl"],
        "auth": "account for native apply; many offers are external",
        "workflow": "IT job board; native apply plus employer redirects.",
        "adapter": "",
        "status": "discovery_adapter_pending",
        "evidence": "curl_cffi chrome124: /job-offers/all-locations/ai → 200 (1.4 MB, ~1330 AI offers named in JSON-LD CollectionPage); /api/offers now 404; offer data embedded in Next.js RSC flight payload (not __NEXT_DATA__).",
        "target": 500,
        "notes": "High inventory; parser needs the RSC payload or detail pages.",
    },
    "useme": {
        "name": "Useme (Poland freelance)",
        "urls": ["https://useme.com/en/"],
        "categories": ["D"],
        "countries": ["PL", "EU"],
        "languages": ["pl", "en"],
        "auth": "account required; proposal fees possible",
        "workflow": "Freelance project marketplace (bids).",
        "adapter": "",
        "status": "externally_blocked",
        "evidence": "curl: 403; curl_cffi chrome124: 403 (6 KB Cloudflare).",
        "target": "proposals",
        "notes": "Cloudflare; no auto-bids by policy.",
    },
    "hoofdkraan": {
        "name": "Hoofdkraan (Netherlands freelance)",
        "urls": ["https://www.hoofdkraan.nl/"],
        "categories": ["D"],
        "countries": ["NL"],
        "languages": ["nl"],
        "auth": "account required to bid; Dutch-language platform",
        "workflow": "Dutch freelance assignments (bids).",
        "adapter": "",
        "status": "directory_only",
        "evidence": "plain curl: 200 (81 KB) reachable.",
        "target": "proposals",
        "notes": "Dutch-only; candidate is not Dutch-fluent — discovery only, no auto-proposals.",
    },
    "freelancer_nl": {
        "name": "Freelancer.nl (NL freelancer directory)",
        "urls": ["https://freelancer.nl/freelancers"],
        "categories": ["F"],
        "countries": ["NL"],
        "languages": ["nl"],
        "auth": "none for browsing",
        "workflow": "Directory of freelancers for clients (profile listing), not a job board.",
        "adapter": "",
        "status": "directory_only",
        "evidence": "plain curl: 200 (140 KB).",
        "target": "prospects (separate metric)",
        "notes": "Client-discovery directory; a saved prospect is not an application.",
    },
    "airtasker": {
        "name": "Airtasker (AU gig tasks)",
        "urls": ["https://www.airtasker.com/au/"],
        "categories": ["D"],
        "countries": ["AU", "NZ"],
        "languages": ["en"],
        "auth": "account required; taskers bid on tasks",
        "workflow": "Gig/task marketplace (local tasks, not remote AI engineering roles).",
        "adapter": "",
        "status": "externally_blocked",
        "evidence": "curl: 403; curl_cffi chrome124: 403 (6 KB).",
        "target": "proposals",
        "notes": "Low relevance to AI engineering roles.",
    },
    "seek": {
        "name": "SEEK (Australia / NZ)",
        "urls": ["https://au.seek.com/"],
        "categories": ["B", "A", "H"],
        "countries": ["AU", "NZ"],
        "languages": ["en"],
        "auth": "candidate account required to apply; SEEK API requires partner client credentials",
        "workflow": "Large AU/NZ board; native apply or employer ATS redirect.",
        "adapter": "",
        "status": "externally_blocked",
        "evidence": "curl: 403 (4.5 KB); curl_cffi chrome124: 403 (50 KB bot page). Official developer API is partner/credentials-gated (no individual-applicant search key).",
        "target": 500,
        "notes": "Needs an authenticated browser session; not started.",
    },
    "thehub": {
        "name": "The Hub (Nordic/European startup jobs)",
        "urls": ["https://thehub.io/"],
        "categories": ["B"],
        "countries": ["DK", "SE", "NO", "FI", "DE", "NL", "UK", "EU remote"],
        "languages": ["en"],
        "auth": "none for discovery",
        "workflow": "Startup job board; listings link to employer application pages (often ATS).",
        "adapter": "core/platforms/thehub/client.py + scripts/tools/discover_thehub.py",
        "status": "live_discovery_verified",
        "evidence": "2026-12-18 live run: GET /jobs?search=… 200, cards parsed, 2 AI roles queued to queue/portal_thehub.jsonl ('Senior AI Engineer, AI Enablement…' @ Shine, 'AI Applied Engineer (LLM)' @ Framna); funnel fetched=13 unique=11 role-matched=2 new=2.",
        "target": 500,
        "notes": "Discovery works with curl_cffi chrome124. Detail pages carry schema.org JobPosting JSON-LD.",
    },
    "glints": {
        "name": "Glints (SEA: SG/ID/MY/VN/TW)",
        "urls": ["https://glints.com/"],
        "categories": ["B", "A"],
        "countries": ["SG", "ID", "MY", "VN", "TW"],
        "languages": ["en", "id"],
        "auth": "account for native apply",
        "workflow": "SEA job board with GraphQL API (/api/graphql).",
        "adapter": "",
        "status": "discovery_adapter_pending",
        "evidence": "curl: 403; curl_cffi chrome124: POST /api/graphql → 200 unauthenticated ({\"data\":{\"__typename\":\"Query\"},\"isAuthenticated\":false}); schema not yet mapped.",
        "target": 500,
        "notes": "GraphQL endpoint is reachable; needs query introspection to list jobs.",
    },
    "techinasia": {
        "name": "Tech in Asia (Asia startup jobs)",
        "urls": ["https://www.techinasia.com/"],
        "categories": ["B"],
        "countries": ["SG", "ID", "MY", "PH", "VN", "TH"],
        "languages": ["en"],
        "auth": "account for native apply",
        "workflow": "Asia startup job board; outbound to employer/ATS.",
        "adapter": "",
        "status": "discovery_adapter_pending",
        "evidence": "plain curl: https://www.techinasia.com/jobs → 200 (337 KB); curl_cffi attempt timed out once.",
        "target": 500,
        "notes": "Listing page reachable; structure not mapped yet.",
    },
    "99freelas": {
        "name": "99Freelas (Brazil freelance)",
        "urls": ["https://www.99freelas.com.br/"],
        "categories": ["D"],
        "countries": ["BR"],
        "languages": ["pt"],
        "auth": "account required; proposal credits/plans",
        "workflow": "Brazilian freelance projects (bids).",
        "adapter": "",
        "status": "directory_only",
        "evidence": "plain curl: https://www.99freelas.com.br/projects → 200 (113 KB).",
        "target": "proposals",
        "notes": "Portuguese-only; candidate is not Portuguese-fluent — no auto-proposals.",
    },
    "workana": {
        "name": "Workana (LatAm freelance)",
        "urls": ["https://www.workana.com/"],
        "categories": ["D"],
        "countries": ["BR", "AR", "MX", "CO", "+ LatAm"],
        "languages": ["es", "pt"],
        "auth": "account required; proposal credits",
        "workflow": "Freelance project marketplace (bids).",
        "adapter": "",
        "status": "directory_only",
        "evidence": "curl: 403; curl_cffi chrome124: 200 (144 KB).",
        "target": "proposals",
        "notes": "Spanish/Portuguese; proposals must not be auto-sent.",
    },
    "clutch": {
        "name": "Clutch (B2B agency directory)",
        "urls": ["https://clutch.co/"],
        "categories": ["F"],
        "countries": ["global"],
        "languages": ["en"],
        "auth": "none for browsing",
        "workflow": "Directory of agencies/consultants for buyers — client-discovery, not job applications.",
        "adapter": "",
        "status": "directory_only",
        "evidence": "curl: 403; curl_cffi chrome124: 200 (2.5 MB).",
        "target": "prospects",
        "notes": "Separate prospect metric; never counted as an application.",
    },
}


def platform_rows() -> list[dict]:
    """Flat rows for reports/tests (one per research platform entry)."""
    rows = []
    for key, p in PLATFORMS.items():
        rows.append(
            {
                "key": key,
                "name": p["name"],
                "urls": list(p["urls"]),
                "categories": list(p["categories"]),
                "category_labels": [CATEGORY_LABELS[c] for c in p["categories"]],
                "countries": list(p["countries"]),
                "languages": list(p["languages"]),
                "auth": p["auth"],
                "workflow": p["workflow"],
                "adapter": p.get("adapter", ""),
                "status": p["status"],
                "evidence": p["evidence"],
                "target": p["target"],
                "notes": p.get("notes", ""),
            }
        )
    return rows


def render_markdown() -> str:
    rows = platform_rows()
    lines = [
        f"# International platform matrix — research {RESEARCH_DATE}",
        "",
        "Categories: " + " · ".join(f"{k} = {v}" for k, v in CATEGORY_LABELS.items()),
        "",
        "| Platform | Categories | Countries | Languages | Status | Adapter | Evidence |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        cats = ", ".join(f"{c}" for c in r["categories"])
        lines.append(
            f"| {r['name']} | {cats} | {', '.join(r['countries'][:6])}{'…' if len(r['countries']) > 6 else ''} | "
            f"{', '.join(r['languages'])} | `{r['status']}` | {r['adapter'] or '—'} | {r['evidence']} |"
        )
    lines += ["", "## Workflow notes", ""]
    for r in rows:
        lines.append(f"- **{r['name']}** — {r['workflow']} {r['notes']}")
    return "\n".join(lines) + "\n"
