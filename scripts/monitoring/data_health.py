"""
Structured data-health report for the Shipnoise pipeline.

Answers "is data still flowing?" for every site, at each stage:

  collection  newest raw AIS file per site is recent (collector is alive)
  volume      last complete hourly file has a normal message count vs. its own recent median
  processing  daily processing inserted records for the expected date
  disk        free space on the data volume
  database    records table is readable

Every check returns {"status": "ok" | "warn" | "fail", ...details}. The report's overall
status is the worst status of any check. Stdlib only, so the API can serve it and tests
can run it without the pipeline's heavy dependencies.
"""
from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

OK, WARN, FAIL = "ok", "warn", "fail"
_RANK = {OK: 0, WARN: 1, FAIL: 2}

# Collector writes a new file per ~1-hour chunk and appends as messages arrive.
COLLECTION_WARN_MIN = 90
COLLECTION_FAIL_MIN = 180
# Last complete file below this fraction of the site's recent median is suspicious.
VOLUME_WARN_RATIO = 0.25
VOLUME_MIN_BASELINE = 20       # skip the ratio check for sites that are naturally quiet
VOLUME_BASELINE_FILES = 48     # ~2 days of hourly files
VOLUME_SILENT_FILES = 2        # every site at zero for this many complete files = stream is down
# Daily processing runs at PROCESS_HOUR_UTC; give it this long before expecting records.
PROCESSING_GRACE_HOURS = 2
DISK_WARN_FREE_PCT = 10.0
DISK_FAIL_FREE_PCT = 5.0

# (path, mtime) -> message count. Complete files never change, so this keeps repeated
# health requests from re-reading days of raw data.
_count_cache: dict[tuple[str, float], int] = {}


def worst(statuses) -> str:
    result = OK
    for s in statuses:
        if _RANK[s] > _RANK[result]:
            result = s
    return result


def count_messages(path: Path) -> int:
    """AIS messages in a raw .jsonl file: non-empty lines after the _meta header."""
    key = (str(path), path.stat().st_mtime)
    if key in _count_cache:
        return _count_cache[key]
    n = 0
    with open(path, encoding="utf-8", errors="ignore") as f:
        for i, line in enumerate(f):
            if i > 0 and line.strip():
                n += 1
    _count_cache[key] = n
    return n


def _prune_cache() -> None:
    """Drop entries for files that were deleted (KEEP_DAYS cleanup) or have since been
    appended to, so the cache stays the size of what is on disk."""
    for key in list(_count_cache):
        path, mtime = key
        try:
            if Path(path).stat().st_mtime == mtime:
                continue
        except OSError:
            pass
        del _count_cache[key]


def _raw_files(sites_dir: Path, site: str) -> list[Path]:
    """Raw AIS files for a site, oldest first (file names embed a UTC timestamp)."""
    site_dir = sites_dir / f"{site}_data"
    if not site_dir.is_dir():
        return []
    files = [
        f
        for d in site_dir.iterdir()
        if d.is_dir() and d.name.isdigit()
        for f in d.glob("ais_raw_*.jsonl")
    ]
    return sorted(files, key=lambda f: f.name)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def check_collection(files: list[Path], now: datetime) -> dict:
    if not files:
        return {"status": FAIL, "reason": "no raw AIS files on disk"}
    newest = max(files, key=lambda f: f.stat().st_mtime)
    mtime = newest.stat().st_mtime
    age_min = (now.timestamp() - mtime) / 60
    if age_min > COLLECTION_FAIL_MIN:
        status = FAIL
    elif age_min > COLLECTION_WARN_MIN:
        status = WARN
    else:
        status = OK
    return {
        "status": status,
        "newest_file": f"{newest.parent.name}/{newest.name}",
        "last_write_utc": _iso(mtime),
        "age_minutes": round(age_min, 1),
    }


