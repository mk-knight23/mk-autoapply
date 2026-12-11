"""Country intelligence: currency, salary conventions, work-authorisation phrasing.

Eight target markets. The point of this module is to stop the engine from reusing an
Indian application for a UK role: salary must be quoted in the local currency and period,
and "authorised to work?" must resolve per country rather than to one global answer.

Facts here describe the *market*, never the candidate. Eligibility answers always come
from `profile.json` and `answers.json`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse


@dataclass(frozen=True)
class Country:
    code: str
    name: str
    currency: str
    currency_symbol: str
    salary_period: str          # "annual" or "monthly" — never mix these up
    salary_note: str
    work_auth_phrases: tuple[str, ...] = ()
    hosts: tuple[str, ...] = ()
    language_note: str = ""
    extra: dict = field(default_factory=dict)


COUNTRIES: dict[str, Country] = {
    "IN": Country(
        code="IN", name="India", currency="INR", currency_symbol="₹",
        salary_period="annual",
        salary_note="Indian offers are commonly quoted as annual CTC, sometimes monthly in-hand.",
        work_auth_phrases=("authorised to work in india", "eligible to work in india"),
        hosts=("in.indeed.com", "glassdoor.co.in"),
    ),
    "AE": Country(
        code="AE", name="United Arab Emirates", currency="AED", currency_symbol="AED ",
        salary_period="monthly",
        salary_note="UAE salaries are quoted monthly, usually inclusive of housing and transport allowances.",
        work_auth_phrases=("uae work visa", "authorised to work in the uae", "emirates id"),
        hosts=("ae.indeed.com",),
    ),
    "SG": Country(
        code="SG", name="Singapore", currency="SGD", currency_symbol="S$",
        salary_period="monthly",
        salary_note="Singapore salaries are quoted monthly; employers must sponsor an Employment Pass or S Pass.",
        work_auth_phrases=("employment pass", "s pass", "authorised to work in singapore"),
        hosts=("sg.indeed.com",),
    ),
    "GB": Country(
        code="GB", name="United Kingdom", currency="GBP", currency_symbol="£",
        salary_period="annual",
        salary_note="UK salaries are annual gross; right-to-work checks are mandatory before employment.",
        work_auth_phrases=("right to work in the uk", "authorised to work in the uk",
                           "sponsorship licence", "skilled worker visa"),
        hosts=("uk.indeed.com", "glassdoor.co.uk"),
    ),
    "CA": Country(
        code="CA", name="Canada", currency="CAD", currency_symbol="C$",
        salary_period="annual",
        salary_note="Canadian salaries are annual gross; most roles require existing work authorisation.",
        work_auth_phrases=("authorised to work in canada", "canadian work permit", "lmia"),
        hosts=("ca.indeed.com", "simplyhired.ca"),
    ),
    "US": Country(
        code="US", name="United States", currency="USD", currency_symbol="$",
        salary_period="annual",
        salary_note="US salaries are annual gross; sponsorship depends on the employer and visa category.",
        work_auth_phrases=("authorised to work in the us", "legally authorised to work in the united states",
                           "work authorization", "sponsorship"),
        hosts=("www.indeed.com", "simplyhired.com"),
    ),
    "NZ": Country(
        code="NZ", name="New Zealand", currency="NZD", currency_symbol="NZ$",
        salary_period="annual",
        salary_note="New Zealand salaries are annual; most roles require an accredited employer work visa.",
        work_auth_phrases=("authorised to work in new zealand", "accredited employer work visa"),
        hosts=("nz.indeed.com", "glassdoor.co.nz"),
    ),
    "FR": Country(
        code="FR", name="France", currency="EUR", currency_symbol="€",
        salary_period="annual",
        salary_note="French salaries are quoted annual gross; CVs conventionally include a photo and are often in French.",
        work_auth_phrases=("autorisation de travail", "authorised to work in france", "titre de séjour"),
        hosts=("fr.indeed.com", "glassdoor.fr"),
        language_note="French-language roles may require a French CV; never claim French fluency without a verified fact.",
    ),
}


def country_from_url(url: str) -> Country | None:
    """Identify the market from a job URL's host. Returns None when unknown."""
    host = (urlparse(url or "").hostname or "").lower()
    if not host:
        return None
    for country in COUNTRIES.values():
        for h in country.hosts:
            if host == h or host.endswith("." + h):
                return country
    # Indeed subdomains that are not explicitly mapped (e.g. de.indeed.com)
    if host.endswith(".indeed.com"):
        cc = host.split(".")[0].upper()
        return COUNTRIES.get(cc)
    return None


def salary_for_country(amount_usd: int, country: Country) -> str:
    """Render a salary expectation in the local currency and period.

    Straight conversion at a fixed reference rate — this is a *presentation* helper for
    screening questions, not financial advice, and it is deliberately approximate. The
    authoritative number still comes from the answer bank; this only prevents an INR or
    USD figure being typed into a GBP field.
    """
    # Reference rates, approximately mid-2026. Update when a question's answer matters.
    usd_per_unit = {"USD": 1.0, "INR": 0.012, "AED": 0.272, "SGD": 0.74,
                    "GBP": 1.27, "CAD": 0.73, "NZD": 0.61, "EUR": 1.08}
    rate = usd_per_unit.get(country.currency, 1.0)
    local_annual = int(round(amount_usd / rate / 1000.0)) * 1000
    if country.salary_period == "monthly":
        return f"{country.currency_symbol}{int(round(local_annual / 12.0 / 100)) * 100:,} per month"
    return f"{country.currency_symbol}{local_annual:,} per year"


def work_auth_keys(country: Country) -> tuple[str, ...]:
    """Phrase fragments that identify a work-authorisation question for this market."""
    return (country.work_auth_phrases or ()) + (f"work in {country.name.lower()}",)
