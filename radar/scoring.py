"""공고 원문과 회사 프로필을 비교하는 설명 가능한 규칙 기반 평가."""
from __future__ import annotations

from datetime import datetime
import re
from unicodedata import normalize

from .models import KST, Notice, Profile

KINDS = {"bid": "입찰공고", "prespec": "사전규격", "support": "지원사업"}
REGION_ALIASES = {
    "서울특별시": "서울", "서울시": "서울", "부산광역시": "부산", "대구광역시": "대구",
    "인천광역시": "인천", "광주광역시": "광주", "대전광역시": "대전",
    "울산광역시": "울산", "세종특별자치시": "세종", "경기도": "경기",
    "강원도": "강원", "강원특별자치도": "강원", "충청북도": "충북",
    "충청남도": "충남", "전라북도": "전북", "전북특별자치도": "전북",
    "전라남도": "전남", "경상북도": "경북", "경상남도": "경남",
    "제주도": "제주", "제주특별자치도": "제주",
}


def _fold(text: str) -> str:
    return " ".join(normalize("NFKC", text).casefold().split())


def _contains(text: str, term: str) -> bool:
    """Match a tag phrase; PM does not match PMO, but PMO를 matches PMO."""
    term = _fold(term)
    if not term:
        return False
    pattern = r"\s*".join(re.escape(word) for word in term.split())
    if re.match("[a-z0-9]", term[0]):
        pattern = r"(?<![a-z0-9])" + pattern
    if re.match("[a-z0-9]", term[-1]):
        pattern += r"(?![a-z0-9])"
    return re.search(pattern, _fold(text)) is not None


def _passages(fields) -> list[str]:
    passages = (part.strip() for field in fields for part in re.split(r"(?<=[.!?。])\s+|\n+", field))
    return list(dict.fromkeys(p for p in passages if p))


def _quotes(passages, terms) -> list[str]:
    # Keep exact passages. Select one per matching term, preserving profile order.
    matches = (next((p for p in passages if _contains(p, term)), None) for term in terms)
    return list(dict.fromkeys(p for p in matches if p))


def _component_quotes(notice, key, passages, terms):
    fields = notice.evidence.get(key) if key != "keywords" else None
    if fields:
        # Field provenance disambiguates compact dates, Korean currency units,
        # and identical amounts/dates repeated in unrelated source fields.
        specific = _passages(fields)
        quotes = _quotes(specific, terms) or specific
    else:
        quotes = _quotes(passages, terms)
    if key == "qualification":
        quotes = list(dict.fromkeys((*quotes, *notice.evidence.get("license_review", ()))))
    return quotes


def _budget(notice: Notice, profile: Profile):
    amount = notice.budget
    if amount is None:
        return .4, "예산 미공개 · 원문 확인"
    label = f"{amount:,}원"
    if amount < profile.budget_min:
        return .65 * amount / profile.budget_min, f"{label} · 선호 예산 하한 미달"
    if amount > profile.budget_max:
        return .75 * profile.budget_max / amount, f"{label} · 선호 예산 상한 초과"
    return 1, f"{label} · 선호 예산 범위 내"


def _deadline(notice: Notice, now: datetime):
    if notice.deadline is None:
        return .4, "마감 일시 미확인", None
    if notice.deadline.utcoffset() is None:
        raise ValueError("공고 마감 일시에는 시간대가 필요합니다.")
    due = notice.deadline.astimezone(KST)
    days = (due.date() - now.astimezone(KST).date()).days
    if now >= due:
        return 0, "접수 마감 시각 경과", days
    for threshold, factor in ((14, 1), (7, .85), (3, .6), (1, .3)):
        if days >= threshold:
            return factor, f"마감까지 {days}일", days
    return .1, f"오늘 {due:%H:%M} 마감", days


