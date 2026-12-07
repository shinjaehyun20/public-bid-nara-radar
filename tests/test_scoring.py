from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from radar.models import KST, Notice, Profile
from radar.scoring import score


NOW = datetime(2026, 12, 1, 12, tzinfo=KST)
WEIGHTS = {"budget": 20, "deadline": 15, "fit": 15, "keywords": 25,
           "qualification": 15, "competition": 10}
PROFILE = Profile(
    name="검증 회사", tags=("금융권 UI/UX", "PMO", "감리 대응"), budget_min=100_000_000,
    budget_max=300_000_000, regions=("서울", "경기"), max_duration_days=180,
    staff={"PMO": 2}, qualifications=("중소기업",),
    preferred_kinds=("bid",), preferred_agencies=("금융원",),
)
NOTICE = Notice(
    id="bid:R001", kind="bid", title="온라인 채널 개편", agency="한국금융원",
    deadline=NOW + timedelta(days=18), budget=200_000_000,
    regions=("서울특별시",), qualifications=("중소기업",), staff={"PMO": 2},
    duration_days=180, method="제한경쟁", price_method="단일예가",
    texts=("사업 예산은 200,000,000원입니다. 접수는 2026-12-19에 마감합니다.",
           "금융권 UI/UX 개편 및 pmo를 수행합니다. 감리대응 이력이 필요합니다.",
           "한국금융원은 제한경쟁 및 단일예가 방식으로 모집합니다.",
           "중소기업만 신청 가능하며 PMO 2명이 필요합니다."),
)


def evaluate(notice=NOTICE, profile=PROFILE, *, now=NOW, weights=WEIGHTS):
    return score(notice, profile, weights, now)


@pytest.mark.parametrize(("amount", "points", "label"), [
    (100_000_000, 20, "범위 내"), (300_000_000, 20, "범위 내"),
    (50_000_000, 6.5, "미달"), (450_000_000, 10, "초과"),
    (0, 0, "미달"), (None, 8, "미공개"),
])
def test_budget_endpoints_distance_and_missing(amount, points, label):
    part = evaluate(replace(NOTICE, budget=amount))["components"]["budget"]
    assert part["points"] == points
    assert label in part["reason"]


@pytest.mark.parametrize(("days", "factor"), [
    (0, .1), (1, .3), (2, .3), (3, .6), (6, .6), (7, .85), (13, .85), (14, 1),
])
def test_days_left_uses_korean_calendar_and_clock(days, factor):
    due = NOW.replace(hour=13) + timedelta(days=days)
    row = evaluate(replace(NOTICE, deadline=due), now=NOW.astimezone(timezone.utc))
    assert row["days_left"] == days
    assert row["components"]["deadline"]["points"] == round(15 * factor, 2)
    assert row["reasons"] == []


def test_korean_midnight_changes_days_left_before_24_hours_pass():
    now = datetime(2026, 12, 1, 14, 59, tzinfo=timezone.utc)
    row = evaluate(replace(NOTICE, deadline=now + timedelta(minutes=2)), now=now)
    assert row["days_left"] == 1
    assert row["reasons"] == []


@pytest.mark.parametrize(("due", "status"), [
    (NOW, "open"), (NOW - timedelta(minutes=1), "open"), (None, "closed"),
    (NOW + timedelta(days=3), "cancelled"),
])
def test_closed_and_cancelled(due, status):
    row = evaluate(replace(NOTICE, deadline=due, status=status))
    assert any("마감" in reason or "취소" in reason for reason in row["reasons"])


def test_unknown_conditions_are_visible_and_not_treated_as_disqualifying():
    bare = Notice("bid:002", "bid", "접수 공고", "", None, None, status="unknown")
    row = evaluate(bare)
    assert row["days_left"] is None
    assert "미확인" in row["components"]["deadline"]["reason"]
    assert "미확인" in row["components"]["qualification"]["reason"]
    assert row["reasons"] == []


def test_keyword_evidence_matches_original_sentences_and_handles_ascii_boundaries():
    row = evaluate(profile=replace(PROFILE, tags=("PM", "PMO", "감리 대응", "금융권 UI/UX")))
    assert row["keywords"] == ["PMO", "감리 대응", "금융권 UI/UX"]
    assert set(row["components"]["keywords"]["quotes"]) == {
        "금융권 UI/UX 개편 및 pmo를 수행합니다.", "감리대응 이력이 필요합니다.",
    }
    assert row["components"]["keywords"]["points"] == 25
    assert "금융권 UI/UX" in row["summary"]


