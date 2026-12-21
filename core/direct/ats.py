"""ATS detection: classify an employer application URL (and page HTML) into its ATS vendor.

One detector is used by the whole pipeline (Indeed offsite redirects, overflow queue,
direct-career engine). It never claims a vendor is *supported* unless a driver is wired up —
``is_supported_ats`` reflects real drivers only.
"""

from __future__ import annotations

# (ats name, URL substrings) — order matters: more specific vendors first.
_URL_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("mygreenhouse", ("my.greenhouse.io",)),
    ("greenhouse", ("greenhouse.io", "gh_jid=", "grnh.se")),
    ("lever", ("lever.co",)),
    ("ashby", ("ashbyhq.com",)),
    ("workable", ("workable.com",)),
    ("teamtailor", ("teamtailor.com",)),
    ("breezy", ("breezy.hr",)),
    ("smartrecruiters", ("smartrecruiters.com",)),
    ("bamboohr", ("bamboohr.com",)),
    ("workday", ("myworkdayjobs.com", "workday.com/en-us", "wd1.myworkdayjobs", "wd5.myworkdayjobs")),
    ("icims", ("icims.com",)),
    ("jobvite", ("jobvite.com",)),
    ("recruitee", ("recruitee.com",)),
    ("jazzhr", ("jazzhr.com", "applytojob.com")),
    ("personio", ("personio.de", "personio.com")),
    ("successfactors", ("successfactors.com", "sapsf.com", "successfactors.eu")),
    ("oracle", ("oraclecloud.com", "oracle.com/careers")),
)

# HTML/template fingerprints used when the URL alone is not decisive (custom company career
# pages embedding an ATS widget).
_HTML_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("greenhouse", ("boards.greenhouse.io", "grnh.se", "gh_jid=", "greenhouse.io/embed")),
    ("lever", ("jobs.lever.co", "lever.co/", "lever-jobs")),
    ("ashby", ("jobs.ashbyhq.com", "ashbyhq.com/")),
    ("workable", ("apply.workable.com", "workable.com")),
    ("smartrecruiters", ("smartrecruiters.com",)),
    ("workday", ("myworkdayjobs.com", "workday.com")),
    ("bamboohr", ("bamboohr.com",)),
    ("icims", ("icims.com",)),
    ("jobvite", ("jobvite.com",)),
    ("teamtailor", ("teamtailor.com",)),
    ("breezy", ("breezy.hr",)),
    ("recruitee", ("recruitee.com",)),
    ("jazzhr", ("jazzhr.com", "applytojob.com")),
    ("personio", ("personio.de", "personio.com")),
    ("successfactors", ("successfactors.com", "sapsf.com")),
    ("oracle", ("oraclecloud.com",)),
)

ATS_NAMES: tuple[str, ...] = tuple(name for name, _ in _URL_PATTERNS) + ("custom",)

# Vendors with a real application driver in this repo.
SUPPORTED_ATS: tuple[str, ...] = ("greenhouse", "lever", "ashby", "workable", "teamtailor", "smartrecruiters")


def detect_ats(url: str, html: str = "") -> str:
    """Return the ATS vendor for a URL (and optional page HTML); ``custom`` when unknown."""
    low = (url or "").lower()
    for name, patterns in _URL_PATTERNS:
        if any(p in low for p in patterns):
            return name
    if html:
        low_html = html.lower()
        for name, patterns in _HTML_PATTERNS:
            if any(p in low_html for p in patterns):
                return name
    return "custom"


def is_supported_ats(ats: str) -> bool:
    """True when a real driver exists for this ATS in the current pipeline."""
    return (ats or "").strip().lower() in SUPPORTED_ATS


def ats_display_name(ats: str) -> str:
    """Human-readable ATS label for reports and the dashboard."""
    names = {
        "greenhouse": "Greenhouse",
        "mygreenhouse": "Greenhouse (MyGreenhouse)",
        "lever": "Lever",
        "ashby": "Ashby",
        "workable": "Workable",
        "teamtailor": "Teamtailor",
        "breezy": "Breezy HR",
        "smartrecruiters": "SmartRecruiters",
        "bamboohr": "BambooHR",
        "workday": "Workday",
        "icims": "iCIMS",
        "jobvite": "Jobvite",
        "recruitee": "Recruitee",
        "jazzhr": "JazzHR",
        "personio": "Personio",
        "successfactors": "SAP SuccessFactors",
        "oracle": "Oracle Recruiting",
        "custom": "Custom / generic form",
    }
    key = (ats or "").strip().lower()
    return names.get(key, key or "unknown")
