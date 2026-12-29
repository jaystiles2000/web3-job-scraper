#!/usr/bin/env python3
"""
Web3 Job Board Daily Scraper — v3
===================================
- Global deduplication across all boards by normalised URL
- Extracts: title, company, location, salary, link
- Removes duplicate jobs that appear on multiple boards

Requirements:
    pip install requests beautifulsoup4 feedparser lxml
"""

import html
import json
import re
import sys
import time
import argparse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse, urlunparse, parse_qs, urlencode, urljoin

# Ensure UTF-8 output on Windows so emoji don't crash
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")
if sys.stderr.encoding and sys.stderr.encoding.lower() != "utf-8":
    sys.stderr.reconfigure(encoding="utf-8")

import requests
from bs4 import BeautifulSoup
import feedparser

SEEN_JOBS_FILE = Path(__file__).parent / "seen_jobs.json"
REQUEST_DELAY  = 1.5

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

def load_seen() -> dict:
    """
    Load the seen-jobs store. Returns a dict mapping job-id → first-seen
    ISO date string.

    Tolerates the legacy list-of-strings format produced by older runs:
    if we encounter one, we migrate it in-memory to the dict shape with
    every existing entry stamped as "first seen long ago" so they keep
    deduping correctly.
    """
    if not SEEN_JOBS_FILE.exists():
        return {}
    try:
        with open(SEEN_JOBS_FILE) as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}
    if isinstance(data, list):
        # Legacy format — migrate. Stamp everything as far-in-the-past
        # so any future recency filtering treats them as old.
        return {str(jid): "1970-01-01" for jid in data}
    if isinstance(data, dict):
        return {str(k): str(v) for k, v in data.items()}
    return {}


def save_seen(seen: dict):
    """
    Persist the seen-jobs dict. Sorted keys for stable git diffs so the
    Actions workflow commit is reviewable.
    """
    with open(SEEN_JOBS_FILE, "w") as f:
        json.dump(dict(sorted(seen.items())), f, indent=2)
        f.write("\n")


def bootstrap_seen_from_digest(seen: dict, digest_path: Path | None = None) -> int:
    """
    One-time seeder: if seen is empty (e.g. fresh deploy with no
    committed seen_jobs.json yet) AND a previous jobs_digest.txt is on
    disk, parse the jobs out of it and pre-populate seen so the next run
    doesn't treat every still-listed job as new.

    Returns the number of entries added.
    """
    digest_path = digest_path or Path(__file__).parent / "jobs_digest.txt"
    if seen or not digest_path.exists():
        return 0
    try:
        text = digest_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return 0
    added = 0
    today_iso = datetime.now().strftime("%Y-%m-%d")
    # The digest blocks are separated by blank lines. Each job block
    # contains a <b>title</b> first line, then optional 🏢/💰/📍/🔗 lines.
    for block in re.split(r"\r?\n\s*\r?\n", text):
        lines = [l.strip() for l in block.splitlines() if l.strip()]
        if not lines:
            continue
        # Pull title (strip HTML tags and any leading emoji)
        title_raw = lines[0]
        title = re.sub(r"<[^>]+>", "", title_raw).strip()
        # Skip header rows like "🆕 Web3 Jobs — 11 May 2026 10:53"
        if re.search(r"web3 jobs|big co jobs|new jobs", title, re.I):
            continue
        company = ""
        url = ""
        for ln in lines[1:]:
            ln_clean = re.sub(r"<[^>]+>", "", ln)
            if ln_clean.startswith("🏢"):
                company = ln_clean.replace("🏢", "").strip()
            elif ln_clean.startswith("🔗"):
                m = re.search(r"https?://\S+", ln_clean)
                if m:
                    url = m.group(0)
        if not title and not company:
            continue
        norm = normalise_url(url) if url else ""
        jid = make_seen_id(title, company, norm)
        if jid not in seen:
            seen[jid] = today_iso
            added += 1
    return added

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get(url: str, timeout=15):
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        r.raise_for_status()
        return r
    except Exception as e:
        print(f"  [WARN] {url}: {e}", file=sys.stderr)
        return None


# Cache validation results within a single run so we don't HEAD the same
# URL more than once if the same job appears on multiple boards.
_URL_VALIDATION_CACHE: dict[str, bool] = {}


def url_is_alive(url: str, timeout: int = 8) -> bool:
    """HEAD-probe (with GET fallback) to check that a job URL actually
    resolves before we ship it to Telegram. Aggregator boards like Getro
    sometimes serve URLs for jobs that have already been removed from
    that specific portfolio view (the same job lives on the canonical
    board but the cross-listed copy 404s when clicked).

    Treats anything in 2xx/3xx as alive. Counts 4xx (especially 404, 410)
    as dead. Network failure → treat as alive (don't punish transient
    blips that aren't really about the URL).
    """
    if not url:
        return False
    if url in _URL_VALIDATION_CACHE:
        return _URL_VALIDATION_CACHE[url]
    alive = True
    try:
        r = requests.head(url, headers=HEADERS, timeout=timeout, allow_redirects=True)
        # Some servers don't support HEAD (return 405 / 400) — fall back to GET.
        if r.status_code in (400, 403, 405, 501):
            r = requests.get(url, headers=HEADERS, timeout=timeout, allow_redirects=True, stream=True)
            r.close()
        if 400 <= r.status_code < 500:
            alive = False
    except requests.RequestException:
        alive = True  # transient — give it the benefit of the doubt
    _URL_VALIDATION_CACHE[url] = alive
    return alive


def soup(r) -> BeautifulSoup:
    return BeautifulSoup(r.text, "lxml")

def clean(t: str) -> str:
    t = t.strip()
    t = re.sub(r"Read more about.*", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"\s+", " ", t)
    return t

def clean_company(name: str) -> str:
    """Clean up company names extracted from URLs."""
    import urllib.parse
    name = urllib.parse.unquote(name)
    name = re.sub(r"[-_]", " ", name)
    # Strip trailing " 2" or " 2 <uuid>" suffixes Getro adds
    name = re.sub(r"\s+2\s+[0-9a-f\s]{8,}$", "", name, flags=re.IGNORECASE)
    name = re.sub(r"\s+2$", "", name.strip())
    # Strip hex UUID fragments
    name = re.sub(r"\b[0-9a-f]{4,}\b", "", name, flags=re.IGNORECASE)
    # Strip long greenhouse board slugs like "m0dbathenextthingltd"
    if len(name.replace(" ", "")) > 20 and " " not in name.strip():
        return ""
    name = re.sub(r"\s+", " ", name).strip()
    # Title case preserving acronyms
    acronyms = {"AI", "HQ", "CEO", "CTO", "CFO", "BD", "VC", "UK", "US",
                "UAE", "KYC", "AML", "DeFi", "NFT", "DAO", "ZK", "DEX",
                "RWA", "SDK", "API", "SVM", "EVM", "GTM", "SDR"}
    words = []
    for w in name.split():
        if w.upper() in acronyms:
            words.append(w.upper())
        else:
            words.append(w.capitalize())
    return " ".join(words).strip()

def clean_location(loc: str) -> str:
    """Only return location if it looks like a real place."""
    if not loc:
        return ""
    loc = loc.strip().title()

    # Direct fixes for truncated/mangled locations
    loc_fixes = {
        "Kong": "Hong Kong", "Kong Sar": "Hong Kong",
        "Hong Kong Sar": "Hong Kong", "York": "New York",
        "States": "United States", "Kingdom": "United Kingdom",
        "Xico": "Mexico", "Paulo": "Sao Paulo",
        "Francisco": "San Francisco", "America": "Latin America",
        "Uae": "UAE", "Uae Dubai": "Dubai",
    }
    if loc in loc_fixes:
        return loc_fixes[loc]

    # Accepted real locations
    valid_locations = {
        "Remote", "Worldwide", "Global", "United States", "United Kingdom",
        "New York", "San Francisco", "London", "Singapore", "Dubai",
        "Hong Kong", "Berlin", "Amsterdam", "Zurich", "Geneva",
        "Lisbon", "Madrid", "Paris", "Tokyo", "Seoul", "Sydney",
        "Toronto", "Vancouver", "Austin", "Miami", "Los Angeles",
        "Chicago", "Boston", "Seattle", "Denver", "Atlanta",
        "Latin America", "Europe", "Asia", "EMEA", "APAC", "LATAM",
        "Remote US", "Remote UK", "Remote Europe", "Remote Global",
        "Malta", "Portugal", "Spain", "Brazil", "India", "Poland",
        "Germany", "Netherlands", "France", "Italy", "Canada",
        "Australia", "Japan", "South Korea", "UAE", "Sao Paulo",
        "Mexico", "Argentina", "Colombia", "Nigeria", "Kenya",
        "New York NY", "Jersey City NJ", "Houston TX",
    }

    # Check exact match
    if loc in valid_locations:
        return loc

    # Check if it starts with a valid location
    for valid in valid_locations:
        if loc.startswith(valid):
            return valid

    # If 2 words or less and looks like a place (not a job title word)
    words = loc.split()
    job_words = {
        "engineer", "manager", "developer", "analyst", "lead", "director",
        "specialist", "consultant", "associate", "coordinator", "executive",
        "officer", "architect", "designer", "researcher", "scientist",
        "trader", "programmer", "founder", "head", "chief", "senior",
        "junior", "staff", "principal", "defi", "blockchain", "crypto",
        "remote", "acquisition", "content", "product", "platform",
        "attribution", "strategy", "partnerships", "management",
    }
    if len(words) <= 2 and not any(w.lower() in job_words for w in words):
        if len(loc) >= 3:
            return loc

    return ""

def normalise_url(url: str) -> str:
    """
    Strip tracking params and anchors so the same job linked from
    multiple boards deduplicates correctly.
    """
    try:
        p = urlparse(url)
        # Normalise LinkedIn regional subdomains to linkedin.com
        netloc = p.netloc
        if "linkedin.com" in netloc:
            netloc = "www.linkedin.com"
        # Strip all tracking/referral query params
        qs = parse_qs(p.query, keep_blank_values=True)
        clean_qs = {k: v for k, v in qs.items()
                    if not k.startswith("utm_")
                    and k not in ("gh_src", "lever-source[]", "gh_jid",
                                  "utm_medium", "utm_campaign", "utm_content",
                                  "gh_src", "trk", "src")}
        clean_query = urlencode(clean_qs, doseq=True)
        # Always strip fragment/anchor (e.g. #content from Getro boards)
        cleaned = urlunparse((p.scheme, netloc, p.path, p.params, clean_query, ""))
        return cleaned.lower().rstrip("/")
    except Exception:
        return url.lower().rstrip("/")


def clean_display_url(url: str) -> str:
    """Strip fragment, tracking params and utm from display URLs."""
    # Strip #anchor (e.g. #content from Getro)
    url = url.split("#")[0]
    # Strip utm params
    if "utm_" in url or "?gh_src" in url:
        try:
            p = urlparse(url)
            qs = parse_qs(p.query, keep_blank_values=True)
            clean_qs = {k: v for k, v in qs.items()
                        if not k.startswith("utm_")
                        and k not in ("gh_src", "trk", "src")}
            clean_query = urlencode(clean_qs, doseq=True)
            url = urlunparse((p.scheme, p.netloc, p.path, p.params, clean_query, ""))
        except Exception:
            pass
    return url.rstrip("/")

def make_seen_id(title: str, company: str, norm_url: str) -> str:
    """Dedup key: same title + same company = same job, even across boards."""
    t = re.sub(r"[^a-z0-9]", "", title.lower())[:60]
    c = re.sub(r"[^a-z0-9]", "", company.lower())[:30]
    if t and c:
        return f"job::{t}::{c}"
    if norm_url and len(norm_url) > 20:
        return f"url::{norm_url}"
    return f"title::{t}"


# ---------------------------------------------------------------------------
# Non-web3 company blocklist
# ---------------------------------------------------------------------------

BLOCKED_COMPANIES = {
    # HR/payroll/banking - not web3
    "deel", "loft", "earnin", "mercury", "cross river", "runway",
    "valon", "wingspan", "carta", "addi", "sentilink", "current",
    "branch international", "veem", "taxbit", "clutch", "yuno",
    "ng cash", "coinswitch kuber",
    # HR/recruiting software
    "ashby",
    # Non-crypto companies that appear via portfolio boards
    "ftmo", "discord", "inworld ai", "tellus", "hadrian",
    "indeed",    # job board itself appearing as a company
    "world",     # Worldcoin slug "world-2" resolves to just "World"
    # Big tech with no web3 angle
    "audible", "amazon web services", "amazon",
    # Data center / mining infrastructure (not web3 jobs)
    "crusoe", "genesis digital assets",
    # Non-web3 that keep slipping through
    "audible inc", "audible", "amazon", "amazon web services",
    "delta exchange",  # Indian crypto exchange, not web3 native
    "employinc", "employ inc",
    "fullcircl", "ncino",  # Non-crypto from general VC portfolios
    "zscaler",  # Enterprise security, not web3
    # --- Additions May 2026 — companies that snuck in because the role
    # was located in "Solana Beach, CA" (a real California town with no
    # relation to the blockchain). Pure retail/hospitality/etc — block
    # them at source so the "solana" substring match doesn't snag them.
    "staples", "remington hospitality", "marriott", "courtyard by marriott",
    # Fidelity's general engineering org occasionally posts Rust roles
    # that aren't crypto-related. Fidelity Digital Assets is the crypto
    # arm — that one comes through under "Fidelity Digital Assets" so
    # blocking the parent here doesn't lose anything Jay would chase.
    "fidelity investments", "fidelity",
    # --- Additions Jun 2026 — "Solana" the venue / mall / retirement
    # home, not the blockchain. Each surfaced as a noisy LinkedIn hit.
    "koelsch communities",          # "Solana at The Park" — retirement home
    "abercrombie & fitch co.",      # "Shoppes at Solana, Hollister" — mall
    "abercrombie & fitch",
    "greystar",                     # "Solana Lakewood" — apartment complex
}

# Title-fragment patterns that indicate the role has nothing to do with
# the Solana blockchain even when the title mentions "Solana" (because
# "Solana" is a venue name in the role). Any title containing one of
# these phrases is dropped before the company-level filter even runs.
JUNK_TITLE_PATTERNS = (
    "active living coordinator",
    "brand representative",
    "service technician",
    "leasing agent",
    "leasing consultant",
    "concierge",
    "front desk",
    "barista",
    "host/hostess",
    "groundskeeper",
    "housekeeper",
    "maintenance technician",
    "assistant property manager",
    "property manager",
    "sales associate",
    "store manager",
    "lifeguard",
    "bartender",
    # Non-crypto financial / lending roles that surface at similarly-
    # named companies (wrong Switchboard, wrong Bullet, etc.).
    "mortgage lender",
    "loan officer",
    "mortgage broker",
    # NB intentionally NOT blocking "community manager" or "server" —
    # both terms are heavily used by web3 / infrastructure projects.
)

# When "Solana" appears as part of a venue / mall / apartment name the
# surrounding phrase usually has a tell-tale shape. These regex hits
# scream "this is a place, not the blockchain" — drop even if the rest
# of the role looks plausible.
SOLANA_AS_PLACE_PATTERNS = (
    re.compile(r"\bat\s+the\s+(shoppes?|shops?|plaza|mall)\s+(at|of)\s+solana\b", re.I),
    re.compile(r"\bsolana\s+(beach|lakewood|park|crossing|place|ranch|heights|village|estates|apartments|gardens)\b", re.I),
    re.compile(r"\bshoppes?\s+at\s+solana\b", re.I),
    re.compile(r"\bsolana\s+at\s+the\s+park\b", re.I),
)


BLOCKED_URL_FRAGMENTS = {
    "loft.teamtailor.com",
    "branchinternational.applytojob.com",
    "veem.applytojob.com",
    "people-job-posts.vercel.app",
    "crossriver.com",
    "current.com/careers",
    "wellfound.com",
    "indeed.com/viewjob",      # Indeed job links via Multicoin board
    "careers.employinc.com",   # Non-web3 HR company
    "hire.withgoogle.com",     # Google hiring nav link
}

# Company name fixes — map messy extracted names to clean versions
COMPANY_NAME_FIXES = {
    "chainalysis careers": "Chainalysis",
    "chainalysis-careers": "Chainalysis",
    "mesh 3": "Mesh",
    "breeze 2": "Breeze",
    "3box labs 2": "3Box Labs",
    "douro labs 2": "Douro Labs",
    "kast 2": "Kast",
    "anza 2": "Anza",
    "range 2": "Range",
    "crossmint 2": "Crossmint",
    "1inch 2": "1inch",
    "1inch network": "1inch",
    "openzeppelin 2": "OpenZeppelin",
    "layerzero 2": "LayerZero",
    "layerzerolabs": "LayerZero Labs",
    "binance 2": "Binance",
    "keyrock 2": "Keyrock",
    "whitebit 2": "WhiteBIT",
    "op labs": "OP Labs",
    "oplabs": "OP Labs",
    "nomic.foundation": "Nomic Foundation",
    "lido.fi": "Lido",
    "monad.foundation": "Monad Foundation",
    "tools for humanity": "Tools for Humanity",
    "streamingfast": "StreamingFast",
    "mystenlabs": "Mysten Labs",
    "aptoslabs": "Aptos Labs",
    "avalabs": "Ava Labs",
    "skymavis": "Sky Mavis",
    "bcbgroup": "BCB Group",
    "tryjeeves": "Jeeves",
    "talos trading": "Talos",
    "talos-trading": "Talos",
    "cruxclimate": "Crux Climate",
    "opensea": "OpenSea",
    "eigen labs": "EigenLayer",
    "kraken bitcoin": "Kraken",          # ClawJobs' name for Kraken
    "m0dbathenextthingltd": "M^0 Labs",
    "blackbird labs inc": "Blackbird",
    "blackbird-labs-inc": "Blackbird",
    "tools for humanity": "Tools for Humanity",
    "ondo-finance": "Ondo Finance",
    "ondo finance": "Ondo Finance",
    "wintermute trading": "Wintermute",
    "layerzerolabs": "LayerZero Labs",
    "offchain labs": "Offchain Labs",
}

def apply_company_fixes(name: str) -> str:
    """Apply known company name fixes."""
    if not name:
        return name
    fixed = COMPANY_NAME_FIXES.get(name.lower().strip())
    return fixed if fixed else name

# Junk job titles to always skip regardless of source
JUNK_JOB_TITLES = {
    "don't see any role for you? be the wild card",
    "don t see any role for you be the wild card",
    "general application",
    "general applications",
    "join our community",
    "web3 recruiter (full-time/part-time/intern)",
    "no open positions",
    "see all jobs",
    "view all jobs",
}

# =============================================================================
# NEW MODEL (Jul 2026) - allowlist first, strict topical gate second.
#
# The old model was "block bad stuff, everything else passes" — which worked
# for pure crypto sources but LinkedIn kept slipping through generic Rust
# roles at defense / automotive / outsourcing shops.
#
# The new model has three gates, checked in order:
#   1. HARD BLOCK: junk titles, place-name titles, blocked companies,
#      Rust-farm outsourcing shops, banned URL fragments -> return False.
#   2. PURE CRYPTO SOURCES: crypto-only job boards -> return True.
#   3. ALLOWLIST GATE: company is in SOLANA_ECOSYSTEM_COMPANIES ->
#      True for ANY role (People Ops, Marketing, Compliance, etc.).
#      This is the biggest lever — any role at Render Network, Zeta,
#      Phantom, Moonshot, etc. is fair game since they're Solana-native.
#   4. TOPICAL GATE: title or URL mentions a crypto signal keyword
#      (blockchain, solana, anchor, defi, web3, dApp, SVM, MEV,
#      validator, wallet, stablecoin, tokenomics, etc.) -> True.
#   5. Everything else -> False (stricter default).
# =============================================================================

# Solana-ecosystem companies. Any role at these passes without needing a
# crypto keyword in the title. Populated from jobs.solana.com and the
# ecosystem list Jay curated. Case-insensitive substring match against
# the company field — so "Render" catches "Render Network", "Render Labs"
# etc. Keep entries as short as safe.
SOLANA_ECOSYSTEM_COMPANIES = {
    # Core protocol / infra
    "solana foundation", "solana labs", "anza", "jito labs", "jito foundation",
    "helius", "syndica", "triton one", "quicknode",
    # Wallets
    "phantom", "solflare", "backpack",
    # DeFi / DEXs
    "jupiter", "raydium", "orca", "drift protocol", "drift labs",
    "marginfi", "margin.fi", "kamino", "sanctum", "marinade",
    "meteora", "lifinity", "solend", "cega", "exponent", "flash.trade",
    "hedgehog markets", "step finance", "ranger finance", "reflect",
    "loopscale", "bridgesplit", "defituna", "cropper finance",
    "keel", "hylo", "perena", "veda", "streamflow",
    # Perps / trading infra
    "zeta markets", "01 exchange", "ellipsis labs", "phoenix",
    "bullet", "bulk labs", "bulk trade", "deriverse", "joyride labs",
    "hive labs",
    # NFT / gaming / consumer
    "magic eden", "tensor", "metaplex", "moonshot", "pump.fun",
    "baton corporation", "star atlas", "aurory", "genopets",
    "nyan heroes", "the seeds labs", "chillchat games", "chain crisis",
    "earth from another sun",
    # AI / DePIN / infra
    "render network", "render foundation", "hivemapper", "nosana",
    "nous research", "kuzco", "mawari", "raad", "pipe network",
    "sendai",
    # Payments / stablecoins / RWA
    "helio", "coinflow", "crossmint", "sphere", "kast", "easy labs",
    "espresso cash", "huma", "fin", "sempo", "rain", "zynta",
    "m0", "metawealth", "ondo finance", "ctrl alt",
    # Security / dev tools
    "sec3", "range", "almanax", "asymmetric research", "codigo",
    "runtime verification", "darklake labs", "invariant",
    # LSTs / restaking / oracles
    "kyros", "pyth network", "douro labs", "switchboard",
    # L2 / SVM / networking
    "solayer", "soon", "magicblock", "termina", "nitro labs",
    "sonic svm", "mirror world", "rome protocol",
    # DAOs / governance / social
    "squads", "metadao", "monkedao", "nation", "primitives",
    "dialect", "solana id", "bonfida", "sns",
    # Community / accelerators / research
    "colosseum", "superteam", "blockworks",
    # Compliance / RegTech in crypto
    "fireblocks", "anchorage digital", "fidelity digital assets",
    # Market makers with crypto mandate
    "wintermute", "ergonia",
    # Wormhole family
    "wormhole", "wormhole foundation", "wormhole labs",
    # Cross-chain infra
    "li.fi", "cow dao", "credix", "wasabi",
    # Analytics / data
    "flipside", "artemis", "vybe network", "solanafm",
    # Wrapped / DePIN misc
    "trustless engineering", "hedgehog markets",
    # Newer additions
    "trojan trading",
}

# Rust-heavy crypto companies that are NOT Solana-native. Added so
# is_web3_relevant() admits roles like "Senior Backend Engineer at
# Flashbots" (title has no crypto word, LinkedIn URL has none either
# → previously dropped). Hugo's digest depends on this allowlist to
# catch generic-title Rust roles across the whole crypto space.
RUST_CRYPTO_COMPANIES = {
    # Core Ethereum Rust clients + tooling
    "flashbots", "paradigm", "paradigm.xyz", "paradigmxyz",
    "lambda class", "lambdaclass",
    "sigma prime", "lighthouse",
    "nethermind",
    # ZK Rust shops
    "succinct", "succinct labs",
    "risc zero", "riscv zero", "risczero",
    "polygon zero",
    "scroll", "scroll foundation",
    "linea", "consensys",
    "matter labs", "zksync", "zksync era",
    "starkware", "starknet foundation",
    "aleo", "aleo network",
    # Rust L1s / L2s / infra
    "fuel labs", "fuel",
    "near", "near foundation", "pagoda", "near one",
    "parity", "parity technologies", "polkadot",
    "web3 foundation",
    "dusk", "dusk network",
    "namada", "heliax", "anoma", "anoma foundation",
    "chainflip", "chainflip labs",
    "autonomys", "subspace network",
    "secret network",
    "gear", "vara network", "gear foundation",
    "fluence", "fluence labs",
    "nervos", "nervos foundation", "ckb",
    "casper", "casper association",
    "holochain",
    "mina", "mina foundation", "o(1) labs",
    "iota", "iota foundation",
    "dfinity", "internet computer",
    "taiko",
    "celestia", "celestia labs",
    "monad", "monad foundation", "monad labs",
    # Bitcoin Rust ecosystem
    "nomic", "nomic foundation",
    "blockstream",
    "foundation devices",
    "alpen", "alpen labs",
    "botanix", "botanix labs",
    "spiral", "lightning labs",
    "fedimint",
    "darkfi",
    # Privacy
    "nym", "nym technologies",
    "oasis", "oasis foundation",
    "zcash", "electric coin", "electric coin co",
    # Exchanges / institutions with real Rust hiring
    "kraken", "payward",
    "coinbase",
    "stellar", "stellar development foundation",
    "jump trading", "jump crypto",
    # Other known Rust-heavy crypto
    "cow dao", "cow protocol", "cow swap",
    "op labs", "optimism",
    "arbitrum", "offchain labs",
    "mysten", "mysten labs",
    "aptos", "aptos labs",
    "polymesh",
    "concordium",
    "fluent",
    "logos", "logos network",
    "waku",
    "spire labs",
    "irrefutable labs",
    "analog",
    # Digital-assets institutions that Jay called out
    "anchorage", "anchorage digital",
    "fireblocks",
    "fidelity digital assets",
    "chainalysis",
    "elliptic",
}

# Words that when present in the JOB TITLE (or URL slug) strongly
# indicate the role is crypto/blockchain-related. Keep tight — must
# be signals that never (or rarely) mean anything else.
CRYPTO_SIGNAL_KEYWORDS = (
    "solana", "anchor", "blockchain", "web3", "defi", "cefi",
    "crypto", "cryptocurrency", "cryptography",
    "dapp", "d-app",
    "svm", "evm",
    "validator", "validators", "staking",
    "mev",
    "wallet", "custody",
    "stablecoin", "stablecoins",
    "smart contract", "smart contracts",
    "onchain", "on-chain",
    "l2", "layer 2", "layer-2",
    "rollup", "rollups",
    "zk ", "zero knowledge", "zero-knowledge",
    "zksnark", "zk-snark", "snark",
    "erc20", "erc-20", "erc721", "erc-721", "spl token",
    "nft", "nfts",
    "solidity", "vyper", "cairo",
    "tokenomics",
    "consensus",
    "ethereum", "polygon", "arbitrum", "optimism", "avalanche",
    "cosmos", "polkadot", "sui", "aptos", "near protocol",
    "bitcoin",
)

# Companies that RELIABLY post Rust roles that are NOT crypto — hard
# block them so LinkedIn's "keywords=rust" search stops polluting.
# Add liberally: cost of a false negative (missing a genuinely crypto
# job from BairesDev) is much lower than the noise cost.
NON_CRYPTO_RUST_COMPANIES = {
    # Outsourcing agencies / body shops
    "bairesdev", "strativ group", "amtex systems inc", "amtex systems",
    # Defense / hardware
    "anduril industries", "anduril",
    # Automotive
    "gentherm",
    # AI chips
    "matx",
    # Enterprise SaaS
    "progress software", "genius sports",
    # Fixed-income tradfi
    "openyield",
    # Not crypto
    "travoom",
    # Big generic tech (already partially blocked, but Rust roles slip)
    "amazon", "amazon web services", "aws",
    "google", "microsoft", "meta", "apple",
    # NB: not blocking "switchboard" — the Solana oracle IS on the
    # allowlist. Wrong-Switchboard mortgage roles are handled by the
    # "mortgage lender" title pattern instead.
}