def test_fit_scores_project_type_agency_and_source_separately():
    profile = replace(PROFILE, preferred_project_types=("정보화",))
    notice = replace(NOTICE, project_type="정보화 용역")
    assert evaluate(notice, profile)["components"]["fit"]["points"] == 15
    mismatch = evaluate(replace(notice, project_type="물품"), profile)["components"]["fit"]
    assert mismatch["points"] == 11.25
    assert "선호 사업 유형과 다름" in mismatch["reason"]
    assert evaluate(replace(notice, agency="교육원"), profile)["components"]["fit"]["points"] == 7.5
    missing = evaluate(replace(notice, project_type=""), profile)["components"]["fit"]
    assert missing["points"] == 13.12
    assert "사업 유형 미확인" in missing["reason"]
    any_profile = replace(PROFILE, preferred_kinds=(), preferred_agencies=())
    assert evaluate(notice, any_profile)["components"]["fit"]["points"] == 7.5


@pytest.mark.parametrize(("changes", "expected"), [
    ({"qualifications": ("중소기업", "보안 인증")}, "자격 미달"),
    ({"regions": ("충청북도",)}, "지역 제한"),
    ({"staff": {"PMO": 3}}, "인력 미달"),
    ({"duration_days": 181}, "수행 가능 기간 초과"),
])
def test_concrete_ineligibility_rules(changes, expected):
    row = evaluate(replace(NOTICE, **changes))
    assert row["components"]["qualification"]["points"] == 0
    assert len(row["reasons"]) == 1
    assert expected in row["reasons"][0] and expected in row["summary"]


@pytest.mark.parametrize(("source", "available"), [
    ("경기도", "수도권"), ("충청북도", "전국"), ("전국", "부산"), ("대구광역시", "대구"),
])
def test_nationwide_and_region_aliases(source, available):
    row = evaluate(replace(NOTICE, regions=(source,)), replace(PROFILE, regions=(available,)))
    assert row["reasons"] == []
    assert row["components"]["qualification"]["points"] == 15


def test_competition_contribution_reflects_type_method_and_pricing():
    def part(**changes):
        return evaluate(replace(NOTICE, **changes))["components"]["competition"]
    low = part(method="수의계약", price_method="단일예가")
    high = part(method="일반경쟁", price_method="복수예가")
    assert low["points"] > high["points"]
    assert "경쟁 강도 낮음 추정" in low["reason"]
    assert "경쟁 강도 높음 추정" in high["reason"]
    assert part(method="일반경쟁", price_method="단일예가")["points"] > high["points"]
    assert part(kind="prespec")["points"] != part(kind="support")["points"]


def test_weights_zero_and_component_contributions_sum_to_score():
    row = evaluate()
    assert row["score"] == pytest.approx(sum(c["points"] for c in row["components"].values()))
    for component in row["components"].values():
        assert 0 <= component["points"] <= component["weight"]
        assert component["quotes"]
        for quote in component["quotes"]:
            assert any(quote in text for text in (*NOTICE.texts, *NOTICE.regions, NOTICE.title,
                                                   NOTICE.agency, NOTICE.method, NOTICE.price_method))
    weights = dict.fromkeys(WEIGHTS, 0)
    weights["budget"] = 100
    row = evaluate(weights=weights)
    assert row["score"] == 100
    assert all(c["points"] == 0 for k, c in row["components"].items() if k != "budget")


def test_reject_naive_clock():
    with pytest.raises(ValueError, match="시간대"):
        evaluate(now=NOW.replace(tzinfo=None))


def test_neighbouring_districts_do_not_match_but_citywide_availability_does():
    narrow = replace(NOTICE, regions=("서울특별시 중구",))
    assert evaluate(narrow, replace(PROFILE, regions=("서울시",)))["reasons"] == []
    assert "지역 제한" in evaluate(narrow, replace(PROFILE, regions=("서울 서초구",)))["reasons"][0]


def test_repeated_tags_do_not_inflate_points():
    profile = replace(PROFILE, tags=("PMO", "pmo", "PMO", "부동산", "연구개발"))
    row = evaluate(profile=profile)
    assert row["keywords"] == ["PMO"]
    assert row["components"]["keywords"]["points"] == pytest.approx(8.33)


def test_field_evidence_uses_exact_amount_and_deadline_even_if_other_field_has_same_value():
    notice = replace(
        NOTICE, budget=300_000_000, deadline=datetime(2026, 12, 19, 23, 59, tzinfo=KST),
        texts=("운영비 집행 실적은 300,000,000원입니다.", "설명회는 2026-12-19에 열립니다.",
               "사업비 3억원", "2026년 12월 19일 마감"),
        evidence={"budget": ("사업비 3억원",), "deadline": ("2026년 12월 19일 마감",)},
    )
    components = evaluate(notice)["components"]
    assert components["budget"]["quotes"] == ["사업비 3억원"]
    assert components["deadline"]["quotes"] == ["2026년 12월 19일 마감"]
    assert all(q in notice.texts for k in ("budget", "deadline") for q in components[k]["quotes"])
