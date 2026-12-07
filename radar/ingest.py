"""나라장터·K-Startup 응답을 출처 필드와 함께 정규화한다."""
from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
import json
import re
from xml.etree import ElementTree as ET

from .models import KINDS, KST, Notice


# Keys within each tuple are in precedence order.
_FIELDS = {
    "bid": {
        "id": ("bidNtceNo",), "title": ("bidNtceNm",),
        "agency": ("dminsttNm", "ntceInsttNm"), "deadline": ("bidClseDt",),
        "budget": ("asignBdgtAmt", "bdgtAmt", "presmptPrce"), "project_type": ("srvceDivNm", "bsnsDivNm"),
        "revision": ("bidNtceOrd",), "url": ("bidNtceDtlUrl", "bidNtceUrl"),
    },
    "prespec": {
        "id": ("bfSpecRgstNo",), "title": ("prdctClsfcNoNm",),
        "agency": ("orderInsttNm", "rlDminsttNm"), "deadline": ("opninRgstClseDt",),
        "budget": ("asignBdgtAmt",), "project_type": ("bsnsDivNm",),
        "revision": ("chgDt", "rgstDt"), "url": ("bfSpecDtlUrl", "specDocFileUrl1"),
    },
    "support": {
        "id": ("pbanc_sn",), "title": ("biz_pbanc_nm",),
        "agency": ("pbanc_ntrp_nm", "pbanc_ntrp_nm_kr"), "deadline": ("pbanc_rcpt_end_dt",),
        "budget": (), "project_type": ("supt_biz_clsfc",),
        "revision": ("mdfcn_dt",), "url": ("detl_pg_url", "biz_gdnc_url"),
    },
}


def _value(row: dict, *fields: str) -> str:
    for field in fields:
        raw = row.get(field)
        if isinstance(raw, (str, int, float)) and not isinstance(raw, bool):
            text = str(raw).strip()
            if text and text != "-":
                return text
    return ""


def _unique(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(v for v in values if v))


def parse_deadline(value: str) -> datetime | None:
    """A date without a time includes the closing day in Korea."""
    value = value.strip()
    try:
        if re.fullmatch(r"\d{4}([-./]?)\d{2}\1\d{2}", value):
            day = date.fromisoformat(re.sub(r"(\d{4})[-./]?(\d{2})[-./]?(\d{2})", r"\1-\2-\3", value))
            return datetime.combine(day, time(23, 59, 59), KST)
        if re.fullmatch(r"\d{12}|\d{14}", value):
            fmt = "%Y%m%d%H%M" if len(value) == 12 else "%Y%m%d%H%M%S"
            return datetime.strptime(value, fmt).replace(tzinfo=KST)
        value = re.sub(r"^(\d{4})[./](\d{2})[./](\d{2})", r"\1-\2-\3", value)
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return stamp.astimezone(KST) if stamp.tzinfo else stamp.replace(tzinfo=KST)
    except ValueError:
        return None


_NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_UNITS = {"조": 10**12, "억": 10**8, "천만": 10**7, "백만": 10**6, "만": 10**4,
          "천": 10**3, "백": 100, "": 1}
_MONEY_TOKEN = re.compile(rf"({_NUMBER})\s*(천만|백만|[조억만천백])?")


def parse_budget(value: str) -> int | None:
    """Parse a single disclosed KRW amount. Keep ranges and placeholders unknown."""
    value = value.strip().removesuffix("원").strip()
    if not value:
        return None
    amount = Decimal(0)
    last_unit = float("inf")
    while value:
        token = _MONEY_TOKEN.match(value)
        if not token:
            return None
        unit = _UNITS[token[2] or ""]
        if unit >= last_unit:
            return None
        amount += Decimal(token[1].replace(",", "")) * unit
        last_unit = unit
        value = value[token.end():].lstrip()
    return int(amount) if amount == amount.to_integral_value() else None


def _status(value: str) -> str:
    if "취소" in value or "철회" in value:
        return "cancelled"
    if value == "N" or any(word in value for word in ("마감", "종료", "폐찰")):
        return "closed"
    if value == "Y" or any(word in value for word in ("공고", "접수중", "등록", "모집중", "게시")):
        return "open"
    return "unknown"


# Only explicit labels are machine-enforced. General descriptions and alternative
# eligibility paths remain available as source text for the human reviewer.
def _clause(text: str, label: str) -> str:
    found = re.search(rf"(?:{label})\s*[:：]\s*([^.;。\n()\[\]]+)", text)
    return found[1].strip() if found else ""


def _names(value: str) -> tuple[str, ...]:
    return _unique(item.strip() for item in re.split(r"[,;·|]", value))


# A short named credential can be compared directly with a profile. Preserve
# descriptive conditions (years of operation, revenue, exceptions) for review.
_CREDENTIAL = re.compile(
    r"(?:[가-힣A-Za-z0-9-]+ ){0,2}[가-힣A-Za-z0-9-]*(?:업자|기업|확인서|등록증|자격증|인증서?|면허|"
    r"기사|기술사|업|기관|사업체|법인|조합|창업자|기술자|기능사)|[A-Z][A-Z0-9 -]{1,18}"
)


