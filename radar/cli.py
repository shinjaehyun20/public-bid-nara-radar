"""수주 레이더 명령행 진입점."""

import argparse
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Sequence

from .api import load_api
from .config import example_path, load_profile, load_settings
from .ingest import load_fixtures
from .models import KST
from .reports import write_csv, write_reports
from .service import scan_report
from .watch import output_lock, run_watch

FIXTURE_TIME = datetime(2026, 12, 1, 9, tzinfo=KST)


class KoreanParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, add_help=False, **kwargs)
        self._positionals.title = "명령"
        self._optionals.title = "선택 항목"
        self.add_argument("-h", "--help", action="help", help="도움말 표시")

    def format_help(self):
        return super().format_help().replace("usage: ", "사용법: ", 1)

    def format_usage(self):
        return super().format_usage().replace("usage: ", "사용법: ", 1)

    def error(self, message):
        # argparse builds these messages before passing them to the parser.
        for english, korean in (
            ("the following arguments are required:", "필수 입력 누락:"),
            ("unrecognized arguments:", "알 수 없는 입력:"),
            ("invalid choice:", "선택할 수 없는 값:"),
            ("choose from ", "허용 값 "),
            ("expected one argument", "값 하나가 필요합니다"),
            ("invalid int value:", "정수를 입력하세요:"),
            ("argument ", "항목 "),
        ):
            message = message.replace(english, korean)
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog} 입력 오류 · {message}\n")


def parser() -> argparse.ArgumentParser:
    root = KoreanParser(prog="radar", description="회사 프로필로 공공 입찰·지원사업의 우선순위를 평가합니다.")
    commands = root.add_subparsers(dest="command", required=True, metavar="{scan,watch,profile}")
    for name, description in (("scan", "공고를 평가해 리포트 3종 생성"),
                              ("watch", "마감 임박 공고를 재확인하고 직전 결과와의 차이 출력")):
        cmd = commands.add_parser(name, help=description, description=description)
        if name == "scan":
            cmd.add_argument("--csv", type=Path, metavar="경로", help="엑셀 호환 UTF-8-BOM CSV 추가 저장 경로")
        cmd.add_argument("--source", choices=("fixtures", "api"), default="fixtures",
                         help="수집 소스 (기본 fixtures, 실데이터 api)")
        cmd.add_argument("--profile", type=Path, metavar="파일", help="회사 프로필 YAML")
        cmd.add_argument("--settings", type=Path, metavar="파일", help="가중치와 표시 설정 YAML")
        cmd.add_argument("--out", type=Path, metavar="폴더", default=Path("out"), help="리포트 폴더 (기본 out/)")
        cmd.add_argument("--fixtures-dir", type=Path, metavar="폴더", help="별도의 XML/JSON 픽스처 폴더")
        cmd.add_argument("--top-n", type=int, metavar="개수", help="우선순위 표에 표시할 건수")
        cmd.add_argument("--as-of", metavar="시각", help="평가 시각 (ISO 8601 또는 now, 시간대 생략 시 한국 시각)")
    profile = commands.add_parser("profile", help="회사 프로필 관리")
    action = profile.add_subparsers(dest="action", required=True, metavar="{init}")
    init = action.add_parser("init", help="편집 가능한 예시 프로필 생성")
    init.add_argument("--out", type=Path, default=Path("profile.yaml"), metavar="파일",
                      help="프로필 저장 경로 (기본 profile.yaml)")
    return root


def _default_config(name: str) -> Path:
    local = Path(name)
    return local if local.is_file() else example_path(name)


def _as_of(args, clock: Callable[[], datetime] | None) -> datetime:
    if args.as_of and args.as_of != "now":
        try:
            instant = datetime.fromisoformat(args.as_of.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("--as-of에는 ISO 8601 시각 또는 now를 입력하세요.") from exc
        return instant.replace(tzinfo=KST) if instant.tzinfo is None else instant.astimezone(KST)
    if clock is not None:
        return clock()
    if args.as_of is None and args.source == "fixtures" and args.fixtures_dir is None:
        return FIXTURE_TIME
    return datetime.now(KST)


def main(argv: Sequence[str] | None = None, *, clock: Callable[[], datetime] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "profile":
            sample = example_path("profile.yaml").read_text(encoding="utf-8")
            args.out.parent.mkdir(parents=True, exist_ok=True)
            try:
                with args.out.open("x", encoding="utf-8") as stream:
                    stream.write(sample)
            except FileExistsError as exc:
                raise ValueError(f"{args.out} 파일이 이미 있습니다. 다른 경로를 지정하세요.") from exc
            print(f"회사 프로필 생성 · {args.out}")
            return 0

        if args.source == "api" and args.fixtures_dir is not None:
            raise ValueError("--fixtures-dir은 fixtures 소스에서 사용할 수 있습니다.")
        settings = load_settings(args.settings or _default_config("settings.yaml"))
        profile = load_profile(args.profile or _default_config("profile.yaml"))
        if args.top_n is not None:
            if args.top_n <= 0:
                raise ValueError("--top-n은 1 이상이어야 합니다.")
            settings["top_n"] = args.top_n
        now = _as_of(args, clock)

        def fetch(ids):
            if args.source == "api":
                return load_api(now, recheck_ids=ids)
            return load_fixtures(args.fixtures_dir or example_path("fixtures"))

        if args.command == "watch":
            diff = run_watch(out=args.out, profile=profile, settings=settings, source=args.source,
                             now=now, fetch=fetch)
            if diff:
                print(diff)
        else:
            with output_lock(args.out):
                report = scan_report(fetch(()), profile, settings, now, source=args.source)
                write_reports(report, args.out)
            if getattr(args, 'csv', None):
                write_csv(report, args.csv)
            print(f"평가 기준 {report['generated_at']} · 우선순위 {len(report['ranked'])}건"
                  f" · 부적합 {len(report['excluded'])}건 · 저장 위치 {args.out}")
        return 0
    except (OSError, ValueError) as exc:
        print(f"실행 오류 · {exc}", file=sys.stderr)
        return 1
