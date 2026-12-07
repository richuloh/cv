#!/usr/bin/env python3
"""Download the public ORCID record and keep a compact, site-friendly snapshot."""

from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = ROOT / "content" / "profile.json"
OUTPUT_PATH = ROOT / "data" / "orcid.json"
API_ROOT = "https://pub.orcid.org/v3.0"
CROSSREF_ROOT = "https://api.crossref.org/works"


def read_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def nested_value(value: Any, *keys: str, default: str = "") -> str:
    current = value
    for key in keys:
        if not isinstance(current, dict):
            return default
        current = current.get(key)
    if current is None:
        return default
    return str(current).strip()


def validate_orcid(orcid_id: str) -> None:
    compact = orcid_id.replace("-", "").upper()
    if not re.fullmatch(r"\d{15}[\dX]", compact):
        raise ValueError(f"Invalid ORCID format: {orcid_id}")

    total = 0
    for digit in compact[:15]:
        total = (total + int(digit)) * 2
    result = (12 - (total % 11)) % 11
    expected = "X" if result == 10 else str(result)
    if compact[-1] != expected:
        raise ValueError(f"Invalid ORCID checksum: {orcid_id}")


def fetch_json(url: str, user_agent: str, attempts: int = 3, accept: str = "application/vnd.orcid+json") -> dict[str, Any]:
    request = Request(
        url,
        headers={
            "Accept": accept,
            "User-Agent": user_agent,
        },
    )
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError):
            if attempt == attempts - 1:
                raise
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Unable to fetch {url}")


def date_parts(item: dict[str, Any]) -> dict[str, str]:
    raw = item.get("publication-date") or {}
    return {
        "year": nested_value(raw, "year", "value"),
        "month": nested_value(raw, "month", "value"),
        "day": nested_value(raw, "day", "value"),
    }


def external_ids(item: dict[str, Any]) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    raw_ids = (item.get("external-ids") or {}).get("external-id") or []
    for raw in raw_ids:
        id_type = str(raw.get("external-id-type") or "").lower().strip()
        value = str(raw.get("external-id-value") or "").strip()
        if not id_type or not value:
            continue
        if id_type == "doi":
            value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value, flags=re.I).lower()
        url = nested_value(raw, "external-id-url", "value")
        result[id_type] = {"value": value, "url": url}
    return result


def contributors(item: dict[str, Any]) -> list[dict[str, str]]:
    result = []
    raw_contributors = (item.get("contributors") or {}).get("contributor") or []
    for raw in raw_contributors:
        name = nested_value(raw, "credit-name", "value")
        if not name:
            continue
        attributes = raw.get("contributor-attributes") or {}
        result.append(
            {
                "name": name,
                "role": str(attributes.get("contributor-role") or ""),
                "sequence": str(attributes.get("contributor-sequence") or ""),
            }
        )
    return result


def normalize_work(summary: dict[str, Any], detail: dict[str, Any]) -> dict[str, Any]:
    source = detail or summary
    ids = external_ids(source) or external_ids(summary)
    doi = ids.get("doi", {})
    url = doi.get("url") or nested_value(source, "url", "value")
    if doi.get("value") and not url:
        url = f"https://doi.org/{doi['value']}"

    title = nested_value(source, "title", "title", "value")
    if not title:
        title = nested_value(summary, "title", "title", "value")

    source_name = nested_value(source, "source", "source-name", "value")
    return {
        "put_code": source.get("put-code") or summary.get("put-code"),
        "title": title,
        "journal": nested_value(source, "journal-title", "value")
        or nested_value(summary, "journal-title", "value"),
        "type": str(source.get("type") or summary.get("type") or ""),
        "date": date_parts(source if source.get("publication-date") else summary),
        "contributors": contributors(source),
        "external_ids": ids,
        "url": url,
        "source": source_name,
    }


def crossref_authors(doi: str, user_agent: str) -> list[dict[str, str]]:
    """Author list from Crossref, used only when the ORCID copy of a work carries no contributors."""
    try:
        message = fetch_json(f"{CROSSREF_ROOT}/{quote(doi, safe='/')}", user_agent, attempts=2, accept="application/json").get("message") or {}
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError):
        return []
    result = []
    for position, author in enumerate(message.get("author") or []):
        name = " ".join(part for part in (author.get("given"), author.get("family")) if part) or str(author.get("name") or "")
        if name.strip():
            result.append({"name": name.strip(), "role": "author", "sequence": "first" if position == 0 else "additional"})
    return result


def merge_group(versions: list[dict[str, Any]]) -> dict[str, Any]:
    """Collapse the copies ORCID groups as one work (one per source) into a single entry.

    ORCID lists the copy from the most recently added source first, and some sources
    (e.g. Web of Science) push copies without an author list. Take the copy with the
    richest author list so authorship order and per-work overrides stay stable.
    """
    best = max(
        range(len(versions)),
        key=lambda index: (len(versions[index]["contributors"]), bool(versions[index]["external_ids"].get("doi")), -index),
    )
    work = dict(versions[best])
    merged_ids: dict[str, dict[str, str]] = {}
    for version in versions:
        for id_type, value in version["external_ids"].items():
            merged_ids.setdefault(id_type, value)
    merged_ids.update(work["external_ids"])
    work["external_ids"] = merged_ids
    if not work.get("journal"):
        work["journal"] = next((version["journal"] for version in versions if version.get("journal")), "")
    work["put_codes"] = [version["put_code"] for version in versions if version.get("put_code")]
    work["sources"] = sorted({version["source"] for version in versions if version.get("source")})
    return work


