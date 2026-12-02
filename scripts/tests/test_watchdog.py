import json
from datetime import datetime, timezone

from monitoring import watchdog as wd

NOW = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
BASE = "https://api.example"
AUDIO = "https://audio-orcasound-net.s3.amazonaws.com/rpi_bush_point/hls/1/live.m3u8"


def fake_get(routes):
    """routes: {url_prefix: (status, payload)}; payload dicts are JSON-encoded."""
    def get(url, method="GET"):
        for prefix, (code, payload) in routes.items():
            if url.startswith(prefix):
                body = json.dumps(payload).encode() if isinstance(payload, dict) else b""
                return code, body
        return 0, b""
    return get


def clips(*pairs):
    return {"results": [{"site": s, "date": d, "hls_url": AUDIO} for s, d in pairs]}


ALL_RECENT = clips(*[(s, "20261201") for s in wd.DEFAULT_SITES])
HEALTH_OK = {
    "status": "ok",
    "sites": {s: {"status": "ok", "checks": {"collection": {"status": "ok"}}} for s in wd.DEFAULT_SITES},
    "system": {"database": {"status": "ok"}},
}


def test_full_mode_uses_health_endpoint():
    get = fake_get({f"{BASE}/health/data": (200, HEALTH_OK), f"{BASE}/clips": (200, ALL_RECENT), AUDIO: (200, None)})
    r = wd.run(BASE, NOW, get)
    assert r["mode"] == "full" and r["status"] == "ok"
    assert r["system"]["audio"]["status"] == "ok"


def test_full_mode_propagates_fail():
    health = json.loads(json.dumps(HEALTH_OK))
    health["sites"]["sunset_bay"] = {"status": "fail", "checks": {"collection": {"status": "fail", "age_minutes": 400}}}
    get = fake_get({f"{BASE}/health/data": (200, health), f"{BASE}/clips": (200, ALL_RECENT), AUDIO: (200, None)})
    r = wd.run(BASE, NOW, get)
    assert r["status"] == "fail"
    md = wd.to_markdown(r)
    assert "sunset_bay / collection" in md and "age_minutes=400" in md


def test_fallback_when_endpoint_not_deployed():
    get = fake_get({f"{BASE}/health/data": (404, None), f"{BASE}/clips": (200, ALL_RECENT), AUDIO: (200, None)})
    r = wd.run(BASE, NOW, get)
    assert r["mode"] == "fallback" and r["status"] == "ok"


def test_fallback_flags_stale_site_and_total_outage():
    stale_one = clips(("bush_point", "20261201"), ("sunset_bay", "20261125"))
    get = fake_get({f"{BASE}/health/data": (404, None), f"{BASE}/clips": (200, stale_one), AUDIO: (200, None)})
    r = wd.run(BASE, NOW, get)
    assert r["sites"]["sunset_bay"]["status"] == "warn"
    assert r["sites"]["orcasound_lab"]["status"] == "warn"  # no records at all
    assert r["status"] == "warn"

    get = fake_get({f"{BASE}/health/data": (404, None), f"{BASE}/clips": (200, {"results": []})})
    assert wd.run(BASE, NOW, get)["status"] == "fail"


def test_api_down_fails():
    r = wd.run(BASE, NOW, fake_get({}))
    assert r["status"] == "fail"


def test_broken_audio_warns_only():
    get = fake_get({f"{BASE}/health/data": (200, HEALTH_OK), f"{BASE}/clips": (200, ALL_RECENT), AUDIO: (403, None)})
    r = wd.run(BASE, NOW, get)
    assert r["system"]["audio"]["status"] == "warn"
    assert r["status"] == "warn"


def test_main_exit_code_and_outputs(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr(wd, "http_get", fake_get({}))
    out = tmp_path / "r.json"
    assert wd.main(["--base-url", BASE, "--json-out", str(out)]) == 1
    assert json.loads(out.read_text())["status"] == "fail"
    assert "Shipnoise watchdog" in summary.read_text()