_REGION_PART = re.compile(
    r"(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남|경북|경남|제주|수도권|"
    r"[가-힣]{1,9}[시도군구읍면동])"
)


def parse_regions(value: str) -> tuple[str, ...]:
    # A mixture of known locations and an unparsed alternative does not
    # justify rejecting bidders in the unparsed location.
    names = _unique(p.strip() for p in re.split(r"[,;/·|]|\s+또는\s+", value))
    if all(all(_REGION_PART.fullmatch(part) for part in name.split()) for name in names):
        return names
    return ()


def _requirements(prose, region_field, industry, delivery):
    regions = parse_regions(region_field)
    qualifications = [industry] if industry and not re.search(r"[,;/|]|또는|혹은", industry) else []
    staff = {}
    days = int(delivery) if delivery.isascii() and delivery.isdecimal() and int(delivery) > 0 else None
    evidence = [region_field, industry, delivery]
    for text in prose:
        names = _clause(text, r"참가\s*자격|신청\s*자격|필수\s*자격")
        required = _names(names)
        if (required and all(_CREDENTIAL.fullmatch(name) for name in required)
                and not re.search(r"또는|혹은|택[일1]|[ /]중[ /]|해당|참조|기준|다음", names)):
            qualifications.extend(required)
            evidence.append(text)
        roles = _clause(text, r"필수\s*인력|투입\s*인력")
        if roles and not re.search(r"또는|택[일1]", roles):
            for role in _names(roles):
                match = re.fullmatch(r"([\w가-힣/ -]+?)\s+(\d+)\s*명(?:\s*이상)?", role)
                if match:
                    staff[match[1]] = max(staff.get(match[1], 0), int(match[2]))
                    evidence.append(text)
        duration = re.search(r"(?:수행|사업)\s*기간\s*[:：]\s*(\d+)\s*일", text)
        if days is None and duration and int(duration[1]) > 0:
            days = int(duration[1])
            evidence.append(text)
        if not region_field and not regions:
            region = _clause(text, r"지역\s*제한|참가\s*가능\s*지역")
            if not region:
                match = re.search(r"[\[(]([^()\[\]]+?)\s+지역\s*제한[)\]]", text)
                region = match[1] if match else ""
            if region:
                regions = parse_regions(region)
                evidence.append(text)
    return regions, _unique(qualifications), staff, days, _unique(evidence)


def normalize(row: dict, kind: str) -> Notice:
    source = {k: _value(row, *fields) for k, fields in _FIELDS[kind].items()}
    if not source["id"] or not source["title"]:
        raise ValueError(f"{kind} 공고 식별자 또는 제목이 누락되었습니다.")
    prose = _unique((source["title"], *(_value(row, key) for key in
                    ("pbanc_ctnt", "aply_trgt_ctnt", "bidNtceDtlCn", "ntceSpecCn"))))
    industry = _value(row, "indstrytyNm")
    regions, qualifications, staff, days, eligibility = _requirements(
        prose, _value(row, "prtcptPsblRgnNm", "supt_regin"), industry,
        _value(row, "dlvrDaynum"),
    )
    method = _value(row, "cntrctCnclsMthdNm")
    price_method = _value(row, "prearngPrceDcsnMthdNm")
    state = _value(row, "ntceKindNm", "rcrt_prgs_yn")
    amount, budget_quote = None, ""
    # A zero/blank assigned budget on G2B often accompanies a usable estimated
    # price. Prefer the first disclosed positive amount in source order.
    for key in _FIELDS[kind]["budget"]:
        raw_amount = _value(row, key)
        parsed = parse_budget(raw_amount)
        if parsed is not None and parsed > 0:
            amount, budget_quote = parsed, raw_amount
            break
    if kind == "support":
        for field in prose:
            match = re.search(r"(?:기업당\s*지원금|지원\s*금액|지원\s*한도)\s*[:：]\s*([\d.,조억만천백원 \t]+?원)[ \t]*(?:이내[ \t]*)?(?=[.;。\n)\]]|$)", field)
            if match and (amount := parse_budget(match[1])) is not None:
                budget_quote = field
                break
    evidence = {
        "budget": _unique([budget_quote]), "deadline": _unique([source["deadline"]]),
        "fit": _unique([source["project_type"], source["agency"]]), "qualification": eligibility,
        "competition": _unique([method, price_method]),
    }
    if industry:
        evidence["industry"] = (industry,)
    texts = _unique((*prose, *(v for fields in evidence.values() for v in fields), state,
                     _value(row, "aply_trgt"), _value(row, "aply_excl_trgt_ctnt")))
    url = source["url"]
    if url.startswith("www."):
        url = "https://" + url
    return Notice(
        id=f"{kind}:{source['id']}", kind=kind, title=source["title"], agency=source["agency"],
        deadline=parse_deadline(source["deadline"]), budget=amount, status=_status(state),
        regions=regions, qualifications=qualifications, staff=staff, duration_days=days,
        method=method, price_method=price_method, texts=texts, url=url, revision=source["revision"],
        project_type=source["project_type"], evidence=evidence,
    )


