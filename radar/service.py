"""하나의 평가 시각으로 모든 공고를 점수화하고 정렬한다."""

from datetime import datetime
from typing import Iterable

from .models import KST, Notice, Profile
from .scoring import score


def scan_report(notices: Iterable[Notice], profile: Profile, settings: dict,
                now: datetime, source: str = "fixtures") -> dict:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("평가 기준 시각에는 시간대가 필요합니다.")
    now = now.astimezone(KST)
    ranked, excluded = [], []
    seen = set()
    for notice in notices:
        if notice.id in seen:
            raise ValueError(f"같은 공고 식별자가 중복되었습니다 ({notice.id}).")
        seen.add(notice.id)
        row = score(notice, profile, settings["weights"], now)
        (excluded if row["reasons"] else ranked).append(row)

    # 동점은 먼저 마감하는 공고가 우선이며, 최종 순서는 안정 식별자로 결정한다.
    def priority(item: dict) -> tuple:
        deadline = item["deadline"]
        instant = datetime.fromisoformat(deadline).timestamp() if deadline else float("inf")
        return -item["score"], instant, item["id"]

    return {
        "schema_version": 1, "generated_at": now.isoformat(),
        "profile": profile.name, "source": source, "top_n": settings["top_n"],
        "ranked": sorted(ranked, key=priority), "excluded": sorted(excluded, key=priority),
    }
