"""
The orchestrator calls each processing step as a subprocess with CLI flags. argparse
exits on any flag a step doesn't declare, so a flag dropped from a step but still
passed by run_pipeline.py silently skips that step in production (12-01 data was never
written to the DB because extract_loudest_segment.py stopped accepting --sites-dir).
These tests feed the exact command run_pipeline.py builds into the step's own main().
"""
import sys

import pytest

import extract_loudest_segment as els
import run_pipeline as rp


DATE = "20261201"


def _captured_commands(monkeypatch):
    calls = []
    monkeypatch.setattr(rp, "run_cmd", lambda args, label="", **kw: calls.append(args) or True)
    monkeypatch.setattr(rp, "_shutdown", False)
    rp.process_pipeline(DATE)
    return calls


def _command_for(calls, script_name):
    matches = [c for c in calls if str(c[1]).endswith(script_name)]
    assert matches, f"run_pipeline.py no longer calls {script_name}"
    return [str(a) for a in matches[0]]


def test_extract_step_accepts_the_command_run_pipeline_builds(monkeypatch, tmp_path):
    cmd = _command_for(_captured_commands(monkeypatch), "extract_loudest_segment.py")

    # Point --sites-dir at a temp tree with one merged CSV for the date.
    i = cmd.index("--sites-dir")
    cmd[i + 1] = str(tmp_path)
    csv_dir = tmp_path / "bush_point_data" / f"{DATE}_output"
    csv_dir.mkdir(parents=True)
    csv_path = csv_dir / f"{DATE}_windowed_merged.csv"
    csv_path.write_text("mmsi,segment_range\n")

    processed = []
    monkeypatch.setattr(els, "process_csv",
                        lambda site, site_dir, s3_prefix, path, verbose: processed.append(path))
    monkeypatch.setattr(sys, "argv", cmd[1:])

    els.main()  # argparse raises SystemExit on an unknown flag

    assert processed == [str(csv_path)]


def test_extract_step_rejects_unknown_flags(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["extract_loudest_segment.py", "--site", "all", "--bogus", "x"])
    with pytest.raises(SystemExit):
        els.main()