def _fit(notice: Notice, profile: Profile):
    scores, type_scores, labels = [], [], []
    if profile.preferred_kinds:
        matched = notice.kind in profile.preferred_kinds
        type_scores.append(float(matched))
        labels.append("선호 공고 유형" if matched else "선호 유형과 다름")
    if profile.preferred_project_types:
        if notice.project_type:
            matched = any(_contains(notice.project_type, term) for term in profile.preferred_project_types)
            type_scores.append(float(matched))
            labels.append("선호 사업 유형" if matched else "선호 사업 유형과 다름")
        else:
            type_scores.append(.5)
            labels.append("사업 유형 미확인")
    if type_scores:
        scores.append(sum(type_scores) / len(type_scores))
    if profile.preferred_agencies:
        if notice.agency:
            matched = any(_contains(notice.agency, term) for term in profile.preferred_agencies)
            scores.append(float(matched))
            labels.append("선호 발주처" if matched else "선호 발주처와 다름")
        else:
            scores.append(.5)
            labels.append("발주처 미확인")
    if not scores:
        return .5, "선호 유형·발주처 미설정"
    return sum(scores) / len(scores), " · ".join(labels)


def _region_paths(names) -> set[tuple]:
    paths = set()
    for name in names:
        if name.strip() == "수도권":
            paths.update({("서울",), ("경기",), ("인천",)})
        else:
            parts = name.split()
            if parts:
                paths.add((REGION_ALIASES.get(parts[0], parts[0]), *parts[1:]))
    return paths


def _region_overlap(company, notice) -> bool:
    unrestricted = {"전국", "지역제한없음", "제한없음", "무관"}
    if not company or not notice or any("".join(s.split()) in unrestricted for s in (*company, *notice)):
        return True
    # A company available in 경기도 covers 경기도 수원시; unrelated cities stay distinct.
    for a in _region_paths(company):
        for b in _region_paths(notice):
            length = min(len(a), len(b))
            if a[:length] == b[:length]:
                return True
    return False


_LICENSE_WITH_CODE = re.compile(r"(.+?)\s*[\[(](?:업종코드\s*:?\s*)?([0-9]{4})[\])]")


def _owned_qualifications(notice: Notice, profile: Profile) -> set[str]:
    owned = {_fold(q) for q in profile.qualifications}
    annotated = [match for label in owned if (match := _LICENSE_WITH_CODE.fullmatch(label))]
    codes = owned | {match.group(2) for match in annotated}
    names = {match.group(1).strip() for match in annotated}
    # Apply code aliases only to a license the source identifies as compulsory.
    for raw in notice.evidence.get("license_single", ()):
        label = _fold(raw)
        rule = _LICENSE_WITH_CODE.fullmatch(label)
        if rule and rule.group(2) in codes:
            owned.add(rule.group(1).strip())
        elif label in names:
            owned.add(label)
    return owned


def _eligibility(notice: Notice, profile: Profile):
    problems = []
    owned = _owned_qualifications(notice, profile)
    missing = [q for q in notice.qualifications if _fold(q) not in owned]
    if missing:
        problems.append("자격 미달 · " + ", ".join(missing))
    staff = {_fold(role): count for role, count in profile.staff.items()}
    for role, required in notice.staff.items():
        count = staff.get(_fold(role), 0)
        if count < required:
            problems.append(f"인력 미달 · {role} {required}명 필요, {count}명 보유")
    if notice.duration_days is not None and profile.max_duration_days is not None:
        if notice.duration_days > profile.max_duration_days:
            problems.append(f"수행 가능 기간 초과 · {notice.duration_days}일 필요, 최대 {profile.max_duration_days}일")
    if not _region_overlap(profile.regions, notice.regions):
        problems.append("지역 제한 · " + ", ".join(notice.regions))
    if problems:
        return 0, " / ".join(problems), problems
    if notice.evidence.get("license_review"):
        return .5, "면허 조합·허용업종 원문 확인", []
    if notice.qualifications or notice.staff:
        return 1, "공고에서 식별한 자격·인력 요건 충족", []
    return .5, "별도 자격·인력 요건 미확인 · 공고 상세 확인", []


def _competition(notice: Notice):
    kind = KINDS[notice.kind]
    if notice.kind == "bid":
        factor = .5
    elif notice.kind == "prespec":
        factor = .55
    else:
        factor = .45
    basis = [kind]
    method = notice.method
    if any(word in method for word in ("수의", "지명")):
        factor += .35
    elif "제한" in method:
        factor += .15
    elif any(word in method for word in ("일반", "공개")):
        factor -= .2
    if method:
        basis.append(method)
    if "복수" in notice.price_method:
        factor -= .1
    elif "단일" in notice.price_method:
        factor += .05
    if notice.price_method:
        basis.append(notice.price_method)
    level = "높음" if factor < .4 else "낮음" if factor >= .7 else "보통"
    return factor, f"경쟁 강도 {level} 추정 · {' / '.join(basis)}"


