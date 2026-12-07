import json
from datetime import timedelta

import pytest
import yaml

from radar import cli
from radar.config import example_path, load_profile, load_settings
from radar.models import Notice
from radar.service import scan_report


def test_cli_offline_scan_watch_and_profile_init(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("NARA_API_KEY", raising=False)
    monkeypatch.setattr(cli, "load_api", lambda *a, **kw: pytest.fail("픽스처에서 API 호출"))
    assert cli.main(["profile", "init"]) == 0
    profile = tmp_path / "profile.yaml"
    assert load_profile(profile) == load_profile(example_path("profile.yaml"))
    assert cli.main(["profile", "init"]) == 1
    assert "이미 있습니다" in capsys.readouterr().err

    assert cli.main(["scan", "--source", "fixtures", "--profile", "profile.yaml",
                     "--out", "out/", "--top-n", "2"]) == 0
    report_dir = tmp_path / "out"
    assert all((report_dir / name).is_file() for name in ("radar.json", "radar.md", "dashboard.html"))
    report = json.loads((report_dir / "radar.json").read_text())
    assert report["generated_at"] == cli.FIXTURE_TIME.isoformat()
    assert report["top_n"] == 2
    assert len(report["ranked"]) + len(report["excluded"]) == 20
    assert report["ranked"] and report["excluded"]
    capsys.readouterr()
    assert cli.main(["watch", "--top-n", "2"]) == 0
    assert capsys.readouterr().out == ""


def test_injected_clock_and_as_of_override(tmp_path):
    out = tmp_path / "reports"
    clock = lambda: cli.FIXTURE_TIME + timedelta(days=1)
    args = ["scan", "--out", str(out)]
    assert cli.main(args, clock=clock) == 0
    assert json.loads((out / "radar.json").read_text())["generated_at"] == clock().isoformat()
    assert cli.main([*args, "--as-of", "2026-12-01T00:00Z"], clock=clock) == 0
    assert json.loads((out / "radar.json").read_text())["generated_at"] == cli.FIXTURE_TIME.isoformat()


def test_failed_api_refresh_preserves_reports(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("NARA_API_KEY", raising=False)
    assert cli.main(["scan", "--out", str(tmp_path)]) == 0
    saved = {f: f.read_bytes() for f in tmp_path.glob("*") if f.is_file()}
    assert cli.main(["scan", "--source", "api", "--out", str(tmp_path)]) == 1
    assert "NARA_API_KEY" in capsys.readouterr().err
    assert all(f.read_bytes() == contents for f, contents in saved.items())


@pytest.mark.parametrize("update", [
    {"budget_max": -1}, {"budget_min": True}, {"max_duration_days": 0},
    {"staff": {"PM": 1.2}}, {"tags": "PMO"}, {"preferred_kinds": ["기타"]},
    {"budget_maximum": 200}, {"name": " "},
])
def test_invalid_profile(tmp_path, update):
    profile = tmp_path / "invalid.yaml"
    data = {"name": "테스트", "budget_min": 10, "budget_max": 100, **update}
    profile.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError):
        load_profile(profile)


@pytest.mark.parametrize("update", [
    {"weights": {"budget": 100}}, {"top_n": 0}, {"watch_days": -1},
    {"weights": dict.fromkeys(("budget", "deadline", "fit", "keywords", "qualification", "competition"), 10)},
])
def test_invalid_settings(tmp_path, update):
    path = tmp_path / "invalid.yaml"
    path.write_text(yaml.safe_dump(load_settings(example_path("settings.yaml")) | update))
    with pytest.raises(ValueError):
        load_settings(path)


def test_tied_scores_are_sorted_by_deadline_then_stable_id():
    settings = load_settings(example_path("settings.yaml"))
    settings["weights"] = {key: (100 if key == "budget" else 0) for key in settings["weights"]}
    profile = load_profile(example_path("profile.yaml"))
    rows = [
        Notice(id, "bid", "용역", "", cli.FIXTURE_TIME + timedelta(days=days) if days else None,
               profile.budget_min)
        for id, days in [("bid:A", 10), ("bid:D", None), ("bid:C", 8), ("bid:B", 8)]
    ]
    report = scan_report(rows, profile, settings, cli.FIXTURE_TIME)
    assert [r["id"] for r in report["ranked"]] == ["bid:B", "bid:C", "bid:A", "bid:D"]