# Pure crypto job boards — end-to-end trusted, no title-signal check
# needed. Defined here so is_web3_relevant can consult it during
# both the hard-block sweep and the admit gate.
PURE_CRYPTO_SOURCES = {
    "EthereumJobBoard", "BitcoinerJobs", "TalentWeb3",
    "DeFi.jobs", "CryptoJobsList", "CryptocurrencyJobs",
    "MyWeb3Jobs", "BlockchainHeadhunter", "BitcoinJobs",
    "SolanaJobs",           # jobs.solana.com — Solana Foundation board
    "Web3.career",          # web3.career — pure crypto agg
    "HashtagWeb3",          # hashtag.web3 aggregator
    "ClawJobs",             # clawjobs.cc/crypto, where defi-jobs.xyz now leads (Dec 2026)
}

def is_web3_relevant(job: dict) -> bool:
    """Filter out obvious non-web3 jobs from aggregator boards.

    New model (Jul 2026): allowlist + topical gate. See module doc above."""
    title_raw = job.get("title", "")
    title = title_raw.lower().strip()
    company = job.get("company", "").lower().strip()
    url = job.get("url", "").lower()
    source = job.get("source", "")

    # -------- HARD BLOCKS (nothing survives these) -----------------
    if title in JUNK_JOB_TITLES:
        return False
    if any(p in title for p in JUNK_TITLE_PATTERNS):
        return False
    if any(pat.search(title_raw) for pat in SOLANA_AS_PLACE_PATTERNS):
        return False
    if any(b in company for b in BLOCKED_COMPANIES):
        return False
    if any(f in url for f in BLOCKED_URL_FRAGMENTS):
        return False

    # Non-crypto Rust farms — LinkedIn-only. Pure crypto sources are
    # already trusted and shouldn't be gated by this. Switchboard is
    # the only overlap; deal with it below.
    if source not in PURE_CRYPTO_SOURCES:
        if any(b in company for b in NON_CRYPTO_RUST_COMPANIES):
            return False

    # -------- ADMIT GATES (any pass = keep) ------------------------
    # 1. Pure crypto sources trusted end-to-end.
    if source in PURE_CRYPTO_SOURCES:
        return True

    # 2. Company is on the Solana-ecosystem allowlist — ANY role type
    #    is relevant (People Ops, Marketing, Compliance, engineering,
    #    etc.). This is what lets Render Network / Zeta / Phantom
    #    non-eng roles land.
    if any(a in company for a in SOLANA_ECOSYSTEM_COMPANIES):
        return True

    # 2b. Company is on the Rust-crypto allowlist (non-Solana) — same
    #     logic as Solana ecosystem but for Flashbots / Paradigm /
    #     Succinct / Fuel / NEAR / Parity / Kraken / Stellar etc.
    #     Lets "Senior Backend Engineer at Flashbots" land in Hugo's
    #     digest even when title has no crypto word.
    if any(a in company for a in RUST_CRYPTO_COMPANIES):
        return True

    # 3. Title contains a crypto signal — the job is crypto-adjacent
    #    regardless of company. Handles "Blockchain Security Engineer
    #    at Jobgether", "Software Engineer - Solana at Builtin", etc.
    if any(kw in title for kw in CRYPTO_SIGNAL_KEYWORDS):
        return True

    # 4. URL slug contains a crypto signal (catches web3.career and
    #    similar where the company field is missing but the URL says
    #    "/rust-engineer-bullet/" — bullet is a Solana infra company).
    if any(kw in url for kw in CRYPTO_SIGNAL_KEYWORDS):
        return True

    # -------- DEFAULT: DROP --------------------------------------
    # Anything not admitted by a gate is dropped. This is the big
    # behavioural change vs. the old model — LinkedIn results without
    # a crypto signal in the title no longer get through.
    return False

def loc_from_url(url: str) -> str:
    """CryptoJobsList embeds location in URL: /jobs/title-CITY-COUNTRY-at-company"""
    # Pattern: everything between last run of location words and -at-company
    m = re.search(r"/jobs/[^/]+-at-[^/]+$", url)
    if not m:
        return ""
    # Strip the -at-company suffix, then strip the job title prefix
    # URL format: job-title-words-LOCATION-WORDS-at-company
    slug = re.sub(r"-at-[^/]+$", "", url.split("/jobs/")[-1])
    # Known location keywords to look for at the end of the slug
    loc_patterns = [
        r"(remote)$",
        r"(worldwide)$",
        r"(global)$",
        r"([a-z]+-remote)$",
        r"(united-states)$",
        r"(united-kingdom)$",
        r"(hong-kong)$",
        r"([a-z]+-[a-z]+)$",   # two-word location like "new-york" or "latin-america"
        r"([a-z]+)$",           # single word location
    ]
    for pat in loc_patterns:
        lm = re.search(pat, slug)
        if lm:
            raw = lm.group(1).replace("-", " ").title()
            return clean_location(raw)
    return ""

JUNK_TITLES = {
    "post job", "post a job", "find a job", "find jobs", "all jobs",
    "companies", "sign up", "login", "log in", "for candidates",
    "for companies", "read more", "engineering", "design", "marketing",
    "sales", "operations", "non tech", "metaverse", "crypto", "gaming",
    "blockchain", "customer support", "entry level", "finance", "legal",
    "research", "devops", "rust", "java", "golang", "moderator",
}

BAD_URL_PATTERNS = [
    r"/jobs$", r"/jobs/$",
    r"/jobs/design$", r"/jobs/engineering$", r"/jobs/marketing$",
    r"/jobs/sales$", r"/jobs/crypto$", r"/jobs/gaming$",
    r"/jobs/\w+-jobs$",
    r"company/jobs/create",
    r"/post$", r"/post-job",
    r"t\.me/", r"linkedin\.com/company/",
    r"twitter\.com", r"x\.com/hashtag",
    r"instagram\.com", r"facebook\.com",
]

def is_real_job(title: str, url: str) -> bool:
    if not title or len(title) < 5:
        return False
    if title.lower().strip() in JUNK_TITLES:
        return False
    for pat in BAD_URL_PATTERNS:
        if re.search(pat, url):
            return False
    return True

# ---------------------------------------------------------------------------
# Scrapers
# ---------------------------------------------------------------------------

def company_from_slug(slug: str, title: str) -> str:
    """The company in a link like /jobs/senior-rust-engineer-nova or
    /jobs/nova-senior-rust-engineer: the slug without the title's words at
    either end (Jay, 22 Dec 2026: the company came first in some links, so
    "Nova Senior Rust Engineer" was taken as the company)."""
    words = re.sub(r"[^a-z0-9]", " ", (title or "").lower()).split()
    parts = [p for p in (slug or "").lower().split("-") if p]
    while parts and parts[-1].isdigit():
        parts.pop()                       # an id at the end
    vocab = set(words)
    for end in (-1, 0):                   # the end first, then the start
        n = 0
        while len(parts) > 1 and n < len(words) and parts[end] in vocab:
            parts.pop(end)
            n += 1
    return " ".join(parts).title() if parts and not set(parts) <= vocab else ""


def scrape_ethereumjobboard() -> list[dict]:
    jobs, seen_urls = [], set()
    r = get("https://www.ethereumjobboard.com/jobs")
    if not r: return jobs
    s = soup(r)
    for card in s.select("a[href*='/jobs/']"):
        title = clean(card.get_text())
        href = card["href"]
        if not href.startswith("http"):
            href = "https://www.ethereumjobboard.com" + href
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        # Extract company from URL slug
        # Format: /jobs/job-title-words-company-name
        # Strategy: title words are known, remainder is company
        slug = href.rstrip("/").split("/")[-1]
        company = company_from_slug(slug, title)
        # Clean up known noise
        if company.lower() in {"remote", "global", "worldwide", "full", "time"}:
            company = ""
        if is_real_job(title, href) and not is_intern(title):
            jobs.append({"title": title, "company": company, "url": href,
                         "source": "EthereumJobBoard"})
    return jobs


def scrape_bitcoinerjobs() -> list[dict]:
    """Niceboard-powered — scrape HTML job listings directly."""
    jobs, seen_urls = [], set()
    # Try multiple Niceboard API endpoints
    for api_url in [
        "https://bitcoinerjobs.com/api/v1/jobs?per_page=50",
        "https://bitcoinerjobs.com/api/jobs",
        "https://niceboard.co/api/v1/boards/bitcoinerjobs/jobs",
    ]:
        r = get(api_url)
        if not r: continue
        try:
            data = r.json()
            items = data if isinstance(data, list) else data.get("jobs", data.get("data", []))
            if not items: continue
            for job in items:
                title = clean(str(job.get("title", "")))
                url = (job.get("url") or job.get("job_url") or
                       job.get("apply_url") or job.get("external_url", ""))
                if not url:
                    slug = job.get("slug", "")
                    url = f"https://bitcoinerjobs.com/jobs/{slug}" if slug else ""
                company = job.get("company", {})
                if isinstance(company, dict):
                    company = company.get("name", "")
                elif not isinstance(company, str):
                    company = ""
                norm = normalise_url(url)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                if is_real_job(title, url):
                    jobs.append({"title": title, "company": company,
                                 "url": url, "source": "BitcoinerJobs"})
            if jobs: return jobs
        except Exception:
            continue
    # HTML fallback — scrape category pages which list actual job postings
    categories = ["engineering", "business-operations", "marketing",
                  "product", "other", "media-and-events"]
    for cat in categories:
        r = get(f"https://bitcoinerjobs.com/category/{cat}")
        if not r: continue
        s = soup(r)
        for a in s.select("a[href]"):
            href = a.get("href", "")
            if not href.startswith("http"):
                href = "https://bitcoinerjobs.com" + href
            if "bitcoinerjobs.com" not in href: continue
            # Job links look like /job-title-company or contain /jobs/
            path = href.replace("https://bitcoinerjobs.com", "").rstrip("/")
            # Skip known non-job pages
            skip = {"/", "/companies", "/post", "/categories", "/places",
                    "/tos", "/privacy", "/seeker/login", "/seeker/signup",
                    "/employer/login", "/employer/signup", "/job-alerts"}
            if path in skip: continue
            if path.startswith("/category"): continue
            if path.startswith("/company"): continue
            # Must look like a job slug - at least 2 hyphens
            if path.count("-") < 2: continue
            norm = normalise_url(href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            title = clean(a.get_text())
            if not title or len(title) < 5: continue
            # Skip descriptions and metadata text
            if len(title) > 100: continue
            if any(x in title.lower() for x in ["jobs", "bitcoin company",
                                                  "bitcoin wealth", "mining industry",
                                                  "atomic economy"]): continue
            if is_real_job(title, href):
                jobs.append({"title": title, "company": "",
                             "url": href, "source": "BitcoinerJobs"})
        time.sleep(0.5)
    return jobs


def scrape_talentweb3() -> list[dict]:
    jobs, seen_urls = [], set()
    r = get("https://talentweb3.careers-page.com/")
    if not r: return jobs
    for a in soup(r).select("a[href*='/jobs/']"):
        title = clean(a.get_text())
        href = a["href"]
        if not href.startswith("http"):
            href = "https://talentweb3.careers-page.com" + href
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        if is_real_job(title, href):
            jobs.append({"title": title, "company": "", "url": href,
                         "source": "TalentWeb3"})
    return jobs


def _to_iso_date(value) -> str:
    """Turn the many date shapes job APIs use into 'YYYY-MM-DD' (or '').

    Handles epoch seconds, epoch milliseconds and ISO 8601 strings."""
    if value in (None, "", 0):
        return ""
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
            n = float(value)
            if n > 1e12:  # milliseconds
                n /= 1000.0
            return datetime.fromtimestamp(n, tz=timezone.utc).strftime("%Y-%m-%d")
        m = re.match(r"(\d{4}-\d{2}-\d{2})", str(value).strip())
        return m.group(1) if m else ""
    except (ValueError, OverflowError, OSError):
        return ""


_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL
)


def _next_data(html_text: str):
    """Return the parsed __NEXT_DATA__ JSON embedded in a Next.js page, or None."""
    m = _NEXT_DATA_RE.search(html_text or "")
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except (ValueError, TypeError):
        return None


def _walk(obj):
    """Yield every dict and list nested anywhere inside a JSON value."""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            yield cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            yield cur
            stack.extend(cur)


def _getro_job_list(data) -> tuple[list[dict], int]:
    """Find the list of Getro job records (and the total count) in a JSON blob.

    Getro has changed its page layout a few times, so rather than hard-code
    one path we look for any list whose items look like job records (they
    have a title and an organization)."""
    best: list[dict] = []
    total = 0
    for node in _walk(data):
        if isinstance(node, list) and node and all(isinstance(x, dict) for x in node):
            if all("title" in x and isinstance(x.get("organization"), dict) for x in node):
                if len(node) > len(best):
                    best = node
        if isinstance(node, dict):
            for key in ("total", "count", "nbHits", "totalCount"):
                v = node.get(key)
                if isinstance(v, int) and v > total and any(
                    isinstance(node.get(k), list) for k in ("found", "jobs", "hits", "results")
                ):
                    total = v
            # Search-API shape: {"results": {"jobs": [...], "count": N}}
            res = node.get("results")
            if isinstance(res, dict) and isinstance(res.get("count"), int):
                total = max(total, res["count"])
    return best, total


def _getro_collection_id(data):
    """Find the Getro collection (network) id in the board's __NEXT_DATA__."""
    for node in _walk(data):
        if isinstance(node, dict):
            for key in ("network", "collection"):
                v = node.get(key)
                if isinstance(v, dict) and isinstance(v.get("id"), (int, str)) and str(v.get("id")).isdigit():
                    return str(v["id"])
    return None


def _getro_record_to_job(item: dict, display: str, base_url: str):
    """Convert one Getro job record into our job dict (or None if unusable)."""
    title = clean(str(item.get("title", "")))
    org = item.get("organization") or {}
    org_slug = str(org.get("slug") or "")
    job_id = item.get("id")
    job_slug = str(item.get("slug") or "")
    if not title or not org_slug or not job_id:
        return None
    path = f"/companies/{org_slug}/jobs/{job_id}" + (f"-{job_slug}" if job_slug else "")
    # Getro job pages live at the root of the board's site, not under /jobs.
    href = "{0.scheme}://{0.netloc}".format(urlparse(base_url)) + path
    if not is_real_job(title, href):
        return None
    # Company comes from the org slug, exactly as the old HTML reader did,
    # so seen-job ids (title + company) for Hugo and the others don't change.
    company = clean_company(re.sub(r"-[0-9a-f-]{8,}$", "", org_slug))
    locs = item.get("locations") or item.get("searchable_locations") or []
    location = ", ".join(str(l) for l in locs if l) if isinstance(locs, list) else str(locs or "")
    job = {"title": title, "company": company, "url": href,
           "source": display, "location": location or loc_from_url(href)}
    # Extra fields used only by Jay's feed (original ad link, real company
    # name, posting date). Other profiles ignore them.
    apply_url = item.get("url") or item.get("apply_url") or ""
    if isinstance(apply_url, str) and apply_url.startswith("http"):
        job["apply_url"] = apply_url
    if org.get("name"):
        job["org_name"] = str(org["name"])
    posted = _to_iso_date(item.get("created_at") or item.get("posted_at") or item.get("published_at"))
    if posted:
        job["posted_at"] = posted
    return job


# ---------------------------------------------------------------------------
# The employer comes from the job itself (Jay, 22 Dec 2026)
# ---------------------------------------------------------------------------
# Job boards sometimes file roles under the wrong company. Electric
# Capital's board lists roles from several Solana companies under one entry
# called "Solana". The apply link names the real employer: a company page on
# another job board, or the company's own Ashby, Greenhouse or Lever board.

_GETRO_JOB_PAGE_RE = re.compile(r"https?://([^/]+)/companies/([^/?#]+)/jobs/\d+", re.IGNORECASE)
# Sites that host other companies' ads or forms, so their name says nothing
# about the employer.
_NOT_AN_EMPLOYER_RE = re.compile(
    r"linkedin|wellfound|angel\.co|indeed|glassdoor|notion|google|typeform|airtable|jotform|tally\.so|"
    r"lu\.ma|twitter|x\.com|t\.me|telegram|discord|github|medium|substack|workable|bamboohr|rippling|"
    r"gusto|breezy|recruitee|teamtailor|pinpoint|smartrecruiters|personio|jobvite|icims|workday|"
    r"getro|ashbyhq|greenhouse|lever\.co|bit\.ly|web3\.career|cryptojobslist|cryptocurrencyjobs",
    re.IGNORECASE)


