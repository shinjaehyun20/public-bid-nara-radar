"""수집 원문의 정규화 결과와 회사 프로필."""

from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
KINDS = ("bid", "prespec", "support")


@dataclass(frozen=True)
class Notice:
    id: str
    kind: str
    title: str
    agency: str
    deadline: datetime | None
    budget: int | None
    status: str = "open"
    regions: tuple[str, ...] = ()
    qualifications: tuple[str, ...] = ()
    staff: dict[str, int] = field(default_factory=dict)
    duration_days: int | None = None
    method: str = ""
    price_method: str = ""
    texts: tuple[str, ...] = ()
    url: str = ""
    revision: str = ""
    project_type: str = ""
    evidence: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class Profile:
    name: str
    tags: tuple[str, ...]
    budget_min: int
    budget_max: int
    regions: tuple[str, ...]
    max_duration_days: int | None
    staff: dict[str, int]
    qualifications: tuple[str, ...]
    preferred_kinds: tuple[str, ...]
    preferred_agencies: tuple[str, ...]
    preferred_project_types: tuple[str, ...] = ()
