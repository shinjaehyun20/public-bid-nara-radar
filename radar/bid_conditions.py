"""나라장터 참가가능지역·면허제한 상세행을 공고번호와 차수로 결합한다."""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import replace
import re

from .ingest import parse_regions
from .models import Notice


REGION_OPERATION = "getBidPblancListInfoPrtcptPsblRgn02"
LICENSE_OPERATION = "getBidPblancListInfoLicenseLimit02"


def _field(row: dict, name: str) -> str:
    value = row.get(name)
    if value is None or str(value).strip() in {"", "-"}:
        return ""
    return str(value).strip()


def _revision(value: str) -> str:
    return value.zfill(3) if re.fullmatch(r"[0-9]{1,3}", value) else ""


def _unique(values):
    return tuple(dict.fromkeys(value for value in values if value))


def _single_license(label: str) -> str:
    # A code suffix describes the same license. Parenthesized business fields
    # such as 소프트웨어사업자(컴퓨터관련서비스사업) are part of the license name.
    name = re.sub(r"\s*[\[(](?:업종코드\s*[:：]?\s*)?[0-9]{4}[\])]$", "", label).strip()
    if re.search(r"또는|혹은|택[일1]|겸유|(?:^|\s)(?:및|중|OR|AND)(?:\s|$)", name, re.I):
        return ""
    if not re.fullmatch(r"[가-힣A-Za-z0-9 -]+(?:\([가-힣A-Za-z0-9 -]+\))?", name):
        return ""
    if any(word in name for word in ("참조", "확인", "따름", "제한없", "제한 없")):
        return ""
    return name


def _with_conditions(notice: Notice, region_rows, license_rows) -> Notice:
    region_values = _unique(_field(row, "prtcptPsblRgnNm") for row in region_rows)
    regions = parse_regions(", ".join(region_values)) if region_values else notice.regions
    licenses = _unique(_field(row, "lcnsLmtNm") for row in license_rows)
    permitted = _unique(_field(row, "permsnIndstrytyList") for row in license_rows)
    quotes = (*region_values, *licenses, *permitted)
    if not quotes:
        return notice

    evidence = dict(notice.evidence)
    evidence["qualification"] = _unique((*evidence.get("qualification", ()), *quotes))
    # A basic listing can name just one business category even when the
    # detailed license rows allow alternatives to it.
    industry = notice.evidence.get("industry", ()) if licenses or permitted else ()
    qualifications = tuple(q for q in notice.qualifications if q not in industry)
    individual = _single_license(licenses[0]) if len(licenses) == 1 and not permitted else ""
    if individual:
        qualifications = _unique((*qualifications, individual))
        evidence["license_single"] = licenses
    elif licenses or permitted:
        # Multiple group/sequence rows or permitted substitutes can be different
        # paths to qualification. Keep the original strings for human review.
        evidence["license_review"] = _unique((*licenses, *permitted))

    return replace(notice, regions=regions, qualifications=qualifications,
                   evidence=evidence, texts=_unique((*notice.texts, *quotes)))


def enrich_bids(notices: Iterable[Notice], *, fetch_rows: Callable[[str, dict], list[dict]],
                recent: dict, recheck_ids: Iterable[str]) -> list[Notice]:
    """두 상세 API를 차수별로 일괄 조회하고 최근 목록 밖의 공고만 개별 조회한다."""
    notices = list(notices)
    old_ids = set(recheck_ids)
    # The portal requires the revision for both lookup modes. All recent
    # notices of the same revision share one request per operation.
    groups = defaultdict(set)
    for notice in notices:
        revision = _revision(notice.revision)
        if notice.kind == "bid" and revision:
            number = notice.id.partition(":")[2]
            target = number if notice.id in old_ids else ""
            groups[revision, target].add((number, revision))

    by_region, by_license = defaultdict(list), defaultdict(list)
    for (revision, target), expected_keys in sorted(groups.items()):
        query = {"inqryDiv": "2", "bidNtceNo": target} if target else dict(recent)
        query["bidNtceOrd"] = revision
        for operation, lookup in ((REGION_OPERATION, by_region), (LICENSE_OPERATION, by_license)):
            for row in fetch_rows(operation, query):
                key = _field(row, "bidNtceNo"), _revision(_field(row, "bidNtceOrd"))
                if key in expected_keys:
                    lookup[key].append(row)
    result = []
    for notice in notices:
        if notice.kind == "bid":
            key = notice.id.partition(":")[2], _revision(notice.revision)
            notice = _with_conditions(notice, by_region[key], by_license[key])
        result.append(notice)
    return result
