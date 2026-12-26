import os
import sqlite3
from datetime import datetime, timezone

import pytest

from monitoring import data_health as dh

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)  # after 10:00 + 2h grace
SITES = ["bush_point", "sunset_bay"]


def write_raw(sites_dir, site, stamp, n_msgs, mtime):
    day = stamp[:8]
    d = sites_dir / f"{site}_data" / day
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"ais_raw_{stamp}Z.jsonl"
    f.write_text('{"_meta": {}}\n' + "".join('{"m": 1}\n' for _ in range(n_msgs)))
    os.utime(f, (mtime, mtime))
    return f


def make_db(path, rows):
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE records (id INTEGER PRIMARY KEY, date TEXT, site TEXT, s3_bucket TEXT,"
        " mmsi TEXT, shipname TEXT, t_cpa TEXT, confidence TEXT, segment_details TEXT)"
    )
    conn.executemany("INSERT INTO records (date, site, t_cpa) VALUES (?, ?, ?)", rows)
    conn.commit()
    conn.close()
    return str(path)


def healthy_site(sites_dir, site, msgs_per_file=100, last_complete=100, minutes_ago=10):
    now = NOW.timestamp()
    for h in range(6):
        write_raw(sites_dir, site, f"20261202T0{h}0000", msgs_per_file, now - (minutes_ago + 60) * 60 - (6 - h) * 3600)
    write_raw(sites_dir, site, "20261202T060000", last_complete, now - (minutes_ago + 60) * 60)
    write_raw(sites_dir, site, "20261202T070000", 5, now - minutes_ago * 60)  # being written


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    dh._count_cache.clear()
    healthy_disk = type("U", (), {"total": 100, "used": 50, "free": 50})
    monkeypatch.setattr(dh.shutil, "disk_usage", lambda p: healthy_disk)


def test_expected_date_waits_for_processing_grace():
    assert dh.expected_processed_date(datetime(2026, 12, 2, 11, tzinfo=timezone.utc), 10) == "20261130"
    assert dh.expected_processed_date(datetime(2026, 12, 2, 12, tzinfo=timezone.utc), 10) == "20261201"


def test_all_healthy(tmp_path):
    for s in SITES:
        healthy_site(tmp_path, s)
    db = make_db(tmp_path / "db.sqlite", [("20261201", s, "t") for s in SITES])
    r = dh.build_report(SITES, tmp_path, db, now=NOW)
    assert r["status"] == "ok", r
    assert r["expected_processed_date"] == "20261201"
    assert r["system"]["database"]["total_records"] == 2
    vol = r["sites"]["bush_point"]["checks"]["volume"]
    assert vol["last_complete_messages"] == 100 and vol["baseline_median_messages"] == 100


def test_stale_collection_fails(tmp_path):
    healthy_site(tmp_path, "bush_point", minutes_ago=200)
    healthy_site(tmp_path, "sunset_bay", minutes_ago=100)
    db = make_db(tmp_path / "db.sqlite", [("20261201", s, "t") for s in SITES])
    r = dh.build_report(SITES, tmp_path, db, now=NOW)
    assert r["sites"]["bush_point"]["checks"]["collection"]["status"] == "fail"
    assert r["sites"]["sunset_bay"]["checks"]["collection"]["status"] == "warn"
    assert r["status"] == "fail"


def test_missing_raw_files_fail(tmp_path):
    healthy_site(tmp_path, "bush_point")
    db = make_db(tmp_path / "db.sqlite", [("20261201", s, "t") for s in SITES])
    r = dh.build_report(SITES, tmp_path, db, now=NOW)
    assert r["sites"]["sunset_bay"]["checks"]["collection"]["status"] == "fail"


def test_volume_drop_warns(tmp_path):
    healthy_site(tmp_path, "bush_point", last_complete=10)
    healthy_site(tmp_path, "sunset_bay")
    db = make_db(tmp_path / "db.sqlite", [("20261201", s, "t") for s in SITES])
    r = dh.build_report(SITES, tmp_path, db, now=NOW)
    vol = r["sites"]["bush_point"]["checks"]["volume"]
    assert vol["status"] == "warn" and vol["ratio_to_median"] == 0.1
    assert r["status"] == "warn"


def test_quiet_site_volume_not_flagged(tmp_path):
    healthy_site(tmp_path, "bush_point", msgs_per_file=10, last_complete=0)
    healthy_site(tmp_path, "sunset_bay")
    db = make_db(tmp_path / "db.sqlite", [("20261201", s, "t") for s in SITES])
    r = dh.build_report(SITES, tmp_path, db, now=NOW)
    assert r["sites"]["bush_point"]["checks"]["volume"]["status"] == "ok"


