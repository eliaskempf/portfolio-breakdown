"""Conservative display labels; never used as instrument identities or persisted."""

from collections import defaultdict
from typing import Literal
import re
import unicodedata


ACRONYMS = {"ADR", "ADS", "AI", "AMD", "ASML", "AT&T", "BASF", "BMW", "BP", "BYD",
            "ETF", "ETN", "EUR", "GBP", "HSBC", "IBM", "IT", "LG", "LVMH", "MSCI",
            "KLA", "NXP", "SAP", "SK", "S&P", "TSMC", "UBS", "UCITS", "USD"}
BRANDS = {"nvidia": "Nvidia", "vaneck": "VanEck", "ishares": "iShares",
          "invesco": "Invesco", "xtrackers": "Xtrackers", "asml": "ASML", "kla": "KLA", "nxp": "NXP", "onsemi": "onsemi"}
# Public company aliases, matched as complete names (with optional share
# qualifiers). Never match merely "Taiwan", which could be another company.
ALIASES = {
    "taiwan semiconductor manufacturing": "TSMC",
    "taiwan semiconductor manufacturing co l": "TSMC",
    "amazon.com": "Amazon", "advanced micro devices": "AMD",
    "meta platforms": "Meta", "vertiv holdings": "Vertiv",
    "cadence design systems": "Cadence", "asml holding": "ASML",
    "space exploration technologies": "SpaceX", "stmicroelectronics": "STMicroelectronics",
    "on semiconductor": "onsemi", "sk hynix": "SK Hynix",
}
# Only remove trailing legal forms, including before explicit share qualifiers.
LEGAL_END = re.compile(
    r"(?:,?\s+(?:incorporated|inc\.?|corporation|corp\.?|limited|ltd\.?|plc|ag|"
    r"co\.?\s+ltd\.?|company|co\.?|nv|n\.v\.))(?=$|\s+(?:[-–—]\s*)?(?:class\b|ADR\b|ADS\b))",
    re.IGNORECASE,
)


def display_name(name: str) -> str:
    """Tidy provider capitalization and legal suffixes, preserving share details.

    Mixed-case custom labels remain as entered. Acronyms, UCITS, currency,
    accumulation/distribution and share-class qualifiers are retained.
    """
    original = " ".join(unicodedata.normalize("NFKC", name).split())
    clean = original
    while (shorter := LEGAL_END.sub("", clean)) != clean:
        clean = shorter
    clean = clean or original
    qualifier = re.search(r"\s+(?:[-–—]\s*)?(?:class\b|ADR\b|ADS\b).*$", clean, re.IGNORECASE)
    base = clean[:qualifier.start()] if qualifier else clean
    if alias := ALIASES.get(base.casefold()):
        return alias + (" " + display_name(qualifier[0].strip()) if qualifier else "")
    uniform_case = clean.isupper() or clean.islower()
    words = []
    for word in clean.split():
        if word.casefold() in BRANDS:
            word = BRANDS[word.casefold()]
        elif uniform_case and word.upper() in ACRONYMS:
            word = word.upper()
        elif uniform_case:
            # Preserve single-letter classes and common instrument abbreviations.
            word = re.sub(r"[A-Za-z]+", lambda match: match[0].upper()
                          if match[0].upper() in ACRONYMS or len(match[0]) == 1
                          else match[0].capitalize(), word)
        words.append(word)
    return " ".join(words)


def instrument_name(row) -> str:
    """A presentation-only label; full source names and identities are retained."""
    get = row.get if hasattr(row, "get") else lambda key, default="": getattr(row, key, default)
    short = get("short_name", "")
    if isinstance(short, str) and short.strip():
        return short.strip()
    return compact_fund_name(get("name", ""))


def ambiguous_position_labels(positions):
    """Reveal full security names on a compact-label collision, then distinguish locations."""
    groups = defaultdict(list)
    for position_id, name, full_name, account in positions:
        location = account.strip() if isinstance(account, str) else ''
        groups[name].append((position_id, full_name or name, location))
    qualified = {}
    for name, group in groups.items():
        if len(group) < 2:
            continue
        accounts_by_full_name = defaultdict(set)
        for _, full_name, account in group:
            accounts_by_full_name[full_name].add(account)
        for position_id, full_name, account in group:
            label = full_name if len(accounts_by_full_name) > 1 else name
            if len(accounts_by_full_name[full_name]) > 1:
                label += f" · {account or 'Unspecified account'}"
            if label != name:
                qualified[position_id] = label
    return qualified


def compact_fund_name(name: str) -> str:
    """Short chart labels; full share-class information stays in position details.

    Only compact explicitly named funds. Do not guess truncated provider names,
    or remove currency from a hedging qualifier or leverage from an index.
    """
    original = display_name(name)
    original = re.sub(r"\b(MSCI Europe Momentum)\s+Factor\b", r"\1", original, flags=re.I)
    if not re.search(r"\b(?:UCITS|ETF)\b", original, flags=re.I):
        return original
    clean = re.sub(r"^Amundi Index Solutions\s*[-–—]\s*(?=Amundi\b)", "", original, flags=re.I)
    clean = re.sub(r"\b(?:UCITS\s+ETF|UCITS|ETF)\b", "", clean, flags=re.I)
    # Peel off trailing listing currency, distribution policy and share codes.
    # A suffix such as 'EUR Hedged' stops the loop and remains intact.
    suffix = re.compile(
        r"(?:[\s(]+|[-–—]\s*)(?:USD|EUR|GBP|CHF|JPY|CAD|AUD|"
        r"Acc(?:umulating|umulation)?|Dist(?:ributing|ribution)?|[1-9][CD]|[ACDI])\)?\.?$",
        re.I,
    )
    clean = clean.strip()
    while (shorter := suffix.sub("", clean).strip()) != clean:
        clean = shorter
    clean = re.sub(r"\(\s*\)", "", clean)
    return " ".join(clean.strip(" -–—").split()) or original


def position_names(holdings, *, account: Literal['auto', 'separate', 'always'] = 'auto') -> dict[str, str]:
    """Qualify duplicate labels without repeating an account shown in its own column."""
    rows = list(holdings.itertuples(index=False))
    labels = {row.position_id: instrument_name(row) for row in rows}
    labels.update(ambiguous_position_labels(
        (row.position_id, labels[row.position_id], row.name,
         getattr(row, 'account', '') if account == 'auto' else '') for row in rows))

    groups = defaultdict(list)
    for row in rows:
        key = row.position_id
        location = getattr(row, 'account', '')
        if not isinstance(location, str):
            location = ''
        if account == 'always' and location:
            labels[key] += f' · {location}'
        groups[labels[key], location if account == 'separate' else ''].append(row)
    # Identical provider names can still refer to different listings.
    used = set(labels.values())
    for (name, _), group in groups.items():
        if len(group) < 2:
            continue
        for number, row in enumerate(group, 1):
            ticker = getattr(row, 'ticker', '')
            label = f'{name} · {ticker}' if isinstance(ticker, str) and ticker else name
            candidate = label
            while candidate in used:
                candidate = f'{label} ({number})'
                number += 1
            labels[row.position_id] = candidate
            used.add(candidate)
    return labels


def named_holdings(holdings):
    result = holdings.copy()
    result["name"] = [instrument_name(row) for _, row in result.iterrows()]
    return result
