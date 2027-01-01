"""JSON screening-question answer bank with normalized, fuzzy, and intent fallback lookup."""

from __future__ import annotations

import difflib
import json
import re
from pathlib import Path
from typing import Any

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
    (("resident of any", "these countries", "following countries"), ("resident of any", "these countries", "following countries")),
)

# Semantic intent matchers mapped to canonical keys in answers.json.
# Only returns a value when the canonical key itself is present and non-empty in `answers`.
_INTENT_CANONICAL_KEYS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (
        # "Why <Company>?" — a bare one-token "why X" question (normalised: "why openrouter")
        # is the standard why-this-company essay. Multi-word questions ("why are you leaving",
        # "why do you want to relocate") never match, and explicitly excluded topics never do.
        re.compile(
            r"^why\s+(?!(?:now|this|that|do|did|is|are|would|can|could|should|not|relocat|leav|resign|"
            r"quit|gap|chang|salary|remot|onsite|hybrid|look|interest|apply)\b)[a-z0-9][a-z0-9&.]{1,24}$"
        ),
        ("Why do you want to work here?",),
    ),
    (
        re.compile(r"\b(hourly rate|per hour|w2 rate)\b|(?:\b|_)hr\b", re.I),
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
        re.compile(r"^(school|university|college|institution)\b|\b(school|university) (name|attended)\b|\b(select|enter|name of) (your )?(college or university|university|school)\b", re.I),
        ("School", "Undergraduate Institution", "What is your highest level of education completed?"),
    ),
    (
        re.compile(r"\b(desired salary|desired compensation|desired annual pay|annual pay|salary expectation\w*|salary range|salary requirement\w*|compensation expectation\w*|annual.*salary|yearly salary|expected yearly|salary for (?:this|the) role|total compensation|target compensation|current pay expectation|expected compensation|compensation range|please enter the amount|monthly compensation|gross .* compensation)\b", re.I),
        ("What is your expected salary?", "Desired Salary"),
    ),
    (
        # Current/base pay variants ("Current Base /Fixed Salary", "current fixed pay").
        # Never matches expected/desired salary wording.
        re.compile(r"(?:current|most recent|last|present|existing)\s+(?:base|fixed)(?:\s*/\s*|\s+)?(?:fixed\s+)?(?:salary|pay|compensation)\b|\bbase\s*/?\s*fixed\s+(?:salary|pay|compensation)\b", re.I),
        ("What is your most recent base salary?", "Current Salary"),
    ),
    (
        # dbt is not among the candidate's verified skills — the canonical answer is No.
        re.compile(r"\b(?:experience\s+(?:using|with|in)|worked\s+with|used)\s+dbt\b|\bdbt\s+(?:experience|skills)\b", re.I),
        ("Do you have experience using DBT?",),
    ),
    (
        # "Have you used / worked with <verified tech>?" phrasings (after the years rules).
        re.compile(r"\b(?:used|worked\s+with|worked\s+on|hands-on\s+with)\s+(?:azure\s+data\s+factory|adf)\b", re.I),
        ("Do you have experience with Azure Data Factory?",),
    ),
    (
        re.compile(r"\b(?:used|worked\s+with|worked\s+on|hands-on\s+with)\s+(?:azure\s+)?databricks\b", re.I),
        ("Do you have experience with Azure Databricks?", "Do you have experience with Databricks?"),
    ),
    (
        re.compile(r"\b(?:used|worked\s+with|worked\s+on|hands-on\s+with)\s+(?:pyspark|apache\s+spark|spark)\b", re.I),
        ("Do you have experience with PySpark?", "Do you have experience with Apache Spark?"),
    ),
    (
        re.compile(r"\b(?:used|worked\s+with|worked\s+on|hands-on\s+with)\s+azure\s+data\s+lake\b", re.I),
        ("Do you have experience with Azure Data Lake Storage Gen2?",),
    ),
    (
        re.compile(r"\b(?:used|worked\s+with|worked\s+on|hands-on\s+with)\s+python\b", re.I),
        ("Do you have experience with Python?",),
    ),
    (
        re.compile(r"\b(?:used|worked\s+with|worked\s+on|hands-on\s+with)\s+sql\b", re.I),
        ("Do you have experience with SQL?",),
    ),
    (
        re.compile(r"\bexperience\s+(?:designing|building|developing|maintaining|implementing|creating)[^?]{0,40}\b(?:data\s+pipelines?|pipelines?|etl|elt)\b", re.I),
        ("Do you have experience with ETL/ELT pipelines?",),
    ),
    (
        # Current CTC / current pay must never resolve to the expected salary. Placed before the
        # generic `ctc` rule below, which maps to expected salary.
        re.compile(r"\b(?:current|present|existing|last\s+drawn|most\s+recent)\s+(?:annual\s+|fixed\s+)?(?:ctc|compensation|salary|pay)\b(?!\s*(?:expect\w*|desired|requirement\w*|range))\b|\bcurrent\s+ctc\b|\bctc\s+split\b", re.I),
        ("What is your current CTC?", "Current CTC", "Current Salary", "What is your current salary?"),
    ),
    (
        # "Years of hands-on <tech> production experience?" phrasings.
        re.compile(r"\byears?\b[^?]{0,60}\bexperience\b[^?]{0,30}\bdatabricks\b|\bdatabricks\b[^?]{0,40}\bexperience\b", re.I),
        ("Years of experience with Databricks", "Years of experience with Azure Databricks"),
    ),
    (
        re.compile(r"\byears?\b[^?]{0,60}\bexperience\b[^?]{0,30}\b(?:azure data factory|adf)\b|\b(?:azure data factory|adf)\b[^?]{0,40}\bexperience\b", re.I),
        ("Years of experience with Azure Data Factory",),
    ),
    (
        re.compile(r"\byears?\b[^?]{0,60}\bexperience\b[^?]{0,30}\bpyspark\b|\bpyspark\b[^?]{0,40}\bexperience\b", re.I),
        ("Years of experience with PySpark",),
    ),
    (
        re.compile(r"\byears?\b[^?]{0,60}\bexperience\b[^?]{0,30}\bpython\b|\bpython\b[^?]{0,40}\bexperience\b", re.I),
        ("Years of experience with Python",),
    ),
    (
        re.compile(r"\byears?\b[^?]{0,60}\bexperience\b[^?]{0,30}\bsql\b|\bsql\b[^?]{0,40}\bexperience\b", re.I),
        ("Years of experience with SQL",),
    ),
    (
        re.compile(r"\byears?\b[^?]{0,60}\bdata engineering\b[^?]{0,30}\bexperience\b|\bdata engineering\b[^?]{0,40}\bexperience\b", re.I),
        ("Years of experience in Data Engineering", "Relevant years of experience"),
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
        re.compile(r"\b(what % of travel|what percentage of travel|percent(?:age)? of travel|% of travel|travel percentage|travel requirement percentage|what level of travel|level of travel are you)\b", re.I),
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
        # Timezone availability questions ("willing to work US PT timezone mornings?") are
        # not answered with the home timezone string.
        re.compile(r"^(?!.*\b(?:willing|able|work|shift|hours?|morning|evening|night|pacific|pst|pdt|est|edt|am|pm)\b).*\b(?:time zone|timezone)\b", re.I),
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
        re.compile(r"\bprofessional(?:ly)? fluent in (?:spoken and written )?english\b|\bfluent in english\b", re.I),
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
        re.compile(r"\bcurrent legal address\b", re.I),
        ("Legal Address", "Address"),
    ),
    (
        re.compile(r"\bbound by any agreements?\b|\bnon[- ]?compete\b|\brestrictive covenant\b|\bnon[- ]?solicitation\b", re.I),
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
        re.compile(r"\b(how many years.*(?:experience|work|software|ai|ml|python|relevant)|number of years of experience|total years of (?:work )?experience|years of experience do you (?:have|possess)|years?\s+of\s+exp\b)\b", re.I),
        ("How many years of work experience do you have?",),
    ),
    (
        re.compile(r"\b(current country|what country|country of residence|country in which you (?:currently )?reside|citizenship)\b", re.I),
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
    # --- 2026-12-23 mass-apply coverage (canonical answers added to the bank) ---
    (
        # "Start date month/year/day" are structured date widgets for an experience or
        # education entry — never an availability question. Without this guard the
        # generic start-date rule answered them with the notice-period text, which no
        # month/year picker accepts (and would be a false statement in a free-text field).
        re.compile(r"\b(earliest (?:date )?(?:you )?(?:can )?(?:join|start|available)|date you can join|when can you join|available to join|start date(?!\s*(?:month|year|day)))\b", re.I),
        ("When can you start?", "What is the earliest date you can join us?"),
    ),
    (
        re.compile(r"\b(family member|family members|relatives?|relative of|related to anyone)\b.{0,80}\b(employ|work|work for)|family members? (?:are )?(?:currently )?employed|\bany relatives?\b", re.I),
        ("Are any of your family members currently employed by this company?",),
    ),
    (
        # Recruiting WhatsApp / SMS marketing opt-in: a communication preference, not a
        # privacy consent — answering Yes here would sign the candidate up for marketing
        # messages. Conservative default: No opt-in (never derived from "Data Consent").
        re.compile(r"\bopt[- ]?in\b.{0,60}\b(whatsapp|sms|text|messag\w+|recruit\w+|marketing|updates)\b|"
                   r"\b(whatsapp|sms|text message|text messages)\b.{0,40}\bopt[- ]?in\b|"
                   r"\breceive (?:whatsapp|sms|text|recruiting|marketing) messages\b", re.I),
        ("Recruiting WhatsApp/SMS opt-in",),
    ),
    (
        re.compile(r"\b(do you agree|i agree|data consent|application consent|i consent|consent to (?:be|the|receive|process|store)|authorize the company to text|permission to contact me via text|contact me via (?:text|sms)|text message regarding my interest|i confirm that all information|i certify that|information i have provided is true)\b", re.I),
        ("Data Consent",),
    ),
    (
        re.compile(r"\bhow did you (?:hear|notice|find|learn) about\b|\bhow did you hear of\b|\bhow did you (?:notice|find) (?:this|the) (?:job|position|role|opportunity)\b", re.I),
        ("How did you hear about us?",),
    ),
    (
        re.compile(r"\b(hourly expectation|hourly pay|hourly rate|expected hourly)\b", re.I),
        ("Expected Hourly Rate", "Expected hourly rate on W2?"),
    ),
    (
        re.compile(r"\b(desired pay|pay for this role|desired base salary|current annual ctc|annual ctc|total compensation expectations|compensation expectations|ctc)\b", re.I),
        ("What is your expected salary?", "Desired Salary"),
    ),
    (
        re.compile(r"\b(have|hold).{0,40}\bclearance\b|\b(top secret|top-secret|cbp clearance|security clearance)\b", re.I),
        ("Do you hold an active security clearance?", "Do you hold any security clearance?"),
    ),
    (
        re.compile(r"\bph d\b|\bphd\b|\bdoctorate\b|\bdoctoral\b", re.I),
        ("Do you have a PhD?",),
    ),
    (
        re.compile(r"\bdrug (?:screen|screening|test)\b", re.I),
        ("Are you willing to participate in pre-employment drug screening?",),
    ),
    (
        re.compile(r"\b(meet all the qualifications|meet all qualifications|meet the qualifications|qualifications in the position)\b", re.I),
        ("Do you meet all the qualifications for this role?",),
    ),
    (
        re.compile(r"\b(advertising agency experience|crm or dealership|dealership management|automotive dealership)\b", re.I),
        ("Do you have experience with CRM or dealership management systems?", "Do you have advertising agency experience?"),
    ),
    (
        re.compile(r"\b(contingent upon an in person meeting|in person meeting no later than the first day)\b", re.I),
        ("This role is contingent upon an in-person meeting no later than the first day of employment. The company will cover necessary travel costs per company policy.",),
    ),
    (
        re.compile(r"\bexcited to be in person|in person in new york city|5 days a week\b.{0,25}\b(office|in person)\b", re.I),
        ("Are you excited to be in-person in New York City 5 days a week?",),
    ),
    (
        re.compile(r"\b(what is it about .* made you apply|what made you apply|why are you applying|what about this role.*aligns|aligns with what you re looking for|what interests you about (?:working|this)|made you want to join|caught your attention|what attracted you|why do you want to join|why this role|why n8n|why (?:would|do) you (?:like|want) to (?:work|join)|what excites you about)", re.I),
        ("What interests you about working for this company?", "Why do you want to work here?"),
    ),
    (
        re.compile(r"\bcurrently employed by,? or have you previously been employed by\b|\bcurrent or former employee\b|\bpreviously been employed by\b|\bcurrently work(?:ing)? for\b|\bare you (?:a )?current\b.{0,90}\bemployee\b", re.I),
        ("Are you a current or former employee of this company?", "Have you ever worked for this company before?"),
    ),
    (
        re.compile(r"\bwhere are you currently working\b|\bwhere do you currently work\b", re.I),
        ("Where are you currently working?",),
    ),
    (
        re.compile(r"\bcurrent permanent address\b|\bpermanent address\b|\bcurrent address\b|\bmailing address\b", re.I),
        ("Address", "Mailing Address"),
    ),
    (
        re.compile(r"\blegal(?:ly)? (?:of )?age\b.{0,60}\btrue,? correct\b|\bdeclare that i am\b|\binformation provided about my citizenship\b", re.I),
        ("Data Consent",),
    ),
    (
        re.compile(r"\b(willing to meet the travel|travel expectations for this position|meet the travel expectations)\b", re.I),
        ("Are you willing to meet the travel expectations for this position?",),
    ),
    (
        re.compile(r"\bprovide previous employment details\b|\bif yes,? please provide.{0,40}details\b", re.I),
        ("If Yes, please provide previous employment details. Type N/A if not applicable.",),
    ),
    (
        re.compile(r"\b1 1 mentorship|mentorship model\b", re.I),
        ("Were you previously a part of our 1-1 mentorship model?",),
    ),
    (
        re.compile(r"\b(include 2 3 links|2 3 links to|hack the box|tryhackme|similar profile link)\b", re.I),
        ("Please include 2-3 links to published research, talks, demo videos, articles or other relevant work.", "Hack The Box, TryHackMe or other similar profile link"),
    ),
    (
        re.compile(r"\byears of experience do you have leading\b|\bleading enterprise applications\b", re.I),
        ("How many years of experience do you have leading Enterprise Applications or IT organizations?",),
    ),
    (
        re.compile(r"\b(are you legally allowed to work at the location|legally allowed to work at the location)\b", re.I),
        ("Are you legally allowed to work at the location you are applying for?",),
    ),
    (
        re.compile(r"\b(us state bar|state bar)\b", re.I),
        ("Are you a member of at least 1 US state bar?",),
    ),
    (
        re.compile(r"\b(legal authorization to work|legally authori[sz]ed to work|authori[sz]ation to work|authori[sz]ed to work|legal right to work|right to work|legally allowed to work)\b", re.I),
        ("Are you authorized to work in the US?", "Are you legally authorized to work in the United States?"),
    ),
    (
        re.compile(r"\b(can you code|can you program|do you code|programming in (?:python|java|javascript|typescript|go|sql))\b", re.I),
        ("Can you code in Python?",),
    ),
    (
        re.compile(r"\b(residing within the eu|reside in the eu|residing in the eu|residing in europe)\b", re.I),
        ("Are you currently residing within the EU?",),
    ),
    (
        re.compile(r"\b(chosen name|preferred name|name you go by)\b", re.I),
        ("Chosen Name",),
    ),
    (
        re.compile(r"\b(worked at .{0,60}(?:as an employee|as a contractor)|previously worked at|previously been employed by .{0,60}(?:employee|contractor))\b", re.I),
        ("Are you a current or former employee of this company?",),
    ),
    (
        re.compile(r"\b(most impressive thing (?:you have|you ve|you) done|most impressive (?:project|achievement)|proudest (?:project|achievement))\b", re.I),
        ("What is the most impressive thing you’ve done in your career?",),
    ),
    (
        re.compile(r"\b(preferred office location|preferred work location|office location preference|preferred location)\b", re.I),
        ("What is your preferred office location?",),
    ),
    (
        re.compile(r"\b(hands on (?:generative ai|genai|llm|large language model)|generative ai development and evaluation|genai development experience|hands on llm experience)\b", re.I),
        ("Do you have hands-on generative AI development experience?",),
    ),
    (
        re.compile(r"\b(available to work full time for \d+ weeks|full time for \d+ weeks in summer|summer 20\d\d internship|available.*for.*summer 20\d\d)\b", re.I),
        ("Are you available to work full-time for 12 weeks in Summer 2027?",),
    ),
    (
        re.compile(r"\b(procurement or contract award|contract award activities|procurement activities involving)\b", re.I),
        ("Have you been involved in procurement or contract award activities involving a government employee or official?",),
    ),
    (
        re.compile(r"\b(have you ever been affiliated with|affiliated with .* or .* inc|are you affiliated with)\b", re.I),
        ("Have you ever been affiliated with this company?",),
    ),
    (
        re.compile(r"\b(in what cities are you available to work|what cities are you available|available to work in (?:which|what) cities)\b", re.I),
        ("In what cities are you available to work?",),
    ),
    (
        re.compile(r"\b(legal resident of (?:the )?united states|are you a legal resident of (?:the )?us)\b", re.I),
        ("Are you a legal resident of the United States?",),
    ),
    (
        re.compile(r"\b(valid driver'?s licen[cs]e|driver'?s licen[cs]e)\b", re.I),
        ("Do you have a valid driver's license?",),
    ),
    (
        re.compile(r"\b(review,? test,? debug|ai generated code|maintain ai generated code)\b", re.I),
        ("Do you have experience reviewing, testing, debugging and maintaining AI-generated code?",),
    ),
    (
        # EEO self-identification (gender identity / race / veteran / disability): the only
        # candidate-safe default is the decline option — never a fabricated characteristic.
        re.compile(r"\b(racial or ethnic|ethnicity or race|gender identity|veteran status|disability status|self identify|race or ethnicity)\b", re.I),
        ("EEO self-identification (decline)",),
    ),
    (
        re.compile(r"^\s*(?:ethnicity|race)\s*$", re.I),
        ("Ethnicity",),
    ),
    (
        re.compile(r"\b(7b parameter|three candidate fine-tuned checkpoints|which one performs best in production|legacy model currently in production)\b", re.I),
        ("Model evaluation question",),
    ),
    (
        re.compile(r"\b(personal/familial relationships|personal or familial relationships|outside business activities|outside activities that you wish)\b", re.I),
        ("Robinhood relationships/outside activities",),
    ),
    (
        re.compile(r"\b(are you a currently .* employee|are you currently (?:an? )?employee of|are you a current employee of)\b", re.I),
        ("Are you a current employee of this company?",),
    ),
    (
        re.compile(r"\b(start date month|month you started|employment start month)\b", re.I),
        ("Start date month",),
    ),
    (
        re.compile(r"\b(end date month|month you ended|employment end month)\b", re.I),
        ("End date month",),
    ),
    (
        re.compile(r"\b(legal age to work|of legal age|at least 18 years|minimum age requirement)\b", re.I),
        ("Are you of legal age to work?",),
    ),
    (
        re.compile(r"\b(related to a current .* employee|name and relationship|being related to a current|specify name and relationship)\b", re.I),
        ("Related to a current employee (name and relationship)",),
    ),
    (
        re.compile(r"^\s*(?:what is your )?(?:sex|gender)\s*$", re.I),
        ("Sex",),
    ),
    (
        re.compile(r"\b(race or ethnicity|what is your race|racial or ethnic|race/ethnicity)\b", re.I),
        ("What is your race or ethnicity?",),
    ),
    (
        re.compile(r"\b(whatsapp messages|opt in to receive .*messages|opt-in to receive .*messages|receive whatsapp)\b", re.I),
        ("Do you opt-in to receive recruiting WhatsApp messages?",),
    ),
    (
        re.compile(r"\b(have you ever.{0,60}(?:working at|worked (?:at|for)|been employed|employed by)|have you been employed|otherwise engaged,? by|are you currently working at|currently working at .{0,60} or (?:are you )?(?:have you))\b", re.I),
        ("Have you ever worked for this company?",),
    ),
    (
        re.compile(r"\b(any deadlines we should be aware|deadlines? (?:we|you) should be aware|notice period deadline|upcoming deadlines|do you have any deadlines)\b", re.I),
        ("Do you have any deadlines we should be aware of?",),
    ),
    (
        re.compile(r"\b(citizen or legal permanent resident of cuba|export control laws|countries of which you are a citizen|citizen or legal permanent resident of (?:cuba|iran|north korea))\b", re.I),
        ("Are you a citizen or legal permanent resident of Cuba, Iran, North Korea, Syria or Ukraine (Crimea region)?",),
    ),
    (
        re.compile(r"\b(do you know anyone (?:currently )?at|know anyone currently at|do you know anyone at)\b", re.I),
        ("Do you know anyone currently at this company?",),
    ),
    (
        re.compile(r"\b(provide documentation reflecting|documentation reflecting the education|education and employment history listed|verify your education and employment)\b", re.I),
        ("If requested, would you be able to provide documentation reflecting the education and employment history listed on your resume?",),
    ),
    (
        re.compile(r"\b(flexibility to work from|pacific time in order to support|accommodate this schedule|7:00 am to 10:00 am pacific)\b", re.I),
        ("Are you able to accommodate this schedule?",),
    ),
    (
        re.compile(r"\b(family members? / relatives|relatives or personal relationships|personal relationships at .* or at any|family members or personal relationships)\b", re.I),
        ("Do you have any family members or personal relationships at this company?",),
    ),
    (
        re.compile(r"\b(open to working \d+ days onsite|days onsite in one of our|onsite in one of our central|one of our central offices)\b", re.I),
        ("Are you open to working onsite in one of our offices?",),
    ),
    (
        re.compile(r"\b(residency status in singapore)\b", re.I),
        ("Residency Status in Singapore",),
    ),
    (
        re.compile(r"\b(job authorization status in the us|work authorization status in the us|authorization status in the us)\b", re.I),
        ("US work authorization status",),
    ),
    (
        re.compile(r"\b(what time zone are you based in|time zone are you based)\b", re.I),
        ("What time zone are you based in?",),
    ),
    (
        re.compile(r"\b(which ai powered development tools|ai-powered development tools have you used|ai powered development tools have you used)\b", re.I),
        ("AI dev tools essay",),
    ),
    (
        re.compile(r"\b(which requests to address first|several technology-related requests|how would you determine which requests)\b", re.I),
        ("Request prioritization essay",),
    ),
    (
        re.compile(r"\b(ml training and evaluation pipeline|building ml training and evaluation)\b", re.I),
        ("ML training and evaluation pipeline essay",),
    ),
    (
        re.compile(r"\b(agree to privacy policy|privacy policy & terms of service|privacy policy and terms of service|acknowledge and consent to the (?:data )?privacy polic|consent to the (?:data )?privacy polic)\b", re.I),
        ("Do you agree to the privacy policy and terms of service?",),
    ),
    (
        re.compile(r"\b(years have you spent in roles focusing|enterprise apps,? business systems,? or automation)\b", re.I),
        ("How many years of experience do you have in enterprise apps, business systems, or automation?",),
    ),
    (
        re.compile(r"\b(complete your most recent degree|most recent degree|when did you,? or will you,? complete)\b", re.I),
        ("Most recent degree completion date",),
    ),
    (
        re.compile(r"\b(align with your compensation expectations|base salary for this role is|does this align with your compensation)\b", re.I),
        ("Does the base salary align with your compensation expectations?",),
    ),
    (
        re.compile(r"\b(travel regularly between|travel regularly between our|regularly between our .* locations)\b", re.I),
        ("Are you able to travel regularly between our office locations?",),
    ),
    (
        re.compile(r"\b(have you led a project|led a project,? and not simply|led a project and not)\b", re.I),
        ("Have you led a project, and not simply been a member of the team?",),
    ),
    (
        re.compile(r"\b(experience with healthcare or clinical|healthcare or clinical environments)\b", re.I),
        ("Healthcare or clinical experience",),
    ),
    (
        re.compile(r"\b(first generation professional|identify as a first generation|first-generation (?:college )?professional)\b", re.I),
        ("First-generation professional status",),
    ),
    (
        re.compile(r"\b(outside business activit|outside business interests|advisory,? consulting,? or board roles|outside employment,? board seats|conflict of interest with)\b", re.I),
        ("Outside business activities",),
    ),
    (
        re.compile(r"\b(microsoft copilot studio|power automate,? power platform|azure openai,? and azure ai search|power platform,? azure openai)\b", re.I),
        ("Microsoft Power Platform experience",),
    ),
    (
        re.compile(r"\b(where did you learn about|learn about .*\?|where did you first hear)\b", re.I),
        ("How did you hear about us?",),
    ),
    (
        re.compile(r"\b(do you have any publications|do you have publications|any publications\?)\b", re.I),
        ("Do you have publications?",),
    ),
    (
        re.compile(r"\b(url to past written publications|written publications that you|publications that you have created|links? to (?:your )?publications)\b", re.I),
        ("Publication links",),
    ),
    (
        re.compile(r"\b(type of employment visa sponsorship|visa sponsorship you require|what type of visa sponsorship)\b", re.I),
        ("Visa sponsorship type",),
    ),
    (
        re.compile(r"\b(clean driving record|valid driving record)\b", re.I),
        ("Do you have a clean driving record?",),
    ),
    (
        re.compile(r"\b(undergrad school|listed your undergrad|undergraduate school.*resume)\b", re.I),
        ("Have you listed your undergrad school(s) in your resume?",),
    ),
    (
        re.compile(r"\b(interview recording consent|consent to (?:record|recording).*interview|recording of (?:the |my )?interview|consent to (?:your )?(?:video )?interviews? being recorded)\b", re.I),
        ("Interview Recording Consent",),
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
    mirror_extension_path: str | None = None,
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


# Fuzzy match must never transfer a "Do you have experience with X?" answer to a different
# technology (X=java matched X=python at ratio 0.85 and answered Yes). The object phrase
# after these lead-ins must share at least one content token between question and key.
_FUZZY_OBJECT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bexperience\s+(?:with|in|using|of|on)\s+(.+)$"),
    re.compile(r"\b(?:proficiency|proficient|knowledge|familiar(?:ity)?|skilled|competency|expertise)\s+(?:with|in|of|using)\s+(.+)$"),
    re.compile(r"\b(?:have|has)\s+you\s+(?:ever\s+)?used\s+(.+)$"),
    re.compile(r"\bworked\s+with\s+(.+)$"),
)
_FUZZY_OBJECT_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "in", "on", "with", "to", "for", "any", "some",
    "this", "that", "your", "their", "production", "hands", "hand", "on", "using", "used",
}