def _compact(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def same_company(a: str, b: str) -> bool:
    """True when two spellings name one company: "Kite DAO" and kite-dao,
    "Nova" and nova-careers, "Nova" and "Nova Foundation"."""
    ka, kb = _compact(apply_company_fixes(a)), _compact(apply_company_fixes(b))
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    short, longer = sorted((ka, kb), key=len)
    return len(short) >= 4 and short in longer


def employer_from_link(url: str, board_host: str = "") -> str:
    """The company an apply link belongs to, or "" when the link doesn't say.
    A company page on another Getro job board gives that company, and an
    Ashby, Greenhouse or Lever ad gives that board's company."""
    url = url or ""
    m = _GETRO_JOB_PAGE_RE.match(url)
    if m and m.group(1).lower() != (board_host or "").lower():
        return apply_company_fixes(clean_company(re.sub(r"-[0-9a-f-]{8,}$", "", m.group(2))))
    ats = _ats_match(url)
    if ats:
        return _ats_company(ats[1])
    return ""


def _employer_from_site(url: str, board_host: str = "") -> str:
    """A best guess from the apply link's website (nova.ai gives Nova).
    Only used for job board entries that hold several companies' roles."""
    host = urlparse(url or "").netloc.lower().split(":")[0]
    board_hosts = {urlparse(u).netloc.lower() for _, _, u in GETRO_BOARDS} | {(board_host or "").lower()}
    if not host or host in board_hosts or _NOT_AN_EMPLOYER_RE.search(host):
        return ""
    parts = [p for p in host.split(".") if p not in ("www", "jobs", "careers", "apply", "app", "boards", "join")]
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net"):
        parts = parts[:-1]
    return clean_company(parts[-2]) if len(parts) >= 2 else ""


def fix_getro_employers(jobs: list[dict], board_host: str) -> int:
    """Rename roles that a job board filed under the wrong company. Returns
    how many were renamed.

    A role moves to its apply link's company when that link is a company page
    on another job board, or when the board's entry holds roles from two or
    more other companies (so the entry isn't one employer). Roles in such an
    entry with no telling link get a best guess from the link's website, or
    no company at all, which is better than the wrong one. The old company is
    kept in "_board_company" so seen-ids made with it still count."""
    by_entry: dict[str, list[dict]] = {}
    for job in jobs:
        by_entry.setdefault(job.get("company", ""), []).append(job)
    renamed = 0
    for entry, members in by_entry.items():
        links = [(job, employer_from_link(job.get("apply_url", ""), board_host)) for job in members]
        others = {_compact(co) for _, co in links if co and not same_company(co, entry)}
        holds_many = len(others) >= 2
        for job, co in links:
            if co and same_company(co, entry):
                continue
            if co and (holds_many or _GETRO_JOB_PAGE_RE.match(job.get("apply_url", ""))):
                new = co
            elif holds_many and not co:
                new = _employer_from_site(job.get("apply_url", ""), board_host)
            else:
                continue
            job["_board_company"] = entry
            job["company"] = new
            if new:
                job["org_name"] = new
            else:
                job.pop("org_name", None)
            renamed += 1
    return renamed


def untangle_company(job: dict) -> None:
    """Fix company names some site readers glue things onto:
    - web3.career puts the location in the company ("Nova 📍 United States")
    - Ethereum Job Board glues the title onto the company
      ("Nova Senior Rust Engineer" for a Senior Rust Engineer role)."""
    title = job.get("title", "") or ""
    company = (job.get("company", "") or "").strip()
    if "📍" in company:
        company, _, place = company.partition("📍")
        company = company.strip()
        if place.strip() and not (job.get("location") or "").strip():
            job["location"] = place.strip()
    c_flat, t_flat = _compact(company), _compact(title)
    if len(t_flat) >= 8 and len(c_flat) > len(t_flat) and c_flat.endswith(t_flat):
        keep, n, words = len(c_flat) - len(t_flat), 0, company.split()
        for i, word in enumerate(words):
            n += len(_compact(word))
            if n == keep:
                company = " ".join(words[: i + 1])
                break
            if n > keep:
                break
    job["company"] = company


GETRO_API = "https://api.getro.com/api/v2/collections/{cid}/search/jobs"
GETRO_PAGE_SIZE = 20
GETRO_MAX_PAGES = 150


def _getro_html(page_html: str, display: str, base_url: str) -> list[dict]:
    """Old reader: only sees the jobs in the first batch of HTML."""
    jobs, seen_urls = [], set()
    s = BeautifulSoup(page_html, "lxml")
    for a in s.select("a[href*='/jobs/']"):
        title = clean(a.get_text())
        if not title or "Read more" in title: continue
        href = a["href"]
        if not href.startswith("http"):
            href = urljoin(base_url, href)
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        # Extract company from URL: /companies/COMPANY/jobs/...
        company = ""
        m = re.search(r"/companies/([^/]+)/jobs/", href)
        if m:
            raw = re.sub(r"-[0-9a-f-]{8,}$", "", m.group(1))  # strip UUID suffixes
            company = clean_company(raw)
        # Strip trailing digits left over from slug dedup e.g. "Senior Product Owner1"
        title = re.sub(r"\s*\d+$", "", title).strip()
        if is_real_job(title, href):
            jobs.append({"title": title, "company": company, "url": href,
                         "source": display, "location": loc_from_url(href)})
    return jobs


def _getro(slug: str, display: str, base_url: str) -> list[dict]:
    """Shared scraper for Getro-powered boards.

    Getro boards only put the first batch of jobs (about 20) in the page
    HTML and load the rest as you scroll. We read the first batch from the
    page's embedded data, then page through Getro's public job-search API
    until we have every job. If anything about that fails we fall back to
    the old first-batch-only HTML reader and say so in the log."""
    r = get(base_url)
    if not r:
        return []
    data = _next_data(r.text)
    first, total = _getro_job_list(data) if data else ([], 0)
    if not first:
        print(f"  [WARN] {display}: no embedded job data, using first-page HTML only", file=sys.stderr)
        return _getro_html(r.text, display, base_url)

    records: dict[str, dict] = {str(x.get("id")): x for x in first}
    cid = _getro_collection_id(data)
    if cid and total > len(records):
        origin = "{0.scheme}://{0.netloc}".format(urlparse(base_url))
        headers = dict(HEADERS, **{"Accept": "application/json", "Origin": origin, "Referer": base_url})
        for page in range(0, GETRO_MAX_PAGES):
            if len(records) >= total:
                break
            try:
                resp = requests.post(
                    GETRO_API.format(cid=cid),
                    json={"hitsPerPage": GETRO_PAGE_SIZE, "page": page, "filters": {}, "query": ""},
                    headers=headers, timeout=15,
                )
                resp.raise_for_status()
                batch, _ = _getro_job_list(resp.json())
            except Exception as e:
                print(f"  [WARN] {display}: Getro paging stopped at page {page}: {e}", file=sys.stderr)
                break
            new = [x for x in batch if str(x.get("id")) not in records]
            if not batch:
                break
            for x in new:
                records[str(x.get("id"))] = x
            time.sleep(0.5)
    elif not cid and total > len(records):
        print(f"  [WARN] {display}: could not find Getro collection id, only first {len(records)} of {total} jobs", file=sys.stderr)

    jobs, seen_urls = [], set()
    for item in records.values():
        job = _getro_record_to_job(item, display, base_url)
        if not job:
            continue
        norm = normalise_url(job["url"])
        if norm in seen_urls:
            continue
        seen_urls.add(norm)
        jobs.append(job)
    renamed = fix_getro_employers(jobs, urlparse(base_url).netloc)
    print(f"  {display}: {len(jobs)} jobs read (board says {total or 'unknown'})"
          + (f", {renamed} renamed to the employer in their apply link" if renamed else ""), file=sys.stderr)
    return jobs

def scrape_safary()      -> list[dict]: return _getro("safary",     "Safary",      "https://jobs.safary.club/jobs")
def scrape_solana_jobs() -> list[dict]: return _getro("solana",     "SolanaJobs",  "https://jobs.solana.com/jobs")
def scrape_a16z_crypto() -> list[dict]:
    """a16z crypto — scrape their Ashby-powered jobs portal directly."""
    jobs, seen_urls = [], set()
    # a16z portfolio jobs are listed at jobs.ashbyhq.com/a16z
    # but the main accessible page is through their Getro board
    r = get("https://a16zcrypto.com/jobs/")
    if not r:
        return jobs
    s = soup(r)
    # Jobs load client-side but some may be in static HTML
    # Try to find any ashbyhq or job links
    for a in s.select("a[href]"):
        href = a.get("href", "")
        if not href.startswith("http"): continue
        if not any(x in href for x in ["ashbyhq", "greenhouse", "lever", "jobs."]):
            continue
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        title = clean(a.get_text())
        company = ""
        m = re.search(r"ashbyhq\.com/([^/]+)/", href)
        if m: company = clean_company(m.group(1))
        if is_real_job(title, href):
            jobs.append({"title": title, "company": company,
                         "url": href, "source": "a16z Crypto"})
    return jobs
def scrape_bitkraft()         -> list[dict]: return _getro("bitkraft",        "BITKRAFT VC",        "https://careers.bitkraft.vc/jobs")
def scrape_multicoin()        -> list[dict]: return _getro("multicoin",       "Multicoin Capital",  "https://jobs.multicoin.capital")
def scrape_delphi()           -> list[dict]: return _getro("delphi",          "Delphi Ventures",    "https://jobs.delphiventures.io/jobs")
def scrape_galaxy_vc()        -> list[dict]: return _getro("galaxy",          "Galaxy Ventures",    "https://venturecareers.galaxy.com/jobs")
def scrape_jump()             -> list[dict]: return _getro("jumpcrypto",      "Jump Crypto",        "https://jobs.jumpcrypto.com/jobs")
def scrape_polychain()        -> list[dict]: return _getro("polychain",       "Polychain",          "https://jobs.polychain.capital/jobs")
def scrape_framework()        -> list[dict]: return _getro("framework",       "Framework Ventures", "https://jobs.framework.ventures")
def scrape_coinfund()         -> list[dict]: return _getro("coinfund",        "CoinFund",           "https://jobs.coinfund.io/jobs")
def scrape_outlier()          -> list[dict]: return _getro("outlierventures", "Outlier Ventures",   "https://jobs.outlierventures.io")
def scrape_electric()         -> list[dict]: return _getro("electriccapital", "Electric Capital",   "https://jobs.electriccapital.com/jobs")
def scrape_variant()          -> list[dict]: return _getro("variant",         "Variant Fund",       "https://jobs.variant.fund")
def scrape_pantera()          -> list[dict]: return _getro("pantera",         "Pantera Capital",    "https://jobs.panteracapital.com/jobs")
def scrape_lemniscap()        -> list[dict]: return _getro("lemniscap",       "Lemniscap",          "https://careers.lemniscap.com/jobs")
def scrape_dragonfly()        -> list[dict]: return _getro("dragonfly",       "Dragonfly",          "https://jobs.dragonfly.xyz")
def scrape_avax()             -> list[dict]: return _getro("avax",            "Avalanche Ecosystem","https://jobs.avax.network")
def scrape_ton()              -> list[dict]: return _getro("ton",             "TON Ecosystem",      "https://jobs.ton.org")
def scrape_blockchain_assoc() -> list[dict]: return _getro("blockchainassociation", "Blockchain Association", "https://jobs.theblockchainassociation.org/jobs")
def scrape_fabric_vc()        -> list[dict]: return _getro("fabric",          "Fabric VC",          "https://careers.fabric.vc/jobs")
def scrape_octopus()          -> list[dict]: return _getro("octopusventures", "Octopus Ventures",   "https://talent.octopusventures.com/jobs")
def scrape_base_hirechain()   -> list[dict]: return _getro("basehirechain",   "Base Ecosystem",     "https://base.hirechain.io/")


# Every Getro board the feed reads, jobs.solana.com first. The BD watcher's
# careers page finder looks companies up here when they have no careers page
# of their own (Jay, 15 Dec 2026). Keep in step with the scrape_* functions
# above (a test checks).
GETRO_BOARDS = [
    ("solana", "SolanaJobs", "https://jobs.solana.com/jobs"),
    ("safary", "Safary", "https://jobs.safary.club/jobs"),
    ("bitkraft", "BITKRAFT VC", "https://careers.bitkraft.vc/jobs"),
    ("multicoin", "Multicoin Capital", "https://jobs.multicoin.capital"),
    ("delphi", "Delphi Ventures", "https://jobs.delphiventures.io/jobs"),
    ("galaxy", "Galaxy Ventures", "https://venturecareers.galaxy.com/jobs"),
    ("jumpcrypto", "Jump Crypto", "https://jobs.jumpcrypto.com/jobs"),
    ("polychain", "Polychain", "https://jobs.polychain.capital/jobs"),
    ("framework", "Framework Ventures", "https://jobs.framework.ventures"),
    ("coinfund", "CoinFund", "https://jobs.coinfund.io/jobs"),
    ("outlierventures", "Outlier Ventures", "https://jobs.outlierventures.io"),
    ("electriccapital", "Electric Capital", "https://jobs.electriccapital.com/jobs"),
    ("variant", "Variant Fund", "https://jobs.variant.fund"),
    ("pantera", "Pantera Capital", "https://jobs.panteracapital.com/jobs"),
    ("lemniscap", "Lemniscap", "https://careers.lemniscap.com/jobs"),
    ("dragonfly", "Dragonfly", "https://jobs.dragonfly.xyz"),
    ("avax", "Avalanche Ecosystem", "https://jobs.avax.network"),
    ("ton", "TON Ecosystem", "https://jobs.ton.org"),
    ("blockchainassociation", "Blockchain Association", "https://jobs.theblockchainassociation.org/jobs"),
    ("fabric", "Fabric VC", "https://careers.fabric.vc/jobs"),
    ("octopusventures", "Octopus Ventures", "https://talent.octopusventures.com/jobs"),
    ("basehirechain", "Base Ecosystem", "https://base.hirechain.io/"),
]
GETRO_COMPANIES_API = "https://api.getro.com/api/v2/collections/{cid}/search/companies"


def scrape_venturecapitalcareers() -> list[dict]:
    """VentureCapitalCareers.com - VC portfolio jobs.
    Real job URLs are /companies/{firm}/jobs/{slug}.
    Skip taxonomy pages (/jobs/skills/*, /jobs/category) which have the same selector."""
    jobs, seen_urls = [], set()
    r = get("https://venturecapitalcareers.com/jobs")
    if not r: return jobs
    for a in soup(r).select("a[href*='/companies/']"):
        href = a.get("href", "")
        # Must match /companies/{firm}/jobs/{slug} pattern
        if not re.search(r"/companies/[^/]+/jobs/[^/]+", href):
            continue
        if not href.startswith("http"):
            href = "https://venturecapitalcareers.com" + href
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        title = clean(a.get_text())
        if not title or len(title) < 5:
            # Title not on the link itself — derive from URL slug
            slug = href.rstrip("/").split("/jobs/")[-1]
            title = re.sub(r"[^a-z0-9]+", " ", slug).strip().title()
        if is_real_job(title, href) and not is_intern(title):
            jobs.append({"title": title, "company": "", "url": href, "source": "VCCareers"})
    return jobs


CLAWJOBS_URL = "https://clawjobs.cc/crypto"
_SSR_DATA_MARK = "window.__SSR_DATA__="


def _ssr_data(page_html: str):
    """The page data a clawjobs.cc page carries (window.__SSR_DATA__), or None."""
    i = (page_html or "").find(_SSR_DATA_MARK)
    if i < 0:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(page_html[i + len(_SSR_DATA_MARK):])
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def scrape_defi_jobs_xyz() -> list[dict]:
    """defi-jobs.xyz has redirected every link to clawjobs.cc since Dec 2026,
    so the old reader's links all led to the same page and no ad could be
    read (Jay, 28 Dec 2026). Its crypto page carries each job's company and
    original ad link in its page data, so both are taken from there."""
    r = get(CLAWJOBS_URL)
    if not r:
        return []
    data = _ssr_data(r.text) or {}
    listing = (data.get("jobsResponse") or {}).get("jobs") or []
    jobs, seen_urls = [], set()
    for item in listing:
        if not isinstance(item, dict) or item.get("is_active") is False:
            continue
        title = clean(str(item.get("title") or ""))
        company = clean_company(str(item.get("company_name") or ""))
        ad = str(item.get("url") or "")
        page = f"https://clawjobs.cc/jobs/{item.get('id')}" if item.get("id") else ""
        url = ad if ad.startswith("http") else page
        if not url:
            continue
        norm = normalise_url(url)
        if norm in seen_urls or not is_real_job(title, url) or is_intern(title):
            continue
        seen_urls.add(norm)
        loc = item.get("location") or ""
        if isinstance(loc, (list, tuple)):          # some jobs give a list of places
            loc = ", ".join(str(x) for x in loc if x)
        job = {"title": title, "company": company, "url": url, "source": "ClawJobs",
               "location": clean(str(loc))}
        if item.get("id"):
            # The same job's old link. Roles sent under it still count as seen.
            job["_former_url"] = f"https://defi-jobs.xyz/jobs/{item['id']}"
        if ad.startswith("http"):
            job["apply_url"] = ad
        posted = _to_iso_date(item.get("created_at"))
        if posted:
            job["posted_at"] = posted
        jobs.append(job)
    return jobs


def scrape_cryptojobs_com() -> list[dict]:
    """Cryptojobs.com aggregator - try RSS then HTML."""
    jobs, seen_urls = [], set()
    for feed_url in [
        "https://cryptojobs.com/feed/",
        "https://cryptojobs.com/rss",
        "https://www.cryptojobs.com/feed/",
        "https://cryptojobs.com/jobs.rss",
    ]:
        feed = feedparser.parse(feed_url)
        if feed.entries:
            for e in feed.entries:
                title = clean(getattr(e, "title", ""))
                link = getattr(e, "link", "")
                if not link: continue
                norm = normalise_url(link)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                if is_real_job(title, link) and not is_intern(title):
                    jobs.append({"title": title, "company": "", "url": link,
                                 "source": "CryptoJobs.com"})
            if jobs: return jobs
    for page_url in ["https://cryptojobs.com/jobs", "https://www.cryptojobs.com/jobs",
                     "https://cryptojobs.com/"]:
        r = get(page_url)
        if not r: continue
        for a in soup(r).select("a[href*='/job/'], a[href*='/jobs/']"):
            title = clean(a.get_text())
            href = a.get("href", "")
            if not href.startswith("http"):
                href = "https://cryptojobs.com" + href
            if "cryptojobs.com" not in href: continue
            norm = normalise_url(href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            if is_real_job(title, href) and not is_intern(title):
                jobs.append({"title": title, "company": "", "url": href,
                             "source": "CryptoJobs.com"})
        if jobs: break
    return jobs


def scrape_crypto_jobs_ch() -> list[dict]:
    """Crypto-jobs.ch - Swiss/European crypto jobs."""
    jobs, seen_urls = [], set()
    for page_url in ["https://crypto-jobs.ch/search", "https://crypto-jobs.ch/jobs",
                     "https://crypto-jobs.ch/"]:
        r = get(page_url)
        if not r: continue
        for a in soup(r).select("a[href*='/jobs/'], a[href*='/job/'], a[href*='/position/']"):
            title = clean(a.get_text())
            href = a.get("href", "")
            if not href.startswith("http"):
                href = "https://crypto-jobs.ch" + href
            if "crypto-jobs.ch" not in href: continue
            norm = normalise_url(href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            if is_real_job(title, href) and not is_intern(title):
                jobs.append({"title": title, "company": "", "url": href,
                             "source": "CryptoJobsCH"})
        if jobs: break
    return jobs


def scrape_remote3() -> list[dict]:
    """Remote3 - web3 remote jobs."""
    jobs, seen_urls = [], set()
    # Try RSS/sitemap first
    feed = feedparser.parse("https://www.remote3.co/rss.xml")
    if feed.entries:
        for e in feed.entries:
            title = clean(getattr(e, "title", ""))
            link = getattr(e, "link", "")
            if not link: continue
            norm = normalise_url(link)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            if is_real_job(title, link) and not is_intern(title):
                jobs.append({"title": title, "company": "",
                             "url": link, "source": "Remote3"})
        if jobs: return jobs
    # HTML fallback - look for actual job cards not category links
    for page_url in [
        "https://www.remote3.co/remote-web3-jobs",
        "https://www.remote3.co/",
    ]:
        r = get(page_url)
        if not r: continue
        s = soup(r)
        for a in s.select("a[href]"):
            href = a.get("href", "")
            if not href.startswith("http"):
                href = "https://www.remote3.co" + href
            # Only actual job pages - must have /web3-job/ in path
            if "/web3-job/" not in href: continue
            # Skip category pages ending in -jobs
            if re.search(r"-jobs/?$", href): continue
            title = clean(a.get_text())
            norm = normalise_url(href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            if is_real_job(title, href) and not is_intern(title):
                jobs.append({"title": title, "company": "",
                             "url": href, "source": "Remote3"})
        if jobs: break
    return jobs


def scrape_web3career() -> list[dict]:
    """Web3.career - try their RSS feed first, then HTML."""
    jobs, seen_urls = [], set()
    # Try RSS first
    for feed_url in [
        "https://web3.career/rss",
        "https://web3.career/feed",
        "https://web3.career/remote-web3-jobs.rss",
    ]:
        feed = feedparser.parse(feed_url)
        if feed.entries:
            for e in feed.entries:
                title = clean(getattr(e, "title", ""))
                link = getattr(e, "link", "")
                if not link: continue
                norm = normalise_url(link)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                company = clean(getattr(e, "author", ""))
                if is_real_job(title, link) and not is_intern(title):
                    jobs.append({"title": title, "company": company,
                                 "url": link, "source": "Web3.career"})
            if jobs:
                print(f"  Web3.career RSS: {len(jobs)} jobs", file=sys.stderr)
                return jobs
    # Fallback to HTML with better selectors
    r = get("https://web3.career/web3-jobs")
    if not r: return jobs
    s = soup(r)
    for row in s.select("tr[data-jobid], div[data-jobid]"):
        # Title lives in the <h2> inside .job-title-mobile; the first <a> often
        # has no visible text (it wraps a logo or icon), so grab title first.
        h2 = row.find("h2")
        title = clean(h2.get_text()) if h2 else ""
        if not title or len(title) < 5:
            continue
        a = row.find("a", href=True)
        if not a: continue
        href = a["href"]
        if not href.startswith("http"):
            href = "https://web3.career" + href
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        company = ""
        co_el = row.find(class_=re.compile(r"company|employer"))
        if co_el: company = clean(co_el.get_text())
        if is_real_job(title, href) and not is_intern(title):
            jobs.append({"title": title, "company": company,
                         "url": href, "source": "Web3.career"})
    return jobs


def scrape_cryptodotjobs() -> list[dict]:
    jobs, seen_urls = [], set()
    feed = feedparser.parse("https://crypto.jobs/feed")
    for e in feed.entries:
        title = clean(e.title)
        norm = normalise_url(e.link)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        if is_real_job(title, e.link) and not is_intern(title):
            jobs.append({"title": title, "company": "", "url": e.link, "source": "Crypto.jobs"})
    if jobs: return jobs
    r = get("https://crypto.jobs/jobs")
    if not r: return jobs
    for a in soup(r).select("a[href*='/jobs/']"):
        title = clean(a.get_text())
        href = a.get("href", "")
        if not href.startswith("http"):
            href = "https://crypto.jobs" + href
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        if is_real_job(title, href) and not is_intern(title):
            jobs.append({"title": title, "company": "", "url": href, "source": "Crypto.jobs"})
    return jobs


def scrape_jobstash() -> list[dict]:
    """Jobstash public API - crypto/web3 focused."""
    jobs, seen_urls = [], set()
    # Try multiple API endpoints
    for api_url in [
        "https://api.jobstash.xyz/jobs?page=1&limit=100&tags=crypto,web3,blockchain,defi",
        "https://api.jobstash.xyz/jobs?page=1&limit=100",
        "https://jobstash.xyz/api/jobs?page=1",
    ]:
        r = get(api_url)
        if not r: continue
        try:
            data = r.json()
            # Handle different response shapes
            items = (data.get("data") or data.get("jobs") or
                     data.get("results") or
                     (data if isinstance(data, list) else []))
            if not items: continue
            for job in items:
                title = clean(str(job.get("title", "")))
                url = (job.get("url") or job.get("apply_url") or
                       job.get("applicationUrl") or "")
                org = job.get("organization") or job.get("company") or {}
                company = org.get("name", "") if isinstance(org, dict) else str(org)
                if not url or not title: continue
                norm = normalise_url(url)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                if is_real_job(title, url) and not is_intern(title):
                    jobs.append({"title": title, "company": company,
                                 "url": url, "source": "Jobstash"})
            if jobs: return jobs
        except Exception as e:
            print(f"  Jobstash API error: {e}", file=sys.stderr)
            continue
    return jobs


def scrape_stablecoin_jobs() -> list[dict]:
    """Stablecoin-jobs.com - niche stablecoin jobs board."""
    jobs, seen_urls = [], set()
    # Try RSS first
    for feed_url in ["https://www.stablecoin-jobs.com/feed/",
                     "https://www.stablecoin-jobs.com/rss"]:
        feed = feedparser.parse(feed_url)
        if feed.entries:
            for e in feed.entries:
                title = clean(getattr(e, "title", ""))
                link = getattr(e, "link", "")
                if not link: continue
                norm = normalise_url(link)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                if is_real_job(title, link) and not is_intern(title):
                    jobs.append({"title": title, "company": "",
                                 "url": link, "source": "StablecoinJobs"})
            if jobs: return jobs
    r = get("https://www.stablecoin-jobs.com/")
    if not r: return jobs
    for a in soup(r).select("a[href*='/job/'], a[href*='/jobs/'], a[href*='/position/']"):
        href = a.get("href", "")
        if not href.startswith("http"):
            href = "https://www.stablecoin-jobs.com" + href
        if "stablecoin-jobs.com" not in href: continue
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        title = clean(a.get_text())
        if is_real_job(title, href) and not is_intern(title):
            jobs.append({"title": title, "company": "", "url": href, "source": "StablecoinJobs"})
    return jobs


def scrape_beincrypto() -> list[dict]:
    """BeInCrypto jobs - try RSS then HTML."""
    jobs, seen_urls = [], set()
    for feed_url in [
        "https://beincrypto.com/jobs/feed/",
        "https://beincrypto.com/feed/",
    ]:
        feed = feedparser.parse(feed_url)
        if feed.entries:
            for e in feed.entries:
                title = clean(getattr(e, "title", ""))
                link = getattr(e, "link", "")
                if not link or "beincrypto.com" not in link: continue
                if "/jobs/" not in link: continue
                norm = normalise_url(link)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                if is_real_job(title, link) and not is_intern(title):
                    jobs.append({"title": title, "company": "",
                                 "url": link, "source": "BeInCrypto"})
            if jobs: return jobs
    r = get("https://beincrypto.com/jobs/")
    if not r: return jobs
    for a in soup(r).select("a[href*='/jobs/']"):
        title = clean(a.get_text())
        href = a.get("href", "")
        if not href.startswith("http"):
            href = "https://beincrypto.com" + href
        if "beincrypto.com" not in href: continue
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        if is_real_job(title, href) and not is_intern(title):
            jobs.append({"title": title, "company": "", "url": href, "source": "BeInCrypto"})
    return jobs


def scrape_blockchainjobseurope() -> list[dict]:
    """BlockchainJobsEurope - it's actually a blog, skip it."""
    return []


def scrape_cryptojobshub() -> list[dict]:
    """CryptoJobsHub aggregator."""
    jobs, seen_urls = [], set()
    for feed_url in [
        "https://cryptojobshub.com/feed/",
        "https://cryptojobshub.com/rss/",
        "https://cryptojobshub.com/rss.xml",
        "https://www.cryptojobshub.com/feed/",
    ]:
        feed = feedparser.parse(feed_url)
        if feed.entries:
            for e in feed.entries:
                title = clean(getattr(e, "title", ""))
                link = getattr(e, "link", "")
                if not link: continue
                norm = normalise_url(link)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                if is_real_job(title, link) and not is_intern(title):
                    jobs.append({"title": title, "company": "", "url": link,
                                 "source": "CryptoJobsHub"})
            if jobs: return jobs
    for page_url in ["https://cryptojobshub.com", "https://cryptojobshub.com/jobs"]:
        r = get(page_url)
        if not r: continue
        for a in soup(r).select("a[href*='/job/'], a[href*='/jobs/'], a[href*='/position/']"):
            title = clean(a.get_text())
            href = a.get("href", "")
            if not href.startswith("http"):
                href = "https://cryptojobshub.com" + href
            if "cryptojobshub.com" not in href: continue
            norm = normalise_url(href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            if is_real_job(title, href) and not is_intern(title):
                jobs.append({"title": title, "company": "", "url": href,
                             "source": "CryptoJobsHub"})
        if jobs: break
    return jobs


def scrape_blockchain_works() -> list[dict]:
    """Blockchain.works-hub job board."""
    jobs, seen_urls = [], set()
    r = get("https://blockchain.works-hub.com/jobs")
    if not r: return jobs
    for a in soup(r).select("a[href*='/jobs/']"):
        title = clean(a.get_text())
        href = a.get("href", "")
        if not href.startswith("http"):
            href = "https://blockchain.works-hub.com" + href
        # Skip pagination and nav links
        if "page=" in href: continue
        if "search?" in href: continue
        if "hire.withgoogle" in href: continue
        # Must be a job slug (has alphanumeric ID at end)
        if not re.search(r"/jobs/[a-z0-9-]{5,}$", href): continue
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        # Skip titles that are nav items
        if not title or len(title) < 5: continue
        if title.lower() in {"careers", "show more jobs", "view all jobs"}: continue
        if is_real_job(title, href) and not is_intern(title):
            jobs.append({"title": title, "company": "", "url": href,
                         "source": "BlockchainWorks"})
    return jobs


def scrape_builtin_web3() -> list[dict]:
    """Built In web3 jobs section."""
    jobs, seen_urls = [], set()
    r = get("https://builtin.com/jobs/web3")
    if not r: return jobs
    for a in soup(r).select("a[href*='/job/']"):
        title = clean(a.get_text())
        href = a.get("href", "")
        if not href.startswith("http"):
            href = "https://builtin.com" + href
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        if is_real_job(title, href) and not is_intern(title):
            # Try to get company from parent
            company = ""
            parent = a.find_parent(class_=re.compile(r"company|employer|org"))
            if parent:
                company = clean(parent.get_text())[:50]
            jobs.append({"title": title, "company": company, "url": href,
                         "source": "BuiltIn"})
    return jobs


# (duplicate scrape_crypto_jobs_ch removed)


def scrape_cryptojobslist() -> list[dict]:
    jobs, seen_urls = [], set()
    for e in feedparser.parse("https://cryptojobslist.com/rss").entries:
        title = clean(e.title)
        url = e.link
        norm = normalise_url(url)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        # Extract company from URL: /jobs/title-at-COMPANY
        company, old_company = "", ""
        m = re.search(r"-at-([^/]+)$", url)
        if m:
            company = m.group(1).replace("-", " ").title()
            # The board adds a counter to repeated links ("...-at-nova-1").
            # It isn't part of the name. Ids made with it still count as seen.
            trimmed = re.sub(r"-\d+$", "", m.group(1))
            if trimmed and trimmed != m.group(1):
                company, old_company = trimmed.replace("-", " ").title(), company
        if is_real_job(title, url):
            jobs.append({"title": title, "company": company, "url": url,
                         "source": "CryptoJobsList", "location": loc_from_url(url),
                         **({"_old_company": old_company} if old_company else {})})
    return jobs


def scrape_cryptocurrencyjobs() -> list[dict]:
    """Jobs are server-rendered in HTML under category paths like /engineering/slug/"""
    jobs, seen_urls = [], set()
    categories = ["engineering", "marketing", "sales", "operations",
                  "product", "design", "finance", "non-tech", "other"]
    for cat in categories:
        r = get(f"https://cryptocurrencyjobs.co/{cat}/")
        if not r: continue
        s = soup(r)
        for a in s.select("a[href]"):
            href = a.get("href", "")
            # Job links match /<category>/<company-job-slug>/
            if not re.match(r"^/" + cat + r"/.+/$", href):
                continue
            full_href = "https://cryptocurrencyjobs.co" + href
            norm = normalise_url(full_href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            # Title is in an h2 or h3 inside the card
            title = ""
            heading = a.find(["h2", "h3"])
            if heading:
                title = clean(heading.get_text())
            if not title:
                title = clean(a.get_text())
            # Company is usually in a sub-heading
            company = ""
            sub = a.find(["h3", "h4", "p"])
            if sub and sub != heading:
                company = clean(sub.get_text())
            if is_real_job(title, full_href):
                jobs.append({"title": title, "company": company,
                             "url": full_href, "source": "CryptocurrencyJobs"})
        time.sleep(0.5)
    return jobs


def scrape_myweb3jobs() -> list[dict]:
    """WordPress site — try RSS feed variants, then HTML."""
    jobs, seen_urls = [], set()
    feed_urls = [
        "https://myweb3jobs.com/feed/",
        "https://myweb3jobs.com/job-feed/",
        "https://myweb3jobs.com/?feed=rss2",
        "https://myweb3jobs.com/?post_type=job_listing&feed=rss2",
    ]
    for feed_url in feed_urls:
        feed = feedparser.parse(feed_url)
        if feed.entries:
            for e in feed.entries:
                title = clean(e.title)
                norm = normalise_url(e.link)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                if is_real_job(title, e.link):
                    jobs.append({"title": title, "company": "", "url": e.link,
                                 "source": "MyWeb3Jobs"})
            break
    # HTML fallback — WP Job Manager uses /job/ URLs
    if not jobs:
        r = get("https://myweb3jobs.com/")
        if r:
            s = soup(r)
            for a in s.select("a[href*='/job/'], a[href*='/jobs/']"):
                title = clean(a.get_text())
                href = a["href"]
                if not href.startswith("http"):
                    href = "https://myweb3jobs.com" + href
                norm = normalise_url(href)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                if is_real_job(title, href):
                    jobs.append({"title": title, "company": "", "url": href,
                                 "source": "MyWeb3Jobs"})
    return jobs


def scrape_defi_jobs() -> list[dict]:
    """DeFi.jobs - Webflow site, job links contain /jobs/ with a slug."""
    jobs, seen_urls = [], set()
    r = get("https://www.defi.jobs/")
    if not r: return jobs
    s = soup(r)
    for a in s.select("a[href*='/jobs/']"):
        href = a.get("href", "")
        # Must be a real job slug, not just /jobs
        if not re.search(r"/jobs/[a-z0-9][a-z0-9-]{4,}", href):
            continue
        if not href.startswith("http"):
            href = "https://www.defi.jobs" + href
        # Check title BEFORE deduping — each card has two <a> tags for the same URL,
        # the first with no text. If we dedup on the empty one, the real title is lost.
        title = clean(a.get_text())
        if not title or len(title) < 5:
            continue
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        # Strip trailing dedup numbers e.g. " 3", " 9"
        title = re.sub(r"\s+\d+$", "", title).strip()
        if is_real_job(title, href):
            jobs.append({"title": title, "company": "", "url": href,
                         "source": "DeFi.jobs"})
    return jobs


def scrape_hashtagweb3() -> list[dict]:
    """Only external job links, no social/nav, title fixed via URL slug."""
    jobs, seen_urls = [], set()
    skip_domains = {
        "linkedin.com", "twitter.com", "x.com", "instagram.com",
        "t.me", "facebook.com", "youtube.com", "telegram.org",
    }
    r = get("https://hashtagweb3.com/jobs")
    if not r: return jobs
    for a in soup(r).select("a[href]"):
        href = a["href"]
        if not href.startswith("http"): continue
        if "hashtagweb3.com" in href: continue
        if any(d in href for d in skip_domains): continue
        norm = normalise_url(href)
        if norm in seen_urls: continue
        seen_urls.add(norm)

        # Clean title: strip appended company names from HashtagWeb3
        raw = clean(a.get_text())
        title = raw

        # Strip appended domain names e.g. "moonshot.money"
        title = re.sub(r"\s+\w+\.\w+$", "", title).strip()

        # Strip number-prefixed company names like "3Box Labs"
        title = re.sub(r"\s*\d+[A-Z][A-Za-z\s]+$", "", title).strip()

        # Strip known company names appended directly (with or without space)
        # Use a broad pattern: if the title ends with a known company name, strip it
        company_suffixes = [
            "Uniswap", "UniSwap", "Anchorage Digital", "Anchorage",
            "Ashby", "Crossmint", "Coinbase", "Fireblocks", "Phantom",
            "Lido", "VALR", "Binance", "Ripple", "Circle", "Alchemy",
            "LayerZero", "Offchain Labs", "Consensys", "Eigen", "EigenLayer",
            "Gensyn", "Matrixport", "Nansen", "Range", "Veda", "Breeze",
            "Paradigm", "Chainalysis", "Polygon Labs", "Polygon", "BitGo",
            "Bitgo", "Lightspark", "Sky Mavis", "Aave", "Mysten Labs",
            "Solana Foundation", "Sui Foundation", "OP Labs", "OPLabs",
            "Spade", "Method", "Walrus Foundation", "Crux", "Avalabs",
            "Ava Labs", "Bastion", "OpenSea", "Opensea", "Sardine",
            "Jeeves", "LayerZero Labs", "Aptos Labs", "Aptoslabs",
            "Kast", "Helius", "Anza", "Wintermute", "Worldcoin", "World",
            "StreamingFast", "Streamingfast", "Kalshi", "Ondo Finance",
            "Talos", "Monad Foundation", "Nomic Foundation", "1inch Network",
            "1Inch Network", "Ripple", "Multicoin Capital", "Dragonfly",
            "Pantera Capital", "Shima Capital", "3Box Labs", "Ceramic",
            "BCB Group", "VALR", "Immutable", "Polygon", "Starkware",
            "Scroll", "Celestia", "Wormhole", "Axelar", "dYdX",
            "Bitso", "Morpho Labs", "Morpho", "Blackbird", "M^0 Labs",
            "Coinbase", "Kraken", "Gemini", "Galaxy", "Offchain Labs",
            "CoinSwitch Kuber", "CoinSwitch", "Sovrun", "Pixion Games",
            "Blockworks", "Magic Eden", "Sei Labs", "Li Fi", "Mesh",
            "Figment", "Temporal", "Lever", "Flow Blockchain",
            "OpenZeppelin", "Addressable",
        ]
        for suffix in company_suffixes:
            if title.endswith(suffix):
                title = title[:-len(suffix)].strip()
                break

        # Extract company from URL where possible
        company = ""
        for pat in [
            r"greenhouse\.io/([^/]+)/jobs",
            r"ashbyhq\.com/([^/]+)/",
            r"lever\.co/([^/]+)/",
            r"jobs\.[^/]+/companies/([^/]+)/jobs",
            r"gem\.com/([^/]+)/",
        ]:
            m = re.search(pat, href)
            if m:
                company = clean_company(m.group(1))
                break

        if is_real_job(title, href):
            jobs.append({"title": title, "company": company, "url": href,
                         "source": "HashtagWeb3"})
    return jobs


def scrape_blockchainheadhunter() -> list[dict]:
    """BlockchainHeadhunter - try multiple approaches to get jobs."""
    jobs, seen_urls = [], set()
    skip_paths = {"/for-companies", "/news", "/about", "/contact",
                  "/blog", "/education", "/jobs", "/sponsored",
                  "/apply", "/submit-cv"}
    # Try sitemap variants
    for sitemap in ["https://blockchainheadhunter.com/sitemap.xml",
                     "https://blockchainheadhunter.com/sitemap_index.xml",
                     "https://blockchainheadhunter.com/page-sitemap.xml"]:
        r = get(sitemap)
        if not r: continue
        urls = re.findall(r"<loc>(https://blockchainheadhunter\.com/[^<]+)</loc>", r.text)
        if not urls: continue
        for href in urls:
            path = "/" + href.split("blockchainheadhunter.com/")[-1].rstrip("/")
            if any(path.startswith(s) for s in skip_paths): continue
            if href.count("/") < 4: continue  # must have a slug
            norm = normalise_url(href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            slug = href.rstrip("/").split("/")[-1]
            title = re.sub(r"-\d+$", "", slug).replace("-", " ").title()
            if is_real_job(title, href):
                jobs.append({"title": title, "company": "", "url": href,
                             "source": "BlockchainHeadhunter"})
        if jobs: break
    # HTML fallback with broad selector but strict filtering
    if not jobs:
        r = get("https://blockchainheadhunter.com/jobs")
        if r:
            s = soup(r)
            for a in s.select("a[href]"):
                href = a.get("href", "")
                # Skip mailto, anchors, external links
                if href.startswith("mailto:") or href.startswith("#"): continue
                if not href.startswith("http"):
                    href = "https://blockchainheadhunter.com" + href
                if "blockchainheadhunter.com" not in href: continue
                # Skip legal/nav pages
                path = "/" + href.split("blockchainheadhunter.com/")[-1].rstrip("/")
                if any(path.startswith(sp) for sp in skip_paths): continue
                if "/legal/" in path: continue
                # Must look like a job slug: /word-word-word (at least 2 hyphens)
                if path.count("-") < 2: continue
                norm = normalise_url(href)
                if norm in seen_urls: continue
                seen_urls.add(norm)
                title = clean(a.get_text())
                # Skip nav-style short titles
                if not title or len(title) < 8: continue
                if title.lower() in {"submit your cv", "email", "terms and conditions",
                                     "privacy policy", "geobot", "post sponsored job"}:
                    continue
                if is_real_job(title, href):
                    jobs.append({"title": title, "company": "", "url": href,
                                 "source": "BlockchainHeadhunter"})
    return jobs


def scrape_bitcoinjobs() -> list[dict]:
    """BitcoinJobs uses /job-title-company slugs not /job/id paths."""
    jobs, seen_urls = [], set()
    r = get("https://bitcoinjobs.com/")
    if not r: return jobs
    s = soup(r)
    # Job cards are <a> tags linking to slugs like /software-engineer-river
    for a in s.select("a[href]"):
        href = a["href"]
        # Must be a root-level slug (not nav links)
        if not re.match(r"^/[a-z][a-z0-9-]+$", href):
            continue
        if href in ["/", "/companies", "/job-alerts", "/categories", "/post"]:
            continue
        full_href = "https://bitcoinjobs.com" + href
        norm = normalise_url(full_href)
        if norm in seen_urls: continue
        seen_urls.add(norm)
        # Get title from the h2 inside the card if possible
        h2 = a.find("h2")
        title = clean(h2.get_text()) if h2 else clean(a.get_text())
        # Get company — usually the next text node or a separate element
        company_el = a.find(string=re.compile(r"[A-Z][a-z]"))
        company = ""
        if is_real_job(title, full_href):
            jobs.append({"title": title, "company": company, "url": full_href,
                         "source": "BitcoinJobs"})
    return jobs


# ---------------------------------------------------------------------------
# Big companies - still shown but separated into their own section
# ---------------------------------------------------------------------------

BIG_COMPANIES = {
    "coinbase", "kraken", "binance", "gemini", "crypto.com", "crypto com",
    "okx", "bitfinex", "bitmex", "robinhood", "ripple", "circle",
    "galaxy", "galaxy digital", "jpmorgan", "jpmorgan chase co",
    "goldman sachs", "deloitte", "amazon", "amazon web services",
    "coindesk", "consensys", "chainalysis", "fireblocks", "anchorage",
    "anchorage digital", "bitgo", "ledger", "trezor", "polygon labs",
    "chainlink labs", "stellar development foundation", "ethereum foundation",
    "solana foundation", "sui foundation", "ava labs", "aptos labs",
    "animoca brands", "grayscale", "ark invest", "bitwise",
    "trm labs", "elliptic", "nansen", "messari",
}

# ---------------------------------------------------------------------------
# Direct company careers pages
# ---------------------------------------------------------------------------

CRYPTO_COMPANIES_GREENHOUSE = [
    # Only companies confirmed working via JSON API
    # (companies that returned 0 and are already on Ashby have been removed)
    ("Fireblocks",      "fireblocks"),
    # Moved Dec 2026 (board audit, the new board links to the company's website): Alchemy is now on Ashby.
    ("BitGo",           "bitgo"),
    ("Gensyn",          "gensyn"),
    ("Aptos Labs",      "aptoslabs"),
    # Moved Dec 2026 (board audit, the new board links to the company's website): Ava Labs is now on Ashby.
    ("Ondo Finance",    "ondofinance"),       # moved from Ashby, Dec 2026
    ("LayerZero Labs",  "layerzerolabs"),
    ("Coinbase",        "coinbase"),
    ("Ripple",          "ripple"),
    ("Gemini",          "gemini"),
    ("Nansen",          "nansen"),
    ("M^0 Labs",        "m0dbathenextthingltd"),
    ("Kalshi",          "kalshi"),
    # --- Discovered from patch list via tools/discover_patch_company_boards.py
    ("Jump Crypto",         "jumpcrypto"),
    ("OpenZeppelin",        "openzeppelin"),
    # Removed Dec 2026: ("Sonic SVM", "sonic") pointed at an unrelated
    # construction company (roles like "Plant Closeout Specialist").
    # Removed Dec 2026: ("Honeycomb Protocol", "honeycomb") is Honeycomb the
    # software monitoring company (enterprise sales roles).
    ("Eclipse",             "eclipse"),
    # Removed Dec 2026: ("Foundry Digital", "foundry") is foundryco.com, a media company.
    ("Dfinity",             "dfinity"),
    ("Figment",             "figment"),
    ("Flipside Crypto",     "flipside"),
    # Removed Dec 2026: ("Oasis", "oasis") is a physical therapy employer.
    ("Messari",             "messari"),
    ("Helium",              "helium"),
    ("Glow Wallet",         "glow"),
    ("Casa",                "casa"),
    ("Blueshift",           "blueshift"),
    # Moved Dec 2026: ("Orca", "orca") is empty here. Orca is on Ashby now.
    # Removed: Lighthouse Solana — slug 'lighthouse' on Greenhouse returns
    # ~50 jobs from an unrelated SaaS (Lighthouse Health or similar). The
    # actual Solana Lighthouse doesn't appear to host a public Greenhouse
    # board. If they spin one up later, find the real slug and re-add.
]

CRYPTO_COMPANIES_ASHBY = [
    # Native Ashby boards
    ("Uniswap",             "uniswap"),
    ("Lightspark",          "lightspark"),
    ("Sky Mavis",           "skymavis"),
    ("OP Labs",             "oplabs"),
    ("Phantom",             "phantom"),
    ("Lido",                "lido.fi"),
    ("OpenSea",             "opensea"),
    ("EigenLayer",          "eigen-labs"),
    ("Mysten Labs",         "mystenlabs"),
    ("Bastion",             "bastion"),
    ("Sardine",             "sardine"),
    # Removed Dec 2026: ("Method", "method") is a payments fintech.
    ("Walrus Foundation",   "walrus"),
    ("Solana Foundation",   "solana%20foundation"),
    ("Sui Foundation",      "sui%20foundation"),
    ("Chainalysis",         "chainalysis-careers"),
    ("Nomic Foundation",    "nomic.foundation"),
    # Removed Dec 2026: ("Crux", "cruxclimate") is a climate finance company.
    ("Monad Foundation",    "monad.foundation"),
    ("Tools for Humanity",  "tools%20for%20humanity"),
    ("Paradigm",            "paradigm"),
    ("Talos",               "talos-trading"),
    # Moved Dec 2026 (board audit, the new board links to the company's website): Ondo Finance is now on Greenhouse.
    ("Blackbird",           "blackbird-labs-inc"),
    ("Privy",               "privy"),
    ("Turnkey",             "turnkey"),
    ("Blockaid",            "blockaid"),
    # VC funds that moved from Getro to Ashby
    ("Multicoin Capital",   "multicoin-capital"),
    ("Pantera Capital",     "pantera"),
    ("Variant Fund",        "variant"),
    ("Framework Ventures",  "framework-ventures"),
    ("Outlier Ventures",    "outlierventures"),
    ("Lemniscap",           "lemniscap"),
    ("Fabric VC",           "fabric"),
    ("a16z Crypto",         "a16z-crypto"),
    # --- Discovered from patch list via tools/discover_patch_company_boards.py
    ("Backpack",            "backpack"),
    ("Helius",              "helius"),
    ("Magic Eden",          "magiceden"),
    ("Pyth Network",        "pythnetwork"),
    # Removed Dec 2026: ("Render Network", "render") is Render the cloud
    # hosting company, not the Render Network DePIN project.
    ("Squads",              "squads"),
    # Removed Dec 2026: ("Switchboard", "switchboard") is switchboardhiring.com.
    ("Syndica",             "syndica"),
    # Removed Dec 2026: ("Light Protocol", "light") is poweredbylight.com, finance software.
    # Removed Dec 2026: ("Stacks Foundation", "stacks") is stacks.ai, accounting software.
    # Removed Dec 2026: ("Aleph Zero", "aleph") is getaleph.com, finance software.
    ("Blockstream",         "blockstream"),
    ("Espresso Systems",    "espresso"),
    # Removed Dec 2026: ("Fleek", "fleek") is joinfleek.com, not the web3 Fleek.
    ("Goldsky",             "goldsky"),
    ("MetaDAO",             "metadao"),
    # Removed Dec 2026: ("Phoenix / Ellipsis", "phoenix") is a healthcare
    # employer (roles like "Bilingual Nurse Practitioner").
    # This board is Rain (rain.xyz), not Rain.fi, a different company. Named
    # Rain so copies merge under the right company (FORMER_NAMES keeps roles
    # already sent under the old name as sent).
    ("Rain",                "rain"),
    ("Subspace Network",    "subspace"),
    ("Succinct Labs",       "succinct"),
    # Removed Dec 2026: ("Foundation Devices", "foundation") is buildwithfoundation.com.
    # Removed Dec 2026: ("Dust Protocol", "dust") is Dust the AI company.
    ("Dusk Network",        "dusk"),
    ("Parity",              "parity"),
    ("Allium",              "allium"),
    # --- Discovery pass May 2026: more Solana ecosystem + adjacent
    # SVM/L2 companies from Jay's patch DB + known direct boards.
    ("Anza",                "anza"),
    ("Marinade Finance",    "marinade"),
    ("Mango Markets",       "mango"),
    ("Drift Protocol",      "drift"),
    ("Tensor",              "tensor"),
    ("Pyth Network Labs",   "pythdataassociation"),
    ("Wormhole",            "wormholelabs"),        # was "wormholefoundation" until Dec 2026
    ("Hivemapper",          "hivemapper"),
    ("Sky / MakerDAO",      "makerdao"),
    ("Sui",                 "mystenlabs"),
    # Removed Dec 2026: ("Eigen Labs", "eigenlabs") is gone. Its board,
    # "eigen-labs", is already read above as EigenLayer.
    ("Polygon Labs",        "polygon-labs"),        # was "polygontechnology" until Dec 2026
    ("Risc Zero",           "riscolabs"),
    ("Linea (ConsenSys)",   "consensys"),
    ("Optimism",            "oplabs"),
    ("Arbitrum Foundation", "offchainlabs"),
    ("Across Protocol",     "across"),
    ("Lit Protocol",        "litprotocol"),
    ("Worldcoin",           "worldcoin"),
    ("Toku",                "tokucareers"),
    ("Toggl Crypto",        "togglcrypto"),
    ("Tally",               "tallyho"),
    ("Sui Foundation",      "suifoundation"),
    # Moved here from Greenhouse and Lever, Dec 2026 (board audit, each new
    # board links to the company's website).
    ("Alchemy",             "alchemy"),
    ("Ava Labs",            "ava-labs"),
    ("Blockworks",          "blockworks"),
    ("Kamino Finance",      "kamino"),
    ("Orca",                "orca"),
]

# Lever-hosted careers boards. JSON API is public + simple.
CRYPTO_COMPANIES_LEVER = [
    # Removed Dec 2026: ("Ethena Labs", "ethena") is goethena.com, not
    # Ethena Labs the stablecoin issuer.
    ("Jito",            "jito"),
    ("MoonPay",         "moonpay"),
    ("Renegade",        "renegade"),
    # Removed Dec 2026: ("Zeta Markets", "zeta") is Zeta the Indian fintech
    # (zeta.tech), not the Solana perps exchange.
    ("InfStones",       "infstones"),
    ("Maple Finance",   "maple-finance"),
    # Removed Dec 2026: ("Basis Markets", "basis") is an advertising company.
    # --- Discovery pass May 2026
    # Helius and Squads left Lever. Their Ashby boards were already in the Ashby list.
    ("Jupiter Aggregator",    "jup"),
    ("Sanctum",               "sanctum"),
    ("Triton One",            "triton-one"),
    # Moved Dec 2026 (board audit, the new board links to the company's website): Blockworks and Kamino Finance are now on Ashby.
    ("Marinade",              "marinade-finance"),
    ("Step Finance",          "step-finance"),
    ("Star Atlas",            "staratlas"),
    ("Aurory",                "aurorystudios"),
    ("Backpack Exchange",     "backpack-exchange"),
    ("Bonk",                  "bonk"),
    ("Drift Protocol",        "drift-protocol"),
    ("OpenBook",              "openbook"),
    ("Solflare",              "solflare"),
    ("Lighthouse",            "lighthouse-protocol"),
]


def scrape_company_greenhouse(company: str, slug: str) -> list[dict]:
    """Scrape a company's Greenhouse job board via JSON API."""
    jobs = []
    r = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    if not r:
        return jobs
    try:
        data = r.json()
    except Exception:
        return jobs
    for job in data.get("jobs", []):
        title = clean(str(job.get("title", "")))
        url = job.get("absolute_url", "")
        loc = job.get("location", {})
        location = loc.get("name", "") if isinstance(loc, dict) else ""
        if not url or not is_real_job(title, url):
            continue
        if is_intern(title):
            continue
        jobs.append({
            "title": title,
            "company": company,
            "url": url,
            "location": location,
            "source": "Direct",
            "posted_at": _to_iso_date(job.get("first_published") or job.get("updated_at")),
            # Companies like Coinbase host the ad on their own site; this
            # Greenhouse link lets Jay's feed read the full ad text.
            "apply_url": f"https://job-boards.greenhouse.io/{slug}/jobs/{job.get('id')}" if job.get("id") else "",
        })
    return jobs


def scrape_company_lever(company: str, slug: str) -> list[dict]:
    """Scrape a company's Lever job board via its public JSON API.
    Endpoint returns a flat array of postings, each with hostedUrl + text
    fields. Lever doesn't expose location as a structured field, so we
    pull it from categories.location when present.
    """
    jobs: list[dict] = []
    r = get(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if not r:
        return jobs
    try:
        data = r.json()
    except Exception:
        return jobs
    if not isinstance(data, list):
        return jobs
    for posting in data:
        if not isinstance(posting, dict):
            continue
        title = clean(str(posting.get("text", "")))
        url = posting.get("hostedUrl") or posting.get("applyUrl") or ""
        if not title or not url:
            continue
        if not is_real_job(title, url):
            continue
        if is_intern(title):
            continue
        location = ""
        cats = posting.get("categories")
        if isinstance(cats, dict):
            location = str(cats.get("location") or "")
        jobs.append({
            "title": title,
            "company": company,
            "url": url,
            "location": location,
            "source": "Direct",
            "posted_at": _to_iso_date(posting.get("createdAt")),
        })
    return jobs


def scrape_company_ashby(company: str, slug: str) -> list[dict]:
    """Scrape an Ashby job board via embedded window.__appData JSON."""
    import urllib.parse
    jobs = []
    r = get(f"https://jobs.ashbyhq.com/{slug}")
    if not r:
        return jobs
    # Ashby is React-rendered; job data is embedded in a <script> tag as
    # window.__appData = { ..., "jobBoard": { "jobPostings": [...] } }
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", r.text, re.DOTALL)
    for script in scripts:
        if "jobPostings" not in script:
            continue
        try:
            # Extract the outermost JSON object by counting braces
            start = script.index("{")
            depth = 0
            end = start
            for i, c in enumerate(script[start:], start):
                if c == "{":
                    depth += 1
                elif c == "}":
                    depth -= 1
                    if depth == 0:
                        end = i + 1
                        break
            data = json.loads(script[start:end])
            postings = data.get("jobBoard", {}).get("jobPostings", [])
            decoded_slug = urllib.parse.unquote(slug)
            for job in postings:
                if not job.get("isListed", True):
                    continue
                title = clean(str(job.get("title", "")))
                job_id = job.get("id", "")
                if not title or not job_id:
                    continue
                if is_intern(title):
                    continue
                # Keep slug URL-safe: replace %20 (encoded spaces) with hyphens
                url_slug = slug.replace("%20", "-")
                url = f"https://jobs.ashbyhq.com/{url_slug}/{job_id}"
                location = job.get("locationName", "") or ""
                jobs.append({
                    "title": title,
                    "company": company,
                    "url": url,
                    "location": location,
                    "source": "Direct",
                    "posted_at": _to_iso_date(job.get("publishedDate") or job.get("publishedAt")),
                })
            break  # found the right script block
        except Exception:
            continue
    return jobs


def scrape_linkedin_playwright() -> list[dict]:
    """Headless-browser LinkedIn fetch via Playwright.

    The HTTP-only scraper below gets blocked by LinkedIn most days
    (403/999). A real browser session sidesteps that — LinkedIn serves
    the public guest job search page to actual browsers reliably.

    Playwright is optional: if it's not installed (e.g. local dev
    without it, or the GitHub Action package missing) we silently
    return [] and let the HTTP scraper try its luck instead.

    Hits the SAME keyword variants as the HTTP scraper but parses the
    rendered DOM instead of fragmenting raw HTML. Adds a 5-10s cost
    per run but typically returns 30-100 jobs vs 0 for HTTP-only.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("  [INFO] Playwright not installed — falling back to HTTP scraper", file=sys.stderr)
        return []

    jobs: list[dict] = []
    seen_urls: set[str] = set()
    # Per Jay (29 May 2026): "anything solana, SVM based with any mention
    # of it" — broader queries, not just engineering. Time filter = last
    # 24h (f_TPR=r86400) so we don't drown in stale roles.
    searches = [
        ("solana",           "solana"),
        ("svm",              "svm%20blockchain"),
        ("rust crypto",      "rust%20crypto"),
        ("anchor solana",    "anchor%20solana"),
        ("solana engineer",  "solana%20engineer"),
        ("pinocchio",        "pinocchio"),
        ("firedancer",       "firedancer"),
    ]
    list_url = (
        "https://www.linkedin.com/jobs/search/?keywords={kw}"
        "&f_TPR=r86400&position=1&pageNum=0"
    )

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            context = browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/123.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1280, "height": 900},
            )
            for label, kw in searches:
                page = context.new_page()
                try:
                    page.goto(list_url.format(kw=kw), wait_until="domcontentloaded", timeout=20000)
                    # Wait a beat for the JS-rendered list to populate;
                    # LinkedIn lazy-loads with intersection observer.
                    page.wait_for_timeout(2500)
                    cards = page.query_selector_all(
                        "ul.jobs-search__results-list > li, div.base-card"
                    )
                    accepted = 0
                    for card in cards:
                        link_el = card.query_selector("a.base-card__full-link, a.job-card-container__link")
                        if not link_el:
                            continue
                        href = (link_el.get_attribute("href") or "").strip()
                        if "?" in href:
                            href = href.split("?", 1)[0]
                        if not href or "linkedin.com/jobs/view/" not in href:
                            continue
                        if href in seen_urls:
                            continue
                        seen_urls.add(href)
                        title_el = card.query_selector(
                            "h3.base-search-card__title, .job-search-card__title"
                        )
                        company_el = card.query_selector(
                            "h4.base-search-card__subtitle, .job-search-card__subtitle a"
                        )
                        loc_el = card.query_selector(".job-search-card__location")
                        title = clean(title_el.inner_text()) if title_el else ""
                        company = clean(company_el.inner_text()) if company_el else ""
                        location = clean(loc_el.inner_text()) if loc_el else ""
                        if not title or not is_real_job(title, href):
                            continue
                        if is_intern(title):
                            continue
                        jobs.append({
                            "title": title,
                            "company": company,
                            "url": href,
                            "location": location,
                            "source": "LinkedIn",
                        })
                        accepted += 1
                    print(f"  [LinkedIn:{label}] {accepted} from {len(cards)} cards", file=sys.stderr)
                except Exception as e:
                    print(f"  [WARN] LinkedIn Playwright {label}: {e}", file=sys.stderr)
                finally:
                    page.close()
                time.sleep(2.0)
        finally:
            browser.close()

    return jobs


def scrape_linkedin_jobs() -> list[dict]:
    """Combined LinkedIn fetcher: Playwright first, HTTP fallback.

    Tries the headless-browser variant which actually returns results.
    If Playwright fails or isn't installed, falls back to the HTTP-only
    variant below (which usually returns 0 these days but won't crash).
    """
    pw_jobs = scrape_linkedin_playwright()
    if pw_jobs:
        return pw_jobs
    return _scrape_linkedin_http()


def _scrape_linkedin_http() -> list[dict]:
    """Best-effort scrape of LinkedIn's guest job-search page.

    LinkedIn aggressively rate-limits and IP-blocks (esp. from cloud
    runners like GitHub Actions). On any given day this scraper might
    return 0, 5, or rarely 20+ jobs. Built to fail silently rather than
    error — we'd rather a quiet 0 than a noisy stack trace.

    Uses the guest job search endpoint which sometimes returns HTML for
    the first few requests before serving a login wall. We hit several
    keyword variants with delays between to maximise our chances.
    """
    jobs: list[dict] = []
    seen_urls: set[str] = set()
    # Each search: (label, keywords). Time filter is last-24h (r86400).
    searches = [
        ("solana rust",      "solana%20rust"),
        ("anchor solana",    "anchor%20solana"),
        ("solana engineer",  "solana%20engineer"),
        ("rust blockchain",  "rust%20blockchain"),
    ]
    base_url = (
        "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
        "?keywords={kw}&f_TPR=r86400&position=1&pageNum=0"
    )
    blocked = False
    for label, kw in searches:
        if blocked:
            break  # don't keep hammering once we hit a block
        url = base_url.format(kw=kw)
        try:
            r = requests.get(url, headers=HEADERS, timeout=10)
        except requests.RequestException as e:
            print(f"  [INFO] LinkedIn {label}: {e}", file=sys.stderr)
            continue
        # 429 / 999 / 403 → blocked. Bail rather than burning more attempts.
        if r.status_code in (403, 429, 999):
            print(
                f"  [INFO] LinkedIn blocked us ({r.status_code}) — stopping",
                file=sys.stderr,
            )
            blocked = True
            break
        if r.status_code != 200 or not r.text:
            continue

        # The guest API returns HTML fragments — parse with BeautifulSoup.
        try:
            s = BeautifulSoup(r.text, "lxml")
        except Exception:
            continue
        cards = s.select("li, div.job-search-card")
        for card in cards:
            title_el = card.select_one(
                "h3.base-search-card__title, .job-search-card__title, a.base-card__full-link"
            )
            company_el = card.select_one(
                "h4.base-search-card__subtitle, .job-search-card__subtitle a"
            )
            link_el = card.select_one("a.base-card__full-link, a.job-search-card__link")
            if not link_el:
                continue
            href = link_el.get("href", "").strip()
            # Strip the LinkedIn tracking query params so dedup works.
            if "?" in href:
                href = href.split("?", 1)[0]
            if not href or "linkedin.com/jobs/view/" not in href:
                continue
            if href in seen_urls:
                continue
            seen_urls.add(href)
            title = clean(title_el.get_text()) if title_el else ""
            company = clean(company_el.get_text()) if company_el else ""
            if not title or not is_real_job(title, href):
                continue
            if is_intern(title):
                continue
            jobs.append({
                "title": title,
                "company": company,
                "url": href,
                "location": "",
                "source": "LinkedIn",
            })
        time.sleep(2.0)  # be polite, lower chance of triggering block
    return jobs


def scrape_wellfound() -> list[dict]:
    """Wellfound - try role-specific crypto searches."""
    jobs, seen_urls = [], set()
    # Wellfound blocks generic scrapers but specific role searches sometimes work
    searches = [
        "https://wellfound.com/role/r/blockchain-engineer",
        "https://wellfound.com/role/r/web3",
        "https://wellfound.com/role/r/defi",
        "https://wellfound.com/role/r/crypto",
    ]
    for url in searches:
        r = get(url)
        if not r: continue
        s = soup(r)
        for a in s.select("a[href*='/jobs/']"):
            title = clean(a.get_text())
            href = a.get("href", "")
            if not href.startswith("http"):
                href = "https://wellfound.com" + href
            if "wellfound.com" not in href: continue
            norm = normalise_url(href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            if is_real_job(title, href) and not is_intern(title):
                jobs.append({"title": title, "company": "",
                             "url": href, "source": "Wellfound"})
        time.sleep(1)
    return jobs


def scrape_workatastartup() -> list[dict]:
    """Y Combinator Work at a Startup - crypto/blockchain filter."""
    jobs, seen_urls = [], set()
    urls = [
        "https://www.workatastartup.com/jobs?industry=crypto",
        "https://www.workatastartup.com/jobs?industry=blockchain",
        "https://www.workatastartup.com/jobs?q=crypto",
        "https://www.workatastartup.com/jobs?q=web3",
    ]
    for page_url in urls:
        r = get(page_url)
        if not r: continue
        s = soup(r)
        for a in s.select("a[href*='/jobs/']"):
            title = clean(a.get_text())
            href = a.get("href", "")
            if not href.startswith("http"):
                href = "https://www.workatastartup.com" + href
            if "workatastartup.com" not in href: continue
            norm = normalise_url(href)
            if norm in seen_urls: continue
            seen_urls.add(norm)
            if is_real_job(title, href) and not is_intern(title):
                company = ""
                parent = a.find_parent()
                if parent:
                    for sib in parent.find_all(string=True):
                        t = sib.strip()
                        if t and t != title and 2 < len(t) < 60:
                            company = t
                            break
                jobs.append({"title": title, "company": company,
                             "url": href, "source": "YC Startups"})
        time.sleep(1)
    return jobs


# ---------------------------------------------------------------------------
# New sources (Jay, 28 Dec 2026). The company job boards fixed in Dec and the two job
# sites whose full ads can now be read bring roles that were already open.
# On the first run that can read the Sheet, those go in one catch-up file per
# feed (Jay's and Hugo's, with the usual Patch split) instead of the daily
# message: 3 months old at most, older ones counted in the file, never sent.
# Roles first posted in the last 2 days go in the daily message as normal.
# ---------------------------------------------------------------------------

SOURCES_CATCH_UP_VERSION = 1
NEW_SOURCE_BOARDS: set[tuple[str, str]] = {         # (job board, board name) fixed in Dec 2026
    ("ashby", "alchemy"), ("ashby", "ava-labs"), ("greenhouse", "ondofinance"), ("ashby", "polygon-labs"),
    ("ashby", "blockworks"), ("ashby", "kamino"), ("ashby", "orca"), ("ashby", "wormholelabs"),
}
NEW_SOURCE_SITES = {"ClawJobs", "MyWeb3Jobs"}
CATCH_UP_FRESH_DAYS = 2
CATCH_UP_MAX_DAYS = 90
JAY_OLD_NEW_SOURCE: list[str] = []      # roles from new sources Jay's selection hid as over 3 months


def _flag_new_source(jobs: list[dict], kind: str, slug: str) -> None:
    if (kind, slug) in NEW_SOURCE_BOARDS:
        for job in jobs:
            job["_new_source"] = True


def split_new_source_catch_up(candidates: list[dict], today: str) -> tuple[list[dict], list[dict], list[dict]]:
    """(the rest, catch-up roles, roles left out as over 3 months old).
    A role is in the catch-up when a copy came from a new source and it
    wasn't first posted in the last CATCH_UP_FRESH_DAYS days."""
    rest, catch_up, too_old = [], [], []
    for job in candidates:
        posted = job.get("posted_at") or ""
        age = _days_between(posted[:10], today) if posted else None
        if not job.get("_new_source") or (age is not None and age <= CATCH_UP_FRESH_DAYS):
            rest.append(job)
        elif age is not None and age > CATCH_UP_MAX_DAYS:
            too_old.append(job)
        else:
            catch_up.append(job)
    return rest, catch_up, too_old


def scrape_direct_companies() -> list[dict]:
    """Scrape all known crypto company job boards directly."""
    all_jobs = []
    total = len(CRYPTO_COMPANIES_GREENHOUSE) + len(CRYPTO_COMPANIES_ASHBY) + len(CRYPTO_COMPANIES_LEVER)
    print(f"→ Direct company boards ({total} companies)...", file=sys.stderr)

    for company, slug in CRYPTO_COMPANIES_GREENHOUSE:
        try:
            jobs = scrape_company_greenhouse(company, slug)
            _flag_new_source(jobs, "greenhouse", slug)
            all_jobs.extend(jobs)
        except Exception as e:
            print(f"  [WARN] {company}: {e}", file=sys.stderr)
        time.sleep(0.3)

    for company, slug in CRYPTO_COMPANIES_ASHBY:
        try:
            jobs = scrape_company_ashby(company, slug)
            _flag_new_source(jobs, "ashby", slug)
            all_jobs.extend(jobs)
        except Exception as e:
            print(f"  [WARN] {company}: {e}", file=sys.stderr)
        time.sleep(0.3)

    for company, slug in CRYPTO_COMPANIES_LEVER:
        try:
            jobs = scrape_company_lever(company, slug)
            _flag_new_source(jobs, "lever", slug)
            all_jobs.extend(jobs)
        except Exception as e:
            print(f"  [WARN] {company}: {e}", file=sys.stderr)
        time.sleep(0.3)

    return all_jobs


_INTERN_RE = re.compile(r"\b(?:interns?|internships?|co-?op|students?|campus|apprentices?|apprenticeships?|"
                        r"fellowships?|graduate (?:program|programme|scheme)|summer analyst)\b", re.IGNORECASE)


def is_intern(title: str) -> bool:
    """Intern, campus and student roles (Jay, 16 Dec 2026: not real hires
    for him). Whole words, so "International" and "Internal" roles stay."""
    return bool(_INTERN_RE.search(title or ""))


# General applications aren't real roles (Jay, 16 Dec 2026), such as
# "Don't See A Perfect Fit?" and "Join our talent network".
_GENERAL_APPLICATION_RE = re.compile(
    r"\b(?:don.?t|do not|didn.?t|can.?t|cannot) (?:see|find)\b.{0,30}\b(?:fit|role|job|position|opening)s?\b|"
    r"\b(?:general|open|spontaneous|speculative|unsolicited) applications?\b|"
    r"\btalent (?:network|pool|community|collective)\b|\bfuture (?:opportunities|openings|roles)\b|"
    r"^(?:join|connect with) (?:us|our|the)\b.{0,40}\b(?:team|talent|community)\s*[!.?]*$",
    re.IGNORECASE)


def is_general_application(title: str) -> bool:
    return bool(_GENERAL_APPLICATION_RE.search((title or "").strip()))


class Blocklist:
    """Companies and title starts that never reach anyone (Jay, 22 Dec
    2026). The rows come from the Sheet's Blocked tab, or the built-in list
    on a day the Sheet can't be read."""

    def __init__(self, rows):
        self.companies: list[tuple[str, str, list[str]]] = []
        self.titles: list[str] = []
        for row in rows or ():
            name = (row.get("Company") or "").strip()
            start = (row.get("Title starts with") or "").strip().lower()
            if name:
                self.companies.append((exact_company_key(name), normalise_company(name), _name_words(name)))
            if start:
                self.titles.append(re.sub(r"\s+", " ", start))

    def reason(self, company: str, title: str = "") -> str:
        """"company" or "title" when blocked, else ""."""
        if company and self.blocks_company(company):
            return "company"
        t = re.sub(r"\s+", " ", (title or "").strip().lower())
        if t and any(t.startswith(p) for p in self.titles):
            return "title"
        return ""

    def blocks_company(self, company: str) -> bool:
        exact, loose, words = exact_company_key(company), normalise_company(company), _name_words(company)
        for b_exact, b_loose, b_words in self.companies:
            if (exact and exact == b_exact) or (loose and loose == b_loose) or (
                    b_words and words[:len(b_words)] == b_words):
                return True
        return False


def _name_words(name: str) -> list[str]:
    return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split()


def _feed_sheet(env=None):
    """Jay's Sheet for the feed, or None (no secrets, as in a test run, or
    it can't be opened). Never raises."""
    from sheet import open_sheet
    import os
    try:
        return open_sheet(env if env is not None else os.environ)
    except Exception as e:  # noqa: BLE001
        print(f"  Sheet unreadable ({type(e).__name__})", file=sys.stderr)
        return None


def load_blocklist(book) -> tuple["Blocklist", str]:
    """(the block list, where it came from) for the log. Never raises."""
    from sheet import BLOCKED_SEED
    if book is not None:
        try:
            return Blocklist(book.blocked()), "the Sheet's Blocked tab"
        except Exception as e:  # noqa: BLE001  the built-in list keeps the run going
            print(f"  Blocked tab unreadable ({type(e).__name__}), using the built-in list", file=sys.stderr)
    return Blocklist(BLOCKED_SEED), "the built-in list"


def load_watcher_sent(book) -> set[str]:
    """Ids of roles the BD watcher already sent Jay, from its memory tab.
    Read just before Jay's roles are picked, so a watcher run that finished
    while the feed was reading job boards still counts. Never raises."""
    if book is None:
        return set()
    try:
        return {rec.get("Key", "") for rec in book.memory().records()
                if rec.get("Kind") == WATCHER_SENT_KIND and rec.get("Key")}
    except Exception as e:  # noqa: BLE001
        print(f"  Watcher memory unreadable ({type(e).__name__})", file=sys.stderr)
        return set()


BLOCKLIST = None      # set by run() or the watcher. None means the built-in list.


def blocklist() -> "Blocklist":
    global BLOCKLIST
    if BLOCKLIST is None:
        from sheet import BLOCKED_SEED
        BLOCKLIST = Blocklist(BLOCKED_SEED)
    return BLOCKLIST


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

SCRAPERS = [
    # Pure web3 job boards
    scrape_ethereumjobboard,
    scrape_talentweb3,
    scrape_myweb3jobs,
    scrape_defi_jobs,
    # scrape_hashtagweb3  — fully JS-rendered, 0 links in HTML, needs headless browser
    # VC portfolio boards (Getro-powered — confirmed working)
    scrape_safary,
    scrape_bitkraft,
    scrape_delphi,
    scrape_galaxy_vc,
    scrape_jump,
    scrape_polychain,
    scrape_coinfund,
    scrape_electric,
    scrape_dragonfly,
    scrape_blockchain_assoc,
    # Ecosystem boards (Getro-powered — confirmed working)
    scrape_solana_jobs,
    # Aggregators
    scrape_cryptojobslist,
    scrape_cryptocurrencyjobs,
    scrape_remote3,
    scrape_web3career,
    # Direct company boards (Greenhouse JSON API + Ashby appData)
    scrape_direct_companies,
    # Best-effort LinkedIn (often blocked; degrades gracefully to 0)
    scrape_linkedin_jobs,
    # Additional boards
    scrape_blockchain_works,
    scrape_builtin_web3,
    scrape_crypto_jobs_ch,
    scrape_venturecapitalcareers,
    scrape_defi_jobs_xyz,
    scrape_cryptojobs_com,
    # Removed (broken/blocked):
    # scrape_bitcoinerjobs   — API now requires key
    # scrape_bitcoinjobs     — silent 0, site restructured
    # scrape_stablecoin_jobs — domain offline
    # scrape_blockchainheadhunter — all sitemaps 404
    # scrape_jobstash        — DNS failure (domain gone)
    # scrape_cryptodotjobs   — 500 Internal Server Error
    # scrape_cryptojobshub   — 502 Bad Gateway
    # scrape_wellfound       — 403 Forbidden
    # scrape_beincrypto      — 403 Forbidden
    # scrape_workatastartup  — 0 results, JS-rendered
    # scrape_blockchainjobseurope — 0 results
    # scrape_multicoin/framework/outlier/variant/pantera/lemniscap/fabric_vc
    #   — Getro now blocks scraping; these funds now in CRYPTO_COMPANIES_ASHBY
    # scrape_avax/scrape_ton — Getro blocks; Ashby boards have 0 jobs currently
    # scrape_a16z_crypto     — moved to CRYPTO_COMPANIES_ASHBY
    # scrape_base_hirechain  — different platform (hirechain.io), no public API
]

# ---------------------------------------------------------------------------
# Profiles — multi-recipient fan-out
# ---------------------------------------------------------------------------
# Each profile gets:
#   - its own seen-jobs file (independent dedup)
#   - its own jobs digest text file (sent to its own Telegram chat)
#   - a filter that decides which scraped jobs land in its digest
#
# Workflow reads the digest files and uses the chat_id_env value to look up
# the secret holding that person's Telegram chat ID.

# Solana ecosystem allowlist — any job from these companies passes Jay's
# filter even if the title doesn't mention solana/rust/anchor/etc. So a
# Phantom product designer or a Jupiter BD role still surfaces. Lowercased
# for case-insensitive match. Expand this set rather than the keyword list
# whenever a new Solana-native company shows up.
SOLANA_ECOSYSTEM_COMPANIES: set[str] = {
    # Foundation / core protocol
    "solana foundation", "solana labs", "solana mobile", "anza",
    "firedancer", "jump crypto", "douro labs", "syndica",
    # Validator / infra / RPC
    "jito", "jito labs", "jito network", "jito foundation",
    "helius", "helius labs", "triton", "triton one", "triton.one",
    "blockdaemon", "shyft", "genesysgo", "quicknode",
    # Wallets
    "phantom", "phantom technologies", "backpack", "backpack exchange",
    "solflare", "glow", "ottr", "tiplink", "decaf wallet",
    # DEX / AMM / order books
    "jupiter", "jupiter exchange", "raydium", "orca", "saber",
    "openbook", "phoenix", "ellipsis labs", "drift", "drift protocol",
    "drift trade", "zeta markets", "mango", "mango markets",
    "cypher", "cypher protocol", "01 protocol", "01 exchange",
    "tensor", "tensor foundation", "tensor.trade", "magic eden",
    "hadeswap", "hyperspace", "solanart", "holaplex",
    # Lending / liquid staking / yield
    "kamino", "kamino finance", "marginfi", "mrgn", "mrgn labs",
    "solend", "larix", "apricot finance", "marinade", "marinade finance",
    "sanctum", "blazestake", "jpool", "spool", "lido on solana",
    "tulip", "francium", "hubble protocol", "uxd protocol",
    # Oracles / data
    "pyth", "pyth network", "switchboard", "switchboard labs",
    "chainlink solana",
    # NFTs / creator
    "metaplex", "metaplex foundation", "metaplex studios", "drip haus",
    "drip", "monkedao", "famous fox federation", "claynosaurz",
    "okay bears", "magic eden", "tensor",
    # Gaming / consumer
    "star atlas", "aurory", "stepn", "audius", "matrica labs",
    "bitsong", "fimo", "pump.fun", "moonshot.money", "moonshot",
    # DePIN
    "helium", "nova labs", "render network", "hivemapper",
    "grass", "grass.io", "dawn", "dawn internet", "wifimap",
    "natix", "powerledger",
    # Trading / market making (Solana-heavy)
    "wintermute", "jane street solana", "flowtraders",
    # Memecoin / treasury
    "bonk", "bonk inu", "bonk foundation", "dogwifhat",
    # Stablecoin / payments
    "perena", "elixir", "ondo finance",  # multichain but heavy on Solana
    "sphere labs",
    # Cross-chain bridges
    "wormhole", "wormhole foundation", "debridge", "allbridge",
    # Tooling / dev infra
    "squads", "squads protocol", "squads labs", "crossmint",
    "privy", "turnkey", "blowfish", "bonfida", "step finance",
    "fragmetric", "hxro", "hxro network", "lulo", "realms",
    "saros", "saros finance", "psyfi", "psyoptions", "friktion",
    "cega", "streamflow", "cardinal", "lighthouse solana",
    "modular cloud", "shyft technologies",
    # Older identifiers kept for legacy match
    "bitsadmin", "bitsadminteam",
    # --- Additions May 2026 — recent SVM/Solana ecosystem launches +
    # companies on Jay's patch DB that weren't here yet.
    "eclipse", "eclipse labs", "eclipse foundation",
    "sonic svm", "sonic labs",
    "monad", "monad labs", "monad foundation",
    "berachain", "berachain foundation",
    "succinct", "succinct labs",
    "fragmetric", "fragmetric labs",
    "drift labs", "drift foundation",
    "marginfi labs", "marginfi network",
    "tensor labs", "tensor protocol",
    "ondo labs", "ondo finance labs",
    "openserv", "openserv labs",
    "alephium", "alephium foundation",
    "chainflip", "chainflip labs", "chainflip foundation",
    "lighthouse labs",
    "magic eden labs",
    "kamino lend", "kamino swap",
    "perena labs", "perena finance",
    "render labs", "render foundation",
}

# Substring keywords — terms with no realistic false-positive in a job
# title or description. Per Jay (29 May 2026): "anything solana, SVM
# based with any mention of it" — we want any role mentioning these,
# not just engineering. So we now also check the job description /
# body text when available, not only title+company.
JAY_KEYWORDS_SUBSTR: tuple[str, ...] = (
    "solana", "anchor framework", "pinocchio", "sealevel", "spl token",
    "geyser", "solana program", "agave validator", "firedancer",
    "anza protocol", "svm based", "svm-based", "svm chain",
    "solana virtual machine", "solana ecosystem",
)

# Regex word-boundary patterns for terms that need it to avoid false
# positives ("rust" in "trust", "svm" in "TSVM" etc) but still catch
# variations like "(Rust)", "Rust-based", "Rust/Go", "Anchor".
JAY_KEYWORDS_REGEX = re.compile(
    r"\b(rust|svm|anchor)\b",
    re.IGNORECASE,
)

# Jay's personal market-mapping digest. Not actively looking but wants
# to see what's out there over time. Matches internal-recruitment,
# people, chief-of-staff, BD / sales / partnerships / growth roles
# across the whole crypto space (any chain, not Solana-scoped).
# is_web3_relevant() already filters out non-crypto roles upstream.
JAY_PERSONAL_REQUIRE_ANY: tuple[str, ...] = (
    # Talent / recruitment / people
    "talent acquisition",
    "head of talent",
    "director of talent",
    "talent lead",
    "talent partner",
    "head of recruiting",
    "head of recruitment",
    "director of recruiting",
    "director of recruitment",
    "recruitment manager",
    "recruiting manager",
    "recruitment lead",
    "recruiting lead",
    "senior recruiter",
    "lead recruiter",
    "principal recruiter",
    "staff recruiter",
    "technical recruiter",
    "technical sourcer",
    "senior sourcer",
    "head of people",
    "people operations",
    "people partner",
    "chief people officer",
    " chro",
    "head of hr",
    # Chief of staff
    "chief of staff",
    "chief-of-staff",
    # BD / sales / partnerships / growth / revenue
    "business development",
    " bd manager",
    "head of business development",
    "director of business development",
    " bd lead",
    "head of bd",
    "sales manager",
    "sales lead",
    "head of sales",
    "director of sales",
    "vp sales",
    "vp of sales",
    "account executive",
    "head of partnerships",
    "director of partnerships",
    "partnerships manager",
    "partnerships lead",
    "head of growth",
    "director of growth",
    "growth lead",
    "head of revenue",
    "chief revenue officer",
    " cro ",
    "revenue operations",
)

# Hugo covers Rust across the whole crypto space EXCEPT Solana —
# Jay owns that lane. Carve-out: a role lands in Hugo's digest when
# the title/company mentions Rust (word boundary) AND there's no
# Solana signal in the title/company AND the company isn't on the
# Solana-ecosystem allowlist.
#
# Word boundary on "rust" avoids "trust" / "trusted" false positives
# while still catching "(Rust)", "Rust-based", "Rust/Go".
HUGO_KEYWORDS_REGEX = re.compile(r"\b(rust)\b", re.IGNORECASE)

# Solana markers used to EXCLUDE roles from Hugo's digest.
#
# Split into two groups for correctness:
#   - HUGO_SOLANA_EXCLUDE_PHRASES: multi-word phrases, substring match
#     safe because collisions are rare.
#   - HUGO_SOLANA_EXCLUDE_REGEX: single tokens that need word boundaries
#     ("anchor" shouldn't match "anchorage", "svm" shouldn't match
#     "nasvm", "jito" shouldn't match "jitosolpool", "agave" shouldn't
#     match "agavecompany" etc.)
HUGO_SOLANA_EXCLUDE_PHRASES: tuple[str, ...] = (
    "spl token",
    "solana program",
    "solana virtual machine",
    "solana ecosystem",
    "solana foundation",
    "solana labs",
    "solana mobile",
)
HUGO_SOLANA_EXCLUDE_REGEX = re.compile(
    r"\b(solana|svm|anchor|pinocchio|sealevel|geyser|firedancer|agave|jito|anza|saga)\b",
    re.IGNORECASE,
)


def _haystack(job: dict) -> str:
    """Lowercased title + company string for keyword matching.

    Used for cheap first-pass matching and for exclusion checks (so a
    tangential Solana mention in a Reth job description doesn't push
    the role out of Hugo's digest)."""
    return f"{job.get('title', '')} {job.get('company', '')}".lower()


# =============================================================================
# Description fetching — for ATS-sourced jobs (Greenhouse / Lever / Ashby)
#
# Many crypto Rust roles are titled "Software Engineer" or "Backend Engineer"
# with Rust only mentioned in the JD body. To catch those for Jay + Hugo we
# fetch the full description from the per-job ATS endpoint on demand, cache
# it on the job dict (`job["_description"]`), and expose it via
# `_deep_haystack(job)` for keyword matching.
#
# Lazy + cached: _description_for() returns "" if the ATS can't be detected
# from the URL (so most LinkedIn / aggregator jobs stay title-only — those
# APIs are too varied to deep-fetch reliably). First call per job fetches,
# subsequent calls return the cached string.
# =============================================================================

_GREENHOUSE_URL_RE = re.compile(
    r"https?://(?:boards(?:-api)?\.greenhouse\.io|job-boards(?:-api)?\.(?:greenhouse\.io|eu\.greenhouse\.io))/(?:embed/job_app\?token=|v1/boards/)?([a-z0-9_-]+)(?:/jobs|/embed/job_app)?/(?:gh_jid=|)?(\d+)",
    re.IGNORECASE,
)
_LEVER_URL_RE = re.compile(
    r"https?://jobs\.(?:eu\.)?lever\.co/([^/]+)/([0-9a-f-]{36})",
    re.IGNORECASE,
)
_ASHBY_URL_RE = re.compile(
    r"https?://(?:jobs|api)\.ashbyhq\.com/(?:posting-api/job-board/)?([^/]+)/([0-9a-f-]{36})",
    re.IGNORECASE,
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_HTML_ENTITY_RE = re.compile(r"&(nbsp|amp|lt|gt|quot|apos|#\d+);")


def _strip_html(s: str) -> str:
    """Cheap HTML → plain text. Not perfect but good enough for keyword hits."""
    if not s:
        return ""
    s = _HTML_TAG_RE.sub(" ", s)
    s = _HTML_ENTITY_RE.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _fetch_description_greenhouse(slug: str, job_id: str) -> str:
    try:
        r = get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}")
        if r is None or r.status_code != 200:
            return ""
        data = r.json()
        return _strip_html(data.get("content", "") or "")
    except Exception:
        return ""


def _fetch_description_lever(slug: str, job_id: str) -> str:
    try:
        r = get(f"https://api.lever.co/v0/postings/{slug}/{job_id}")
        if r is None or r.status_code != 200:
            return ""
        data = r.json()
        chunks: list[str] = [
            _strip_html(data.get("description", "") or ""),
            _strip_html(data.get("additional", "") or ""),
        ]
        for lst in data.get("lists", []) or []:
            chunks.append(_strip_html(lst.get("text", "") or ""))
            chunks.append(_strip_html(lst.get("content", "") or ""))
        return " ".join(c for c in chunks if c)
    except Exception:
        return ""


def _fetch_description_ashby(slug: str, job_id: str) -> str:
    """Ashby's per-job API answers 401 Unauthorized (it never worked), so read
    the company's public board feed instead and pick the ad by id. The feed
    is fetched once per company per run and shared with Jay's feed. Plain
    get(), so Hugo's and jay_personal's reads don't use Jay's read budget."""
    try:
        board = _ashby_board(slug, fetch=get)
        rec = (board or {}).get(job_id.lower())
        if not rec:
            return ""
        txt = rec.get("descriptionPlain") or ""
        if not txt:
            txt = _strip_html(rec.get("descriptionHtml", "") or "")
        return txt
    except Exception:
        return ""


def _description_for(job: dict) -> str:
    """Return the job description (lowercase, stripped), lazily fetched + cached.

    Returns "" when the source URL isn't a recognised ATS (so we don't blow
    time on LinkedIn / aggregator URLs where there's no cheap deep-fetch)."""
    if "_description" in job:
        return job["_description"]
    url = job.get("url", "") or ""
    desc = ""
    if m := _GREENHOUSE_URL_RE.search(url):
        desc = _fetch_description_greenhouse(m.group(1), m.group(2))
    elif m := _LEVER_URL_RE.search(url):
        desc = _fetch_description_lever(m.group(1), m.group(2))
    elif m := _ASHBY_URL_RE.search(url):
        desc = _fetch_description_ashby(m.group(1), m.group(2))
    desc_lower = desc.lower() if desc else ""
    job["_description"] = desc_lower
    return desc_lower


def _deep_haystack(job: dict) -> str:
    """Lowercased title + company + description (lazy-fetched for ATS jobs).

    Used for INCLUSION matching when the title-only haystack misses. Keep
    exclusion checks on `_haystack` so a tangential Solana mention in a
    description doesn't wrongly carve a non-Solana role out of Hugo's digest.
    """
    return f"{_haystack(job)} {_description_for(job)}"


# =============================================================================
# Jay's feed (profile "jay"), rules from CLAUDE.md (Dec 2026)
#
# A role is shown when its TITLE or FULL DESCRIPTION mentions Solana or Rust
# (whole word) and the role or company is crypto. Company names are never
# searched for keywords. "Anchor" only counts as the Solana framework.
#
# Everything in this section runs on Jay's own copy of each job, so the
# Hugo and jay_personal profiles see exactly the same jobs as before.
# =============================================================================

from company_names import exact_company_key, normalise_company

JAY_FEED_VERSION = 3   # 3: the Patch split (22 Dec 2026). Big first batches go as one file

# Boards that only list crypto roles (on top of PURE_CRYPTO_SOURCES, which
# Hugo's feed also uses and is left alone). A role on one of these has
# crypto context even if the ad itself never says "crypto". Generalist VC
# boards (Octopus Ventures, BITKRAFT, Fabric VC ...) are deliberately left
# out: there the ad itself has to show crypto.
JAY_CRYPTO_BOARD_SOURCES = {
    # Getro boards
    "SolanaJobs", "Safary", "Delphi Ventures", "Galaxy Ventures",
    "Jump Crypto", "Polychain", "CoinFund", "Electric Capital", "Dragonfly",
    "Blockchain Association",
    # Crypto-only job sites
    "DeFiJobsXYZ", "ClawJobs", "Remote3", "CryptoJobs.com", "Crypto.jobs", "CryptoJobsHub",
    "Jobstash", "StablecoinJobs",
    # The BD watcher (bd-watcher/watch.py) only reads companies Jay chose
    # as crypto targets or clients, so the company itself is crypto. The
    # role still has to mention Solana, Rust or the Anchor framework.
    "BD watcher",
}
WATCHER_SOURCE = "BD watcher"
# Boards renamed after roles were already sent under the old name. Ids made
# with the old name still count as seen, so those roles aren't sent again.
FORMER_NAMES = {"Rain": ("Rain.fi",)}
# The kind of row in the Sheet's "Watcher memory" tab that records a role the
# watcher sent Jay, keyed by this feed's id for it (Jay, 22 Dec 2026).
WATCHER_SENT_KIND = "sent"

JAY_SOLANA_RE = re.compile(
    r"\bsolana\b|\bfiredancer\b|\bsealevel\b|\bpinocchio\b|\bspl[\s-]tokens?\b"
    r"|\bagave validator\b|\bsvm[\s-](?:based|chain|compatible|rollup|l2)\b",
    re.IGNORECASE,
)
JAY_RUST_RE = re.compile(r"\brust\b", re.IGNORECASE)
JAY_ANCHOR_PHRASE_RE = re.compile(
    r"\banchor[\s-]+framework\b|\banchor[-_]lang\b"
    r"|\b(?:rust|solana)\s*/\s*anchor\b|\banchor\s*/\s*(?:rust|solana)\b"
    r"|\banchor\s*\(\s*solana\s*\)",
    re.IGNORECASE,
)
_ANCHOR_WORD_RE = re.compile(r"\banchor\b", re.IGNORECASE)
_ANCHOR_NAME_RE = re.compile(r"\banchor\s+(?:protocol|co-?living)\b", re.IGNORECASE)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+|•|;")

# Words that show a role or ad is about crypto. Word boundaries throughout,
# and no ordinary-English words (no "consensus", "wallet", "custody").
JAY_CRYPTO_CONTEXT_RE = re.compile(
    r"\b(?:blockchains?|web\s?3|crypto|cryptocurrenc(?:y|ies)|defi|dapps?"
    r"|smart[\s-]contracts?|on[\s-]?chain|stablecoins?|tokenomics|nfts?"
    r"|solidity|ethereum|bitcoin|digital[\s-]assets?|layer[\s-]?[12]|rollups?"
    r"|zero[\s-]knowledge|zk[\s-]?(?:proofs?|snarks?|rollups?)|staking|evm"
    r"|dex|depin|rwas?|tokeni[sz]ation|solana)\b",
    re.IGNORECASE,
)

JAY_MAX_AGE_DAYS = 90            # Jay: roles posted over 3 months ago never show
JAY_STRUGGLING_DAYS = 60         # roles open 2 to 3 months get the struggling flag
JAY_REPOST_MIN_DAYS = 14         # ignore id changes within two weeks
JAY_CHECKED_TTL_DAYS = 30        # re-read rejected ads after a month
JAY_MAX_DESCRIPTION_FETCHES = 1500
JAY_HOST_DELAY = 0.5             # seconds between reads of the same site
JAY_SLOW_HOSTS = {"www.linkedin.com": 2.0, "linkedin.com": 2.0}  # same pace as the LinkedIn search
BACKLOG_MIN_JOBS = 15


def _strip_places(text: str) -> str:
    """Remove place names like "Solana Beach" so they can't count as Solana."""
    for pat in SOLANA_AS_PLACE_PATTERNS:
        text = pat.sub(" ", text)
    return text


def jay_keyword_hits(text: str) -> set[str]:
    """Which of solana / rust / anchor (the framework) a piece of text mentions."""
    text = _strip_places(text or "")
    hits: set[str] = set()
    if JAY_SOLANA_RE.search(text):
        hits.add("solana")
    if JAY_RUST_RE.search(text):
        hits.add("rust")
    if JAY_ANCHOR_PHRASE_RE.search(text):
        hits.add("anchor")
    elif _ANCHOR_WORD_RE.search(text):
        for sentence in _SENTENCE_SPLIT_RE.split(text):
            if (_ANCHOR_WORD_RE.search(sentence) and not _ANCHOR_NAME_RE.search(sentence)
                    and (JAY_SOLANA_RE.search(sentence) or JAY_RUST_RE.search(sentence))):
                hits.add("anchor")
                break
    return hits


# Jay, 17 Dec 2026: "SVM" on its own counts too (the Solana Virtual
# Machine), except in a sentence about machine learning, where SVM is a
# support vector machine.
JAY_SVM_RE = re.compile(r"\bsvms?\b", re.IGNORECASE)
_ML_SVM_RE = re.compile(r"support[\s-]vector|machine[\s-]learning|random[\s-]forests?|xgboost|scikit"
                        r"|regression|classifiers?|neural|k-?means|\bml\b", re.IGNORECASE)
JAY_SOLANA_WORDS = {"solana", "svm", "anchor"}


def jay_solana_hits(text: str) -> set[str]:
    """Which of solana / svm / anchor (the framework) a piece of text
    mentions. This is Jay's rule (a) from 17 Dec: a role that mentions one
    of them comes to Jay, whatever the company. Rust alone doesn't count."""
    text = _strip_places(text or "")
    hits = jay_keyword_hits(text) & JAY_SOLANA_WORDS
    if "svm" not in hits and JAY_SVM_RE.search(text):
        for sentence in _SENTENCE_SPLIT_RE.split(text):
            if JAY_SVM_RE.search(sentence) and not _ML_SVM_RE.search(sentence):
                hits.add("svm")
                break
    return hits


# ---------------------------------------------------------------------------
# The Patch split (Jay, 17 and 22 Dec 2026): "I keep Solana, Hugo gets
# non-Solana Rust." A role comes to Jay by one of three routes:
#   a  its title or ad mentions Solana, SVM or Anchor (the framework)
#   b  its company's Patch (Sheet, Targets or Clients tab) is Jay
#   c  its company is on jobs.solana.com and isn't marked Hugo
# Routes b and c have no 3-month limit (old roles show "open since").
# ---------------------------------------------------------------------------

import patches  # noqa: E402

PATCHES = None                    # patches.Lookup from the Sheet, None when it can't be read
SOLANA_BOARD_KEYS: set = set()    # companies with roles on jobs.solana.com today (exact keys)
JAY_TAKEN: set = set()            # _jid of every copy of a role that went to Jay this run
JAY_NOT_JAYS: set = set()         # _jid of copies Jay's feed read and turned down this run
JAY_RUST_FOR_HUGO: set = set()    # _jid of crypto roles Jay's reading found Rust (not Solana) in
JAY_COMPANY_ROUTES = ("b", "c")
PATCH_SPLIT_FROM = ""             # first day of the split: Jay's earlier roles were picked by the old rule
JAY_AGE_RULE_FROM = "2026-12-15"  # the 3-month rule started: older roles seen after this were hidden, not sent
JAY_CATCH_UP_DAYS = 28            # the catch-up leaves out roles Jay was sent in the last four weeks
HUGO_CATCH_UP_READS = 400         # ads read once for Hugo's catch-up of the Rust roles only Jay had


def patches_words() -> set[str]:
    return set(JAY_SOLANA_WORDS)


def company_patch(company: str) -> str:
    """Jay, Hugo, check or "" (not on the Sheet, or the Sheet unreadable)."""
    return PATCHES.get(company) if PATCHES is not None and company else ""


def on_solana_board(job: dict) -> bool:
    return job.get("source") == "SolanaJobs" or exact_company_key(job.get("company", "")) in SOLANA_BOARD_KEYS


def jay_company_route(job: dict) -> str:
    """b when the company's Patch is Jay, c when it is on jobs.solana.com
    and not marked Hugo, else ""."""
    patch = company_patch(job.get("company", ""))
    if patch == patches.JAY:
        return "b"
    if patch != patches.HUGO and on_solana_board(job):
        return "c"
    return ""


def routes_to_jay(job: dict, jay_seen: dict | None = None) -> bool:
    """True when a role is Jay's under the Patch split, so it stays out of
    Hugo's feed. Uses what Jay's feed decided this run, then Jay's record
    (roles sent since the split began), then the company and the words in
    the title and any ad already read."""
    jid = job["_jid"]
    if jid in JAY_TAKEN:
        return True
    if jid in JAY_NOT_JAYS:
        return False
    if jay_seen:
        dates = [jay_seen[i] for i in (jid, *(job.get("_alt_jids") or ())) if i in jay_seen]
        if dates and PATCH_SPLIT_FROM and min(dates) >= PATCH_SPLIT_FROM:
            return True
    if jay_company_route(job):
        return True
    text = " ".join([job.get("title", ""), job.get("_description", ""),
                     _JAY_DESC_CACHE.get(job.get("url", ""), ("", {}))[0]])
    return bool(jay_solana_hits(text))


def load_patches(book):
    """The Patch column from the Sheet, or None when it can't be read. Never raises."""
    if book is None:
        return None
    try:
        return patches.lookup_from_sheet(book)
    except Exception as e:  # noqa: BLE001
        print(f"  Patch column unreadable ({type(e).__name__})", file=sys.stderr)
        return None


def jay_seen_before_split(job: dict, jay_seen: dict) -> bool:
    """True when Jay was sent (or shown) this role under the old rule."""
    dates = [jay_seen[i] for i in (job["_jid"], *(job.get("_alt_jids") or ())) if i in jay_seen]
    return bool(dates) and (not PATCH_SPLIT_FROM or min(dates) < PATCH_SPLIT_FROM)


def rust_in_full_ad(job: dict) -> bool:
    """Hugo's catch-up: read the full ad (as Jay's feed does) of a role only
    Jay had, and keep it when it mentions Rust, not Solana, at a crypto company."""
    desc, _ = _resolve_full_description(job)
    text = f"{job.get('title', '')} {desc}"
    return ("rust" in jay_keyword_hits(text) and not jay_solana_hits(text)
            and _jay_has_context(job, text))


_ENGINEERING_RE = re.compile(
    r"\b(?:engineer\w*|developer|dev|devops|devsecops|sre|site reliability|architect|programmer|"
    r"smart[\s-]contracts?|solidity|rust|back[\s-]?end|front[\s-]?end|full[\s-]?stack|software|firmware|"
    r"cto|chief technology|tech(?:nical)? lead|research(?:er)?s? engineer|"
    r"(?:security|protocol|cryptography|zk|blockchain) research(?:er)?|cryptographer|"
    r"data scien\w*|machine learning|qa)\b", re.IGNORECASE)
_NOT_ENGINEERING_RE = re.compile(
    r"\b(?:recruit\w*|talent|sourcer|developer relations|developer advocate|devrel|developer marketing|"
    r"community|evangelist|account executive|sales|business development|"
    r"product (?:manager|lead|owner|director|marketing|designer)|head of product|designer)\b", re.IGNORECASE)


def is_engineering_role(title: str) -> bool:
    """Engineering roles go first in Jay's and Hugo's digests: engineers,
    developers, DevOps and SRE, architects, smart contracts, security
    research, data and ML engineering, CTO. Recruiters, DevRel and sales
    engineers don't count."""
    title = title or ""
    return bool(_ENGINEERING_RE.search(title)) and not _NOT_ENGINEERING_RE.search(title)


OTHER_ROLES_LABEL = {"jay": "Other roles at Solana companies", "hugo": "Other roles"}


def engineering_first(jobs: list[dict]) -> tuple[list[dict], list[dict]]:
    eng = [j for j in jobs if is_engineering_role(j.get("title", ""))]
    return eng, [j for j in jobs if not is_engineering_role(j.get("title", ""))]


def jay_route(job: dict, text: str = "") -> str:
    """Which route brings a role to Jay ("a", "b" or "c"), or ""."""
    return jay_company_route(job) or ("a" if jay_solana_hits(f"{job.get('title', '')} {text}") else "")


def _jay_crypto_company(job: dict) -> bool:
    """True if the company is on one of our crypto company lists (exact name)."""
    names = {normalise_company(apply_company_fixes(job.get("company", ""))),
             normalise_company(job.get("org_name", ""))}
    names.discard("")
    if not names:
        return False
    return bool(names & _crypto_company_keys())


_CRYPTO_COMPANY_KEYS: set[str] = set()


def _crypto_company_keys() -> set[str]:
    if not _CRYPTO_COMPANY_KEYS:
        _CRYPTO_COMPANY_KEYS.update(normalise_company(c) for c in SOLANA_ECOSYSTEM_COMPANIES | RUST_CRYPTO_COMPANIES)
    return _CRYPTO_COMPANY_KEYS


def _jay_has_context(job: dict, text: str) -> bool:
    if job.get("source") in PURE_CRYPTO_SOURCES or job.get("source") in JAY_CRYPTO_BOARD_SOURCES:
        return True
    if _jay_crypto_company(job):
        return True
    return bool(JAY_CRYPTO_CONTEXT_RE.search(_strip_places(text or "")))


# ---------------------------------------------------------------------------
# Reading the full ad for any source
# ---------------------------------------------------------------------------

_JAY_DESC_CACHE: dict[str, tuple[str, dict]] = {}
_JAY_HOST_LAST_HIT: dict[str, float] = {}
JAY_FETCH_STATS = {"fetches": 0, "read": 0, "failed": 0, "over_budget": 0,
                   "blocked_hosts": set(), "by_source": {}}

_GETRO_JOB_URL_RE = re.compile(r"/companies/[^/]+/jobs/\d+")
_DESC_CONTAINER_RE = re.compile(
    r"job[-_]?description|description__text|show-more-less-html|posting[-_]?(?:body|description)"
    r"|job[-_]?(?:body|details|content)|(?:^|\s)content[-_]description(?:\s|$)|^description$",
    re.IGNORECASE,
)
_BOT_CHECK_RE = re.compile(
    r"just a moment\.\.\.|cf-challenge|captcha|are you a robot|verify you are human",
    re.IGNORECASE,
)

_KNOWN_ATS: dict[str, str] = {}


def _known_ats_companies() -> dict[str, str]:
    """slug -> company name for the ATS boards we already know about."""
    if not _KNOWN_ATS:
        for company, slug in CRYPTO_COMPANIES_GREENHOUSE + CRYPTO_COMPANIES_ASHBY + CRYPTO_COMPANIES_LEVER:
            _KNOWN_ATS.setdefault(slug.replace("%20", "-").lower(), company)
    return _KNOWN_ATS


def _ats_match(url: str):
    """Return (kind, slug, job_id) if the URL is a Greenhouse/Lever/Ashby job ad."""
    url = url or ""
    if m := _GREENHOUSE_URL_RE.search(url):
        return "greenhouse", m.group(1), m.group(2)
    if m := _LEVER_URL_RE.search(url):
        return "lever", m.group(1), m.group(2)
    if m := _ASHBY_URL_RE.search(url):
        return "ashby", m.group(1), m.group(2)
    return None


def ats_job_id(url: str) -> str:
    """Stable id of a company-ATS job ad, e.g. 'ashby:helius:fbe6...', or ''."""
    m = _ats_match(url)
    return f"{m[0]}:{m[1].lower()}:{m[2].lower()}" if m else ""


def _ats_company(slug: str) -> str:
    slug_l = slug.replace("%20", "-").lower()
    known = _known_ats_companies().get(slug_l)
    return known or apply_company_fixes(clean_company(slug))


def _polite_get(url: str):
    """GET with a short pause between reads of the same site, and a run budget."""
    if JAY_FETCH_STATS["fetches"] >= JAY_MAX_DESCRIPTION_FETCHES:
        JAY_FETCH_STATS["over_budget"] += 1
        return "over_budget"
    host = urlparse(url).netloc
    delay = JAY_SLOW_HOSTS.get(host, JAY_HOST_DELAY) if JAY_HOST_DELAY else 0
    wait = delay - (time.time() - _JAY_HOST_LAST_HIT.get(host, 0.0))
    if wait > 0:
        time.sleep(wait)
    _JAY_HOST_LAST_HIT[host] = time.time()
    JAY_FETCH_STATS["fetches"] += 1
    return get(url, timeout=15)


# Ashby's per-job API answers 401 Unauthorized, so every feed reads Ashby
# ads from the public job-board feed instead: one request per company
# returns every open ad with its full text.
ASHBY_BOARD_API = "https://api.ashbyhq.com/posting-api/job-board/{slug}"
_ASHBY_BOARDS: dict[str, dict | None] = {}


def _ashby_slug_variants(slug: str) -> list[str]:
    out = [slug]
    flat = slug.replace("%20", "-").lower()
    for _, known in CRYPTO_COMPANIES_ASHBY:
        if known.replace("%20", "-").lower() == flat and known not in out:
            out.append(known)
    return out


def _ashby_board(slug: str, fetch=None) -> dict | None:
    """{job id: posting} for one Ashby board, cached for the run. Jay's feed
    fetches with _polite_get (read budget), Hugo's reader with plain get."""
    fetch = fetch or _polite_get
    key = slug.replace("%20", "-").lower()
    if key in _ASHBY_BOARDS:
        return _ASHBY_BOARDS[key]
    board = None
    for variant in _ashby_slug_variants(slug):
        r = fetch(ASHBY_BOARD_API.format(slug=variant))
        if r == "over_budget":
            return None
        try:
            jobs = r.json().get("jobs") if r is not None else None
        except ValueError:
            jobs = None
        if isinstance(jobs, list):
            board = {str(j.get("id", "")).lower(): j for j in jobs if isinstance(j, dict)}
            break
    _ASHBY_BOARDS[key] = board
    return board


def _read_ashby(slug: str, job_id: str) -> tuple[str, dict]:
    info: dict = {"company": _ats_company(slug)}
    board = _ashby_board(slug)
    post = (board or {}).get(job_id.lower())
    if board and not post:
        info["closed"] = True
        return "", info
    if post:
        text = post.get("descriptionPlain") or _html_to_text(post.get("descriptionHtml", ""))
        posted = _to_iso_date(post.get("publishedAt") or post.get("publishedDate"))
        if posted:
            info["posted_at"] = posted
        if text:
            return text, info
    # Fall back to the ad page itself (structured JobPosting data).
    r = _polite_get(f"https://jobs.ashbyhq.com/{slug}/{job_id}")
    if r in (None, "over_budget"):
        return "", info
    page = BeautifulSoup(r.text, "lxml")
    ld = _jsonld_jobposting(page)
    if ld:
        posted = _to_iso_date(ld.get("datePosted"))
        if posted:
            info.setdefault("posted_at", posted)
        return _html_to_text(str(ld.get("description") or "")), info
    return "", info


def _fetch_json_status(url: str):
    """(status, data) for a JSON API, with the same politeness as _polite_get.
    status is None on network errors, "over_budget" when out of reads."""
    if JAY_FETCH_STATS["fetches"] >= JAY_MAX_DESCRIPTION_FETCHES:
        JAY_FETCH_STATS["over_budget"] += 1
        return "over_budget", None
    host = urlparse(url).netloc
    wait = (JAY_HOST_DELAY if JAY_HOST_DELAY else 0) - (time.time() - _JAY_HOST_LAST_HIT.get(host, 0.0))
    if wait > 0:
        time.sleep(wait)
    _JAY_HOST_LAST_HIT[host] = time.time()
    JAY_FETCH_STATS["fetches"] += 1
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
    except requests.RequestException as e:
        print(f"  [WARN] {url}: {e}", file=sys.stderr)
        return None, None
    if r.status_code != 200:
        return r.status_code, None
    try:
        return 200, r.json()
    except ValueError:
        return 200, None


def _read_greenhouse(slug: str, job_id: str) -> tuple[str, dict]:
    info: dict = {"company": _ats_company(slug)}
    status, data = _fetch_json_status(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}")
    if status == 404:
        info["closed"] = True
    if status == "over_budget":
        info["over_budget"] = True
    if not isinstance(data, dict):
        return "", info
    posted = _to_iso_date(data.get("first_published") or data.get("updated_at"))
    if posted:
        info["posted_at"] = posted
    return _html_to_text(data.get("content", "") or ""), info


def _read_lever(slug: str, job_id: str) -> tuple[str, dict]:
    info: dict = {"company": _ats_company(slug)}
    status, data = _fetch_json_status(f"https://api.lever.co/v0/postings/{slug}/{job_id}")
    if status == 404:
        info["closed"] = True
    if status == "over_budget":
        info["over_budget"] = True
    if not isinstance(data, dict):
        return "", info
    posted = _to_iso_date(data.get("createdAt"))
    if posted:
        info["posted_at"] = posted
    chunks = [_html_to_text(data.get("description", "") or ""), _html_to_text(data.get("additional", "") or "")]
    for lst in data.get("lists", []) or []:
        chunks.append(_html_to_text(lst.get("text", "") or ""))
        chunks.append(_html_to_text(lst.get("content", "") or ""))
    return " ".join(c for c in chunks if c), info


def _read_ats(url: str) -> tuple[str, dict]:
    """Jay's reader for a company ATS ad. Unlike Hugo's reader it can tell
    when an ad has been taken down (info["closed"])."""
    m = _ats_match(url)
    if not m:
        return "", {}
    kind, slug, job_id = m
    reader = {"ashby": _read_ashby, "greenhouse": _read_greenhouse, "lever": _read_lever}[kind]
    text, info = reader(slug, job_id)
    info["apply_url"] = url
    if not text and not info.get("closed") and not info.get("over_budget"):
        _note_unreadable(url, "company ATS ad could not be read")
    return text, info


JAY_UNREADABLE_SAMPLES: dict[str, list[str]] = {}


def _note_unreadable(url: str, detail: str) -> None:
    """Keep up to two examples per site of ads we couldn't read (dry-run log)."""
    host = urlparse(url).netloc
    samples = JAY_UNREADABLE_SAMPLES.setdefault(host, [])
    if len(samples) < 2:
        samples.append(f"{url} ({detail})")


def _jsonld_jobposting(page: BeautifulSoup):
    for tag in page.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (ValueError, TypeError):
            continue
        for node in _walk(data):
            if isinstance(node, dict):
                t = node.get("@type")
                if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                    return node
    return None


def _html_to_text(s: str) -> str:
    return _strip_html(html.unescape(s or ""))


# Sites whose ad pages name the company only in the page title
# ("Senior Engineer at Example - Web3 Jobs").
_PAGE_TITLE_COMPANY = {"myweb3jobs.com": re.compile(r"\bat (.+?) - Web3 Jobs\s*$")}


def _read_page(url: str) -> tuple[str, dict]:
    """Read an aggregator or careers page. Prefers, in order: the company's
    own ATS ad linked from an Apply button, the page's JobPosting data, then
    a block on the page marked as the job description. Never the whole page,
    because sidebars list other jobs and would cause false matches."""
    r = _polite_get(url)
    if r == "over_budget":
        return "", {"over_budget": True}
    if r is None:
        return "", {}
    if _BOT_CHECK_RE.search(r.text[:5000]):
        return "", {"blocked": urlparse(url).netloc}
    page = BeautifulSoup(r.text, "lxml")
    info: dict = {}

    # 1. Apply link pointing at the company's own ATS
    for a in page.select("a[href]"):
        label = (a.get_text(" ") + " " + " ".join(a.get("class") or [])).lower()
        if "apply" in label and _ats_match(a["href"]):
            text, ats_info = _read_ats(a["href"])
            if text:
                return text, ats_info

    # 2. JobPosting structured data
    ld = _jsonld_jobposting(page)
    if ld:
        org = ld.get("hiringOrganization")
        if isinstance(org, dict) and org.get("name"):
            info["company"] = clean(str(org["name"]))
        elif isinstance(org, str) and org.strip():
            info["company"] = clean(org)
        posted = _to_iso_date(ld.get("datePosted"))
        if posted:
            info["posted_at"] = posted
        if isinstance(ld.get("title"), str) and ld["title"].strip():
            info["title"] = clean(html.unescape(ld["title"]))
        direct = ld.get("url") or ld.get("directApply") or ""
        if isinstance(direct, str) and _ats_match(direct):
            text, ats_info = _read_ats(direct)
            if text:
                return text, {**info, **ats_info}
        text = _html_to_text(str(ld.get("description") or ""))
        if len(text) > 20:
            return text, info

    # 3. A block marked as the description
    best = ""
    for el in page.find_all(True, attrs={"class": True}) + page.find_all(True, attrs={"id": True}):
        marker = " ".join(el.get("class") or []) + " " + (el.get("id") or "")
        if _DESC_CONTAINER_RE.search(marker):
            txt = clean(el.get_text(" "))
            if len(txt) > len(best):
                best = txt
    host = urlparse(url).netloc.lower().removeprefix("www.")
    if best and host in _PAGE_TITLE_COMPANY and page.title and "company" not in info:
        m = _PAGE_TITLE_COMPANY[host].search(clean(page.title.get_text()))
        if m:
            info["company"] = clean(m.group(1))
    if not best:
        title = clean(page.title.get_text()) if page.title else ""
        classes = sorted({c for el in page.find_all(True, attrs={"class": True}) for c in el.get("class") or []
                          if re.search(r"job|desc|content|post|detail|body", c, re.I)})[:12]
        outbound = sorted({urlparse(a["href"]).netloc for a in page.select("a[href^='http']")
                           if urlparse(a["href"]).netloc != urlparse(url).netloc})[:8]
        _note_unreadable(url, f"status {r.status_code}, title '{title[:60]}', {len(r.text)} bytes, "
                              f"job-like classes {classes}, links out to {outbound}")
    return best[:30000], info


def _read_getro(url: str) -> tuple[str, dict]:
    r = _polite_get(url)
    if r == "over_budget":
        return "", {"over_budget": True}
    if r is None:
        return "", {}
    data = _next_data(r.text)
    if not data:
        return _read_page_from_response(r, url)
    best_node = None
    for node in _walk(data):
        if isinstance(node, dict) and isinstance(node.get("description"), str):
            if best_node is None or len(node["description"]) > len(best_node["description"]):
                best_node = node
    info: dict = {}
    if best_node:
        org = best_node.get("organization")
        if isinstance(org, dict) and org.get("name"):
            info["company"] = str(org["name"])
        posted = _to_iso_date(best_node.get("created_at"))
        if posted:
            info["posted_at"] = posted
        apply_url = best_node.get("url") or ""
        if isinstance(apply_url, str) and _ats_match(apply_url):
            text, ats_info = _read_ats(apply_url)
            if text:
                return text, {**info, **ats_info}
        return _html_to_text(best_node["description"]), info
    return "", info


def _read_page_from_response(r, url: str) -> tuple[str, dict]:
    page = BeautifulSoup(r.text, "lxml")
    ld = _jsonld_jobposting(page)
    if ld:
        return _html_to_text(str(ld.get("description") or "")), {}
    return "", {}


def _read_linkedin(url: str) -> tuple[str, dict]:
    """Public LinkedIn job page only (no login). If LinkedIn hides the ad
    behind a sign-in wall or a bot check we stop and flag it for Jay."""
    r = _polite_get(url)
    if r == "over_budget":
        return "", {"over_budget": True}
    if r is None or "authwall" in r.url or "/login" in r.url or "checkpoint" in r.url:
        return "", {"hidden": True}
    if _BOT_CHECK_RE.search(r.text[:5000]):
        return "", {"hidden": True, "blocked": "linkedin.com"}
    page = BeautifulSoup(r.text, "lxml")
    el = page.select_one("div.show-more-less-html__markup, div.description__text")
    if not el:
        return "", {"hidden": True}
    info: dict = {}
    org = page.select_one("a.topcard__org-name-link, span.topcard__flavor")
    if org and clean(org.get_text()):
        info["company"] = clean(org.get_text())
    return clean(el.get_text(" ")), info


def _resolve_full_description(job: dict, original: dict | None = None) -> tuple[str, dict]:
    """Full ad text plus anything learned on the way (company, original
    link, posting date). Cached per URL for the whole run."""
    url = job.get("url", "") or ""
    if url in _JAY_DESC_CACHE:
        return _JAY_DESC_CACHE[url]
    own = _ats_match(url)
    info: dict = {}
    if own and own[0] == "ashby":
        text, info = _read_ashby(own[1], own[2])
    else:
        # Greenhouse / Lever ads: same reader Hugo uses (shares its cache).
        text = _description_for(original if original is not None else job)
        if text and own:
            info["company"] = _ats_company(own[1])
    if not text and not own:
        apply_url = job.get("apply_url", "")
        if apply_url and _ats_match(apply_url):
            text, info = _read_ats(apply_url)
        if not text and not info.get("closed"):
            if _GETRO_JOB_URL_RE.search(url):
                text, more = _read_getro(url)
                # Getro often has no copy of the ad: read the company's own page.
                if not text and apply_url.startswith("http") and not _ats_match(apply_url) \
                        and not more.get("over_budget"):
                    text, page_info = _read_page(apply_url)
                    more = {**more, **page_info}
            elif "linkedin.com/jobs/view/" in url:
                text, more = _read_linkedin(url)
            elif url.startswith("http"):
                text, more = _read_page(url)
            else:
                more = {}
            info = {**more, **info} if info else more
    src = job.get("source", "?")
    per = JAY_FETCH_STATS["by_source"].setdefault(src, {"read": 0, "failed": 0})
    if text:
        JAY_FETCH_STATS["read"] += 1
        per["read"] += 1
    elif not info.get("over_budget"):
        JAY_FETCH_STATS["failed"] += 1
        per["failed"] += 1
    if info.get("blocked"):
        JAY_FETCH_STATS["blocked_hosts"].add(info["blocked"])
    result = (text.lower() if text else "", info)
    if not info.get("over_budget"):
        _JAY_DESC_CACHE[url] = result
    return result


JAY_GARBLED_TITLE_LEN = 100
# "#081HeliusSenior Backend Engineer..." (list number glued to the company)
_GARBLED_TITLE_RE = re.compile(r"#\d{2,4}[A-Za-z]")


def jay_evaluate(job: dict, original: dict | None = None):
    """Decide whether a job belongs in Jay's feed (the Patch split, see
    jay_route above).

    Returns (decision, reason). decision is True, False, or None when we
    couldn't decide yet (ad unreadable or read budget used up), in which
    case the job is simply looked at again next run. Updates `job` in place
    with the company (if it was missing), posting date, route and flags."""
    title = job.get("title", "") or ""
    route = jay_route(job)
    # Copies that point at a company ATS ad are always checked there, so
    # stale listings (closed on the company's own board) drop out.
    links_to_ats = bool(_ats_match(job.get("apply_url", ""))) and not _ats_match(job.get("url", ""))
    company_route = route in JAY_COMPANY_ROUTES
    need_text = (not job.get("company") or links_to_ats
                 or (not company_route and (route != "a" or not _jay_has_context(job, title))))
    desc, info = ("", {})
    if need_text:
        desc, info = _resolve_full_description(job, original)
        if info.get("company") and not (job.get("company") or "").strip():
            job["company"] = info["company"]
            job["_company_filled"] = True
        if info.get("posted_at") and not job.get("posted_at"):
            job["posted_at"] = info["posted_at"]
        if info.get("apply_url") and not job.get("apply_url"):
            job["apply_url"] = info["apply_url"]
        # Some list pages (BlockchainWorks) jam the whole job card into the
        # title. Show the ad's own title instead.
        ad_title = info.get("title", "")
        garbled = len(title) > JAY_GARBLED_TITLE_LEN or _GARBLED_TITLE_RE.match(title)
        if garbled and 3 <= len(ad_title) <= JAY_GARBLED_TITLE_LEN:
            job["title"] = ad_title
            title = ad_title
        job["_desc_read"] = bool(desc)
        job["_unreadable_for_good"] = bool(info.get("hidden") or info.get("blocked"))
        route = jay_route(job, desc)          # the company may have been filled in from the ad
        company_route = route in JAY_COMPANY_ROUTES
    if info.get("closed"):
        job["_unreadable_for_good"] = True
        return False, "closed on the company's own careers board"
    blocked = blocklist().reason(job.get("company", ""), job.get("title", ""))
    if blocked:
        job["_unreadable_for_good"] = True        # never worth reading again
        return False, f"on the Blocked tab ({blocked})"
    hits = jay_keyword_hits(title) | jay_keyword_hits(desc) | jay_solana_hits(f"{title} {desc}")
    job["_jay_hits"] = sorted(hits)
    job["_jay_route"] = route
    if company_route:
        return True, ("its company's Patch is Jay" if route == "b"
                      else "its company is on jobs.solana.com and not marked Hugo")
    unread = need_text and not desc
    if route != "a":
        if unread and info.get("over_budget"):
            return None, "read budget used up"
        if unread and job.get("_unreadable_for_good"):
            return False, "ad hidden (sign-in wall or bot check), no Solana in title"
        if unread:
            return None, "ad could not be read"
        if "rust" in hits:
            if _jay_has_context(job, f"{title} {desc}"):
                job["_rust_for_hugo"] = True
            return False, "mentions Rust but not Solana, at a company that isn't Jay's (Hugo's feed)"
        return False, "no Solana in title or ad"
    if not _jay_has_context(job, f"{title} {desc}"):
        if unread and job.get("_unreadable_for_good"):
            job["_check_by_hand"] = True
            return True, "title match, ad hidden so crypto not confirmed"
        if unread:
            return None, "ad could not be read"
        return False, "mentions " + "/".join(sorted(hits)) + " but nothing crypto"
    return True, "mentions " + "/".join(sorted(hits & patches_words()))


def _matches_jay(job: dict) -> bool:
    """Simple yes/no form of jay_evaluate (kept for callers and tests)."""
    return jay_evaluate(dict(job), job)[0] is True


# ---------------------------------------------------------------------------
# Duplicates, flags and the per-run selection for Jay
# ---------------------------------------------------------------------------

_TITLE_WORD_FIXES = {"sr": "senior", "jr": "junior", "snr": "senior", "eng": "engineer",
                     "engr": "engineer", "dev": "developer", "mgr": "manager"}
_TITLE_TAIL_DROP = {"remote", "hybrid", "onsite", "worldwide", "global"}


_TITLE_PAY_NOTE_RE = re.compile(r"\([^)]*(?:[$£€]|salary|\bpay\b)[^)]*\)")


def normalise_title(title: str, company: str = "") -> str:
    t = (title or "").lower().replace("&", " and ")
    # "Staff Solana Program Engineer ($300 - $500k salary)" -> drop the pay note
    t = _TITLE_PAY_NOTE_RE.sub(" ", t)
    words = [_TITLE_WORD_FIXES.get(w, w) for w in re.sub(r"[^a-z0-9]+", " ", t).split()]
    comp_words = re.sub(r"[^a-z0-9]+", " ", (company or "").lower()).split()
    # "Infrastructure Engineer, Privy" -> "infrastructure engineer"
    if comp_words and len(words) > len(comp_words) and words[-len(comp_words):] == comp_words:
        words = words[: -len(comp_words)]
    while len(words) > 1 and words[-1] in _TITLE_TAIL_DROP:
        words.pop()
    return " ".join(words)


def _copy_rank(job: dict) -> int:
    url = job.get("url", "")
    if _ats_match(url):
        return 0
    if job.get("source") == "Direct" or _GETRO_JOB_URL_RE.search(url):
        return 1
    if "linkedin.com" in url:
        return 3
    return 2


def _where(job: dict) -> str:
    host = urlparse(job.get("url", "")).netloc.lower()
    for prefix in ("www.", "jobs.", "boards.", "job-boards."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return host or job.get("source", "")


JAY_SPECIFIC_TITLE_WORDS = 4


def dedupe_jay_jobs(jobs: list[dict]) -> list[dict]:
    """Merge copies of the same role (same company + normalised title).

    Copies with no company are merged into a role when that role's company
    name shows up in the copy's link or ad text, or when the title is
    specific (4+ words) and only one company has it today. The kept copy is
    the company's own careers page where possible; the others are listed
    under job["also_on"]."""
    groups: dict[tuple[str, str], list[dict]] = {}
    no_company: list[dict] = []
    for job in jobs:
        ckey = normalise_company(apply_company_fixes(job.get("company", "")))
        if not ckey:
            no_company.append(job)
            continue
        groups.setdefault((ckey, normalise_title(job.get("title", ""), job.get("company", ""))), []).append(job)
    for job in no_company:
        tkey = normalise_title(job.get("title", ""))
        url_flat = re.sub(r"[^a-z0-9]", "", (job.get("url", "") + job.get("apply_url", "")).lower())
        desc_flat = re.sub(r"[^a-z0-9]", "", _JAY_DESC_CACHE.get(job.get("url", ""), ("", {}))[0])
        homes = [k for k in groups if k[1] == tkey and len(k[0]) >= 3
                 and (k[0] in url_flat or k[0] in desc_flat)]
        specific = len(tkey.split()) >= JAY_SPECIFIC_TITLE_WORDS
        if not homes and specific:
            # Sites like defi-jobs.xyz give no company and can't be read.
            # A specific title that only one company has today is that role.
            homes = [k for k in groups if k[0] and k[1] == tkey]
        if len(homes) == 1:
            groups[homes[0]].append(job)
        elif specific:
            # Same specific title posted twice on one site: one role.
            groups.setdefault(("", tkey + "|" + _where(job)), []).append(job)
        else:
            groups[("", tkey + "|" + normalise_url(job.get("url", "")))] = [job]
    out: list[dict] = []
    for members in merge_same_ad(list(groups.values())):
        members.sort(key=_copy_rank)
        # A copy whose ad couldn't be read yet ("_pending") joins a role
        # another copy qualified, but never makes a role on its own.
        decided = [m for m in members if not m.get("_pending")]
        if not decided:
            continue
        keep = dict(decided[0])
        others = [m for m in members if m is not decided[0]]
        if not keep.get("company"):
            keep["company"] = next((m["company"] for m in others if m.get("company")), "")
        keep["also_on"] = sorted({_where(m) for m in others} - {_where(keep)})
        dates = [m.get("posted_at") for m in members if m.get("posted_at")]
        if dates:
            keep["posted_at"] = min(dates)
        keep["_repost"] = any(m.get("_repost") for m in decided)
        keep["_new_source"] = any(m.get("_new_source") for m in members)
        keep["_check_by_hand"] = all(m.get("_check_by_hand") for m in decided)
        keep["_jay_route"] = next((m["_jay_route"] for m in decided if m.get("_jay_route") in JAY_COMPANY_ROUTES),
                                  keep.get("_jay_route", ""))
        keep["_member_ids"] = sorted({i for m in members for i in _jay_ids(m)})
        keep["_members"] = members
        out.append(keep)
    return out


def ad_link_keys(job: dict) -> set[str]:
    """The original ads a copy points to: links to one job on a company's
    job board (Ashby, Greenhouse, Lever and so on) or a company's page on a
    Getro job board. Never a careers home page, which many roles share."""
    keys = set()
    for u in (job.get("apply_url", ""), job.get("url", "")):
        if not u:
            continue
        m = _GETRO_JOB_PAGE_RE.match(u)
        if m:
            keys.add(f"getro:{m.group(2).lower()}:{u.rstrip('/').rsplit('/', 1)[-1]}")
        elif _ats_match(u) and re.search(r"[0-9a-f]{6,}|\d{4,}", urlparse(u).path, re.I):
            keys.add(normalise_url(u))
    return keys


def merge_same_ad(groups: list[list[dict]]) -> list[list[dict]]:
    """Join groups whose copies point to the same original ad (Jay, 22 Dec
    2026: one role came through three times from three job boards)."""
    parent = list(range(len(groups)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    owner: dict[str, int] = {}
    for i, members in enumerate(groups):
        for key in {k for m in members for k in ad_link_keys(m)}:
            if key in owner:
                parent[find(i)] = find(owner[key])
            else:
                owner[key] = i
    merged: dict[int, list[dict]] = {}
    for i, members in enumerate(groups):
        merged.setdefault(find(i), []).extend(members)
    return list(merged.values())


def _jay_ids(job: dict) -> set[str]:
    """Seen-ids for a job: the scrape-time id plus one using the filled-in company."""
    ids = {job["_jid"]} if job.get("_jid") else set()
    ids.update(job.get("_alt_jids") or ())
    if job.get("company"):
        ids.add(make_seen_id(job.get("title", ""), job["company"], normalise_url(job.get("url", ""))))
    return ids


def _days_between(a: str, b: str) -> int:
    try:
        return (datetime.strptime(b, "%Y-%m-%d") - datetime.strptime(a, "%Y-%m-%d")).days
    except (ValueError, TypeError):
        return 0


def struggling_note(job: dict, today_iso: str) -> str:
    """'' or a short plain-English reason the company may be struggling to hire:
    open 2 to 3 months (older roles aren't shown), or taken down and posted again."""
    posted = job.get("posted_at", "")
    age = _days_between(posted, today_iso) if posted else 0
    since = ""
    if age >= JAY_STRUGGLING_DAYS:
        since = datetime.strptime(posted, "%Y-%m-%d").strftime("%b %Y")
    if job.get("_repost"):
        return "reposted" + (f", first posted {since}" if since else "")
    if since:
        return f"open since {since} ({age // 30} months)"
    return ""


def role_age_days(role: dict, today_iso: str) -> int:
    """Days since the earliest posting date of any copy, 0 when unknown."""
    posted = role.get("posted_at", "")
    return _days_between(posted, today_iso) if posted else 0


def jay_read_order(all_jobs: list[dict]) -> list[dict]:
    """Order in which Jay's feed reads full ads, so a limited read budget is
    spent where it matters: titles already mentioning Solana/Rust first, then
    company boards, crypto aggregators and Solana jobs, then crypto VC boards
    (smallest first), then everything else, with the biggest boards last."""
    sizes: dict[str, int] = {}
    for j in all_jobs:
        sizes[j.get("source", "")] = sizes.get(j.get("source", ""), 0) + 1

    def rank(j: dict):
        src = j.get("source", "")
        if jay_keyword_hits(j.get("title", "")):
            tier = 0
        elif src in ("Direct", "SolanaJobs") or src in PURE_CRYPTO_SOURCES:
            tier = 1
        elif src == "LinkedIn":
            tier = 2
        elif src in JAY_CRYPTO_BOARD_SOURCES:
            tier = 3
        else:
            tier = 4
        return (tier, sizes.get(src, 0))

    return sorted(all_jobs, key=rank)


def tidy_jay_job(job: dict) -> None:
    """Fix display problems some site readers leave in Jay's copy of a job:
    - web3.career puts the location in the company ("Helius 📍 United States")
    - Ethereum Job Board glues the title onto the company
      ("Matter Labs Senior Software Engineer Production")
    - some LinkedIn titles arrive with broken characters ("â€”" for a dash)
    - web3.career titles lose "for" inside words ("Inmation" for "Information")"""
    title = job.get("title", "") or ""
    if re.search(r"â€|Ã.", title):
        try:
            job["title"] = title = title.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    url = job.get("url", "") or ""
    if "web3.career/" in url:
        # web3.career's list drops the letters "for" from inside words
        # ("Data Platm" for "Data Platform"). The link still has the real words.
        slug_words = re.sub(r"[^a-z0-9]+", " ", urlparse(url).path.lower()).split()
        fixes = {sw.replace("for", ""): sw for sw in slug_words if "for" in sw and sw.replace("for", "")}

        def _repair(m):
            word = m.group(0)
            full = fixes.get(word.lower())
            if not full or word.lower() in slug_words:
                return word
            return full.capitalize() if word[0].isupper() else full
        job["title"] = title = re.sub(r"[A-Za-z]+", _repair, title)
    untangle_company(job)


def jay_select(all_jobs: list[dict], seen: dict, checked: dict, history: dict,
               today_iso: str, ignore_state: bool = False, report: list | None = None,
               watcher_sent: set | None = None, catch_up: list | None = None) -> list[dict]:
    """Pick Jay's new roles for this run.

    seen     : Jay's seen_jobs.json (role ids already sent)
    watcher_sent : role ids the BD watcher already sent Jay. Not sent again,
               and not added to seen_jobs.json (it is public)
    checked  : ids of ads already read and rejected, with the date read
    history  : role id -> {"first_seen", "ats"} used to spot reposts
    ignore_state=True looks at every job as if new (used by the dry run).
    catch_up : given once, on the first run of the Patch split. It collects
               every role at Jay's Solana companies (routes b and c) open over
               3 months that he wasn't sent in the last four weeks, for one
               attachment. Those roles aren't in the list returned."""
    JAY_OLD_NEW_SOURCE.clear()
    matched: list[dict] = []
    pending: list[dict] = []        # ads not read yet: they only join a role another copy qualified
    for job in jay_read_order(all_jobs):
        jid = job["_jid"]
        copy = dict(job)
        tidy_jay_job(copy)
        if not ignore_state:
            jid = next((k for k in [jid, *(job.get("_alt_jids") or ())] if k in seen), jid)
            if jid in seen:
                ats = ats_job_id(job.get("url", ""))
                rec = history.get(jid)
                if ats and rec and rec.get("ats") and rec["ats"] != ats \
                        and _days_between(rec.get("first_seen", today_iso), today_iso) >= JAY_REPOST_MIN_DAYS:
                    copy["_repost"] = True
                elif catch_up is not None and jay_company_route(copy):
                    pass        # looked at again for the catch-up (no ad read needed)
                else:
                    if ats and jid not in history:
                        history[jid] = {"first_seen": seen[jid], "ats": ats}
                    continue
            elif jid in checked and _days_between(checked[jid], today_iso) < JAY_CHECKED_TTL_DAYS \
                    and not (catch_up is not None and jay_company_route(copy)):
                # Turned down before. On the first run of the split, roles at
                # Jay's Solana companies are looked at again under the new rule.
                continue
        decision, reason = jay_evaluate(copy, job)
        if report is not None:
            report.append((decision, reason, copy))
        if decision is False:
            JAY_NOT_JAYS.add(job["_jid"])
        if copy.get("_rust_for_hugo"):
            JAY_RUST_FOR_HUGO.add(job["_jid"])
        if decision is None:
            copy["_pending"] = True
            pending.append(copy)
            continue
        if decision is False:
            # Remember the rejection only if we actually read the ad (or the
            # site hides it for good), so failed reads are retried next run.
            if copy.get("_desc_read") or copy.get("_unreadable_for_good"):
                checked[jid] = today_iso
            continue
        matched.append(copy)

    selected: list[dict] = []
    for role in dedupe_jay_jobs(matched + pending):
        ids = role["_member_ids"]
        JAY_TAKEN.update(m["_jid"] for m in role.get("_members", []) if m.get("_jid"))
        company_route = role.get("_jay_route") in JAY_COMPANY_ROUTES
        old = role_age_days(role, today_iso) > JAY_MAX_AGE_DAYS and not role.get("_repost")
        if catch_up is not None and company_route and old:
            recent = not ignore_state and (_sent_recently(role, seen, today_iso)
                                           or bool(watcher_sent and any(i in watcher_sent for i in ids)))
            if not recent:
                role["_struggling"] = struggling_note(role, today_iso)
                catch_up.append(role)
            if not ignore_state:
                for i in ids:
                    seen.setdefault(i, today_iso)
            continue
        if not ignore_state and not role.get("_repost") and any(i in seen for i in ids):
            for i in ids:
                seen.setdefault(i, today_iso)
            continue
        if not ignore_state and not role.get("_repost") and watcher_sent and any(i in watcher_sent for i in ids):
            JAY_FETCH_STATS["watcher_sent"] = JAY_FETCH_STATS.get("watcher_sent", 0) + 1
            continue
        ats = ats_job_id(role.get("url", ""))
        if ats:
            history[role["_jid"]] = {"first_seen": history.get(role["_jid"], {}).get("first_seen", today_iso),
                                     "ats": ats}
        # Jay: nothing posted over 3 months ago, unless it is at one of his
        # Solana companies (routes b and c), where it shows "open since".
        # Remember it as seen so it is never read or sent later. A repost is
        # a fresh ad, so it still shows.
        if old and not company_route:
            if role.get("_new_source"):
                JAY_OLD_NEW_SOURCE.append(role["_jid"])   # counted in the new sources' catch-up file
            for member in role.get("_members", []):
                member["_too_old"] = role["posted_at"]
            if not ignore_state:
                for i in ids:
                    seen.setdefault(i, today_iso)
            continue
        role["_struggling"] = struggling_note(role, today_iso)
        selected.append(role)
    return selected


def _sent_recently(role: dict, seen: dict, today_iso: str) -> bool:
    """True when Jay was sent this role in the last four weeks. A role seen
    while over 3 months old after the 3-month rule began was hidden, not sent."""
    dates = [seen[i] for i in role.get("_member_ids") or [role["_jid"]] if i in seen]
    if not dates:
        return False
    first = min(dates)
    if _days_between(first, today_iso) > JAY_CATCH_UP_DAYS:
        return False
    posted = role.get("posted_at", "")
    return first < JAY_AGE_RULE_FROM or not posted or _days_between(posted, first) <= JAY_MAX_AGE_DAYS


def jay_fetch_summary() -> list[str]:
    """Counts-only log lines about reading full ads, with a failure warning."""
    s = JAY_FETCH_STATS
    lines = [f"  Jay full-ad reads: {s['read']} read, {s['failed']} unreadable, "
             f"{s['over_budget']} left for next run (budget {JAY_MAX_DESCRIPTION_FETCHES})"]
    if s.get("watcher_sent"):
        lines.append(f"  {s['watcher_sent']} role(s) skipped because the BD watcher already sent them")
    for src, c in sorted(s["by_source"].items()):
        lines.append(f"    {src}: {c['read']} read, {c['failed']} unreadable")
    total = s["read"] + s["failed"]
    if total >= 20 and s["failed"] / total > 0.5:
        lines.append(f"  [WARN] More than half of full-ad reads failed ({s['failed']}/{total}). "
                     "Check the sites below by hand.")
    if s["blocked_hosts"]:
        lines.append("  [WARN] Bot checks or sign-in walls on: " + ", ".join(sorted(s["blocked_hosts"])))
    if JAY_UNREADABLE_SAMPLES:
        lines.append("  Examples of ads that could not be read, per site:")
        for host, samples in sorted(JAY_UNREADABLE_SAMPLES.items()):
            for sample in samples:
                lines.append(f"    {sample}")
    return lines


def _matches_jay_personal(job: dict) -> bool:
    # Title-only first (cheap). If a function keyword hits, we're done.
    hay = _haystack(job)
    if any(kw in hay for kw in JAY_PERSONAL_REQUIRE_ANY):
        return True
    # Deep pass — the function title often lives in the JD body not the
    # posted title. Lazy fetches the description for Greenhouse / Lever /
    # Ashby jobs and re-runs the substring check.
    deep = _deep_haystack(job)
    if deep == hay:
        return False
    return any(kw in deep for kw in JAY_PERSONAL_REQUIRE_ANY)


def _matches_hugo(job: dict) -> bool:
    # Per Jay (20 Oct 2026): "they can be solana too fuck it. just any
    # that have rust in the description or title and web3/crypto/
    # blockchain/digital assets and anything else." No Solana exclusion
    # anymore — if is_web3_relevant() said the job is crypto-adjacent
    # and there's a Rust word anywhere in title/company/description,
    # Hugo gets it. Overlap with Jay's Solana/Rust digest is expected
    # and accepted.
    hay = _haystack(job)
    if HUGO_KEYWORDS_REGEX.search(hay):
        return True
    deep = _deep_haystack(job)
    if deep == hay:
        return False
    return bool(HUGO_KEYWORDS_REGEX.search(deep))


# Profile registry. Each profile gets its own dedup file + digest file.
# chat_id_env names the GitHub Actions secret that holds the Telegram chat ID.
# Jay keeps the original file names so the Patch app's raw.githubusercontent
# fetch of jobs_digest.txt keeps working unchanged.
PROFILES = [
    {
        "name": "jay",
        "label": "Solana / Rust",
        "chat_id_env": "TELEGRAM_CHAT_ID",
        "seen_file": "seen_jobs.json",
        "digest_file": "jobs_digest.txt",
        "matches": _matches_jay,
    },
    {
        "name": "hugo",
        "label": "Rust (crypto-wide)",
        "chat_id_env": "TELEGRAM_CHAT_ID_HUGO",
        "seen_file": "seen_jobs_hugo.json",
        "digest_file": "jobs_digest_hugo.txt",
        "matches": _matches_hugo,
    },
    {
        "name": "jay_personal",
        "label": "Jay — market map (TA / CoS / BD)",
        "chat_id_env": "TELEGRAM_CHAT_ID_JAY_PERSONAL",
        "seen_file": "seen_jobs_jay_personal.json",
        "digest_file": "jobs_digest_jay_personal.txt",
        "matches": _matches_jay_personal,
    },
]


def _load_seen_for(path: Path) -> dict:
    """Per-profile equivalent of load_seen() that takes an explicit path."""
    if not path.exists():
        return {}
    try:
        with open(path) as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}
    if isinstance(data, list):
        return {str(jid): "1970-01-01" for jid in data}
    if isinstance(data, dict):
        return {str(k): str(v) for k, v in data.items()}
    return {}


def _save_seen_for(path: Path, seen: dict) -> None:
    with open(path, "w") as f:
        json.dump(dict(sorted(seen.items())), f, indent=2)
        f.write("\n")


# ---------------------------------------------------------------------------
# Daily search-link footer
# ---------------------------------------------------------------------------
# Pre-built URLs the user can click straight from Telegram to manually
# explore fresh postings on sites we can't reliably scrape (LinkedIn,
# Twitter, broad Google). One footer per profile, tailored to that
# profile's keywords. Costs nothing to generate — they're just links.

import urllib.parse as _urlparse


def _q(s: str) -> str:
    return _urlparse.quote_plus(s)


def _search_links_for(profile_name: str) -> list[tuple[str, str]]:
    """Return list of (label, url) pairs to render in the digest footer."""
    if profile_name == "jay":
        return [
            ("LinkedIn — Solana jobs (last 24h)",
             f"https://www.linkedin.com/jobs/search?keywords={_q('solana')}&f_TPR=r86400"),
            ("LinkedIn — Rust jobs in crypto (last 24h)",
             f"https://www.linkedin.com/jobs/search?keywords={_q('rust blockchain')}&f_TPR=r86400"),
            ("LinkedIn — Anchor (Solana) jobs",
             f"https://www.linkedin.com/jobs/search?keywords={_q('anchor solana')}&f_TPR=r86400"),
            ("Google — Solana hiring this week",
             f"https://www.google.com/search?q={_q('solana hiring engineer')}&tbs=qdr:w"),
            ("Google — Rust crypto careers this week",
             f"https://www.google.com/search?q={_q('rust crypto careers')}&tbs=qdr:w"),
            ("Twitter — Solana hiring tweets",
             f"https://twitter.com/search?q={_q('solana hiring rust')}&f=live"),
        ]
    return []


def _render_search_footer(profile_name: str) -> list[str]:
    """Render the search-link footer block as digest lines.

    Kept as a no-op by default because Jay found the daily-search
    links required too much manual clicking without generating high-
    signal hires. Flip the return to _search_links_for(profile_name)
    output if you want the old footer back for a specific profile.
    """
    _ = _search_links_for  # keep the helper referenced for future revival
    return []


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

FEED_STATE_FILE = "feed_state.json"
JAY_CHECKED_FILE = "seen_jobs_jay_checked.json"
JAY_HISTORY_FILE = "seen_jobs_jay_history.json"


def _load_json(path: Path, default):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, type(default)) else default
    except (OSError, ValueError):
        return default


def _save_json(path: Path, data) -> None:
    with open(path, "w") as f:
        json.dump(dict(sorted(data.items())) if isinstance(data, dict) else data, f, indent=2)
        f.write("\n")


def _plain_digest(lines: list[str]) -> str:
    """Digest lines -> plain text (for the backlog file sent as an attachment)."""
    return html.unescape(re.sub(r"<[^>]+>", "", "\n".join(lines)))


def run(reset: bool = False, dry_run: bool = False, base_dir: Path | None = None,
        read_sheet: bool = False) -> list[dict]:
    """
    Scrape every configured board once, then fan out per-profile filtered
    digests to disk. Each profile maintains its own seen-jobs file so dedup
    is independent across recipients.

    dry_run=True writes everything to ./dry_run/ and saves no state, so the
    next real run is unaffected.
    """
    today_iso = datetime.now().strftime("%Y-%m-%d")
    base = Path(base_dir) if base_dir else Path(__file__).parent
    out_dir = base / "dry_run" if dry_run else base
    out_dir.mkdir(exist_ok=True)
    if dry_run:
        global JAY_MAX_DESCRIPTION_FETCHES
        JAY_MAX_DESCRIPTION_FETCHES = 3000

    JAY_FETCH_STATS.update({"fetches": 0, "read": 0, "failed": 0, "over_budget": 0, "watcher_sent": 0,
                            "blocked_hosts": set(), "by_source": {}})
    JAY_UNREADABLE_SAMPLES.clear()
    feed_state = _load_json(base / FEED_STATE_FILE, {})
    backlog_run = int(feed_state.get("jay_feed_version", 0) or 0) < JAY_FEED_VERSION

    # Per-profile seen stores, loaded fresh each run.
    profile_seen: dict[str, dict] = {}
    for p in PROFILES:
        path = base / p["seen_file"]
        profile_seen[p["name"]] = {} if reset else _load_seen_for(path)
        # Legacy bootstrap for Jay only — the original seen_jobs.json may
        # have been seeded from jobs_digest.txt before profiles existed.
        if p["name"] == "jay" and not profile_seen["jay"]:
            bootstrap_added = bootstrap_seen_from_digest(profile_seen["jay"], base / "jobs_digest.txt")
            if bootstrap_added > 0:
                print(
                    f"  Bootstrap: seeded {bootstrap_added} ids into jay seen from existing jobs_digest.txt",
                    file=sys.stderr,
                )
    jay_checked = {} if reset else _load_json(base / JAY_CHECKED_FILE, {})
    jay_history = {} if reset else _load_json(base / JAY_HISTORY_FILE, {})
    # Forget rejections older than twice the re-check window so the file stays small.
    jay_checked = {k: v for k, v in jay_checked.items()
                   if _days_between(v, today_iso) < 2 * JAY_CHECKED_TTL_DAYS}

    # Global URL dedup across all boards in this run (prevents the same job
    # showing up 5x from 5 boards in one run).
    this_run_urls: set[str] = set()
    all_jobs: list[dict] = []
    global BLOCKLIST, PATCHES, SOLANA_BOARD_KEYS, PATCH_SPLIT_FROM
    # A test run reads the Sheet only when asked (--with-sheet), and never writes it.
    book = _feed_sheet({} if dry_run and not read_sheet else None)
    BLOCKLIST, blocks_from = load_blocklist(book)
    PATCHES = load_patches(book)
    _COMPACT_PATCHES.clear()
    if PATCHES is not None and dry_run:
        # The replay matches companies by the name kept in a seen id.
        try:
            for rec in book.targets().records() + book.clients().records():
                name = (rec.get("Company") or "").strip()
                if name and PATCHES.get(name):
                    _COMPACT_PATCHES.setdefault(_id_part(name, 30), PATCHES.get(name))
        except Exception as e:  # noqa: BLE001
            print(f"  Replay names unreadable ({type(e).__name__})", file=sys.stderr)
    PATCH_SPLIT_FROM = feed_state.get("patch_split_from") or today_iso
    JAY_TAKEN.clear()
    JAY_NOT_JAYS.clear()
    JAY_RUST_FOR_HUGO.clear()
    # The catch-up goes once, and waits for a day the Patch column can be
    # read (a test run has no Sheet, so it shows what would be sent).
    catch_up_run = not feed_state.get("jay_catch_up_sent") and (PATCHES is not None or dry_run)
    # The new sources' catch-up waits for a day the Sheet can be read, so
    # Jay's and Hugo's roles are split by the Patch column (Jay, 28 Dec 2026).
    sources_due = int(feed_state.get("sources_catch_up_version", 0) or 0) < SOURCES_CATCH_UP_VERSION
    sources_catch_up_run = sources_due and (PATCHES is not None or dry_run)
    sources_catch_up_done = False
    sources_catch_up_counts: dict[str, tuple[int, int]] = {}
    catch_up_sent = False
    catch_up_count = 0
    skipped = {"blocked": 0, "general applications": 0}

    print(f"\n{'='*55}", file=sys.stderr)
    print(f"  Web3 Scraper — {datetime.now().strftime('%Y-%m-%d %H:%M')}"
          f"{'  (DRY RUN, nothing saved or sent)' if dry_run else ''}", file=sys.stderr)
    for p in PROFILES:
        print(f"  {p['name']:8s} seen on record: {len(profile_seen[p['name']])}", file=sys.stderr)
    if backlog_run:
        print("  First run of the upgraded feed: large backlogs are sent as one file", file=sys.stderr)
    print(f"{'='*55}\n", file=sys.stderr)

    for fn in SCRAPERS:
        name = fn.__name__.replace("scrape_", "")
        print(f"→ {name}...", file=sys.stderr)
        try:
            jobs = fn()
        except Exception as e:
            print(f"  [ERROR] {e}", file=sys.stderr)
            jobs = []

        accepted = 0
        for job in jobs:
            norm = normalise_url(job.get("url", ""))

            # Filter out obvious non-web3 jobs
            if not is_web3_relevant(job):
                continue

            # Filter out intern roles
            if is_intern(job.get("title", "")):
                continue

            # In-run URL dedup
            if norm in this_run_urls:
                continue
            this_run_urls.add(norm)

            # Fix glued company names for every profile. Ids made with the
            # old name (or the job board's wrong company) still count as seen.
            raw_company = job.get("company", "") or ""
            untangle_company(job)
            old_names = ({raw_company, job.get("_board_company", ""), job.get("_old_company", ""),
                          *FORMER_NAMES.get(job.get("company", ""), ())}
                         - {job.get("company", ""), ""})

            # Jay's Blocked tab and general applications, for every profile.
            if BLOCKLIST.reason(job.get("company", ""), job.get("title", "")):
                skipped["blocked"] += 1
                continue
            if is_general_application(job.get("title", "")):
                skipped["general applications"] += 1
                continue

            if job.get("source") in NEW_SOURCE_SITES:
                job["_new_source"] = True
            # Attach a stable id so profile loops below can dedup cheaply
            job["_jid"] = make_seen_id(job["title"], job.get("company", ""), norm)
            alt = {make_seen_id(job["title"], c, norm) for c in old_names}
            if job.get("_former_url"):
                alt.add(make_seen_id(job["title"], "", normalise_url(job["_former_url"])))
            job["_alt_jids"] = sorted(alt - {job["_jid"]})
            all_jobs.append(job)
            accepted += 1

        print(f"  {len(jobs)} found, {accepted} after web3/intern/url filters", file=sys.stderr)
        time.sleep(REQUEST_DELAY)

    print(f"\n  Total scraped pool: {len(all_jobs)} jobs", file=sys.stderr)
    print(f"  Skipped: {skipped['blocked']} on the block list (from {blocks_from}), "
          f"{skipped['general applications']} general applications", file=sys.stderr)

    # ---------------------------------------------------------------------
    # Per-profile fan-out
    # ---------------------------------------------------------------------

    def format_job_block(job: dict) -> list:
        title   = html.escape(job.get("title", "").strip())
        company = html.escape(apply_company_fixes(job.get("company", "").strip()))
        loc     = html.escape(clean_location(job.get("location", "")))
        sal     = html.escape(job.get("salary", "").strip())
        url     = job.get("url", "").strip()
        display_url = clean_display_url(url)
        if "linkedin.com" in display_url:
            m = re.search(r"(https://[a-z.]*linkedin\.com/jobs/view/[a-z0-9-]+-\d+)", url)
            if m:
                display_url = m.group(1)
        block = [f"<b>{title}</b>"]
        if company:
            block.append(f"🏢 {company}")
        if sal:
            block.append(f"💰 {sal}")
        if loc:
            block.append(f"📍 {loc}")
        # Jay-only extras (other profiles never set these keys)
        if job.get("_struggling"):
            block.append(f"⏳ Struggling to hire: {html.escape(job['_struggling'])}")
        if job.get("also_on"):
            block.append(f"🔁 Also on: {html.escape(', '.join(job['also_on']))}")
        if job.get("_check_by_hand"):
            block.append("🔎 Check by hand: the full ad was hidden, crypto link not confirmed")
        block.append(f"🔗 {display_url}")
        block.append("")
        return block

    timestamp = datetime.now().strftime("%d %b %Y %H:%M")

    # Safety cap: if a profile would suddenly emit > MAX_JOBS_PER_PROFILE
    # new jobs in a single run, treat it as a dedup-state corruption (like
    # the 868-job blast that happened when the GH Actions cache evicted)
    # and write a "needs review" file instead of spamming Telegram.
    # On the first run of the upgraded feed the backlog check below runs
    # first, so a big backlog is sent as one file rather than swallowed.
    MAX_JOBS_PER_PROFILE = 200

    # Route c: the companies with roles on jobs.solana.com today.
    SOLANA_BOARD_KEYS = {exact_company_key(j.get("company", "")) for j in all_jobs
                         if j.get("source") == "SolanaJobs" and (j.get("company") or "").strip()}
    print(f"  Patch column {'read' if PATCHES is not None else 'not read'}, "
          f"{len(SOLANA_BOARD_KEYS)} companies on jobs.solana.com today", file=sys.stderr)

    def write_roles(lines: list[str], jobs: list[dict], name: str) -> None:
        """Engineering roles first, then the rest under their own heading."""
        eng, other = engineering_first(jobs) if name in OTHER_ROLES_LABEL else (jobs, [])
        for job in eng:
            lines.extend(format_job_block(job))
        if other:
            if eng:
                lines.extend([f"<b>{OTHER_ROLES_LABEL[name]}</b>", ""])
            for job in other:
                lines.extend(format_job_block(job))

    for p in PROFILES:
        seen = profile_seen[p["name"]]
        matches = p["matches"]
        digest_path = out_dir / p["digest_file"]
        seen_path = base / p["seen_file"]
        backlog_path = out_dir / f"backlog_{p['name']}.txt"
        if backlog_path.exists():
            backlog_path.unlink()

        def save_seen_state():
            if dry_run:
                return
            _save_seen_for(seen_path, seen)
            if p["name"] == "jay":
                _save_json(base / JAY_CHECKED_FILE, jay_checked)
                _save_json(base / JAY_HISTORY_FILE, jay_history)

        # 1. Candidates: matching and not seen before
        catch_up_path = out_dir / f"catch_up_{p['name']}.txt"
        if catch_up_path.exists():
            catch_up_path.unlink()
        if p["name"] == "jay":
            catch_up = [] if catch_up_run else None
            candidates = jay_select(all_jobs, seen, jay_checked, jay_history, today_iso,
                                    watcher_sent=load_watcher_sent(book), catch_up=catch_up)
            for line in jay_fetch_summary():
                print(line, file=sys.stderr)
            if catch_up is not None:
                catch_up_sent = True
                catch_up_count = len(catch_up)
                print(f"  Catch-up: {len(catch_up)} role(s) at Jay's Solana companies open over 3 months",
                      file=sys.stderr)
            if catch_up:
                lines = [f"📎 <b>Catch-up, {timestamp}</b>",
                         f"<i>{len(catch_up)} roles at your Solana companies, open over 3 months, "
                         f"that weren't sent to you in the last four weeks</i>", ""]
                write_roles(lines, sorted(catch_up, key=lambda j: (j.get("company", "").lower(),
                                                                   j.get("title", "").lower())), "jay")
                catch_up_path.write_text(_plain_digest(lines), encoding="utf-8")
        else:
            # Same order as before: first matching copy of each id wins.
            # Hugo (the Patch split): his Rust rule plus the Rust roles Jay's
            # reading found, minus every role that is Jay's.
            candidates, taken = [], set()
            jay_seen = profile_seen["jay"]
            hugo_reads = 0
            for job in all_jobs:
                if job["_jid"] in seen or job["_jid"] in taken \
                        or any(a in seen for a in job.get("_alt_jids") or ()):
                    continue
                if p["name"] == "hugo":
                    if routes_to_jay(job, jay_seen):
                        continue
                    ok = job["_jid"] in JAY_RUST_FOR_HUGO or matches(job)
                    if not ok and backlog_run and hugo_reads < HUGO_CATCH_UP_READS \
                            and jay_seen_before_split(job, jay_seen):
                        # A role only Jay had: read its ad once for Rust.
                        hugo_reads += 1
                        ok = rust_in_full_ad(job)
                    # Reading the ad can show it mentions Solana, so check again.
                    if not ok or routes_to_jay(job, jay_seen):
                        continue
                elif not matches(job):
                    continue
                taken.add(job["_jid"])
                candidates.append(job)
            if p["name"] == "hugo" and hugo_reads:
                print(f"  Hugo catch-up: {hugo_reads} ad(s) read of roles only Jay had", file=sys.stderr)
            if p["name"] == "hugo":
                # One copy per role (Jay, 22 Dec 2026), as in Jay's feed: copies
                # of a role from several sites, one perhaps with no company
                # name, become one role (28 Dec: a role came twice in Hugo's
                # catch-up file). Every copy's id is remembered as seen.
                before = len(candidates)
                candidates = dedupe_jay_jobs(candidates)
                if before != len(candidates):
                    print(f"  Hugo: {before - len(candidates)} copies joined to roles from other sites",
                          file=sys.stderr)

        def mark_seen(job):
            for jid in job.get("_member_ids") or [job["_jid"]]:
                seen[jid] = today_iso

        # 1b. Roles already open on the new sources: one catch-up file, once.
        if sources_due and p["name"] in ("jay", "hugo"):
            candidates, catch_up_roles, too_old = split_new_source_catch_up(candidates, today_iso)
            hidden_old = len(set(JAY_OLD_NEW_SOURCE)) if p["name"] == "jay" else 0
            if sources_catch_up_run:
                for job in catch_up_roles + too_old:
                    mark_seen(job)
                sources_catch_up_done = True
                n_old = len(too_old) + hidden_old
                sources_catch_up_counts[p["name"]] = (len(catch_up_roles), n_old)
                print(f"  New sources catch-up: {len(catch_up_roles)} role(s) in the file, "
                      f"{n_old} over 3 months left out", file=sys.stderr)
                if catch_up_roles:
                    lines = [f"📎 <b>Catch-up, {timestamp}</b>",
                             f"<i>{len(catch_up_roles)} roles already open on the company job boards the feed now reads again "
                             f"and on two job sites the feed can now read in full. Posted in the last 3 months, "
                             f"or with no date shown."
                             + (f" {n_old} older roles were left out." if n_old else "") + "</i>", ""]
                    write_roles(lines, sorted(catch_up_roles, key=lambda j: (j.get("company", "").lower(),
                                                                             j.get("title", "").lower())),
                                p["name"])
                    earlier = catch_up_path.read_text(encoding="utf-8") + "\n\n" if catch_up_path.exists() else ""
                    catch_up_path.write_text(earlier + _plain_digest(lines), encoding="utf-8")
            # Otherwise (the Sheet couldn't be read) they wait for a day it can,
            # unsent and not marked as seen.

        # 2. One-off backlog after the feed upgrade: mark everything seen and
        #    send one message plus the full list as a file.
        if backlog_run and len(candidates) > BACKLOG_MIN_JOBS:
            for job in candidates:
                mark_seen(job)
            lines = [f"📦 <b>{p['label']} backlog, {timestamp}</b>",
                     f"<i>{len(candidates)} roles</i>", ""]
            write_roles(lines, candidates, p["name"])
            backlog_path.write_text(_plain_digest(lines), encoding="utf-8")
            digest_path.write_text(
                f"📦 <b>{p['label']}, {timestamp}</b>\n"
                f"Backlog after the feed upgrade: {len(candidates)} roles. "
                f"Full list attached. Normal daily digests start tomorrow.\n",
                encoding="utf-8",
            )
            print(f"\n  → {p['name']:8s} ({p['label']}): backlog of {len(candidates)} sent as a file",
                  file=sys.stderr)
            save_seen_state()
            continue

        # 3. Normal run: HEAD-validate each URL before shipping. Skip if the
        #    link 404s (aggregator boards like Getro sometimes serve URLs whose
        #    target job has been removed from that specific portfolio). We
        #    mark the seen set BEFORE the validation check so dead URLs don't
        #    keep getting re-validated on every future run.
        new_for_profile: list[dict] = []
        dead_url_count = 0
        for job in candidates:
            mark_seen(job)
            if not url_is_alive(job.get("url", "")):
                dead_url_count += 1
                continue
            new_for_profile.append(job)

        print(
            f"\n  → {p['name']:8s} ({p['label']}): {len(new_for_profile)} new"
            f" ({dead_url_count} dropped as dead links)",
            file=sys.stderr,
        )

        # Safety cap — bail without sending if suspicious volume
        if len(new_for_profile) > MAX_JOBS_PER_PROFILE:
            print(
                f"  [SAFETY] {p['name']} would emit {len(new_for_profile)} jobs "
                f"(> {MAX_JOBS_PER_PROFILE}). Marking all as seen but writing "
                f"empty digest so Telegram isn't spammed.",
                file=sys.stderr,
            )
            # Still persist the seen set so the *next* run starts clean.
            save_seen_state()
            digest_path.write_text(
                f"<b>{p['label']} — {timestamp}</b>\n"
                f"Safety cap tripped: {len(new_for_profile)} would-be-new jobs suppressed. "
                f"Dedup state has been refreshed; tomorrow's run will be normal.\n",
                encoding="utf-8",
            )
            continue

        if not new_for_profile:
            digest_path.write_text(
                f"<b>{p['label']} — {datetime.now().strftime('%d %b %Y')}</b>\n"
                f"No new jobs since last run.\n",
                encoding="utf-8",
            )
            save_seen_state()
            continue

        # Split into regular vs. big-company jobs (only meaningful for Jay
        # really, but harmless for the others).
        regular_jobs, big_co_jobs = [], []
        for job in new_for_profile:
            company_lower = apply_company_fixes(job.get("company", "")).lower().strip()
            if company_lower in BIG_COMPANIES:
                big_co_jobs.append(job)
            else:
                regular_jobs.append(job)

        # Jay and Hugo: engineering roles first. Everything else goes at the
        # bottom under its own heading (the job blocks are unchanged, so the
        # Patch app still reads jobs_digest.txt).
        other_jobs: list[dict] = []
        if p["name"] in OTHER_ROLES_LABEL:
            regular_jobs, other_regular = engineering_first(regular_jobs)
            big_co_jobs, other_big = engineering_first(big_co_jobs)
            other_jobs = other_regular + other_big

        digest_lines: list[str] = []
        if regular_jobs:
            digest_lines.append(
                f"🆕 <b>{p['label']} Jobs — {timestamp}</b>"
            )
            digest_lines.append(f"<i>{len(regular_jobs)} new jobs</i>")
            digest_lines.append("")
            for job in regular_jobs:
                digest_lines.extend(format_job_block(job))

        if big_co_jobs:
            if digest_lines:
                digest_lines.append("")  # blank line between sections
            digest_lines.append(
                f"🏦 <b>Big Co Jobs — {timestamp}</b>"
            )
            digest_lines.append(f"<i>{len(big_co_jobs)} roles from larger companies</i>")
            digest_lines.append("")
            for job in big_co_jobs:
                digest_lines.extend(format_job_block(job))

        if other_jobs:
            if digest_lines:
                digest_lines.append("")
            digest_lines.append(f"🧭 <b>{OTHER_ROLES_LABEL[p['name']]}, {timestamp}</b>")
            digest_lines.append(f"<i>{len(other_jobs)} roles</i>")
            digest_lines.append("")
            for job in other_jobs:
                digest_lines.extend(format_job_block(job))

        # Jay only: sites that blocked us with a bot check or sign-in wall
        if p["name"] == "jay" and JAY_FETCH_STATS["blocked_hosts"]:
            digest_lines.append(
                "🔎 Couldn't read full ads on "
                + ", ".join(sorted(JAY_FETCH_STATS["blocked_hosts"]))
                + " (bot check or sign-in wall). Worth a look by hand."
            )

        # Always append the search-link footer so the user has a manual
        # fallback to explore platforms we can't reliably scrape
        # (LinkedIn, Twitter, broad Google). Per-profile keywords.
        digest_lines.extend(_render_search_footer(p["name"]))

        digest_path.write_text("\n".join(digest_lines), encoding="utf-8")
        save_seen_state()

    # Notes at the end of Jay's digest (the Patch app reads the job blocks above).
    jay_digest = out_dir / "jobs_digest.txt"
    notes = []
    if (out_dir / "catch_up_jay.txt").exists() and sources_catch_up_done:
        notes.append("📎 Catch-up attached: roles already open on the company job boards the feed now reads again and on two "
                     "job sites the feed can now read in full, 3 months old at most. This comes once.")
    elif (out_dir / "catch_up_jay.txt").exists():
        notes.append("📎 Catch-up attached: every role at your Solana companies that has been open over "
                     "3 months and wasn't sent to you in the last four weeks. This comes once.")
    if PATCHES is None and not dry_run:
        notes.append("⚠️ The Sheet couldn't be read, so the Patch column is unknown today. Only companies "
                     "on jobs.solana.com count as yours, and roles at others you marked Jay may be missing.")
    if notes and jay_digest.exists():
        jay_digest.write_text(jay_digest.read_text(encoding="utf-8").rstrip("\n") + "\n\n"
                              + "\n".join(notes) + "\n", encoding="utf-8")

    hugo_digest = out_dir / "jobs_digest_hugo.txt"
    if (out_dir / "catch_up_hugo.txt").exists() and sources_catch_up_done and hugo_digest.exists():
        hugo_digest.write_text(hugo_digest.read_text(encoding="utf-8").rstrip("\n") + "\n\n📎 Catch-up attached: "
                               "Rust roles already open on job boards the feed now reads, 3 months old at most. "
                               "This comes once.\n", encoding="utf-8")

    state = dict(feed_state)
    state.setdefault("patch_split_from", PATCH_SPLIT_FROM)
    if sources_catch_up_done:
        state["sources_catch_up_version"] = SOURCES_CATCH_UP_VERSION
        for name, (n_file, n_old) in sources_catch_up_counts.items():
            print(f"  {name}: new sources catch-up file {n_file} roles, {n_old} over 3 months left out",
                  file=sys.stderr)
    if catch_up_sent:
        state["jay_catch_up_sent"] = today_iso
    if dry_run:
        _write_patch_replay(all_jobs, profile_seen["jay"], out_dir, today_iso,
                            catch_up_count if catch_up_sent else None)
        _write_dry_run_report(all_jobs, out_dir, today_iso)
    else:
        if JAY_FETCH_STATS["over_budget"]:
            # Not every old job was read yet: stay in backlog mode next run so
            # the leftovers also arrive as one file instead of a flood.
            print(f"  Backlog mode continues: {JAY_FETCH_STATS['over_budget']} ads still to read",
                  file=sys.stderr)
        else:
            state["jay_feed_version"] = JAY_FEED_VERSION
        _save_json(base / FEED_STATE_FILE, state)

    # For backward compat with anyone running the script locally and piping
    # stdout to a file, also echo Jay's digest to stdout.
    jay_path = out_dir / "jobs_digest.txt"
    if jay_path.exists():
        print(jay_path.read_text(encoding="utf-8"))

    return all_jobs


REPLAY_DAY = "2026-12-16"     # the backlog Jay was sent after the feed upgrade


def _id_part(text: str, n: int) -> str:
    """A name as make_seen_id keeps it (letters and digits, cut to n)."""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())[:n]


def _write_patch_replay(all_jobs: list[dict], jay_seen: dict, out_dir: Path, today_iso: str,
                        catch_up_count: int | None) -> None:
    """Test run only: how the 16 Dec backlog sorts under the Patch split.
    Counts only (the log is public). Roles still open are judged with the
    feed's own rule, reading the ad. Roles closed since are judged by name
    only, from the id the feed kept (job::title::company)."""
    ids = [i for i, day in jay_seen.items() if day == REPLAY_DAY]
    by_id: dict[str, dict] = {}
    for job in all_jobs:
        for i in (job["_jid"], *(job.get("_alt_jids") or ())):
            by_id.setdefault(i, job)
    open_counts: Counter = Counter()
    closed_counts: Counter = Counter()
    board = {_id_part(c, 30) for c in SOLANA_BOARD_KEYS}
    for jid in ids:
        job = by_id.get(jid)
        if job is not None:
            copy = dict(job)
            tidy_jay_job(copy)
            decision, reason = jay_evaluate(copy, job)
            route = copy.get("_jay_route", "")
            if decision:
                open_counts[{"a": "stay with Jay: Solana, SVM or Anchor in the title or ad",
                             "b": "stay with Jay: the company's Patch is Jay",
                             "c": "stay with Jay: the company is on jobs.solana.com"}.get(route, "stay with Jay")] += 1
            elif copy.get("_rust_for_hugo"):
                open_counts["move to Hugo: Rust, no Solana"] += 1
            elif decision is None:
                open_counts["undecided: the ad couldn't be read today"] += 1
            else:
                open_counts["drop: " + ("closed or on the Blocked tab" if "closed" in reason or "Blocked" in reason
                                        else "no Solana or Rust found in the ad")] += 1
            continue
        parts = jid.split("::")
        if len(parts) != 3 or parts[0] != "job":
            closed_counts["no longer open, can't be judged (no name in its id)"] += 1
            continue
        title, company = parts[1], parts[2]
        patch = _COMPACT_PATCHES.get(company, "")
        if patch == patches.JAY:
            closed_counts["no longer open, would stay with Jay: the company's Patch is Jay"] += 1
        elif patch != patches.HUGO and company in board:
            closed_counts["no longer open, would stay with Jay: the company is on jobs.solana.com"] += 1
        elif any(word in title for word in ("solana", "svm", "anchor")):
            closed_counts["no longer open, would stay with Jay: Solana in the title"] += 1
        else:
            closed_counts["no longer open, would move to Hugo (unless its ad mentioned Solana)"] += 1
    lines = ["Patch split replay: the 16 Dec backlog under the new rules (counts only)", ""]
    if catch_up_count is not None:
        lines.append(f"Catch-up attachment (sent once): {catch_up_count} roles at Jay's Solana companies "
                     "open over 3 months that he wasn't sent in the last four weeks")
    lines.append(f"Patch column: {'read from the Sheet' if PATCHES is not None else 'not read (jobs.solana.com only)'}")
    lines.append(f"Role ids first recorded on {REPLAY_DAY}: {len(ids)}")
    lines.append(f"  Still open today: {sum(open_counts.values())}")
    lines += [f"    {n} {label}" for label, n in sorted(open_counts.items())]
    lines.append(f"  No longer open: {sum(closed_counts.values())}")
    lines += [f"    {n} {label}" for label, n in sorted(closed_counts.items())]
    text = "\n".join(lines) + "\n"
    (out_dir / "patch_replay.txt").write_text(text, encoding="utf-8")
    print("\n" + text, file=sys.stderr)


_COMPACT_PATCHES: dict[str, str] = {}   # company name as in a seen id -> Patch (set with the Sheet)


def _write_dry_run_report(all_jobs: list[dict], out_dir: Path, today_iso: str) -> None:
    """Dry run only: Jay's decision on EVERY job in the pool, ignoring what
    was already sent, so the test cases in CLAUDE.md can be checked."""
    report: list = []
    kept = jay_select(all_jobs, {}, {}, {}, today_iso, ignore_state=True, report=report)
    lines = ["Jay feed dry-run report (every job in today's pool, ignoring what was already sent)", ""]
    lines.append(f"KEPT after merging duplicates: {len(kept)}")
    for job in kept:
        extra = []
        if job.get("also_on"):
            extra.append("also on " + ", ".join(job["also_on"]))
        if job.get("_struggling"):
            extra.append("struggling: " + job["_struggling"])
        if job.get("_company_filled"):
            extra.append("company filled in")
        if job.get("_check_by_hand"):
            extra.append("check by hand")
        lines.append(f"  KEEP | {job.get('title','')} | {job.get('company','') or '?'} | "
                     f"{', '.join(extra)} | {job.get('url','')}")
    lines += ["", "All decisions:"]
    label = {True: "KEEP", False: "DROP", None: "LATER"}
    report = [(False, f"posted {job['_too_old']}, older than 3 months", job)
              if decision is True and job.get("_too_old") else (decision, reason, job)
              for decision, reason, job in report]
    for decision, reason, job in sorted(report, key=lambda r: (str(r[0]), r[2].get("company", ""))):
        lines.append(f"  {label[decision]:5s} | {reason} | {job.get('title','')} | "
                     f"{job.get('company','') or '?'} | {job.get('source','')} | {job.get('url','')}")
    (out_dir / "jay_report.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Opening of every ad read (public ad text), so decisions can be checked.
    snippets = {url: {"length": len(text), "start": text[:400]} for url, (text, _) in _JAY_DESC_CACHE.items()}
    (out_dir / "jay_ad_text.json").write_text(json.dumps(snippets, indent=1), encoding="utf-8")
    print(f"  Dry run: wrote {out_dir / 'jay_report.txt'}", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    parser.add_argument("--dry-run", action="store_true",
                        help="write digests to ./dry_run/ and save no state")
    parser.add_argument("--with-sheet", action="store_true",
                        help="with --dry-run: read the Sheet (never written) for the Patch column")
    args = parser.parse_args()
    run(reset=args.reset, dry_run=args.dry_run, read_sheet=args.with_sheet)
