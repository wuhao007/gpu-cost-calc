#!/usr/bin/env python3
"""Zero-dependency validator and drift checker for data/pricing.json."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REQUIRED_KEYS = {
    "id",
    "provider",
    "gpu",
    "vram_gb",
    "sku",
    "tier",
    "billing_mode",
    "scale_to_zero",
    "price_per_sec_usd",
    "price_per_hour_usd",
    "billing_increment_s",
    "cpu_ram_included",
    "confidence",
    "source_url",
    "last_verified",
}

CONFIDENCE_ENUM = {
    "official",
    "official_discrepancy",
    "third_party_verified_docs",
    "third_party_index",
    "third_party_unverified",
}

DEFAULT_DATA_PATH = Path("data/pricing.json")
DEFAULT_HASH_PATH = Path("data/source_hashes.json")
DEFAULT_REPORT_PATH = Path("drift_report.md")
STALE_DAYS_THRESHOLD = 14
MATH_TOLERANCE = 0.015  # 1.5%


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Validate data/pricing.json schema, math, staleness, and optional URL drift."
    )
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_DATA_PATH,
        help="Path to pricing JSON file (default: data/pricing.json)",
    )
    parser.add_argument(
        "--hashes",
        type=Path,
        default=DEFAULT_HASH_PATH,
        help="Path to stored URL content hashes JSON (default: data/source_hashes.json)",
    )
    parser.add_argument(
        "--check-urls",
        action="store_true",
        help="Fetch unique source_url pages and compare SHA-256 hashes against --hashes.",
    )
    parser.add_argument(
        "--update-hashes",
        action="store_true",
        help="Fetch unique source_url pages and write updated SHA-256 hashes to --hashes.",
    )
    parser.add_argument(
        "--write-report",
        type=Path,
        nargs="?",
        const=DEFAULT_REPORT_PATH,
        default=None,
        help="Write a Markdown summary/drift report (default path: drift_report.md).",
    )
    parser.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="Exit non-zero if any URL hash drift or fetch error is detected.",
    )
    return parser.parse_args()


def validate_entries(entries: Any) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(entries, list) or not entries:
        return ["Root JSON value must be a non-empty list of pricing objects."], warnings

    today = dt.date.today()
    seen_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()

    for idx, entry in enumerate(entries):
        label = f"entry[{idx}]"
        if not isinstance(entry, dict):
            errors.append(f"{label}: must be a JSON object.")
            continue

        missing = REQUIRED_KEYS - set(entry.keys())
        if missing:
            errors.append(f"{label}: missing required keys: {sorted(missing)}")
            continue

        entry_id = entry["id"]
        provider = entry["provider"]
        gpu = entry["gpu"]
        label = f"{provider}/{gpu}"

        if entry_id in seen_ids:
            errors.append(f"{label}: duplicate id '{entry_id}'.")
        seen_ids.add(entry_id)

        if (provider, gpu) in seen_pairs:
            errors.append(f"{label}: duplicate (provider, gpu) entry.")
        seen_pairs.add((provider, gpu))

        if entry["confidence"] not in CONFIDENCE_ENUM:
            errors.append(
                f"{label}: invalid confidence '{entry['confidence']}'; expected one of {sorted(CONFIDENCE_ENUM)}."
            )

        if not isinstance(entry["vram_gb"], (int, float)) or entry["vram_gb"] <= 0:
            errors.append(f"{label}: vram_gb must be a positive number.")

        if not isinstance(entry["billing_increment_s"], int) or entry["billing_increment_s"] <= 0:
            errors.append(f"{label}: billing_increment_s must be a positive integer.")

        sec = entry["price_per_sec_usd"]
        hr = entry["price_per_hour_usd"]
        if not isinstance(sec, (int, float)) or not isinstance(hr, (int, float)) or sec <= 0 or hr <= 0:
            errors.append(f"{label}: price_per_sec_usd and price_per_hour_usd must be positive numbers.")
        else:
            expected_hr = sec * 3600.0
            rel_diff = abs(expected_hr - hr) / hr
            if rel_diff > MATH_TOLERANCE:
                errors.append(
                    f"{label}: sec/hr mismatch > {MATH_TOLERANCE * 100:.1f}% "
                    f"(sec*3600={expected_hr:.4f} vs hr={hr:.4f}, diff={rel_diff * 100:.2f}%)."
                )

        source_url = entry["source_url"]
        if not isinstance(source_url, str) or not source_url.startswith(("http://", "https://")):
            errors.append(f"{label}: source_url must be a valid http(s) URL.")

        last_verified_raw = entry["last_verified"]
        try:
            last_verified = dt.date.fromisoformat(last_verified_raw)
            age_days = (today - last_verified).days
            if age_days > STALE_DAYS_THRESHOLD:
                warnings.append(
                    f"{label}: stale pricing record ({age_days} days old, last verified {last_verified_raw})."
                )
        except Exception:
            errors.append(f"{label}: last_verified '{last_verified_raw}' is not valid ISO date YYYY-MM-DD.")

        if entry["confidence"] == "official_discrepancy":
            warnings.append(f"{label}: flagged as official_discrepancy; review notes.")

    return errors, warnings


def fetch_url_hash(url: str, timeout: int = 15) -> str:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "gpu-cost-calc-validator/1.0 (+https://github.com/wuhao007/gpu-cost-calc)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    # Normalize whitespace slightly to reduce noise from minor HTML formatting changes
    normalized = " ".join(data.decode("utf-8", errors="ignore").split()).encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


def hashes_match(old_hash: str, new_hash: str) -> bool:
    if old_hash == new_hash:
        return True
    if 12 <= len(old_hash) < len(new_hash) and new_hash.startswith(old_hash):
        return True
    return False


def run_url_checks(
    entries: list[dict[str, Any]], hashes_path: Path, update_hashes: bool
) -> tuple[list[str], list[str], dict[str, str]]:
    unique_urls = sorted({e["source_url"] for e in entries if isinstance(e, dict) and "source_url" in e})
    previous_hashes: dict[str, str] = {}
    if hashes_path.exists():
        try:
            previous_hashes = json.loads(hashes_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            previous_hashes = {}

    drifts: list[str] = []
    fetch_errors: list[str] = []
    current_hashes: dict[str, str] = dict(previous_hashes)

    for url in unique_urls:
        try:
            new_hash = fetch_url_hash(url)
            old_hash = previous_hashes.get(url)
            current_hashes[url] = new_hash
            if old_hash and not hashes_match(old_hash, new_hash):
                drifts.append(f"Drift detected at {url}: {old_hash[:12]} -> {new_hash[:12]}")
            elif not old_hash:
                drifts.append(f"Baseline hash recorded for {url}: {new_hash[:12]}")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            fetch_errors.append(f"Failed to fetch {url}: {exc}")

    if update_hashes:
        hashes_path.parent.mkdir(parents=True, exist_ok=True)
        hashes_path.write_text(json.dumps(current_hashes, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return drifts, fetch_errors, current_hashes


def write_markdown_report(
    report_path: Path,
    entries_count: int,
    errors: list[str],
    warnings: list[str],
    drifts: list[str],
    fetch_errors: list[str],
) -> None:
    lines = [
        "# Pricing Validation & Drift Report",
        "",
        f"- **Generated (UTC):** {dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')}",
        f"- **Entries checked:** {entries_count}",
        f"- **Schema/Math errors:** {len(errors)}",
        f"- **Warnings (staleness/discrepancies):** {len(warnings)}",
        f"- **URL drift notices:** {len(drifts)}",
        f"- **URL fetch errors:** {len(fetch_errors)}",
        "",
    ]

    if errors:
        lines += ["## Errors", ""] + [f"- {e}" for e in errors] + [""]
    if warnings:
        lines += ["## Warnings", ""] + [f"- {w}" for w in warnings] + [""]
    if drifts:
        lines += ["## URL Drift", ""] + [f"- {d}" for d in drifts] + [""]
    if fetch_errors:
        lines += ["## URL Fetch Errors", ""] + [f"- {f}" for f in fetch_errors] + [""]
    if not (errors or warnings or drifts or fetch_errors):
        lines += ["All checks passed with no errors, warnings, or drift detected.", ""]

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    args = parse_args()
    if not args.file.exists():
        print(f"ERROR: Pricing file not found: {args.file}", file=sys.stderr)
        return 1

    try:
        entries = json.loads(args.file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"ERROR: Invalid JSON in {args.file}: {exc}", file=sys.stderr)
        return 1

    errors, warnings = validate_entries(entries)
    drifts: list[str] = []
    fetch_errors: list[str] = []

    if args.check_urls or args.update_hashes:
        drifts, fetch_errors, _ = run_url_checks(entries, args.hashes, args.update_hashes)

    if args.write_report is not None:
        write_markdown_report(
            args.write_report,
            len(entries) if isinstance(entries, list) else 0,
            errors,
            warnings,
            drifts,
            fetch_errors,
        )

    print(f"Checked {len(entries) if isinstance(entries, list) else 0} pricing entries in {args.file}.")
    for err in errors:
        print(f"ERROR: {err}")
    for warn in warnings:
        print(f"WARNING: {warn}")
    for drift in drifts:
        print(f"DRIFT: {drift}")
    for ferr in fetch_errors:
        print(f"FETCH_ERROR: {ferr}")

    if errors:
        return 1
    if args.fail_on_drift and (drifts or fetch_errors):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
