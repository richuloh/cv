#!/usr/bin/env python3
"""Look up Journal Impact Factors for the journals in the publication list.

Local helper, not part of the site build. It reads the licensed JCR lists kept in
"JCR Reports/impact-factors/" (git-ignored, never published) and writes only the
handful of values for this CV's own journals to content/journal_metrics.json,
which the site build reads. Requires PyMuPDF (PDF lists) and openpyxl (xlsx lists).

Rule: a paper published in year Y shows the JIF of year Y-1, i.e. the JCR edition
released in June of year Y (file JCR<Y>_IF<Y-1>.*).

Usage:  python scripts/lookup_jif.py            # fill in missing values
        python scripts/lookup_jif.py --verbose  # also print the matched source rows
"""

from __future__ import annotations

import collections
import html
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_site import all_works, journal_key  # noqa: E402

JCR_DIR = ROOT / "JCR Reports" / "impact-factors"
OUTPUT = ROOT / "content" / "journal_metrics.json"
# JCR titles that differ from the title used by the journal itself / Crossref.
JCR_NAME_ALIASES = {"retinathejournalofretinalandvitreousdiseases": "retina"}
ISSN = re.compile(r"^\d{4}-\d{3}[\dXx]$")
DECIMAL = re.compile(r"^\d{1,3}\.\d{1,3}$")
QUARTILE = re.compile(r"^Q[1-4]$")
THOUSANDS = re.compile(r"^\d{1,3}(,\d{3})+$")  # a "total cites" column


def clean_tokens(tokens: list[str]) -> list[str]:
    """Undo quirks of individual lists: an ISSN glued to a clipped title, comma decimals ("4,2")."""
    cleaned: list[str] = []
    for token in tokens:
        glued = re.fullmatch(r"(.*[A-Za-z])(\d{4}-\d{3}[\dXx])", token)
        if glued:
            cleaned += [glued.group(1), glued.group(2)]
        elif re.fullmatch(r"\d{1,3},\d", token):
            cleaned.append(token.replace(",", "."))
        else:
            cleaned.append(token)
    return cleaned


def crossref_journal(doi: str) -> tuple[str, list[str]]:
    request = Request(
        f"https://api.crossref.org/works/{quote(doi, safe='/')}",
        headers={"Accept": "application/json", "User-Agent": "richul-oh-cv/1.0 (journal lookup)"},
    )
    try:
        with urlopen(request, timeout=30) as response:
            message = json.loads(response.read().decode("utf-8")).get("message") or {}
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError):
        return "", []
    return (message.get("container-title") or [""])[0], [str(i).upper() for i in message.get("ISSN") or []]


def pdf_lines(path: Path):
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    for page in pymupdf.open(path):
        buckets: dict[int, list[tuple[float, str]]] = collections.defaultdict(list)
        for x0, y0, _x1, y1, word, *_ in page.get_text("words"):
            buckets[round((y0 + y1) / 6)].append((x0, word))
        for bucket in sorted(buckets):
            yield [word for _, word in sorted(buckets[bucket])]


def xlsx_lines(path: Path):
    import openpyxl

    sheet = openpyxl.load_workbook(path, read_only=True).worksheets[0]
    rows = sheet.iter_rows(values_only=True)
    header = [str(cell or "").strip().lower() for cell in next(rows)]
    for row in rows:
        yield dict(zip(header, row))


def match_pdf(tokens: list[str], key: str, issns: set[str], previous: list[str]) -> dict[str, str] | None:
    tokens = clean_tokens(tokens)
    words = tokens[1:] if tokens and tokens[0].isdigit() and len(tokens) > 2 else tokens  # leading rank column
    cut = next(
        (i for i, t in enumerate(words) if ISSN.match(t) or DECIMAL.match(t) or QUARTILE.match(t) or THOUSANDS.match(t) or t == "N/A"),
        len(words),
    )
    name_key = journal_key(" ".join(words[:cut]))
    name_key = JCR_NAME_ALIASES.get(name_key, name_key)
    line_issns = {t.upper() for t in words if ISSN.match(t)}
    truncated = len(name_key) >= 30 and key.startswith(name_key)  # some lists clip long titles
    prefix = min(18, len(key))
    by_issn = bool(issns & line_issns) and name_key[:prefix] == key[:prefix]  # lists with a publisher column after the title
    if not (name_key == key or truncated or by_issn):
        return None
    decimals = [t for t in words[cut:] if DECIMAL.match(t)]
    value = decimals[0] if decimals else ""
    row = " ".join(tokens)
    if len(decimals) <= 2 and previous and all(re.fullmatch(r"[\d.]+", t) for t in previous) and len(previous) >= 3:
        # A wrapped table row: most of the numeric columns, JIF first, sit on the line above the title.
        value = next((t for t in previous if DECIMAL.match(t)), value)
        row = " ".join(previous) + " // " + row
    quartile = next((t for t in words[cut:] if QUARTILE.match(t)), "")
    return {"value": value, "quartile": quartile, "row": row} if value else None