def score(notice: Notice, profile: Profile, weights: dict, now: datetime) -> dict:
    """Evaluate at one injected instant. Unknown information never implies ineligibility."""
    if now.utcoffset() is None:
        raise ValueError("기준 시각에는 시간대가 필요합니다.")
    passages = _passages((*notice.texts, notice.title, notice.agency, notice.project_type,
                          notice.method, notice.price_method))
    budget, budget_reason = _budget(notice, profile)
    deadline, deadline_reason, days = _deadline(notice, now)
    fit, fit_reason = _fit(notice, profile)
    unique_tags = {}
    for tag in profile.tags:
        unique_tags.setdefault(_fold(tag).replace(" ", ""), tag)
    matched = [tag for tag in unique_tags.values() if any(_contains(p, tag) for p in passages)]
    keyword_score = min(len(matched) / min(3, len(unique_tags)), 1) if unique_tags else 0
    keyword_reason = "일치 태그 · " + ", ".join(matched) if matched else "수행이력 일치 태그 없음"
    eligibility, eligibility_reason, exclusions = _eligibility(notice, profile)
    competition, competition_reason = _competition(notice)
    if notice.status in ("closed", "cancelled"):
        exclusions.append("공고 취소" if notice.status == "cancelled" else "접수 마감")
    elif notice.deadline is not None and now >= notice.deadline:
        exclusions.append("접수 마감 시각 경과")

    budget_terms = []
    if notice.budget is not None:
        budget_terms = [f"{notice.budget:,}", str(notice.budget)]
    date_terms = []
    if notice.deadline is not None:
        due = notice.deadline.astimezone(KST)
        date_terms = [due.strftime(fmt) for fmt in ("%Y%m%d%H%M%S", "%Y%m%d%H%M", "%Y-%m-%d",
                                                   "%Y%m%d", "%Y.%m.%d", "%Y/%m/%d")]
    requirements = [*notice.qualifications, *notice.staff, *notice.regions]
    if notice.duration_days is not None:
        requirements.append(f"{notice.duration_days}일")
    factors = {
        "budget": (budget, budget_reason, budget_terms),
        "deadline": (deadline, deadline_reason, date_terms),
        "fit": (fit, fit_reason, [notice.project_type, notice.agency]),
        "keywords": (keyword_score, keyword_reason, matched),
        "qualification": (eligibility, eligibility_reason, requirements),
        "competition": (competition, competition_reason, [notice.method, notice.price_method]),
    }
    components = {
        key: {"points": round(factor * weights[key], 2), "weight": weights[key],
              "reason": reason, "quotes": _component_quotes(notice, key, passages, terms)}
        for key, (factor, reason, terms) in factors.items()
    }
    if exclusions:
        summary = "검토 제외 · " + " / ".join(exclusions)
    else:
        if matched:
            tags = "·".join(matched[:3])
            highlight = (f"{tags} 이력을 활용할 수 있고 예산도 선호 범위에 듭니다."
                         if budget == 1 else f"{tags} 이력을 활용할 수 있습니다.")
        elif fit == 1 and notice.agency:
            highlight = f"{notice.agency}의 공고가 설정한 선호 조건에 맞습니다."
        elif budget == 1:
            highlight = "예산이 선호 범위에 들어 수행 범위를 검토할 만합니다."
        else:
            highlight = "공고 원문에서 참여 조건과 수행 범위를 먼저 확인하세요."
        summary = f"{highlight} {deadline_reason}"
    return {
        "id": notice.id, "kind": notice.kind, "title": notice.title, "agency": notice.agency,
        "deadline": notice.deadline.isoformat() if notice.deadline else None,
        "budget": notice.budget, "status": notice.status, "regions": list(notice.regions),
        "project_type": notice.project_type, "source_texts": list(notice.texts),
        "url": notice.url, "revision": notice.revision, "method": notice.method,
        "price_method": notice.price_method, "qualifications": list(notice.qualifications),
        "staff": dict(notice.staff), "duration_days": notice.duration_days,
        "score": round(sum(c["points"] for c in components.values()), 2),
        "components": components, "reasons": exclusions, "keywords": matched,
        "summary": summary, "days_left": days,
    }
