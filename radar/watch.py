"""직전 스캔과 재조회 결과를 비교하는 일회성 감시 작업."""

import json
import os
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from .models import KST, Notice, Profile
from .reports import write_reports
from .service import scan_report


@contextmanager
def output_lock(out: Path):
    """같은 출력 위치의 scan과 watch를 직렬화한다. 프로세스 종료 시 자동 해제된다."""
    out.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        import msvcrt

        with (out / ".radar.lock").open("a+b") as lock:
            if lock.tell() == 0:
                lock.write(b"\0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fd = os.open(out, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


def _rows(report: dict) -> dict[str, dict]:
    rows = report["ranked"] + report["excluded"]
    indexed = {row["id"]: row for row in rows}
    if len(rows) != len(indexed):
        raise ValueError("공고 식별자가 중복되었습니다.")
    return indexed


def _timestamp(raw: str) -> datetime:
    value = datetime.fromisoformat(raw)
    if value.utcoffset() is None:
        raise ValueError("시간대가 누락되었습니다.")
    return value


def _baseline(path: Path, profile: Profile, source: str, now: datetime) -> tuple:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return now, {}
    try:
        report = json.loads(raw)
        if report["schema_version"] != 1:
            raise ValueError("지원하지 않는 리포트 버전입니다.")
        previous = _timestamp(report["generated_at"])
        rows = _rows(report)
        pending = {row["id"]: row for row in report.get("watch_pending", [])}
        rows = pending | rows
        for row in rows.values():
            if row["deadline"]:
                _timestamp(row["deadline"])
            if not isinstance(row["title"], str) or not isinstance(row["reasons"], list):
                raise ValueError("공고 형식이 올바르지 않습니다.")
            if row["status"] not in _STATUS:
                raise ValueError("공고 상태를 확인하세요.")
            for key in _COMPONENTS:
                component = row["components"][key]
                if not {"points", "weight", "reason", "quotes"}.issubset(component):
                    raise ValueError("평가 항목 형식을 확인하세요.")
        context = (report["profile"], report["source"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"기존 리포트 형식을 확인하세요 ({path}).") from exc
    if context != (profile.name, source):
        raise ValueError("기존 리포트와 프로필 또는 수집 경로가 다릅니다. 별도 출력 폴더를 사용하세요.")
    if previous > now:
        raise ValueError("재확인 시각이 기존 리포트의 평가 시각보다 빠릅니다.")
    return previous, rows


_STATUS = {"open": "접수 중", "closed": "마감", "cancelled": "취소", "unknown": "미확인"}
_LABELS = {
    "title": "공고명", "agency": "발주처", "deadline": "마감", "budget": "예산",
    "status": "상태", "regions": "지역", "revision": "차수", "score": "점수",
    "keywords": "근거 키워드", "reasons": "부적합 사유", "qualifications": "자격",
    "staff": "필요 인력", "duration_days": "수행 일수", "method": "공고 방식",
    "price_method": "예가 방식", "project_type": "사업 유형", "url": "원문 주소",
}
_COMPONENTS = {
    "budget": "예산", "deadline": "마감 여유", "fit": "사업·발주처",
    "keywords": "수행이력", "qualification": "자격", "competition": "경쟁 강도",
}


def _format(key: str, value) -> str:
    if value is None or value == "" or value == [] or value == {}:
        return "없음"
    if key == "status":
        return _STATUS.get(value, value)
    if key == "budget":
        return f"{value:,}원"
    if isinstance(value, list):
        return ", ".join(value)
    if isinstance(value, dict):
        return ", ".join(f"{role} {count}명" for role, count in value.items())
    return str(value)


def _changes(old: dict, new: dict) -> list[str]:
    changes = []
    if bool(old["reasons"]) != bool(new["reasons"]):
        changes.append("부적합 → 적합" if old["reasons"] else "적합 → 부적합")
    for key, label in _LABELS.items():
        if key not in old or key not in new:
            continue
        a, b = old[key], new[key]
        if a != b:
            changes.append(f"{label} {_format(key, a)} → {_format(key, b)}")
    for key, label in _COMPONENTS.items():
        a, b = old["components"][key], new["components"][key]
        if (a["points"], a["weight"]) != (b["points"], b["weight"]):
            changes.append(f"{label} 기여도 {a['points']}/{a['weight']} → {b['points']}/{b['weight']}")
        elif a["quotes"] != b["quotes"] or (key != "deadline" and a["reason"] != b["reason"]):
            changes.append(f"{label} 근거 변경")
    if "source_texts" in old and "source_texts" in new:
        before, after = old["source_texts"], new["source_texts"]
        old_texts, new_texts = set(before), set(after)
        if old_texts != new_texts:
            removed = next((text for text in before if text not in new_texts), "없음")
            added = next((text for text in after if text not in old_texts), "없음")
            changes.append(f"원문 변경 «{removed[:120]}» → «{added[:120]}»")
    return changes


def run_watch(*, out: Path, profile: Profile, settings: dict, source: str,
              now: datetime, fetch: Callable[[Iterable[str]], list[Notice]]) -> str:
    """이전 스캔 이후 변경분을 반환하고 같은 출력 폴더의 리포트를 갱신한다."""
    if now.utcoffset() is None:
        raise ValueError("평가 기준 시각에는 시간대가 필요합니다.")
    with output_lock(out):
        previous, old = _baseline(out / "radar.json", profile, source, now)
        horizon = now.astimezone(KST).date() + timedelta(days=settings["watch_days"])
        deadlines = {key: _timestamp(row["deadline"]) for key, row in old.items()
                     if row["deadline"] and row["status"] not in ("closed", "cancelled")}
        due = {key for key, end in deadlines.items()
               if end >= previous and end.astimezone(KST).date() <= horizon}
        notices = fetch(sorted(due))
        report = scan_report(notices, profile, settings, now, source=source)
        current = _rows(report)
        changes = []
        pending = []
        for key in sorted(old.keys() | current.keys()):
            if key not in old:
                row = current[key]
                group = "부적합" if row["reasons"] else "적합"
                changes.append(f"+ [신규·{group}] {key} {row['title']}")
            elif key not in current:
                row = old[key]
                if source == "fixtures":
                    changes.append(f"- [목록에서 삭제] {key} {row['title']}")
                else:
                    # 게시일 기준 API 목록은 미래 마감 공고도 조회 창 밖으로 밀어낸다.
                    # 원래 값을 보관해 마감 임박 시 개별 조회하고 정정 전후를 비교한다.
                    missing = row.get("watch_lookup_missing", False)
                    if key in due and not missing:
                        changes.append(f"? [개별 재조회 결과 없음] {key} {row['title']}")
                    if key in deadlines and deadlines[key] > now:
                        pending.append(dict(row, watch_lookup_missing=missing or key in due))
            else:
                details = _changes(old[key], current[key])
                if old[key].get("watch_lookup_missing"):
                    details.insert(0, "개별 재조회 후 다시 확인됨")
                if details:
                    changes.append(f"~ [변경] {key} {current[key]['title']} | " + " / ".join(details))
        if pending:
            report["watch_pending"] = pending
        write_reports(report, out)
        return "\n".join(changes)
