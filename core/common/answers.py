"""JSON screening-question answer bank with normalized, fuzzy, and intent fallback lookup."""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path

# Fields whose fuzzy match must stay on-topic (trigger terms → accepted key terms).
_FUZZY_TOPIC_GUARDS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("email", "e-mail"), ("email", "e-mail")),
    (("linkedin",), ("linkedin",)),
    (("github",), ("github",)),
    (("phone", "telephone", "mobile", "cell"), ("phone", "telephone", "mobile", "cell")),
    (("portfolio", "website", "url"), ("portfolio", "website", "url", "site")),
    (("zip", "postal"), ("zip", "postal")),
    (("salary", "compensation"), ("salary", "compensation", "pay")),
    (("first name", "given name"), ("first name", "given name")),
    (("last name", "family name", "surname"), ("last name", "family name", "surname")),
    (("city", "town"), ("city", "town", "location")),
    (("country",), ("country", "nationality")),
    (("address",), ("address",)),
)

# Semantic intent matchers mapped to canonical keys in answers.json.
# Only returns a value when the canonical key itself is present and non-empty in `answers`.
_INTENT_CANONICAL_KEYS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (
        re.compile(r"\b(hourly rate|per hour|/hr|w2 rate)\b", re.I),
        ("Expected hourly rate on W2?", "Expected Hourly Rate"),
    ),
    (
        re.compile(r"\b(monthly salary|salary.*per month)\b", re.I),
        ("What is your expected monthly salary in USD?",),
    ),
    (
        re.compile(r"\bare you (?:currently )?(?:living|located|based) in (?:the )?[a-z]", re.I),
        ("Are you currently located in the US?", "Are you currently living in the San Francisco Bay Area?"),
    ),
    (
        re.compile(r"\b(right to work in (?:the )?(?:this )?country|legally authorized to work in the country|authorized to work in the country in which|eligible to work in the country)\b", re.I),
        ("Do you have the right to work in this country without restriction?", "Do you have the right to work in the country you are applying to?", "Are you legally authorized to work in the country in which you are applying?"),
    ),
    (
        re.compile(r"\b(currently (?:located|residing|reside|living|based) in the (?:us|u s|usa|united states)|are you (?:located|residing|reside|living|based) in the (?:us|usa|united states)|do you (?:currently )?(?:reside|live) in the (?:us|u s|usa|united states))\b", re.I),
        ("Are you currently located in the US?", "Are you located in the United States?"),
    ),
    (
        re.compile(r"\bhave you (?:ever )?worked (?:at|for)\b|\b(?:ever worked for|previously worked for|currently work(?:ing)? for|been employed by)\b", re.I),
        ("Have you ever worked for this company before?", "Have you previously applied for a role with us?"),
    ),
    (
        re.compile(r"^(school|university|college|institution)\b|\b(school|university) (name|attended)\b", re.I),
        ("School", "Undergraduate Institution", "What is your highest level of education completed?"),
    ),
    (
        re.compile(r"\b(desired salary|desired compensation|salary expectation\w*|salary range|salary requirement\w*|compensation expectation\w*|annual.*salary|total compensation|target compensation|current pay expectation|expected compensation|compensation range|please enter the amount|monthly compensation|gross .* compensation)\b", re.I),
        ("What is your expected salary?", "Desired Salary"),
    ),
    (
        re.compile(r"\b(when can you start|when are you available to start|timeline to start|preferred start date|date available|available to join|able to join|when would you be able to start|earliest start date|available for full time|notice period|earliest.*start|begin employment|realistically start)\b", re.I),
        ("When can you start?", "What is your notice period?"),
    ),
    (
        # Sponsorship intent. Never fires on an authorization/eligibility question:
        # "Are you legally authorized to work in the United States WITHOUT the need for
        # sponsorship…" is an authorization question (answer No), not a sponsorship one.
        re.compile(
            r"^(?!.*\b(?:authori[sz]ed\s+to\s+work|authori[sz]ation\s+to\s+work|legally\s+(?:authori[sz]ed|eligible|entitled)"
            r"|eligible\s+to\s+work|right\s+to\s+work|permitted\s+to\s+work|work\s+authori[sz]ation)\b)"
            r".*\b(commence.*sponsor\w*|require\w*.*?\bsponsor\w*|employment visa status|visa sponsorship|need.*sponsor\w*|immigration sponsorship|employer sponsorship)\b",
            re.I,
        ),
        ("Will you now or in the future require sponsorship for employment visa status?",),
    ),
    (
        re.compile(r"\b(export control.*u s citizen|u s citizen.*permanent resident)\b", re.I),
        ("Are you a US citizen?",),
    ),
    (
        re.compile(r"\b(us citizen|u s citizen|us citizenship|greencard holder)\b", re.I),
        ("Are you a US citizen?",),
    ),
    (
        re.compile(r"\b(legally authorized to work in the u|authorized to work.*?(?:united states|u s|usa)|right to work in the (?:united states|usa|us)|permitted to work in the united states|eligible to work in the (?:united states|usa|us)|work authorization in the (?:united states|usa|us)|authorized to work in the location|authorized to work in the city|authorized to work in the country|unrestricted right to work|without current or future sponsorship)\b", re.I),
        ("Are you authorized to work in the US?",),
    ),
    (
        re.compile(r"\b(what type of visa|work authorization status|visa type)\b", re.I),
        ("What type of visa or work authorization do you currently have?",),
    ),
    (
        re.compile(r"\b(at least 18|18 years of age|18 or older)\b", re.I),
        ("Are you at least 18 years of age?",),
    ),
    (
        re.compile(r"\b(experience building.*ai|production ai applications|ai products|designed and built.*rag|agentic ai systems)\b", re.I),
        ("Do you have experience building AI Products/AI Features?",),
    ),
    (
        re.compile(r"\b(language\(s\).*speak|languages.*speak|languages?.*native|speak fluently)\b", re.I),
        ("Please type in a language that you speak",),
    ),
    (
        re.compile(r"\b(open to contract work)\b", re.I),
        ("Are you comfortable working on a B2B contractor basis?",),
    ),
    (
        re.compile(r"\b(nationality)\b", re.I),
        ("What is your country of citizenship?", "Country"),
    ),
    (
        re.compile(r"\b(security clearance|clearance level|active clearance|ts sci)\b", re.I),
        ("What clearance level do you currently hold?",),
    ),
    (
        re.compile(r"\b(work remotely|comfortable working remotely|work from home)\b", re.I),
        ("Are you comfortable working remotely?",),
    ),
    (
        re.compile(r"\b(willing to relocate|open to relocat\w*)\b", re.I),
        ("Are you willing to relocate?", "Are you open to relocation?"),
    ),
    (
        re.compile(r"\b(travel|of travel)\b", re.I),
        ("What % of travel are you open to?",),
    ),
    (
        re.compile(r"\b(highest.*education)\b", re.I),
        ("What is your highest level of education completed?", "Highest Education"),
    ),
    (
        re.compile(r"\b(undergraduate institution|university|college)\b", re.I),
        ("Undergraduate Institution",),
    ),
    (
        re.compile(r"\b(time zone|timezone)\b", re.I),
        ("What is your time zone?",),
    ),
    (
        re.compile(r"\b(previously applied|previously worked for|ever been employed by|previous employee or contractor|currently employed or contracted|previously been employed or contracted)\b", re.I),
        ("Have you previously applied for a role with us?",),
    ),
    (
        re.compile(r"\b(were you referred|did any of our employees inform you)\b", re.I),
        ("Were you referred to this role?",),
    ),
    (
        re.compile(r"\b(who referred you|referred by|if you selected referral|referral source)\b", re.I),
        ("Who referred you?",),
    ),
    (
        re.compile(r"\b(facebook profile|facebook url|facebook link)\b", re.I),
        ("Facebook Profile",),
    ),
    (
        re.compile(r"\binterview may be recorded\b|\brecorded in various formats\b|\brecords retention policy\b|\bsecurely stored and deleted\b", re.I),
        ("The interview may be recorded in various formats, including audio, video, and/or transcript, and reviewed by EarnIn’s hiring team for internal evaluation purposes only. These recordings will not be shared outside the company and will be securely stored and deleted in accordance with EarnIn’s Records Retention Policy.",),
    ),
    (
        re.compile(r"\bever been employed by\b|\bhave you ever been employed\b", re.I),
        ("Have you ever been employed by HRL Laboratories, LLC:", "Have you ever worked for this company before?"),
    ),
    (
        re.compile(r"\bcanadian citizen\b|\bcanadian permanent resident\b", re.I),
        ("Are you a Canadian citizen or a Canadian permanent resident?",),
    ),
    (
        re.compile(r"\bprofessional(?:ly)? fluent in (?:spoken and written )?english\b|\bfluent in english\b|\bmeet this requirement\b", re.I),
        ("This role requires professional fluency in spoken and written English. Interviews will be conducted in English. Do you meet this requirement?",),
    ),
    (
        re.compile(r"\bidentify as transgender\b", re.I),
        ("I identify as transgender:",),
    ),
    (
        re.compile(r"\bover the age of 18\b|\bat least 18\b", re.I),
        ("Are you over the age of 18 ?",),
    ),
    (
        re.compile(r"\bwhere are you (?:based|located)\b|\bwhere do you live\b", re.I),
        ("Where are you based?", "Where are you located?"),
    ),
    (
        re.compile(r"\bcurrent \(or most recent\) title\b|\bcurrent (?:job )?title\b|\bmost recent title\b", re.I),
        ("Current (or most recent) title held:",),
    ),
    (
        re.compile(r"\bcurrent or last company\b|\bcurrent (?:or most recent )?employer\b|\bmost recent company\b", re.I),
        ("Current or Last Company Worked",),
    ),
    (
        re.compile(r"\bhow soon would you be available\b|\bhow soon can you start\b", re.I),
        ("If offered a position, how soon would you be available to start?",),
    ),
    (
        re.compile(r"\bsecondary employment\b|\badvisory position\b|\bconflict with your working hours\b", re.I),
        ("If hired by StackAdapt, do you intend to hold any secondary employment, advisory position (e.g. membership on a board of directors), or volunteer position that (1) is on behalf of a business that would be competitive in nature to the business of StackAdapt, (2) conflict with your ability to perform your duties at StackAdapt, or (3) conflict with your working hours at StackAdapt",),
    ),
    (
        re.compile(r"\bbackground investigation\b|\bfederal background\b|\btier 3\b", re.I),
        ("Are you willing to undergo a Tier 3 federal background investigation, if required for this position?",),
    ),
    (
        re.compile(r"\blegal right to work in (?:the )?united kingdom\b|\bright to work in the uk\b", re.I),
        ("Do you currently have the legal right to work in United Kingdom?",),
    ),
    (
        re.compile(r"\bstrong programming skills in python\b", re.I),
        ("Do you have strong programming skills in Python and/or TypeScript/JavaScript?",),
    ),
    (
        re.compile(r"\bprototype through production launch\b|\bsupported it after launch\b", re.I),
        ("Have you personally taken an AI-powered application from prototype through production launch, and supported it after launch?",),
    ),
    (
        re.compile(r"\bever been an? \w+ employee\b|\bcurrently or have you ever been\b", re.I),
        ("Are you currently or have you ever been an Atria employee?",),
    ),
    (
        re.compile(r"\bstore and process my data\b|\bconsidering my eligibility\b", re.I),
        ("I agree to allow Orca Security to store and process my data for the purpose of considering my eligibility regarding my current application for employment.",),
    ),
    (
        re.compile(r"^level of education\b", re.I),
        ("Level of education",),
    ),
    (
        # Country/region-specific residence questions must name that place: a generic
        # "do you currently reside in <somewhere>" was answering every U.S.-state
        # question with the Poland key's "No".
        re.compile(r"\bdo you reside in poland\b|\bdo you currently reside in the washington dc metro area\b", re.I),
        ("Do you reside in Poland?", "Do you currently reside in the Washington DC Metro Area?"),
    ),
    (
        re.compile(r"\bformer .{1,40} associate\b|\bformer employee of\b|\bformer .{1,30} employee\b", re.I),
        ("Are you a former Ensono associate?", "Have you ever worked for this company before?"),
    ),
    (
        re.compile(r"\bhuman candidate\b|\bunmonitored ai model\b|\bautomated application service\b", re.I),
        ("Is this application being filled out by a human candidate, rather than an unmonitored AI model, bot, or automated application service?",),
    ),
    (
        re.compile(r"\bbachelor.{0,10}s? degree in computer science\b|\bdegree in (?:computer science|software engineering|information technology)\b", re.I),
        ("Do you have a bachelor's degree in Computer Science, Software Engineering, Information Technology, Computer Engineering, or a related technical discipline from an accredited institution?",),
    ),
    (
        re.compile(r"\breside in the washington dc metro\b|\blive in the metro atlanta\b|\bcurrently reside in the .{1,40} (?:metro )?area\b", re.I),
        ("Do you currently reside in the Washington DC Metro Area?", "Do you currently live in the metro Atlanta, Georgia area?"),
    ),
    (
        re.compile(r"\bhands-on experience with all of the following\b|\bshipped production features using\b", re.I),
        ("Do you have hands-on experience with all of the following:  JavaScript, TypeScript, React, Redux and Node",),
    ),
    (
        re.compile(r"\blegally authorized to work for this company\b|\bauthorized to work for this company in the us\b", re.I),
        ("Are you legally authorized to work for this Company in the US?",),
    ),
    (
        re.compile(r"\bneed a work visa\b|\brequire a work visa\b", re.I),
        ("Do you need a work visa?",),
    ),
    (
        re.compile(r"\bspeak a language other than english\b", re.I),
        ("Do you speak a language other than English fluently?",),
    ),
    (
        re.compile(r"\bnontraditional startup\b|\bnot a 9-to-5 position\b|\bcomfortable with that work model\b", re.I),
        ("This role requires nontraditional startup hours and is not a 9-to-5 position. Are you comfortable with that work model?",),
    ),
    (
        re.compile(r"\bfinancial expectations \(monthly gross\)\b", re.I),
        ("What are your financial expectations (monthly gross)? (USD)",),
    ),
    (
        re.compile(r"\bexperience building ai-powered tools\b|\bretrieval-augmented generation systems\b", re.I),
        ("Which best describes your experience building AI-powered tools, agents, or Retrieval-Augmented Generation systems?",),
    ),
    (
        re.compile(r"\bcontainerized and serverless applications\b|\bschema validation, rate limits, idempotency\b", re.I),
        ("Do you have a demonstrated experience building and deploying containerized and serverless applications on GCP (Cloud Run, Pub/Sub, Cloud SQL/Postgres) or AWS, and integrating third-party SaaS or enterprise APIs with strong attention to schema validation, rate limits, idempotency, and failure recovery?",),
    ),
    (
        re.compile(r"\bcurrent or former employee of any government\b", re.I),
        ("Are you a current or former employee of any government?",),
    ),
    (
        re.compile(r"\bbound by any agreements?\b|\bnon-?compete\b|\brestrictive covenant\b|\bnon-?solicitation\b", re.I),
        ("Are you currently bound by any agreements with a current or former employer?", "Are you subject to any non-compete obligations?"),
    ),
    (
        re.compile(r"\b(full time basis|perform the essential functions)\b", re.I),
        ("Can you commit to this role on a full-time basis?",),
    ),
    (
        re.compile(r"\b(b2b contractor)\b", re.I),
        ("Are you comfortable working on a B2B contractor basis?",),
    ),
    (
        re.compile(r"\b(gender)\b", re.I),
        ("Gender",),
    ),
    (
        re.compile(r"\b(pronouns)\b", re.I),
        ("[optional] What are your pronouns?",),
    ),
    (
        re.compile(r"\b(reasonable accommodation)\b", re.I),
        ("Reasonable Accommodation",),
    ),
    (
        re.compile(r"\b(how many years.*react)\b", re.I),
        ("How many years of experience do you have with React?",),
    ),
    (
        re.compile(r"\b(how many years.*typescript)\b", re.I),
        ("How many years of experience do you have with TypeScript?",),
    ),
    (
        re.compile(r"\b(how many years.*docker)\b", re.I),
        ("How many years of experience do you have with Docker?",),
    ),
    (
        re.compile(r"\b(how many years.*(?:experience|work|software|ai|ml|python|relevant)|number of years of experience|total years of (?:work )?experience|years of experience do you (?:have|possess))\b", re.I),
        ("How many years of work experience do you have?",),
    ),
    (
        re.compile(r"\b(current country|what country|country of residence|citizenship)\b", re.I),
        ("What is your current country?", "Country", "What is your country of citizenship?"),
    ),
    (
        re.compile(r"\b(certifications|certification|licensure)\b", re.I),
        ("Please list all the relevant certifications you have for this role:",),
    ),
    (
        re.compile(r"\b(how did you hear|where did you hear|find out about this)\b", re.I),
        ("How did you hear about this position?",),
    ),
    (
        re.compile(r"\b(linkedin)\b", re.I),
        ("What is your LinkedIn profile URL?",),
    ),
    (
        re.compile(r"\b(github)\b", re.I),
        ("What is your GitHub URL?",),
    ),
    (
        re.compile(r"\b(portfolio|personal website|public artifact)\b", re.I),
        ("What is your portfolio or personal website URL?",),
    ),
    (
        re.compile(r"\b(school|university|college|where you obtained your last degree|last degree)\b", re.I),
        ("School", "Undergraduate Institution"),
    ),
    (
        re.compile(r"\b(end date year|graduation year|year.*graduat\w*)\b", re.I),
        ("End date year", "What is your expected graduation date?"),
    ),
    (
        re.compile(r"\b(english level|english proficiency|level of english|proficiency in english)\b", re.I),
        ("What is your English level?",),
    ),
    (
        re.compile(r"\b(require a visa to work for the eu|visa.*\beu\b|eu work permit|right to work in the eu)\b", re.I),
        ("Do you require a visa to work for the EU?",),
    ),
    (
        re.compile(r"\b(right to work in this country without restriction|unrestricted right to work|right to work without restriction)\b", re.I),
        ("Do you have the right to work in this country without restriction?",),
    ),
    (
        re.compile(r"\b(what work authorization do you have|current work authorization)\b", re.I),
        ("What work Authorization do you have currently?", "What is your current work authorization status?"),
    ),
    (
        re.compile(r"\b(immigration support for employment|require immigration support)\b", re.I),
        ("Will you now, or in the future, require immigration support for employment status?",),
    ),
    (
        re.compile(r"\b(zipcode|zip code|zip / postal|postal code|postcode)\b", re.I),
        ("Zipcode",),
    ),
    (
        re.compile(r"\b(residing state|which state are you located|state you are located|state do you currently live)\b", re.I),
        ("Residing State", "Which state do you reside in?"),
    ),
    (
        re.compile(r"\b(full middle name|middle name)\b", re.I),
        ("Full Middle Name",),
    ),
    (
        re.compile(r"\b(current designation|current job title|current title)\b", re.I),
        ("Current Designation", "Current Title"),
    ),
    (
        re.compile(r"\b(from where do you intend to work|where do you intend to work|intend to work)\b", re.I),
        ("From where do you intend to work?",),
    ),
    (
        re.compile(r"\b(when would you be available to begin work|available to begin work|when can you begin)\b", re.I),
        ("When would you be available to begin work?", "When can you start?"),
    ),
    (
        re.compile(r"\b(what's your availability|what is your availability|your availability)\b", re.I),
        ("What's your availability?", "When can you start?"),
    ),
    (
        re.compile(r"\b(available start date|what is your available start date)\b", re.I),
        ("What is your available start date?", "When can you start?"),
    ),
    (
        re.compile(r"\b(how did you learn about us|how did you learn about this)\b", re.I),
        ("How did you learn about us?", "How did you hear about this position?"),
    ),
    (
        re.compile(r"\b(existing employee at|currently employed by|current employee of|previously employed by|worked as a contractor for)\b", re.I),
        ("Are you an existing employee at Life360, Tile, or Jiobit?", "Have you previously applied for a role with us?"),
    ),
    (
        re.compile(r"\b(refer you to this position|did a current .* refer you|were you referred)\b", re.I),
        ("Were you referred to this role?",),
    ),
    (
        re.compile(r"\b(mexican citizen|citizen of mexico|residing in mexico)\b", re.I),
        ("Are you a Mexican citizen currently residing in Mexico?",),
    ),
    (
        re.compile(r"\b(background screening|background check|subject to applicable background)\b", re.I),
        ("Do you understand that if offered a position with Viral Nation you may be subject to applicable background screenings/checks?",),
    ),
    (
        re.compile(r"\b(data protection notice|data protection|gdpr consent)\b", re.I),
        ("Data Protection Notice",),
    ),
    (
        re.compile(r"\b(familiarity with artificial intelligence|rate your.*familiarity with ai|overall familiarity with ai)\b", re.I),
        ("In our pursuit of AI-driven advancements, how would you rate your overall familiarity with artificial intelligence",),
    ),
    (
        re.compile(r"\b(agentic products for external customers|hands-on experience building agentic)\b", re.I),
        ("Which best describes your hands-on experience building agentic products for external customers?",),
    ),
    (
        re.compile(r"\b(experience building ai-powered tools|retrieval-augmented generation systems|building ai-powered tools, agents)\b", re.I),
        ("Which best describes your experience building AI-powered tools, agents, or Retrieval-Augmented Generation systems?",),
    ),
    (
        re.compile(r"\b(multi-agent orchestration framework|multi agent orchestration)\b", re.I),
        ("Have you specifically used a multi-agent orchestration framework, If so, in what framework and why?",),
    ),
    (
        re.compile(r"\b(current salary|current base salary|current pay)\b", re.I),
        ("Current Salary",),
    ),
    (
        re.compile(r"\b(target salary|payment expectations for this role)\b", re.I),
        ("What is your target salary?", "What is your expected salary?"),
    ),
)


