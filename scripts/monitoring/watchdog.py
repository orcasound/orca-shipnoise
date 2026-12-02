#!/usr/bin/env python3
"""
External watchdog for the Shipnoise API. Runs hourly from GitHub Actions.

1. Reads GET /health/data (per-site collection, volume, processing, disk, database).
   If the deployed API predates that endpoint, falls back to /clips/search and checks
   that every site has recent records.
2. Probes one recent clip's audio URL on the public Orcasound bucket.
3. Writes the combined report as JSON, prints a Markdown table (also to
   $GITHUB_STEP_SUMMARY), and exits 1 if anything is "fail" so the workflow fails and
   GitHub emails the maintainer.

Stdlib only.

Usage:
  python scripts/monitoring/watchdog.py --base-url https://orca-shipnoise-sjdtow.fly.dev \
      --json-out watchdog-report.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

OK, WARN, FAIL = "ok", "warn", "fail"
_RANK = {OK: 0, WARN: 1, FAIL: 2}
ICON = {OK: "✅", WARN: "⚠️", FAIL: "❌"}
DEFAULT_SITES = ["bush_point", "orcasound_lab", "port_townsend", "sunset_bay"]
# Fallback mode only sees processed records, which land once a day; allow a day of slack.
FALLBACK_MAX_RECORD_AGE_DAYS = 2
TIMEOUT = 30


def worst(statuses) -> str:
    result = OK
    for s in statuses:
        if _RANK[s] > _RANK[result]:
            result = s
    return result


def http_get(url: str, method: str = "GET"):
    """Returns (status_code, body_bytes). Network errors become status 0."""
    req = urllib.request.Request(url, method=method, headers={"User-Agent": "shipnoise-watchdog"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return resp.status, resp.read() if method == "GET" else b""
    except urllib.error.HTTPError as e:
        return e.code, b""
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, b""


def fetch_health(base_url: str, get=http_get):
    """The /health/data report, or None if the deployed API doesn't have it yet."""
    code, body = get(f"{base_url}/health/data")
    if code == 200:
        return json.loads(body)
    if code == 404:
        return None
    return {
        "status": FAIL,
        "sites": {},
        "system": {"api": {"status": FAIL, "reason": f"/health/data returned {code or 'no response'}"}},
    }


def fetch_recent_clips(base_url: str, now: datetime, get=http_get):
    start = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    end = now.strftime("%Y-%m-%d")
    query = urllib.parse.urlencode({"start_date": start, "end_date": end, "limit_per_site": 1})
    code, body = get(f"{base_url}/clips/search?{query}")
    if code != 200:
        return None, code
    return json.loads(body).get("results", []), code


def fallback_report(clips, code, now: datetime) -> dict:
    """Coarse report from /clips/search when /health/data is not deployed."""
    if clips is None:
        return {
            "status": FAIL,
            "mode": "fallback",
            "sites": {},
            "system": {"api": {"status": FAIL, "reason": f"/clips/search returned {code or 'no response'}"}},
        }
    latest = {}
    for c in clips:
        if c.get("date") and c["date"] > latest.get(c["site"], ""):
            latest[c["site"]] = c["date"]
    cutoff = (now - timedelta(days=FALLBACK_MAX_RECORD_AGE_DAYS)).strftime("%Y%m%d")
    sites = {}
    for site in DEFAULT_SITES:
        d = latest.get(site)
        status = OK if d and d >= cutoff else WARN
        sites[site] = {"status": status, "checks": {"processing": {"status": status, "latest_date": d}}}
    if not any(s["status"] == OK for s in sites.values()):
        for s in sites.values():
            s["status"] = s["checks"]["processing"]["status"] = FAIL
    return {
        "status": worst(s["status"] for s in sites.values()),
        "mode": "fallback",
        "note": "/health/data not deployed; only processed records are visible",
        "sites": sites,
        "system": {"api": {"status": OK}},
    }


def check_audio(clips, get=http_get) -> dict:
    """Audio lives in Orcasound's public bucket; check a recent clip still resolves."""
    url = next((c.get("hls_url") for c in clips or [] if c.get("hls_url")), None)
    if not url:
        return {"status": WARN, "reason": "no recent clip with an audio URL"}
    code, _ = get(url, method="HEAD")
    return {"status": OK if code == 200 else WARN, "url": url, "http_status": code}


def run(base_url: str, now: datetime | None = None, get=None) -> dict:
    get = get or http_get
    now = now or datetime.now(timezone.utc)
    base_url = base_url.rstrip("/")
    report = fetch_health(base_url, get)
    clips, code = fetch_recent_clips(base_url, now, get)
    if report is None:
        report = fallback_report(clips, code, now)
    else:
        report.setdefault("mode", "full")
    report.setdefault("system", {})["audio"] = check_audio(clips, get)
    report["status"] = worst(
        [s["status"] for s in report.get("sites", {}).values()]
        + [c["status"] for c in report["system"].values()]
    )
    report["checked_at_utc"] = now.isoformat(timespec="seconds")
    report["base_url"] = base_url
    return report


def _detail(check: dict) -> str:
    skip = {"status"}
    parts = [f"{k}={v}" for k, v in check.items() if k not in skip and v is not None]
    return ", ".join(parts)


def to_markdown(report: dict) -> str:
    lines = [
        f"## Shipnoise watchdog: {ICON[report['status']]} {report['status'].upper()}",
        "",
        f"Checked {report.get('checked_at_utc')} against {report.get('base_url')} "
        f"(mode: {report.get('mode')}).",
    ]
    if report.get("note"):
        lines += ["", f"> {report['note']}"]
    if report.get("expected_processed_date"):
        lines += ["", f"Expected processed date: `{report['expected_processed_date']}`"]

    sites = report.get("sites", {})
    if sites:
        names = sorted({n for s in sites.values() for n in s.get("checks", {})})
        lines += ["", "| site | overall | " + " | ".join(names) + " |",
                  "|---|---|" + "---|" * len(names)]
        for site, s in sites.items():
            cells = [ICON[s["checks"][n]["status"]] if n in s["checks"] else "" for n in names]
            lines.append(f"| {site} | {ICON[s['status']]} | " + " | ".join(cells) + " |")

    lines += ["", "| system check | status | details |", "|---|---|---|"]
    for name, c in report.get("system", {}).items():
        lines.append(f"| {name} | {ICON[c['status']]} | {_detail(c)} |")

    problems = [
        f"- **{site} / {name}**: {_detail(c)}"
        for site, s in sites.items()
        for name, c in s.get("checks", {}).items()
        if c["status"] != OK
    ]
    if problems:
        lines += ["", "### Problems", *problems]
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--base-url", default=os.getenv("SHIPNOISE_API_URL", "https://orca-shipnoise-sjdtow.fly.dev"))
    p.add_argument("--json-out", help="write the full report here")
    args = p.parse_args(argv)

    report = run(args.base_url)
    md = to_markdown(report)
    print(md)
    if args.json_out:
        with open(args.json_out, "w") as f:
            json.dump(report, f, indent=2)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(md)
    return 1 if report["status"] == FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
