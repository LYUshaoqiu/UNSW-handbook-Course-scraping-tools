"""Export UNSW 2025 handbook course data to CSV and SQLite.

This script uses the public UNSW handbook sitemap to enumerate all 2025
course pages, then scrapes the embedded ``__NEXT_DATA__`` payload from each
course page. It writes:

1. a flattened CSV for easy inspection and downstream analysis
2. a SQLite database with both flattened fields and the raw page JSON
3. a JSON file listing any pages that failed to parse

The script intentionally targets 2025 only and does not roll over to 2026.
"""

from __future__ import annotations

import csv
import argparse
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


YEAR = 2025
SITEMAP_INDEX_URL = "https://www.handbook.unsw.edu.au/sitemap.xml"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) handbook-scraper/2025"
COURSE_URL_RE = re.compile(
    rf"^https://www\.handbook\.unsw\.edu\.au/[^/]+/courses/{YEAR}/[^/?#]+/?$",
    flags=re.IGNORECASE,
)
NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
    flags=re.DOTALL,
)
NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = ROOT / "data" / "final_data" / "exports"
CSV_PATH = EXPORT_DIR / f"unsw_handbook_courses_{YEAR}.csv"
SQLITE_PATH = EXPORT_DIR / f"unsw_handbook_courses_{YEAR}.sqlite"
FAILURES_PATH = EXPORT_DIR / f"unsw_handbook_courses_{YEAR}_failures.json"
PROGRESS_PATH = EXPORT_DIR / f"unsw_handbook_courses_{YEAR}_progress.json"
LOG_PATH = EXPORT_DIR / f"unsw_handbook_courses_{YEAR}_progress.log"

CSV_FIELDNAMES = [
    "url",
    "code",
    "title",
    "implementation_year",
    "academic_item_type",
    "study_level",
    "uoc",
    "description",
    "school",
    "faculty",
    "academic_org",
    "parent_academic_org",
    "calendar_type",
    "delivery_method",
    "field_of_education",
    "active",
    "terms",
    "terms_json",
    "attributes_json",
    "equivalents",
    "exclusions",
    "equivalents_json",
    "exclusions_json",
    "enrolment_rules",
]


def fetch_text(url: str, retries: int = 3, timeout: int = 20) -> str:
    """Fetch UTF-8 text with light retry logic."""
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return response.read().decode("utf-8", errors="ignore")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as err:
            last_error = err
            if attempt == retries:
                break
            time.sleep(min(attempt * 1.5, 5))

    assert last_error is not None
    raise last_error


def parse_xml_locs(xml_text: str) -> list[str]:
    root = ET.fromstring(xml_text)
    return [
        loc.text.strip()
        for loc in root.findall(".//sm:loc", NS)
        if loc.text and loc.text.strip()
    ]


def collect_course_urls(timeout: int) -> list[str]:
    sitemap_index = fetch_text(SITEMAP_INDEX_URL, timeout=timeout)
    sitemap_urls = parse_xml_locs(sitemap_index)

    course_urls: set[str] = set()
    for sitemap_url in sitemap_urls:
        sitemap_text = fetch_text(sitemap_url, timeout=timeout)
        for loc in parse_xml_locs(sitemap_text):
            if COURSE_URL_RE.match(loc):
                course_urls.add(loc.rstrip("/"))

    return sorted(course_urls)


def get_first_name(items: Any) -> str:
    if isinstance(items, list) and items:
        first = items[0]
        if isinstance(first, dict):
            return str(first.get("name", "") or "")
    return ""


def get_assoc_codes(items: Any) -> list[str]:
    codes: list[str] = []
    if not isinstance(items, list):
        return codes
    for item in items:
        if not isinstance(item, dict):
            continue
        code = item.get("assoc_code") or item.get("code")
        if code:
            codes.append(str(code))
    return sorted(set(codes))


def get_rule_text(rules: Any) -> str:
    if not isinstance(rules, list):
        return ""
    parts: list[str] = []
    for rule in rules:
        if isinstance(rule, dict):
            description = rule.get("description")
            if description:
                parts.append(str(description).strip())
    return "\n\n".join(part for part in parts if part)


def normalise_terms(offering_detail: Any) -> list[str]:
    if isinstance(offering_detail, dict):
        terms = offering_detail.get("offering_terms")
        if isinstance(terms, list):
            return [str(term).strip() for term in terms if str(term).strip()]
        if isinstance(terms, str) and terms.strip():
            return [terms.strip()]
    return []


