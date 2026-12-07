import json
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from radar.models import KST, Notice, Profile
from radar.reports import write_reports
from radar.service import scan_report
from radar.watch import run_watch


NOW = datetime(2026, 12, 1, 9, tzinfo=KST)
PROFILE = Profile("테스트사", (), 100, 200, (), None, {}, (), (), ())
SETTINGS = {
    "top_n": 2, "watch_days": 7,
    "weights": dict(budget=20, deadline=15, fit=15, keywords=25, qualification=15, competition=10),
}


def notice(key, *, days=4, **extra):
    return Notice(f"bid:{key}", "bid", f"{key} 용역", "중앙기관",
                  NOW + timedelta(days=days), 130, **extra)


def watch(out, items, *, now=NOW, source="fixtures", profile=PROFILE, calls=None):
    def fetch(ids):
        if calls is not None:
            calls.append(list(ids))
        return items
    return run_watch(out=out, profile=profile, settings=SETTINGS, source=source, now=now, fetch=fetch)


def test_compare_scan_baseline_rechecks_even_just_expired_and_excluded(tmp_path):
    items = [notice("오늘", days=0), notice("예정", days=5), notice("장기", days=25),
             notice("지역", days=2, regions=("제주",)), notice("취소", days=2, status="cancelled")]
    earlier = NOW - timedelta(minutes=5)
    local = replace(PROFILE, regions=("서울",))
    write_reports(scan_report(items, local, SETTINGS, earlier, source="api"), tmp_path)
    seen = []
    diff = watch(tmp_path, items, source="api", profile=local, calls=seen)
    assert seen == [sorted(["bid:오늘", "bid:예정", "bid:지역"])]
    assert "적합 → 부적합" in diff and "bid:오늘" in diff
    assert "bid:장기" not in diff and "bid:취소" not in diff


def test_watch_reports_only_new_edited_deleted_and_stays_quiet_on_retry(tmp_path):
    first = [notice("기존"), notice("삭제"), notice("유지")]
    assert watch(tmp_path, first).count("[신규") == 3
    updated = [replace(first[0], deadline=NOW + timedelta(days=8), budget=150,
                       revision="01"), first[2], notice("추가")]
    diff = watch(tmp_path, updated)
    assert "[신규·적합] bid:추가" in diff
    assert "[목록에서 삭제] bid:삭제" in diff
    assert "[변경] bid:기존" in diff and "예산 130원 → 150원" in diff
    assert "2026-12-05" in diff and "2026-12-09" in diff
    assert "bid:유지" not in diff
    assert watch(tmp_path, updated) == ""


def test_daily_clock_noise_filtered_but_crossing_score_band_shown(tmp_path):
    items = [notice("마감", days=5)]
    watch(tmp_path, items)
    assert watch(tmp_path, items, now=NOW + timedelta(days=1)) == ""
    diff = watch(tmp_path, items, now=NOW + timedelta(days=3))
    assert "마감 여유 기여도" in diff
    assert "적합 → 부적합" not in diff


def test_live_rolling_window_hides_old_records_and_rechecks_them_later(tmp_path):
    project = notice("장기", days=21)
    watch(tmp_path, [project], source="api")
    calls = []
    assert watch(tmp_path, [], now=NOW + timedelta(days=1), source="api", calls=calls) == ""
    assert calls[-1] == []
    snapshot = json.loads((tmp_path / "radar.json").read_text())
    assert snapshot["ranked"] == snapshot["excluded"] == []
    assert [row["id"] for row in snapshot["watch_pending"]] == [project.id]

    absent = watch(tmp_path, [], now=NOW + timedelta(days=15), source="api", calls=calls)
    assert calls[-1] == [project.id]
    assert "개별 재조회 결과 없음" in absent
    assert "삭제" not in absent
    assert watch(tmp_path, [], now=NOW + timedelta(days=16), source="api") == ""

    updated = [replace(project, status="cancelled", revision="01")]
    diff = watch(tmp_path, updated, now=NOW + timedelta(days=17), source="api")
    assert "적합 → 부적합" in diff and "상태 접수 중 → 취소" in diff
    assert "[신규" not in diff
    assert "watch_pending" not in json.loads((tmp_path / "radar.json").read_text())


def test_fetch_failure_and_invalid_baseline_preserve_last_snapshot(tmp_path):
    items = [notice("기존")]
    watch(tmp_path, items)
    path = tmp_path / "radar.json"
    baseline = path.read_bytes()

    def failed_fetch(ids):
        raise ValueError("수집 중단")

    with pytest.raises(ValueError, match="수집 중단"):
        run_watch(out=tmp_path, profile=PROFILE, settings=SETTINGS, source="fixtures",
                  now=NOW, fetch=failed_fetch)
    with pytest.raises(ValueError, match="프로필"):
        watch(tmp_path, items, profile=replace(PROFILE, name="새 회사"))
    with pytest.raises(ValueError, match="시각"):
        watch(tmp_path, items, now=NOW - timedelta(minutes=1))
    assert path.read_bytes() == baseline

    path.write_text("{")
    with pytest.raises(ValueError, match="기존 리포트 형식"):
        watch(tmp_path, items)
    assert path.read_text() == "{"


def test_unscored_source_sentence_edit_is_reported_without_revision(tmp_path):
    original = notice("안내", texts=("설명회는 본관에서 실시합니다.",))
    watch(tmp_path, [original])
    moved = replace(original, texts=("설명회는 별관에서 실시합니다.",))
    diff = watch(tmp_path, [moved])
    assert "원문 변경" in diff and "본관" in diff and "별관" in diff


def test_older_snapshots_omit_optional_body_and_project_type(tmp_path):
    project = notice("이력", texts=("온라인 서비스 구축을 지원합니다.",), project_type="서비스")
    watch(tmp_path, [project])
    path = tmp_path / "radar.json"
    baseline = json.loads(path.read_text())
    for key in ("source_texts", "project_type"):
        baseline["ranked"][0].pop(key)
    path.write_text(json.dumps(baseline))
    assert watch(tmp_path, [project]) == ""
    new = replace(project, project_type="연구개발")
    assert "사업 유형 서비스 → 연구개발" in watch(tmp_path, [new])
