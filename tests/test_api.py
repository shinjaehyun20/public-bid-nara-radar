import json
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

import pytest

from radar import api

NOW = datetime(2026, 11, 30, 23, 12, tzinfo=timezone.utc)  # 한국 시각 12월 1일 08:12


def nara(rows=(), total=None):
    body = {"items": list(rows), "totalCount": len(rows) if total is None else total}
    return json.dumps({"response": {"header": {"resultCode": "00"}, "body": body}}).encode()


def support(rows=(), matches=None):
    return json.dumps({"data": list(rows), "currentCount": len(rows),
                       "matchCount": len(rows) if matches is None else matches,
                       "totalCount": 50000}).encode()


def parts(url):
    target = urlsplit(url)
    assert (target.scheme, target.hostname) == ("https", "apis.data.go.kr")
    return target.path, dict(parse_qsl(target.query))


def test_api_uses_real_endpoints_and_exhausts_filtered_pages(monkeypatch):
    # Include URL-sensitive characters and the portal's already percent-encoded representation.
    value = uuid4().hex
    monkeypatch.setenv("NARA_API_KEY", value + "%2B%2F%3D")
    calls = []

    def download(url):
        path, query = parts(url)
        assert query.pop("serviceKey") == value + "+/="
        calls.append((path, query))
        if path.endswith("getBidPblancListInfoServc02"):
            ordinal = query["pageNo"]
            return nara([{"bidNtceNo": "R26BK1", "bidNtceOrd": ordinal,
                          "bidNtceNm": "용역 개정 " + ordinal}], total=2)
        if path.endswith("getBidPblancListInfoPrtcptPsblRgn02"):
            assert query["bidNtceOrd"] == "002"
            return nara([{"bidNtceNo": "R26BK1", "bidNtceOrd": "002",
                          "prtcptPsblRgnNm": "서울특별시"}])
        if path.endswith("getAnnouncementInformation02"):
            assert query["cond[rcrt_prgs_yn::EQ]"] == "Y" and query["returnType"] == "json"
            return support([{"pbanc_sn": query["page"], "biz_pbanc_nm": "지원사업"}], matches=2)
        return nara()

    result = {n.id: n for n in api.load_api(NOW, transport=download)}
    assert result["bid:R26BK1"].title == "용역 개정 2"
    assert result["bid:R26BK1"].regions == ("서울특별시",)
    assert set(result) == {"bid:R26BK1", "support:1", "support:2"}
    paths = {path for path, _ in calls}
    for suffix in ("Servc", "Thng", "Cnstwk", "Frgcpt", "Etc"):
        assert "/1230000/ad/BidPublicInfoService02/getBidPblancListInfo" + suffix + "02" in paths
    for suffix in ("Servc", "Thng", "Cnstwk", "Frgcpt"):
        assert "/1230000/ao/HrcspSsstndrdInfoService/getPublicPrcureThngInfo" + suffix in paths
    assert "/B552735/kisedKstartupService02/getAnnouncementInformation02" in paths
    for path, query in calls:
        if "1230000" in path:
            assert query["type"] == "json" and query["inqryDiv"] == "1"
            assert (query["inqryBgnDt"], query["inqryEndDt"]) == ("202611250000", "202612010812")


def test_watch_refreshes_older_bids_prespecs_and_closed_support(monkeypatch):
    monkeypatch.setenv("NARA_API_KEY", uuid4().hex)
    asked = set()

    def download(url):
        path, query = parts(url)
        if "Announcement" in path:
            if query["cond[rcrt_prgs_yn::EQ]"] == "N":
                return support([{"pbanc_sn": no, "biz_pbanc_nm": "사업", "rcrt_prgs_yn": "N"}
                                for no in ("wanted", "unrelated")])
            return support()
        if query["inqryDiv"] == "2":
            assert "inqryBgnDt" not in query and "inqryEndDt" not in query
            if path.endswith("getBidPblancListInfoThng02"):
                asked.add(query["bidNtceNo"])
                return nara([{"bidNtceNo": "old-bid", "bidNtceNm": "변경된 공고"}])
            if path.endswith("getPublicPrcureThngInfoCnstwk"):
                asked.add(query["bfSpecRgstNo"])
                return nara([{"bfSpecRgstNo": "old-spec", "prdctClsfcNoNm": "건설 사전규격"}])
        return nara()

    ids = {"bid:old-bid", "prespec:old-spec", "support:wanted"}
    result = {n.id: n for n in api.load_api(NOW, transport=download, recheck_ids=ids)}
    assert set(result) == ids
    assert asked == {"old-bid", "old-spec"}
    assert result["support:wanted"].status == "closed"


def test_missing_credentials_fails_before_network(monkeypatch):
    monkeypatch.delenv("NARA_API_KEY", raising=False)
    with pytest.raises(api.ApiError, match="NARA_API_KEY"):
        api.load_api(NOW, transport=lambda url: pytest.fail("네트워크 호출"))


@pytest.mark.parametrize("failure", ["network", "http", "portal", "malformed", "incomplete", "repeat"])
def test_failures_are_not_returned_as_empty_scans_or_echoed(monkeypatch, failure):
    secret = uuid4().hex
    monkeypatch.setenv("NARA_API_KEY", secret)

    def download(url):
        if failure == "network":
            raise ConnectionError(url)
        if failure == "http":
            raise HTTPError(url, 403, secret, {}, None)
        if failure == "portal":
            return json.dumps({"response": {"header": {"resultCode": "30", "resultMsg": url}}}).encode()
        if failure == "malformed":
            return nara([{"bidNtceNo": secret}])
        if failure == "incomplete":
            return nara([], 2)
        return nara([{"bidNtceNo": "same", "bidNtceNm": "중복"}], 2)

    with pytest.raises(api.ApiError) as error:
        api.load_api(NOW, transport=download)
    assert secret not in str(error.value)


def test_pagination_limit_aborts_incomplete_fetch(monkeypatch):
    monkeypatch.setenv("NARA_API_KEY", uuid4().hex)
    monkeypatch.setattr(api, "_MAX_PAGES", 1)
    with pytest.raises(api.ApiError, match="최대 조회 페이지"):
        api.load_api(NOW, transport=lambda url: nara([{"bidNtceNo": "x", "bidNtceNm": "공고"}], 20))
