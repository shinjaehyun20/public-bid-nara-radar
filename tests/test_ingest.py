import json
from datetime import datetime
from pathlib import Path

import pytest

from radar.ingest import load_fixtures, normalize, parse_budget, parse_deadline, parse_page, parse_response
from radar.models import KST


def envelope(items, **body):
    return json.dumps({"response": {"header": {"resultCode": "00"},
                                    "body": {"items": items, **body}}}).encode()


def bid(**changes):
    return {"bidNtceNo": "00004", "bidNtceNm": "정보화 용역", "bidNtceOrd": "001", **changes}


@pytest.mark.parametrize(("raw", "won"), [
    ("18,750,000원", 18_750_000), ("1억 2,500만 원", 125_000_000),
    ("1.25억 원", 125_000_000), ("3천만원", 30_000_000), ("120백만원", 120_000_000),
    ("17000.0", 17_000), ("10.5", None), ("0", 0), ("미정", None),
    ("1억~2억원", None), ("", None), ("1,25원", None), ("-5", None),
])
def test_parse_won(raw, won):
    assert parse_budget(raw) == won


@pytest.mark.parametrize(("raw", "parts"), [
    ("20261225", (2026, 12, 25, 23, 59, 59)), ("2026.12.25", (2026, 12, 25, 23, 59, 59)),
    ("2026-12-25 18:01:00", (2026, 12, 25, 18, 1, 0)),
    ("202612251801", (2026, 12, 25, 18, 1, 0)), ("20261225180103", (2026, 12, 25, 18, 1, 3)),
    ("2026-12-25T10:00:00Z", (2026, 12, 25, 19, 0, 0)),
])
def test_deadline_in_seoul(raw, parts):
    assert parse_deadline(raw) == datetime(*parts, tzinfo=KST)


@pytest.mark.parametrize("raw", ["20260230", "202613091000", "상시 모집", "예산 소진시", ""])
def test_unknown_deadline(raw):
    assert parse_deadline(raw) is None


def test_bid_json_single_item_provenance_and_requirements():
    title = "정보 설계 (참가자격: 중소기업확인서, 소프트웨어사업자) (서울특별시 지역제한)"
    item = bid(bidNtceNm=title, asignBdgtAmt="0", presmptPrce="1.7억원",
               bidClseDt="202612151800", ntceKindNm="변경공고", cntrctCnclsMthdNm="제한경쟁",
               prearngPrceDcsnMthdNm="복수예가", srvceDivNm="일반용역", ntceInsttNm="조달청",
               dminsttNm="한국은행", ntceInsttOfclEmailAdrs="email@example.com")
    notices, count = parse_page(envelope({"item": item}, totalCount="1"), "bid")
    n, = notices
    assert count == 1
    assert (n.id, n.revision, n.kind, n.agency) == ("bid:00004", "001", "bid", "한국은행")
    assert (n.budget, n.project_type, n.status) == (170_000_000, "일반용역", "open")
    assert n.regions == ("서울특별시",)
    assert n.qualifications == ("중소기업확인서", "소프트웨어사업자")
    assert n.evidence["budget"] == ("1.7억원",)
    assert n.evidence["competition"] == ("제한경쟁", "복수예가")
    assert title in n.evidence["qualification"]
    assert "email@example.com" not in n.texts
    assert all(q in n.texts for values in n.evidence.values() for q in values)
    assert normalize(bid(asignBdgtAmt="", bdgtAmt=1200), "bid").budget == 1200


def test_xml_namespaces_and_prespec_deadline_selection():
    xml = """<response xmlns="urn:test"><header><resultCode>000</resultCode></header><body>
    <items><item><bfSpecRgstNo>347525</bfSpecRgstNo><prdctClsfcNoNm>네트워크 구축</prdctClsfcNoNm>
    <rlDminsttNm>공공기관</rlDminsttNm><bsnsDivNm>용역</bsnsDivNm><dlvrDaynum>180</dlvrDaynum>
    <opninRgstClseDt>2026-12-25 18:00:00</opninRgstClseDt><dlvrTmlmtDt>2027-06-01</dlvrTmlmtDt>
    </item></items><totalCount>1</totalCount></body></response>""".encode()
    n, = parse_response(xml, "prespec")
    assert (n.id, n.title, n.agency, n.project_type) == ("prespec:347525", "네트워크 구축", "공공기관", "용역")
    assert n.deadline == datetime(2026, 12, 25, 18, tzinfo=KST)
    assert n.duration_days == 180
    assert n.budget is None