def normalise_study_level(page: dict[str, Any]) -> str:
    study_level_single = page.get("study_level_single")
    if isinstance(study_level_single, dict):
        return str(
            study_level_single.get("label")
            or study_level_single.get("value")
            or ""
        )

    study_level = page.get("study_level")
    if isinstance(study_level, dict):
        return str(study_level.get("label") or study_level.get("value") or "")
    if isinstance(study_level, str):
        return study_level
    return ""


def parse_course_page(url: str, timeout: int) -> dict[str, Any]:
    html = fetch_text(url, timeout=timeout)
    match = NEXT_DATA_RE.search(html)
    if not match:
        raise ValueError("Could not find __NEXT_DATA__")

    next_data = json.loads(match.group(1))
    page = next_data["props"]["pageProps"]["pageContent"]

    code = str(page.get("code") or "").strip()
    if not code:
        raise ValueError("Course page did not contain a course code")

    terms = normalise_terms(page.get("offering_detail"))
    equivalents = get_assoc_codes(page.get("eqivalents"))
    exclusions = get_assoc_codes(page.get("exclusion"))
    enrolment_rules = get_rule_text(page.get("enrolment_rules"))
    attributes = page.get("attributes") if isinstance(page.get("attributes"), list) else []

    record = {
        "url": url,
        "code": code,
        "title": str(page.get("title") or ""),
        "implementation_year": int(page.get("implementation_year") or YEAR),
        "academic_item_type": str(page.get("academic_item_type") or ""),
        "study_level": normalise_study_level(page),
        "uoc": page.get("credit_points"),
        "description": str(page.get("description") or ""),
        "school": get_first_name(page.get("school_detail")),
        "faculty": get_first_name(page.get("faculty_detail")),
        "academic_org": str((page.get("academic_org") or {}).get("value") or ""),
        "parent_academic_org": str((page.get("parent_academic_org") or {}).get("value") or ""),
        "calendar_type": str((page.get("academic_calendar_type") or {}).get("value") or ""),
        "delivery_method": str((page.get("delivery_method") or {}).get("value") or ""),
        "field_of_education": str((page.get("asced_detailed") or {}).get("value") or ""),
        "active": page.get("active"),
        "terms": "|".join(terms),
        "terms_json": json.dumps(terms, ensure_ascii=False),
        "attributes_json": json.dumps(attributes, ensure_ascii=False),
        "equivalents": "|".join(equivalents),
        "exclusions": "|".join(exclusions),
        "equivalents_json": json.dumps(equivalents, ensure_ascii=False),
        "exclusions_json": json.dumps(exclusions, ensure_ascii=False),
        "enrolment_rules": enrolment_rules,
        "raw_json": json.dumps(page, ensure_ascii=False),
    }
    return record


