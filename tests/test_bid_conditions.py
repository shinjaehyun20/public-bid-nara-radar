from datetime import datetime

import pytest

from radar.bid_conditions import LICENSE_OPERATION, REGION_OPERATION, enrich_bids
from radar.ingest import normalize
from radar.models import KST, Notice, Profile
from radar.scoring import score


RECENT = {"inqryDiv": "1", "inqryBgnDt": "202611250000", "inqryEndDt": "202612010900"}
NOW = datetime(2026, 12, 1, 9, tzinfo=KST)
WEIGHTS = {"budget": 20, "deadline": 15, "fit": 20, "keywords": 20, "qualification": 15, "competition": 10}


def bid(number="R26.A", revision="000", **extra):
    return normalize({"bidNtceNo": number, "bidNtceNm": "입찰공고", "bidNtceOrd": revision, **extra}, "bid")


def row(number="R26.A", revision="000", **extra):
    return {"bidNtceNo": number, "bidNtceOrd": revision, "lmtGrpNo": "1", "lmtSno": "1", **extra}


def evaluated(notice, licenses, regions=("서울",)):
    profile = Profile("테스트", (), 0, 10, regions, None, {}, tuple(licenses), (), ())
    return score(notice, profile, WEIGHTS, NOW)


def details(notice, licenses=(), regions=()):
    def fetch(operation, params):
        return regions if operation == REGION_OPERATION else licenses
    item, = enrich_bids([notice], fetch_rows=fetch, recent=RECENT, recheck_ids=[])
    return item


def test_batch_by_revision_and_query_old_ids_separately():
    calls = []
    a, b, changed, old = bid(), bid("R26.B"), bid("R26.C", "001"), bid("R26.OLD", "002")
    support = Notice("support:1", "support", "지원", "창업기관", None, None)
    old_rows = [row("R26.OLD", "2", prtcptPsblRgnNm="서울특별시")]
    recent_rows = [row("R26.A", "0", prtcptPsblRgnNm="경기도"),
                   row("R26.B", 0, prtcptPsblRgnNm="부산광역시"),
                   row("R26.C", "000", prtcptPsblRgnNm="이전 차수"),
                   row("R26.C", "001", prtcptPsblRgnNm="제주특별자치도"),
                   row("R26.OLD", "2", prtcptPsblRgnNm="범위 밖 자료")]

    def fetch(operation, params):
        calls.append((operation, params))
        if operation == LICENSE_OPERATION:
            return []
        return old_rows if params["inqryDiv"] == "2" else recent_rows

    result = enrich_bids([a, b, changed, old, support], fetch_rows=fetch, recent=RECENT,
                         recheck_ids=[old.id, "bid:없는번호", "support:1"])
    assert len(calls) == 6
    for operation in (REGION_OPERATION, LICENSE_OPERATION):
        assert [params for op, params in calls if op == operation] == [
            RECENT | {"bidNtceOrd": "000"}, RECENT | {"bidNtceOrd": "001"},
            {"inqryDiv": "2", "bidNtceNo": "R26.OLD", "bidNtceOrd": "002"},
        ]
    assert [n.regions for n in result] == [
        ("경기도",), ("부산광역시",), ("제주특별자치도",), ("서울특별시",), (),
    ]
    assert result[-1] is support
    assert "경기도" in result[0].evidence["qualification"]
    assert any("지역 제한" in reason for reason in evaluated(result[1], ())["reasons"])


@pytest.mark.parametrize("owned", ["정보통신공사업", "0036", "정보통신공사업(0036)"])
def test_single_license_with_code(owned):
    license_row = row(lcnsLmtNm="정보통신공사업(0036)", permsnIndstrytyList="")
    item = details(bid(), [license_row, license_row])
    assert item.qualifications == ("정보통신공사업",)
    assert not evaluated(item, [owned])["reasons"]
    assert any("자격 미달" in reason for reason in evaluated(item, [])["reasons"])
    assert evaluated(item, [owned])["components"]["qualification"]["quotes"] == ["정보통신공사업(0036)"]


@pytest.mark.parametrize("license_rows", [
    [row(lcnsLmtNm="전기공사업"), row(lmtGrpNo="2", lcnsLmtNm="정보통신공사업")],
    [row(lcnsLmtNm="전기공사업", permsnIndstrytyList="정보통신공사업")],
    [row(lcnsLmtNm="전기공사업 또는 정보통신공사업")],
])
def test_alternative_license_is_cited_for_manual_review(license_rows):
    item = details(bid(indstrytyNm="전기공사업", bidNtceDtlCn="참가자격: 중소기업."), license_rows)
    calculated = evaluated(item, ["중소기업", "정보통신공사업"])
    assert not calculated["reasons"]
    verdict = calculated["components"]["qualification"]
    assert "확인" in verdict["reason"] and verdict["points"] == verdict["weight"] / 2
    assert set(item.evidence["license_review"]) <= set(verdict["quotes"])
    assert set(item.evidence["license_review"]) <= set(item.texts)


def test_without_supplement_specific_match_remains_unchanged():
    notice = bid(revision="002")
    result = details(notice, [row(revision="", lcnsLmtNm="로그인 필요")], [
        row(number="R26.ETC", revision="002", prtcptPsblRgnNm="부산광역시"),
        row(revision="001", prtcptPsblRgnNm="경기도"),
    ])
    assert result is notice


def test_uncertain_supplemental_region_preserved_for_review():
    rows = [row(prtcptPsblRgnNm="부산광역시"), row(prtcptPsblRgnNm="공고문 참조")]
    item = details(bid(prtcptPsblRgnNm="부산광역시"), regions=rows)
    assert not item.regions
    assert "공고문 참조" in item.evidence["qualification"]
    assert not evaluated(item, [], regions=("서울",))["reasons"]