def _rows(body: dict) -> list:
    items = body.get("items")
    if items in (None, ""):
        return []
    if isinstance(items, dict):
        items = items.get("item", [])
    return [items] if isinstance(items, dict) else items


def _xml_object(node: ET.Element):
    if not len(node):
        return node.text or ""
    fields = {}
    for child in node:
        key = child.get("name") or child.tag.rsplit("}", 1)[-1]
        value = _xml_object(child)
        if key == "item":
            fields.setdefault(key, []).append(value)
        else:
            fields[key] = value
    return fields


def parse_rows(payload: bytes, kind: str) -> tuple[list[dict], int | None]:
    """Return physical rows and filtered total for the requesting adapter."""
    if kind not in KINDS:
        raise ValueError(f"지원하지 않는 공고 유형입니다: {kind}")
    try:
        if payload.lstrip().removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"<"):
            root = ET.fromstring(payload)
            raw = {root.tag.rsplit("}", 1)[-1]: _xml_object(root)}
            if "results" in raw:  # ODCLOUD XML mirrors the JSON data array
                raw = raw["results"]
                if isinstance(raw.get("data"), dict):
                    raw["data"] = raw["data"].get("item", [])
                elif raw.get("data") == "":
                    raw["data"] = []
        else:
            raw = json.loads(payload)
        if not isinstance(raw, dict):
            raise ValueError("공공데이터 API 응답이 객체 형식이 아닙니다.")
        if "data" in raw and kind == "support":
            rows, total = raw["data"], raw.get("matchCount", raw.get("totalCount"))
        else:
            response = raw.get("response")
            if not isinstance(response, dict):
                raise ValueError("공공데이터 API 오류 또는 알 수 없는 응답 구조입니다.")
            header = response.get("header", {})
            code = str(header.get("resultCode", ""))
            if code in {"03", "3"}:  # NODATA_ERROR
                return [], 0
            if code not in {"0", "00", "000"}:
                # Provider messages occasionally echo the full request URL.
                raise ValueError("공공데이터 API 결과 코드가 성공이 아닙니다.")
            body = response.get("body")
            if not isinstance(body, dict):
                raise ValueError("공공데이터 API 응답에 본문이 없습니다.")
            rows, total = _rows(body), body.get("totalCount")
            if "items" not in body and str(total) != "0":
                raise ValueError("공공데이터 API 응답에 공고 목록이 없습니다.")
        if not isinstance(rows, list) or not all(isinstance(item, dict) for item in rows):
            raise ValueError("공고 목록 형식을 확인하세요.")
        if total not in (None, "") and not str(total).isascii():
            raise ValueError("공고 건수가 유효하지 않습니다.")
        if total not in (None, "") and not str(total).isdecimal():
            raise ValueError("공고 건수가 유효하지 않습니다.")
        count = None if total in (None, "") else int(total)
        return rows, count
    except (ET.ParseError, json.JSONDecodeError, UnicodeError, TypeError, AttributeError) as exc:
        raise ValueError("공공데이터 XML/JSON 응답을 읽을 수 없습니다.") from exc


def parse_page(payload: bytes, kind: str) -> tuple[list[Notice], int | None]:
    rows, total = parse_rows(payload, kind)
    return [normalize(row, kind) for row in rows], total


def parse_response(payload: bytes, kind: str) -> list[Notice]:
    return parse_page(payload, kind)[0]


def latest_revisions(notices: Iterable[Notice]) -> list[Notice]:
    latest = {}
    for notice in notices:
        old = latest.get(notice.id)
        if old is not None:
            revisions = [old.revision, notice.revision]
            if all(rev.isdecimal() for rev in revisions):
                previous, current = map(int, revisions)
            else:
                previous, current = revisions
            if previous > current:
                continue
        latest[notice.id] = notice
    return list(latest.values())


def load_fixtures(path: Path) -> list[Notice]:
    """Read bid*, prespec*, support* XML/JSON pages in deterministic filename order."""
    path = Path(path)
    if not path.is_dir():
        raise ValueError(f"픽스처 폴더를 찾을 수 없습니다: {path}")
    rows, files = [], 0
    for filename in sorted(path.iterdir()):
        if filename.suffix.lower() not in {".xml", ".json"}:
            continue
        kind = re.split(r"[-_.]", filename.stem, maxsplit=1)[0]
        if kind not in KINDS:
            continue
        try:
            rows.extend(parse_response(filename.read_bytes(), kind))
        except ValueError as exc:
            raise ValueError(f"{filename.name}: {exc}") from exc
        files += 1
    if not files:
        raise ValueError(f"공고 XML/JSON 픽스처가 없습니다: {path}")
    return latest_revisions(rows)