def load_answers(path: str = "answers.json") -> dict[str, str]:
    """Load screening question answers from a JSON file."""
    target = Path(path)
    if not target.exists():
        return {}

    with target.open("r", encoding="utf-8") as handle:
        data = json.load(handle)

    if not isinstance(data, dict):
        raise ValueError(f"Expected JSON object in {path}, got {type(data).__name__}.")
    return {str(k): "" if v is None else str(v) for k, v in data.items()}


def save_answers(
    answers: dict[str, str],
    path: str = "answers.json",
    mirror_extension_path: str | None = "extension/answers.json",
) -> None:
    """Persist screening question answers to JSON and mirror to extension/answers.json if present."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(answers, indent=2, ensure_ascii=False) + "\n"
    target.write_text(payload, encoding="utf-8")

    if mirror_extension_path:
        mirror = Path(mirror_extension_path)
        if mirror.parent.exists() and mirror.resolve() != target.resolve():
            mirror.write_text(payload, encoding="utf-8")


def normalize(question: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace for resilient question matching."""
    cleaned = question.lower().strip()
    cleaned = re.sub(r"[^\w\s]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()


def _fuzzy_topic_ok(norm_q: str, norm_key: str) -> bool:
    """Reject fuzzy bank matches whose topic differs from the question's topic.

    SequenceMatcher scored "email address" ~ "Mailing Address" at 0.857 (above the 0.85
    threshold) and returned the location string for every Email Address input. A field
    that names a distinct topic (email, phone, LinkedIn, address, salary…) may only
    fuzzy-match a bank key that names the same topic.
    """
    for triggers, accepted in _FUZZY_TOPIC_GUARDS:
        q_has = any(t in norm_q for t in triggers)
        k_has = any(t in norm_key for t in triggers)
        if q_has != k_has:
            return False
        if q_has and not any(a in norm_key for a in accepted):
            return False
        if k_has and not any(a in norm_q for a in accepted):
            return False
    return True


_INDEX_CACHE: dict[int, tuple[list[tuple[str, str]], dict[str, str]]] = {}


def _get_normalized_index(answers: dict[str, str]) -> dict[str, str]:
    """Return cached {normalized_key: value} index, rebuilding only if `answers` changed."""
    key = id(answers)
    snap = list(answers.items())
    cached = _INDEX_CACHE.get(key)
    if cached is not None and cached[0] == snap:
        return cached[1]
    idx: dict[str, str] = {}
    for raw_key, raw_val in snap:
        val = (raw_val or "").strip()
        if not val:
            continue
        nk = normalize(raw_key)
        if nk:
            idx[nk] = val
    if len(_INDEX_CACHE) >= 32:
        _INDEX_CACHE.clear()
    _INDEX_CACHE[key] = (snap, idx)
    return idx


_INTENT_CANONICAL_NORM: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = tuple(
    (pattern, tuple(normalize(ckey) for ckey in canonical_keys))
    for pattern, canonical_keys in _INTENT_CANONICAL_KEYS
)


def lookup(question: str, answers: dict[str, str], fuzzy_threshold: float = 0.85) -> str | None:
    """Return a non-empty answer by exact normalized match, fuzzy match (>0.85), or intent fallback."""
    norm_q = normalize(question)
    if not norm_q:
        return None

    normalized_index = _get_normalized_index(answers)
    exact_hit = normalized_index.get(norm_q)
    if exact_hit is not None:
        return exact_hit

    if fuzzy_threshold < 1.0:
        best_ratio = 0.0
        best_val: str | None = None
        matcher = difflib.SequenceMatcher(None, "", norm_q)
        for norm_key, val in normalized_index.items():
            if not _fuzzy_topic_ok(norm_q, norm_key):
                continue
            matcher.set_seq1(norm_key)
            if matcher.real_quick_ratio() <= fuzzy_threshold or matcher.quick_ratio() <= fuzzy_threshold:
                continue
            ratio = matcher.ratio()
            if ratio > fuzzy_threshold and ratio > best_ratio:
                best_ratio = ratio
                best_val = val
        if best_val is not None:
            return best_val

    for pattern, norm_ckeys in _INTENT_CANONICAL_NORM:
        if pattern.search(norm_q):
            for ckey in norm_ckeys:
                found = normalized_index.get(ckey)
                if found:
                    return found

    return None


def record_unknown(
    question: str,
    answers: dict[str, str],
    path: str | None = "answers.json",
) -> bool:
    """Append an unanswered question with an empty string value if not already present."""
    norm_q = normalize(question)
    if not norm_q:
        return False

    for existing_key in answers:
        if normalize(existing_key) == norm_q:
            return False

    answers[question.strip()] = ""
    if path:
        save_answers(answers, path=path)
    return True
