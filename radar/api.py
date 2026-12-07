"""공공데이터포털의 나라장터·K-Startup 목록을 HTTPS로 조회한다."""

import hashlib
import json
import os
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timedelta
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import unquote, urlencode
from urllib.request import Request, urlopen

from .bid_conditions import enrich_bids
from .ingest import latest_revisions, normalize, parse_rows
from .models import KST, Notice

Transport = Callable[[str], bytes]
_BASE = "https://apis.data.go.kr"
BID_BASE = _BASE + "/1230000/ad/BidPublicInfoService02/"
_PRESPEC_BASE = _BASE + "/1230000/ao/HrcspSsstndrdInfoService/"
_SUPPORT = _BASE + "/B552735/kisedKstartupService02/getAnnouncementInformation02"
_CATEGORIES = ("Servc", "Thng", "Cnstwk", "Frgcpt")
_LISTS = {
    "bid": tuple(BID_BASE + "getBidPblancListInfo" + name + "02" for name in (*_CATEGORIES, "Etc")),
    "prespec": tuple(_PRESPEC_BASE + "getPublicPrcureThngInfo" + name for name in _CATEGORIES),
}
_PAGE_SIZE = 100
_MAX_PAGES = 1000
_MAX_BYTES = 32 * 1024 * 1024


class ApiError(ValueError):
    """수집이 완료되지 않았을 때 기존 리포트를 유지하도록 호출자에게 알린다."""


def _download(url: str) -> bytes:
    request = Request(url, headers={"Accept": "application/json, application/xml"})
    with urlopen(request, timeout=30) as response:
        payload = response.read(_MAX_BYTES + 1)
    if len(payload) > _MAX_BYTES:
        raise ApiError("공공데이터포털 응답이 페이지 크기 제한을 초과했습니다.")
    return payload


def _pages(kind: str, endpoint: str, query: dict, fetch: Callable) -> Iterator[list[dict]]:
    is_support = kind == "support"
    received = 0
    page_ids = set()
    for number in range(1, _MAX_PAGES + 1):
        paging = (
            {"page": number, "perPage": _PAGE_SIZE, "returnType": "json"}
            if is_support else {"pageNo": number, "numOfRows": _PAGE_SIZE, "type": "json"}
        )
        payload = fetch(endpoint, query | paging)
        try:
            batch, total = parse_rows(payload, kind)
        except (TypeError, ValueError, KeyError):
            # 외부 오류 전문에는 요청 URL이나 인증키가 포함될 수 있다.
            raise ApiError(f"공공데이터포털 응답을 읽을 수 없습니다 ({endpoint.rsplit('/', 1)[-1]}).") from None
        received += len(batch)
        if total is None or received > total or (not batch and received < total):
            raise ApiError("공공데이터포털의 전체 건수와 페이지 결과가 일치하지 않습니다.")
        # 네트워크 캐시 등이 같은 페이지를 반복해도 완전한 목록으로 처리하지 않는다.
        signature = hashlib.sha256(json.dumps(batch, sort_keys=True).encode()).digest()
        if batch and signature in page_ids:
            raise ApiError("공공데이터포털에서 같은 결과 페이지를 반복했습니다.")
        page_ids.add(signature)
        yield batch
        if received == total:
            return
    raise ApiError("공공데이터포털의 최대 조회 페이지 수를 초과했습니다.")


def load_api(now: datetime, *, recheck_ids: Iterable[str] = (),
             transport: Transport = _download) -> list[Notice]:
    """최근 7일 등록분과 모집 중인 지원사업을 읽고, 감시 중인 공고를 재조회한다."""
    key = os.environ.get("NARA_API_KEY", "").strip()
    if not key:
        raise ApiError("실데이터 조회에는 환경변수 NARA_API_KEY가 필요합니다.")
    if now.utcoffset() is None:
        raise ApiError("조회 기준 시각에는 시간대가 필요합니다.")
    now = now.astimezone(KST)
    recent = {
        "inqryDiv": "1",
        "inqryBgnDt": (now - timedelta(days=6)).strftime("%Y%m%d0000"),
        "inqryEndDt": now.strftime("%Y%m%d%H%M"),
    }

    def fetch(endpoint: str, params: dict) -> bytes:
        # 포털에서 복사한 인코딩 키와 디코딩 키 모두 한 번만 인코딩한다.
        url = endpoint + "?" + urlencode(params | {"serviceKey": unquote(key)})
        try:
            return transport(url)
        except HTTPError as exc:
            raise ApiError(f"공공데이터포털 요청이 실패했습니다 (HTTP {exc.code}).") from None
        except (OSError, HTTPException):
            raise ApiError("공공데이터포털에 연결하지 못했습니다. 네트워크를 확인하세요.") from None

    def normalized_pages(kind: str, endpoint: str, query: dict) -> Iterator[list[Notice]]:
        for rows in _pages(kind, endpoint, query, fetch):
            try:
                yield [normalize(row, kind) for row in rows]
            except (ValueError, TypeError, KeyError):
                raise ApiError("공공데이터포털 공고의 필수 항목을 읽을 수 없습니다.") from None

    def fetch_rows(operation: str, params: dict) -> list[dict]:
        return [row for rows in _pages("bid", BID_BASE + operation, params, fetch) for row in rows]

    notices = []
    for kind, endpoints in _LISTS.items():
        for endpoint in endpoints:
            for batch in normalized_pages(kind, endpoint, recent):
                notices.extend(batch)

    status_filter = "cond[rcrt_prgs_yn::EQ]"
    for batch in normalized_pages("support", _SUPPORT, {status_filter: "Y"}):
        notices.extend(batch)

    # 목록에서 벗어난 공고도 기존 마감시각을 기준으로 재확인한다.
    missing = set(recheck_ids) - {item.id for item in notices}
    for identifier in sorted(missing):
        kind, _, number = identifier.partition(":")
        if kind not in _LISTS or not number:
            continue
        id_field = "bidNtceNo" if kind == "bid" else "bfSpecRgstNo"
        query = {"inqryDiv": "2", id_field: number}
        for endpoint in _LISTS[kind]:
            matches = [
                item for batch in normalized_pages(kind, endpoint, query)
                for item in batch if item.id == identifier
            ]
            if matches:
                notices.extend(matches)
                break

    # K-Startup은 번호 검색을 제공하지 않아 모집마감 응답에서 이전 번호를 대조한다.
    closed_ids = {identifier for identifier in missing if identifier.startswith("support:")}
    if closed_ids:
        for batch in normalized_pages("support", _SUPPORT, {status_filter: "N"}):
            matches = [item for item in batch if item.id in closed_ids]
            notices.extend(matches)
            closed_ids.difference_update(item.id for item in matches)
            if not closed_ids:
                break
    return enrich_bids(latest_revisions(notices), fetch_rows=fetch_rows, recent=recent,
                       recheck_ids={item for item in missing if item.startswith("bid:")})