def check_volume(files: list[Path]) -> dict:
    # The newest file is still being written, so judge the last complete one.
    complete = files[:-1][-VOLUME_BASELINE_FILES:]
    if len(complete) < 3:
        return {"status": OK, "reason": "not enough complete files for a baseline yet",
                "complete_files": len(complete)}
    counts = [count_messages(f) for f in complete]
    last = counts[-1]
    baseline = sorted(counts[:-1])
    median = baseline[len(baseline) // 2]
    ratio = (last / median) if median else None
    status = OK
    if median >= VOLUME_MIN_BASELINE and last < VOLUME_WARN_RATIO * median:
        status = WARN
    return {
        "status": status,
        "last_complete_file": f"{complete[-1].parent.name}/{complete[-1].name}",
        "last_complete_messages": last,
        "silent": not any(counts[-VOLUME_SILENT_FILES:]),
        "baseline_median_messages": median,
        "baseline_files": len(baseline),
        "ratio_to_median": round(ratio, 2) if ratio is not None else None,
    }


def expected_processed_date(now: datetime, process_hour_utc: int) -> str:
    """Newest date whose daily processing should have finished by `now`."""
    days_back = 1 if now.hour >= process_hour_utc + PROCESSING_GRACE_HOURS else 2
    return (now - timedelta(days=days_back)).strftime("%Y%m%d")


def check_database(db_path: str, sites: list[str], expected_date: str) -> tuple[dict, dict]:
    """Returns (database check, {site: per-site records summary})."""
    per_site: dict[str, dict] = {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            total = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            for site in sites:
                latest = conn.execute(
                    "SELECT MAX(date), MAX(t_cpa) FROM records WHERE site = ?", (site,)
                ).fetchone()
                on_expected = conn.execute(
                    "SELECT COUNT(*) FROM records WHERE site = ? AND date = ?",
                    (site, expected_date),
                ).fetchone()[0]
                per_site[site] = {
                    "latest_date": latest[0],
                    "latest_t_cpa": latest[1],
                    "records_on_expected_date": on_expected,
                }
        finally:
            conn.close()
    except sqlite3.Error as e:
        return {"status": FAIL, "reason": f"database error: {e}"}, {}
    return {"status": OK, "total_records": total, "db_path": db_path}, per_site


def check_processing(site_records: dict, expected_date: str) -> dict:
    if not site_records:
        return {"status": FAIL, "reason": "database unavailable"}
    n = site_records.get("records_on_expected_date", 0)
    return {
        # One quiet site can be real (no qualifying transits); all sites empty is a
        # pipeline failure and is escalated in build_report.
        "status": OK if n > 0 else WARN,
        "expected_date": expected_date,
        "records_on_expected_date": n,
        "latest_date": site_records.get("latest_date"),
        "latest_t_cpa": site_records.get("latest_t_cpa"),
    }


def check_disk(path: Path) -> dict:
    try:
        usage = shutil.disk_usage(path)
    except OSError as e:
        return {"status": WARN, "reason": f"cannot stat {path}: {e}"}
    free_pct = usage.free / usage.total * 100
    if free_pct < DISK_FAIL_FREE_PCT:
        status = FAIL
    elif free_pct < DISK_WARN_FREE_PCT:
        status = WARN
    else:
        status = OK
    return {
        "status": status,
        "path": str(path),
        "free_pct": round(free_pct, 1),
        "free_gb": round(usage.free / 1e9, 2),
        "total_gb": round(usage.total / 1e9, 2),
    }


def build_report(
    sites: list[str],
    sites_dir: Path,
    db_path: str,
    process_hour_utc: int = 10,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    sites_dir = Path(sites_dir)
    expected_date = expected_processed_date(now, process_hour_utc)

    database, records_by_site = check_database(db_path, sites, expected_date)

    site_reports = {}
    for site in sites:
        files = _raw_files(sites_dir, site)
        checks = {
            "collection": check_collection(files, now),
            "volume": check_volume(files) if files else {"status": OK, "reason": "no files"},
            "processing": check_processing(records_by_site.get(site, {}), expected_date),
        }
        site_reports[site] = {
            "status": worst(c["status"] for c in checks.values()),
            "checks": checks,
        }
    _prune_cache()

    # One quiet site can be real; every site at zero means the AIS stream stopped delivering. The
    # ratio check cannot say so: it only warns, and passes again once the median falls to zero.
    volumes = [r["checks"]["volume"] for r in site_reports.values()]
    if volumes and all(v.get("silent") for v in volumes):
        for r in site_reports.values():
            r["checks"]["volume"]["status"] = FAIL
            r["checks"]["volume"]["reason"] = "no site is receiving AIS messages"
            r["status"] = FAIL

    # Every site empty for the expected date means processing itself broke.
    if records_by_site and all(
        r["records_on_expected_date"] == 0 for r in records_by_site.values()
    ):
        for site in sites:
            proc = site_reports[site]["checks"]["processing"]
            proc["status"] = FAIL
            proc["reason"] = "no site has records for the expected date"
            site_reports[site]["status"] = FAIL

    system = {
        "database": database,
        "disk": check_disk(sites_dir if sites_dir.exists() else Path("/")),
    }
    overall = worst(
        [r["status"] for r in site_reports.values()] + [c["status"] for c in system.values()]
    )
    return {
        "status": overall,
        "generated_at_utc": now.isoformat(timespec="seconds"),
        "expected_processed_date": expected_date,
        "sites": site_reports,
        "system": system,
    }


# ---------------------------------------------------------------------------
# History for the status page
# ---------------------------------------------------------------------------
HISTORY_HOURS = 48
HISTORY_DAYS = 7


def _file_start(f: Path) -> datetime | None:
    """ais_raw_20261202T083000Z.jsonl -> 2026-12-02 08:30 UTC."""
    try:
        return datetime.strptime(f.name[8:23], "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def hourly_messages(files: list[Path], now: datetime, hours: int = HISTORY_HOURS) -> list[dict]:
    """AIS messages per UTC hour for the last `hours` hours, oldest first.

    A file is attributed to the hour it started in. Hours with no file are
    messages=None (collector not running). The current hour is marked partial.
    """
    end = now.replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(hours=hours - 1)
    buckets: dict[datetime, int] = {}
    for f in files:
        t = _file_start(f)
        if t is None or t < start - timedelta(hours=1):
            continue
        h = t.replace(minute=0, second=0, microsecond=0)
        if h < start:
            continue
        buckets[h] = buckets.get(h, 0) + count_messages(f)
    out = []
    for i in range(hours):
        h = start + timedelta(hours=i)
        out.append({
            "hour_utc": h.isoformat(timespec="minutes"),
            "messages": buckets.get(h),
            "partial": h == end,
        })
    return out


def daily_passages(db_path: str, sites: list[str], last_date: str, days: int = HISTORY_DAYS) -> dict:
    """{site: [{date, passages}, ...]} for the `days` dates ending at last_date."""
    last = datetime.strptime(last_date, "%Y%m%d")
    dates = [(last - timedelta(days=days - 1 - i)).strftime("%Y%m%d") for i in range(days)]
    counts: dict[tuple[str, str], int] = {}
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = conn.execute(
                "SELECT site, date, COUNT(*) FROM records WHERE date BETWEEN ? AND ? GROUP BY site, date",
                (dates[0], dates[-1]),
            ).fetchall()
        finally:
            conn.close()
        counts = {(s, d): n for s, d, n in rows}
    except sqlite3.Error:
        return {}
    return {s: [{"date": d, "passages": counts.get((s, d), 0)} for d in dates] for s in sites}


def build_history(
    sites: list[str],
    sites_dir: Path,
    db_path: str,
    process_hour_utc: int = 10,
    now: datetime | None = None,
) -> dict:
    now = now or datetime.now(timezone.utc)
    sites_dir = Path(sites_dir)
    expected_date = expected_processed_date(now, process_hour_utc)
    daily = daily_passages(db_path, sites, expected_date)
    out = {
        site: {
            "hourly_messages": hourly_messages(_raw_files(sites_dir, site), now),
            "daily_passages": daily.get(site, []),
        }
        for site in sites
    }
    _prune_cache()
    return {
        "generated_at_utc": now.isoformat(timespec="seconds"),
        "expected_processed_date": expected_date,
        "sites": out,
    }