def initialise_outputs(total_urls: int) -> tuple[sqlite3.Connection, Any, csv.DictWriter]:
    """Create fresh output files before scraping starts."""
    for path in [CSV_PATH, SQLITE_PATH, FAILURES_PATH, PROGRESS_PATH]:
        if path.exists():
            path.unlink()

    LOG_PATH.write_text("", encoding="utf-8")
    FAILURES_PATH.write_text("[]", encoding="utf-8")

    csv_file = CSV_PATH.open("w", encoding="utf-8-sig", newline="")
    csv_writer = csv.DictWriter(csv_file, fieldnames=CSV_FIELDNAMES)
    csv_writer.writeheader()
    csv_file.flush()

    conn = sqlite3.connect(SQLITE_PATH)
    conn.execute(
        """
        CREATE TABLE courses (
            url TEXT NOT NULL,
            code TEXT PRIMARY KEY,
            title TEXT,
            implementation_year INTEGER,
            academic_item_type TEXT,
            study_level TEXT,
            uoc REAL,
            description TEXT,
            school TEXT,
            faculty TEXT,
            academic_org TEXT,
            parent_academic_org TEXT,
            calendar_type TEXT,
            delivery_method TEXT,
            field_of_education TEXT,
            active INTEGER,
            terms TEXT,
            terms_json TEXT,
            attributes_json TEXT,
            equivalents TEXT,
            exclusions TEXT,
            equivalents_json TEXT,
            exclusions_json TEXT,
            enrolment_rules TEXT,
            raw_json TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX idx_courses_title ON courses(title)")
    conn.execute("CREATE INDEX idx_courses_faculty ON courses(faculty)")
    conn.execute("CREATE INDEX idx_courses_year ON courses(implementation_year)")
    conn.commit()

    write_progress(
        {
            "year": YEAR,
            "total_urls": total_urls,
            "processed": 0,
            "successful": 0,
            "failed": 0,
            "last_code": None,
            "last_url": None,
            "last_status": "initialised",
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    )
    return conn, csv_file, csv_writer


def write_progress(progress: dict[str, Any]) -> None:
    PROGRESS_PATH.write_text(
        json.dumps(progress, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def append_log(message: str) -> None:
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{timestamp}] {message}"
    print(line, flush=True)
    with LOG_PATH.open("a", encoding="utf-8") as log_file:
        log_file.write(line + "\n")


def append_failure(failure: dict[str, str]) -> None:
    failures: list[dict[str, str]] = []
    if FAILURES_PATH.exists():
        failures = json.loads(FAILURES_PATH.read_text(encoding="utf-8"))
    failures.append(failure)
    FAILURES_PATH.write_text(
        json.dumps(failures, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def write_record(
    conn: sqlite3.Connection,
    csv_file: Any,
    csv_writer: csv.DictWriter,
    record: dict[str, Any],
) -> None:
    csv_writer.writerow({key: record.get(key, "") for key in CSV_FIELDNAMES})
    csv_file.flush()

    conn.execute(
        """
        INSERT OR REPLACE INTO courses (
            url, code, title, implementation_year, academic_item_type,
            study_level, uoc, description, school, faculty, academic_org,
            parent_academic_org, calendar_type, delivery_method,
            field_of_education, active, terms, terms_json, attributes_json,
            equivalents, exclusions, equivalents_json, exclusions_json,
            enrolment_rules, raw_json
        ) VALUES (
            :url, :code, :title, :implementation_year, :academic_item_type,
            :study_level, :uoc, :description, :school, :faculty,
            :academic_org, :parent_academic_org, :calendar_type,
            :delivery_method, :field_of_education, :active, :terms,
            :terms_json, :attributes_json, :equivalents, :exclusions,
            :equivalents_json, :exclusions_json, :enrolment_rules, :raw_json
        )
        """,
        record,
    )
    conn.commit()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export UNSW 2025 handbook course data to CSV and SQLite."
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=20,
        help="per-request timeout in seconds",
    )
    parser.add_argument(
        "--sleep",
        type=float,
        default=0.1,
        help="delay in seconds between course page requests",
    )
    parser.add_argument(
        "--log-every",
        type=int,
        default=25,
        help="write a progress log line every N processed pages",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)

    append_log(f"Collecting {YEAR} course URLs from sitemap...")
    course_urls = collect_course_urls(timeout=args.timeout)
    append_log(f"Discovered {len(course_urls)} course URLs.")

    conn, csv_file, csv_writer = initialise_outputs(len(course_urls))
    completed = 0
    successes = 0
    failures = 0
    last_code: str | None = None
    last_url: str | None = None

    try:
        for url in course_urls:
            completed += 1
            last_url = url
            status = "ok"

            try:
                record = parse_course_page(url, timeout=args.timeout)
                write_record(conn, csv_file, csv_writer, record)
                successes += 1
                last_code = record["code"]
                last_url = record["url"]
            except Exception as err:  # pylint: disable=broad-except
                failures += 1
                status = "failed"
                append_failure({"url": url, "error": str(err)})

            write_progress(
                {
                    "year": YEAR,
                    "total_urls": len(course_urls),
                    "processed": completed,
                    "successful": successes,
                    "failed": failures,
                    "last_code": last_code,
                    "last_url": last_url,
                    "last_status": status,
                    "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
            )

            if completed % args.log_every == 0 or completed == len(course_urls):
                append_log(
                    f"Processed {completed}/{len(course_urls)} pages "
                    f"({successes} ok, {failures} failed). "
                    f"Last code: {last_code or '-'}"
                )

            if args.sleep > 0:
                time.sleep(args.sleep)
    finally:
        csv_file.close()
        conn.close()

    append_log(f"Wrote CSV: {CSV_PATH}")
    append_log(f"Wrote SQLite: {SQLITE_PATH}")
    append_log(f"Wrote failures: {FAILURES_PATH}")
    append_log(
        f"Completed with {successes} successful records and {failures} failures."
    )

    return 0 if successes else 1


if __name__ == "__main__":
    sys.exit(main())