def _fuzzy_object_tokens(norm_text: str) -> set[str]:
    """Content tokens naming the object of an experience/used question, or empty."""
    for pat in _FUZZY_OBJECT_PATTERNS:
        m = pat.search(norm_text or "")
        if m:
            obj = m.group(1)
            return {
                t for t in re.findall(r"[a-z0-9+#.]+", obj)
                if len(t) >= 2 and t not in _FUZZY_OBJECT_STOPWORDS
            }
    return set()


def _fuzzy_topic_ok(norm_q: str, norm_key: str) -> bool:
    """Reject fuzzy bank matches whose topic differs from the question's topic.

    SequenceMatcher scored "email address" ~ "Mailing Address" at 0.857 (above the 0.85
    threshold) and returned the location string for every Email Address input. A field
    that names a distinct topic (email, phone, LinkedIn, address, salary…) may only
    fuzzy-match a bank key that names the same topic.
    """
    q_obj = _fuzzy_object_tokens(norm_q)
    k_obj = _fuzzy_object_tokens(norm_key)
    if q_obj and k_obj and not (q_obj & k_obj):
        return False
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


def lookup(
    question: str,
    answers: dict[str, str],
    fuzzy_threshold: float = 0.85,
    *,
    profile: dict[str, Any] | None = None,
) -> str | None:
    """Return a non-empty answer by exact normalized match, fuzzy match (>0.85), intent fallback, or optional taxonomy lookup."""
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

    if profile is not None and fuzzy_threshold < 1.0:
        from core.knowledge.resolver import lookup_via_taxonomy

        return lookup_via_taxonomy(question, profile)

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
        from core.common.filelock import locked_path

        # Merge any curated answers written to disk by other runs while this pass was alive,
        # so a worker's end-of-pass save never clobbers manually added answer-bank entries.
        with locked_path(path):
            try:
                disk = load_answers(path)
            except Exception:
                disk = {}
            for k, v in disk.items():
                if str(v or "").strip():
                    answers[k] = v
                elif k not in answers:
                    answers[k] = v
            save_answers(answers, path=path)
    return True