def test_support_filtered_count_eligibility_and_korean_amount():
    prose = "신청자격: 창업기업. 필수인력: PM 1명, 데이터 분석가 2명 이상. 사업기간: 90일."
    row = {"pbanc_sn": 1, "biz_pbanc_nm": "지역 창업 실증", "pbanc_ntrp_nm": "공공기관",
           "pbanc_rcpt_end_dt": "20261220", "supt_regin": "제주특별자치도, 부산광역시",
           "rcrt_prgs_yn": "N", "aply_trgt_ctnt": prose, "pbanc_ctnt": "기업당 지원금: 2천만원.",
           "detl_pg_url": "www.k-startup.go.kr/program"}
    rows, count = parse_page(json.dumps({"data": [row], "totalCount": 100, "matchCount": 12}).encode(), "support")
    n, = rows
    assert (n.id, n.status, n.duration_days, count) == ("support:1", "closed", 90, 12)
    assert (n.agency, n.regions, n.qualifications) == ("공공기관", ("제주특별자치도", "부산광역시"), ("창업기업",))
    assert n.staff == {"PM": 1, "데이터 분석가": 2}
    assert n.budget == 20_000_000
    assert n.evidence["budget"] == ("기업당 지원금: 2천만원.",)
    assert n.url == "https://www.k-startup.go.kr/program"


@pytest.mark.parametrize("eligibility", ["중소기업 또는 창업기업", "모집 요강 참조", "사업개시일 기준 3년 이내 중소기업"])
def test_general_prose_and_alternative_requirements_remain_for_review(eligibility):
    n = normalize({"pbanc_sn": 2, "biz_pbanc_nm": "모집",
                   "aply_trgt_ctnt": "신청자격: " + eligibility}, "support")
    assert n.qualifications == ()
    assert "신청자격: " + eligibility in n.texts
    assert n.status == "unknown"


def test_empty_page_and_upstream_failures():
    assert parse_response(envelope("", totalCount=0), "bid") == []
    assert parse_page(b'{"data":[],"matchCount":0,"totalCount":91}', "support") == ([], 0)
    assert parse_page(b'{"response":{"header":{"resultCode":"03"}}}', "bid") == ([], 0)
    denied = b'{"response":{"header":{"resultCode":"30","resultMsg":"serviceKey=private"}}}'
    with pytest.raises(ValueError) as exc:
        parse_page(denied, "bid")
    assert "private" not in str(exc.value)
    for broken in [b"{", b"<error/>", envelope([{"bidNtceNm": "no ID"}]), envelope([True])]:
        with pytest.raises(ValueError):
            parse_response(broken, "bid")


def test_load_fixtures_multiple_pages_deduplicates_numeric_revision(tmp_path):
    for index, revision in enumerate(("3", "10", "2")):
        state = "취소공고" if revision == "10" else "등록공고"
        (tmp_path / f"bid-{index}.json").write_bytes(envelope([bid(bidNtceOrd=revision, ntceKindNm=state)]))
    n, = load_fixtures(tmp_path)
    assert (n.id, n.revision, n.status) == ("bid:00004", "10", "cancelled")


def test_offline_corpus_has_each_feed():
    rows = load_fixtures(Path(__file__).parent / "fixtures")
    assert len({n.id for n in rows}) == 20
    assert {n.kind for n in rows} == {"bid", "prespec", "support"}


def test_ambiguous_region_or_budget_range_is_not_invented():
    n = normalize({"pbanc_sn": 1, "biz_pbanc_nm": "지원 공고", "supt_regin": "상세 공고 참조",
                   "pbanc_ctnt": "지원금액: 1억원 ~ 2억원."}, "support")
    assert n.regions == ()
    assert n.budget is None
    n = normalize(bid(prtcptPsblRgnNm="경기도 수원시/서울특별시"), "bid")
    assert n.regions == ("경기도 수원시", "서울특별시")