def affiliation_date(item: dict[str, Any], key: str) -> str:
    raw = item.get(key) or {}
    year = nested_value(raw, "year", "value")
    month = nested_value(raw, "month", "value")
    day = nested_value(raw, "day", "value")
    return "-".join(part for part in (year, month, day) if part)


def normalize_affiliations(record: dict[str, Any], section: str, summary_key: str) -> list[dict[str, str]]:
    activities = record.get("activities-summary") or {}
    groups = (activities.get(section) or {}).get("affiliation-group") or []
    result: list[dict[str, str]] = []
    for group in groups:
        for wrapper in group.get("summaries") or []:
            item = wrapper.get(summary_key) or {}
            organization = item.get("organization") or {}
            result.append(
                {
                    "organization": str(organization.get("name") or ""),
                    "role": str(item.get("role-title") or item.get("role") or ""),
                    "department": str(item.get("department-name") or item.get("department") or ""),
                    "start": affiliation_date(item, "start-date"),
                    "end": affiliation_date(item, "end-date"),
                }
            )
    return result


def timestamp_from_millis(raw: Any) -> str:
    try:
        millis = int((raw or {}).get("value"))
    except (TypeError, ValueError, AttributeError):
        return ""
    return datetime.fromtimestamp(millis / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def main() -> int:
    profile = read_json(PROFILE_PATH)
    orcid_id = profile["orcid_id"]
    validate_orcid(orcid_id)

    public_email = profile.get("contact", {}).get("emails", ["cv@example.org"])[0]
    user_agent = f"richul-oh-cv/1.0 (mailto:{public_email})"
    record_url = f"{API_ROOT}/{orcid_id}/record"
    print(f"Fetching ORCID record {orcid_id} ...")
    record = fetch_json(record_url, user_agent)

    groups = ((record.get("activities-summary") or {}).get("works") or {}).get("group") or []
    grouped = [group.get("work-summary") or [] for group in groups]
    grouped = [summaries for summaries in grouped if summaries]

    def fetch_detail(summary: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        put_code = summary.get("put-code")
        if not put_code:
            return summary, {}
        detail_url = f"{API_ROOT}/{orcid_id}/work/{put_code}"
        try:
            return summary, fetch_json(detail_url, user_agent)
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as error:
            print(f"Warning: using summary for work {put_code}: {error}", file=sys.stderr)
            return summary, {}

    with ThreadPoolExecutor(max_workers=4) as executor:
        details = [list(executor.map(fetch_detail, summaries)) for summaries in grouped]
    merged = [merge_group([normalize_work(summary, detail) for summary, detail in versions]) for versions in details]

    # Crossref's polite pool only needs a contact URL; the e-mail address stays with ORCID.
    crossref_agent = "richul-oh-cv/1.0 (+https://orcid.org/" + orcid_id + ")"
    normalized: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for work in merged:
        doi = (work["external_ids"].get("doi") or {}).get("value")
        if not work["contributors"] and doi:
            work["contributors"] = crossref_authors(doi, crossref_agent)
            if work["contributors"]:
                work["contributors_source"] = "crossref"
        has_identifier = any(work["external_ids"].get(key) for key in ("doi", "pmid", "pmc"))
        if not work["contributors"] and not has_identifier:
            # Typically a meeting abstract pushed by an indexing service: no DOI and no
            # author list, so it can be neither linked nor classified. Keep it out of the list.
            skipped.append({key: work.get(key) for key in ("put_code", "title", "journal", "date", "sources")})
            print(f"Skipped (no DOI/PMID and no authors): {work['title'][:90]}")
            continue
        normalized.append(work)

    def sort_key(work: dict[str, Any]) -> tuple[str, str, str, str]:
        date = work["date"]
        return (date.get("year", ""), date.get("month", ""), date.get("day", ""), work["title"])

    normalized.sort(key=sort_key, reverse=True)
    person = record.get("person") or {}
    name = person.get("name") or {}
    result = {
        "orcid_id": orcid_id,
        "orcid_url": f"https://orcid.org/{orcid_id}",
        "api_record_url": record_url,
        "name": {
            "given": nested_value(name, "given-names", "value"),
            "family": nested_value(name, "family-name", "value"),
            "credit": nested_value(name, "credit-name", "value"),
        },
        "last_synced_utc": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "record_last_modified_utc": timestamp_from_millis(record.get("history", {}).get("last-modified-date")),
        "works": normalized,
        "skipped_works": skipped,
        "affiliations": {
            "employment": normalize_affiliations(record, "employments", "employment-summary"),
            "education": normalize_affiliations(record, "educations", "education-summary"),
            "qualification": normalize_affiliations(record, "qualifications", "qualification-summary"),
        },
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = OUTPUT_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(OUTPUT_PATH)
    print(f"Saved {len(normalized)} public works to {OUTPUT_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