def match_xlsx(row: dict[str, Any], key: str, issns: set[str]) -> dict[str, str] | None:
    row_issns = {str(row.get(col) or "").upper() for col in ("issn", "eissn")} - {"", "N/A"}
    name_key = JCR_NAME_ALIASES.get(journal_key(str(row.get("name") or "")), journal_key(str(row.get("name") or "")))
    if not (name_key == key or (issns & row_issns)):
        return None
    category = str(row.get("category") or "")
    quartile = next((part for part in category.split("|") if QUARTILE.match(part)), "")
    value = str(row.get("jif") or "").strip()
    return {"value": value, "quartile": quartile, "row": f"{row.get('name')} | {value} | {category}"} if DECIMAL.match(value) else None


def main() -> int:
    verbose = "--verbose" in sys.argv
    data = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}
    journals: dict[str, Any] = data.setdefault("journals", {})

    needed: dict[int, dict[str, set[str]]] = collections.defaultdict(dict)  # jif year -> journal key -> issns
    for work in all_works():
        year = str((work.get("date") or {}).get("year") or "")
        key = journal_key(work.get("journal"))
        if not (year.isdigit() and key):
            continue
        entry = journals.setdefault(key, {"name": work.get("journal"), "issn": [], "jif": {}})
        if not entry.get("issn"):
            doi = ((work.get("external_ids") or {}).get("doi") or {}).get("value")
            name, issns = crossref_journal(doi) if doi else ("", [])
            entry["issn"] = issns
            entry["name"] = html.unescape(name).replace("®", "").strip() or entry["name"]
        if str(int(year) - 1) not in entry["jif"]:
            needed[int(year) - 1][key] = set(entry["issn"])

    missing: list[str] = []
    for jif_year in sorted(needed):
        sources = sorted(JCR_DIR.glob(f"JCR{jif_year + 1}_IF{jif_year}.*"))
        if not sources:
            missing += [f"IF {jif_year}: no file JCR{jif_year + 1}_IF{jif_year}.* -> {journals[k]['name']}" for k in needed[jif_year]]
            continue
        source = sources[0]
        found: dict[str, dict[str, str]] = {}
        if source.suffix.lower() == ".xlsx":
            for row in xlsx_lines(source):
                for key, issns in needed[jif_year].items():
                    if key not in found and (hit := match_xlsx(row, key, issns)):
                        found[key] = hit
        else:
            previous: list[str] = []
            for tokens in pdf_lines(source):
                for key, issns in needed[jif_year].items():
                    if key not in found and (hit := match_pdf(tokens, key, issns, previous)):
                        found[key] = hit
                previous = tokens
        for key in needed[jif_year]:
            hit = found.get(key)
            if not hit:
                missing.append(f"IF {jif_year}: not listed in {source.name} -> {journals[key]['name']}")
                continue
            journals[key]["jif"][str(jif_year)] = {"value": hit["value"], "quartile": hit["quartile"], "source": source.name}
            print(f"IF {jif_year}  {hit['value']:>6} {hit['quartile']:2}  {journals[key]['name']}" + (f"\n            row: {hit['row']}" if verbose else ""))

    data["_note"] = (
        "Journal Impact Factors for this CV's own journals only. Filled by scripts/lookup_jif.py from the "
        "local JCR lists; values may be corrected by hand. A paper published in year Y uses jif[Y-1]."
    )
    OUTPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for line in missing:
        print("MISSING  " + line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
