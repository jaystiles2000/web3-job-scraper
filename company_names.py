"""Company-name normalising shared by the job scraper and the Telegram sender.

Two names count as the same company when they are equal after:
  - lower-casing and dropping accents ("código" = "codigo")
  - dropping a leading "the"
  - dropping a web address ending (.xyz, .io, .com, .co, .net, .org, .ai,
    .app) when at least three letters are left, so "Alchemy.xyz" = "Alchemy"
    but "IO.net" stays "ionet"
  - dropping punctuation and spaces
  - dropping trailing words like Labs, Foundation, Protocol, Network,
    Finance, Inc, Ltd, LLC, Technologies

It is whole-name equality only, never "contains", so short names like
"Fast" or "Sky" can't match "Fastly" or "Skyscanner".
"""

import re
import unicodedata

COMPANY_SUFFIX_WORDS = {
    "labs", "lab", "foundation", "protocol", "network", "finance",
    "inc", "ltd", "llc", "limited", "technologies", "technology",
}

# Legal endings only. Used by exact_company_key, which keeps words like
# Labs and Foundation because they tell two companies apart
# ("Phoenix Labs" and "Phoenix" are different companies).
LEGAL_SUFFIX_WORDS = {"inc", "ltd", "llc", "limited"}

_DOMAIN_ENDING_RE = re.compile(r"\.(xyz|io|com|co|net|org|ai|app)$")


def _company_words(name: str, strip: set[str]) -> str:
    if not name:
        return ""
    s = unicodedata.normalize("NFKD", name.strip().lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    m = _DOMAIN_ENDING_RE.search(s)
    if m and len(re.sub(r"[^a-z0-9]", "", s[: m.start()])) >= 3:
        s = s[: m.start()]
    s = s.replace("&", " and ")
    words = re.sub(r"[^a-z0-9]+", " ", s).split()
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    while len(words) > 1 and words[-1] in strip:
        words.pop()
    return "".join(words)


def normalise_company(name: str) -> str:
    """Return the comparison key for a company name ("" for blank names)."""
    return _company_words(name, COMPANY_SUFFIX_WORDS)


def exact_company_key(name: str) -> str:
    """Like normalise_company, but only drops legal endings (Inc, Ltd, LLC,
    Limited). Words like Labs, Foundation and Protocol are kept."""
    return _company_words(name, LEGAL_SUFFIX_WORDS)
