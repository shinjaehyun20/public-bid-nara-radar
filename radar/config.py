"""배포본 기본 파일 찾기 및 YAML 입력 검증."""

import math
from pathlib import Path

import yaml

from .models import KINDS, Profile

COMPONENTS = ("budget", "deadline", "fit", "keywords", "qualification", "competition")


def example_path(name: str) -> Path:
    package = Path(__file__).resolve().parent
    bundled = package / "examples" / name
    if bundled.exists():
        return bundled
    root = package.parent
    return root / "tests" / name if name == "fixtures" else root / name


def _mapping(path: Path) -> dict:
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} 파일의 YAML 문법을 확인하세요.") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path} 파일에는 설정 항목과 값이 필요합니다.")
    return data


def _integer(value, key: str, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError(f"{key} 값은 {minimum} 이상의 정수여야 합니다.")
    return value


def _strings(value, key: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"{key} 값은 비어 있지 않은 문자열의 목록이어야 합니다.")
    return tuple(dict.fromkeys(item.strip() for item in value))


def load_profile(path: Path) -> Profile:
    data = _mapping(path)
    expected = set(Profile.__dataclass_fields__)
    unknown = set(data) - expected
    if unknown:
        raise ValueError(f"지원하지 않는 프로필 항목 {', '.join(map(str, unknown))}")
    required = {"name", "budget_min", "budget_max"}
    if missing := required - set(data):
        raise ValueError(f"프로필 필수 항목 누락 {', '.join(sorted(missing))}")
    if not isinstance(data["name"], str) or not data["name"].strip():
        raise ValueError("프로필 name에 회사 이름을 입력하세요.")
    name = data["name"].strip()
    low = _integer(data["budget_min"], "budget_min", 0)
    high = _integer(data["budget_max"], "budget_max", low)
    duration = data.get("max_duration_days")
    if duration is not None:
        duration = _integer(duration, "max_duration_days", 1)
    staff = data.get("staff", {})
    if not isinstance(staff, dict) or any(
        not isinstance(role, str) or not role.strip() for role in staff
    ):
        raise ValueError("staff에는 직무별 인원수를 입력하세요.")
    staff = {role.strip(): _integer(count, role, 0) for role, count in staff.items()}
    lists = {
        key: _strings(data.get(key, []), key)
        for key in ("tags", "regions", "qualifications", "preferred_kinds", "preferred_agencies", "preferred_project_types")
    }
    if set(lists["preferred_kinds"]) - set(KINDS):
        raise ValueError("preferred_kinds 값은 bid, prespec, support 중에서 선택하세요.")
    return Profile(name=name, budget_min=low, budget_max=high, max_duration_days=duration,
                   staff=staff, **lists)


def load_settings(path: Path) -> dict:
    data = _mapping(path)
    if set(data) != {"weights", "top_n", "watch_days"}:
        raise ValueError("설정에는 weights, top_n, watch_days 항목이 필요합니다.")
    weights = data["weights"]
    if not isinstance(weights, dict) or set(weights) != set(COMPONENTS):
        raise ValueError(f"weights에 여섯 항목을 입력하세요 ({', '.join(COMPONENTS)}).")
    if any(type(w) not in (float, int) or not 0 <= w <= 100 for w in weights.values()):
        raise ValueError("가중치는 0~100 사이의 숫자여야 합니다.")
    if not math.isclose(sum(weights.values()), 100, rel_tol=0, abs_tol=1e-8):
        raise ValueError("가중치의 합계는 100이어야 합니다.")
    return {
        "weights": weights,
        "top_n": _integer(data["top_n"], "top_n", 1),
        "watch_days": _integer(data["watch_days"], "watch_days", 0),
    }