@pytest.mark.parametrize("earlier", [100, 0])  # just stopped, and so long ago the median is 0
def test_every_site_silent_fails(tmp_path, earlier):
    for s in SITES:
        healthy_site(tmp_path, s, msgs_per_file=earlier, last_complete=0)
        write_raw(tmp_path, s, "20261202T050000", 0, NOW.timestamp() - 3 * 3600)
    db = make_db(tmp_path / "db.sqlite", [("20261201", s, "t") for s in SITES])
    r = dh.build_report(SITES, tmp_path, db, now=NOW)
    assert all(r["sites"][s]["checks"]["volume"]["status"] == "fail" for s in SITES)
    assert r["status"] == "fail"


def test_one_site_without_records_warns(tmp_path):
    for s in SITES:
        healthy_site(tmp_path, s)
    db = make_db(tmp_path / "db.sqlite", [("20261201", "bush_point", "t"), ("20261130", "sunset_bay", "t")])
    r = dh.build_report(SITES, tmp_path, db, now=NOW)
    proc = r["sites"]["sunset_bay"]["checks"]["processing"]
    assert proc["status"] == "warn" and proc["latest_date"] == "20261130"
    assert r["status"] == "warn"


def test_no_site_with_records_fails(tmp_path):
    for s in SITES:
        healthy_site(tmp_path, s)
    db = make_db(tmp_path / "db.sqlite", [("20261130", s, "t") for s in SITES])
    r = dh.build_report(SITES, tmp_path, db, now=NOW)
    assert all(r["sites"][s]["checks"]["processing"]["status"] == "fail" for s in SITES)
    assert r["status"] == "fail"


def test_unreadable_database_fails(tmp_path):
    for s in SITES:
        healthy_site(tmp_path, s)
    r = dh.build_report(SITES, tmp_path, str(tmp_path / "missing.db"), now=NOW)
    assert r["system"]["database"]["status"] == "fail"
    assert r["status"] == "fail"


def test_low_disk(monkeypatch, tmp_path):
    usage = type("U", (), {"total": 100, "used": 97, "free": 3})
    monkeypatch.setattr(dh.shutil, "disk_usage", lambda p: usage)
    assert dh.check_disk(tmp_path)["status"] == "fail"
    usage.free = 8
    assert dh.check_disk(tmp_path)["status"] == "warn"


def test_cache_drops_deleted_and_rewritten_files(tmp_path):
    for s in SITES:
        healthy_site(tmp_path, s)
    db = make_db(tmp_path / "db.sqlite", [("20261201", s, "t") for s in SITES])
    dh.build_report(SITES, tmp_path, db, now=NOW)
    cached = {path for path, _ in dh._count_cache}
    assert len(cached) == 2 * 7  # complete files of both sites

    oldest = tmp_path / "bush_point_data" / "20261202" / "ais_raw_20261202T000000Z.jsonl"
    oldest.unlink()  # KEEP_DAYS cleanup
    appended = tmp_path / "sunset_bay_data" / "20261202" / "ais_raw_20261202T000000Z.jsonl"
    os.utime(appended, (NOW.timestamp(), NOW.timestamp()))  # file changed after counting

    dh.build_report(SITES, tmp_path, db, now=NOW)
    paths = [path for path, _ in dh._count_cache]
    assert str(oldest) not in paths
    assert len(paths) == len(set(paths))  # no stale (path, old mtime) entry left behind


def test_history_hourly_and_daily(tmp_path):
    healthy_site(tmp_path, "bush_point")  # files 00:00..07:00 on 12-02
    write_raw(tmp_path, "bush_point", "20261202T063000", 7, NOW.timestamp())  # restart mid-hour
    db = make_db(tmp_path / "db.sqlite", [("20261201", "bush_point", "t")] * 3 + [("20261129", "sunset_bay", "t")])
    h = dh.build_history(SITES, tmp_path, db, now=NOW)
    hours = {x["hour_utc"]: x for x in h["sites"]["bush_point"]["hourly_messages"]}
    assert len(hours) == 48
    assert hours["2026-12-02T05:00+00:00"]["messages"] == 100
    assert hours["2026-12-02T06:00+00:00"]["messages"] == 107  # both files in that hour summed
    assert hours["2026-12-02T09:00+00:00"]["messages"] is None  # no file = gap
    assert hours["2026-12-02T15:00+00:00"]["partial"] is True
    bp = h["sites"]["bush_point"]["daily_passages"]
    assert len(bp) == 7 and bp[-1] == {"date": "20261201", "passages": 3}
    assert h["sites"]["sunset_bay"]["daily_passages"][-3]["passages"] == 1
    assert h["sites"]["sunset_bay"]["hourly_messages"][0]["messages"] is None
