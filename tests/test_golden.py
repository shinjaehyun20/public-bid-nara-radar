"""두 회사가 같은 원문을 검토했을 때의 우선순위와 제외 결과."""
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytest

from radar.config import load_profile, load_settings
from radar.ingest import load_fixtures
from radar.service import scan_report


ROOT = Path(__file__).resolve().parents[1]
AS_OF = datetime.fromisoformat("2026-12-01T09:00:00+09:00")
# 입찰 6·9번과 사전규격 4번은 마감 또는 취소, 입찰 7·8번은 지역·면허 제한.
# 지원사업 3·4번은 인원·기간 초과, 5번은 모집 종료.
COMMON_EXCLUSIONS = {
    "bid:R26BK99000006", "bid:R26BK99000007", "bid:R26BK99000008",
    "bid:R26BK99000009", "prespec:R26BD99000004",
    "support:990003", "support:990004", "support:990005",
}


@pytest.mark.parametrize(("profile_path", "top_three", "additional_exclusion"), [
    pytest.param(
        "profile.yaml",
        ["bid:R26BK99000001", "bid:R26BK99000003", "prespec:R26BD99000001"],
        "support:990001",
        id="digital-finance",
    ),
    pytest.param(
        "tests/profiles/second.yaml",
        ["bid:R26BK99000002", "support:990001", "bid:R26BK99000004"],
        "support:990002",
        id="marine-data",
    ),
])
def test_profile_ranking_on_original_response_snapshots(profile_path, top_three, additional_exclusion):
    notices = load_fixtures(ROOT / "tests/fixtures")
    assert Counter(n.kind for n in notices) == {"bid": 10, "prespec": 5, "support": 5}
    profile = load_profile(ROOT / profile_path)
    report = scan_report(notices, profile, load_settings(ROOT / "settings.yaml"), AS_OF)
    assert [row["id"] for row in report["ranked"][:3]] == top_three
    excluded = {row["id"] for row in report["excluded"]}
    assert excluded == COMMON_EXCLUSIONS | {additional_exclusion}
    assert len(report["ranked"]) + len(excluded) == 20

    first = report["ranked"][0]
    assert set(first["keywords"]) == set(profile.tags)
    original = next(n for n in notices if n.id == first["id"])
    assert first["components"]["keywords"]["quotes"] == [original.title]
