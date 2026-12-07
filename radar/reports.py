"""Render the same ranked snapshot as UTF-8 JSON, Korean Markdown and offline HTML."""

import json
import os
import re
from datetime import datetime
from html import escape
from importlib.resources import files
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .models import KST

KINDS = {"bid": "입찰공고", "prespec": "사전규격", "support": "지원사업"}
SOURCES = {"fixtures": "오프라인 샘플", "api": "공공데이터포털 API"}
COMPONENTS = {
    "budget": "예산 적합도",
    "deadline": "마감 여유",
    "fit": "사업 유형·발주처",
    "keywords": "수행이력 매칭",
    "qualification": "자격요건",
    "competition": "경쟁 강도 추정",
}


def _local(iso_value):
    parsed = datetime.fromisoformat(iso_value)
    if parsed.tzinfo is None:
        raise ValueError("리포트 일시에 시간대가 필요합니다.")
    return parsed.astimezone(KST)


def _date(iso_value):
    return _local(iso_value).strftime("%Y.%m.%d %H:%M") if iso_value else "미공개"


def _money(amount):
    return f"{amount:,}원" if amount is not None else "미공개"


def _points(value):
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _markdown(value):
    # Preserve literal source text in both table cells and ordinary Markdown.
    single_line = " ".join(str(value).splitlines())
    return re.sub(r"([\\`*_{}\[\]()|#!~])", r"\\\1", escape(single_line, quote=False))


def _markdown_details(item):
    lines = [f"### {_markdown(item['title'])}", "", _markdown(item["summary"]), ""]
    if item["keywords"]:
        lines.extend(["일치 키워드 · " + _markdown(", ".join(item["keywords"])), ""])
    for key, label in COMPONENTS.items():
        part = item["components"][key]
        lines.append(
            f"- **{label}** {_points(part['points'])} / {_points(part['weight'])}점"
            f" · {_markdown(part['reason'])}"
        )
        for quote in part["quotes"]:
            lines.append(f"  - 원문 인용 · “{_markdown(quote)}”")
    return [*lines, ""]


def _render_markdown(report):
    ranked, excluded = report["ranked"], report["excluded"]
    top = ranked[: report["top_n"]]
    source = SOURCES.get(report["source"], report["source"])
    lines = [
        "# 수주 레이더", "",
        f"{_markdown(report['profile'])} · {_date(report['generated_at'])} (한국시간) · {_markdown(source)}",
        "", f"검토 대상 {len(ranked)}건 · 부적합 {len(excluded)}건", "",
        f"## 우선순위 Top {report['top_n']}", "",
        "| 순위 | 공고명 | 유형 | 발주처 | 예산 | 마감 (한국시간) | 점수 | 주목할 이유 |",
        "| ---: | --- | --- | --- | ---: | --- | ---: | --- |",
    ]
    for rank, item in enumerate(top, 1):
        cells = (
            rank, item["title"], KINDS[item["kind"]], item["agency"], _money(item["budget"]),
            _date(item["deadline"]), _points(item["score"]), item["summary"],
        )
        lines.append("| " + " | ".join(_markdown(cell) for cell in cells) + " |")
    if not top:
        lines.extend(["", "검토 대상 공고가 없습니다."])
    else:
        lines.extend(["", "## 상위 공고 평가 근거", ""])
        for item in top:
            lines.extend(_markdown_details(item))
    lines.extend(["", "## 부적합 공고", ""])
    if excluded:
        lines.extend(["| 공고명 | 유형 | 발주처 | 제외 사유 |", "| --- | --- | --- | --- |"])
        for item in excluded:
            cells = (item["title"], KINDS[item["kind"]], item["agency"], " · ".join(item["reasons"]))
            lines.append("| " + " | ".join(_markdown(cell) for cell in cells) + " |")
    else:
        lines.append("부적합 공고가 없습니다.")
    return "\n".join(lines).rstrip() + "\n"


def _html(value):
    return escape(str(value), quote=True)


def _source_link(url):
    if not url or any(ch.isspace() or ord(ch) < 32 for ch in url) or "\\" in url:
        return ""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None:
            return ""
    except ValueError:
        return ""
    return f'<a href="{_html(url)}" target="_blank" rel="noopener noreferrer">공고 원문 열기 ↗</a>'


def _component_html(item):
    cards = []
    for key, label in COMPONENTS.items():
        part = item["components"][key]
        quotes = "".join(f"<blockquote>{_html(q)}</blockquote>" for q in part["quotes"])
        cards.append(
            f'<section class="component"><h4>{label} '
            f'<span>{_points(part["points"])} / {_points(part["weight"])}점</span></h4>'
            f'<p>{_html(part["reason"])}</p>{quotes}</section>'
        )
    return "".join(cards)


def _notice_html(item, index, rank):
    eligible = rank is not None
    state = "ranked" if eligible else "excluded"
    badge = str(rank) if eligible else "제외"
    badge_label = f'{rank}순위' if eligible else '부적합'
    subtitle = item["summary"] if eligible else " · ".join(item["reasons"])
    tags = "".join(f'<span>{_html(tag)}</span>' for tag in item["keywords"])
    tags_html = f'<div class="tags" aria-label="일치 키워드">{tags}</div>' if tags else ""
    region = ", ".join(item["regions"]) or "별도 표기 없음"
    days = item["days_left"]
    if days is None:
        relative = "일정 미확인"
    elif days == 0:
        relative = "오늘 마감"
    elif days < 0:
        relative = f"{abs(days)}일 지남"
    else:
        relative = f"{days}일 남음"
    deadline = item["deadline"]
    due_value = str(int(_local(deadline).timestamp())) if deadline else ""
    date = _date(deadline)
    budget = item["budget"]
    score = _points(item["score"])
    search = " ".join([item["id"], item["title"], item["agency"], *item["keywords"], *item["reasons"]])
    return f"""
<li class="opportunity {state}" data-state="{state}" data-kind="{_html(item['kind'])}"
    data-order="{index}" data-score="{score}" data-deadline="{due_value}" data-budget="{budget if budget is not None else ''}"
    data-search="{_html(search)}">
  <details><summary>
    <span class="rank" aria-label="{badge_label}">{badge}</span>
    <span class="identity"><span class="meta"><span class="kind">{KINDS[item['kind']]}</span> {_html(item['agency'])}</span>
      <strong>{_html(item['title'])}</strong><span class="teaser">{_html(subtitle)}</span></span>
    <span class="field"><span class="mobile-label">예산</span><span>{_money(budget)}</span></span>
    <span class="field"><span class="mobile-label">마감</span><span>{date}</span><small>{relative}</small></span>
    <span class="number"><span class="mobile-label">점수</span>{score}<small>점</small></span>
    <span class="chevron" aria-hidden="true"></span>
  </summary>
  <div class="detail"><div class="detail-header"><h3>평가 근거</h3>{_source_link(item['url'])}</div>
    <p class="identifiers">공고 번호 {_html(item['id'])} · 지역 {_html(region)}</p>
    <p>{_html(item['summary'])}</p>{tags_html}
    <div class="components">{_component_html(item)}</div>
  </div></details>
</li>"""


def _render_dashboard(report):
    ranked, excluded = report["ranked"], report["excluded"]
    total = len(ranked) + len(excluded)
    urgent = sum(1 for item in ranked if item["days_left"] is not None and 0 <= item["days_left"] <= 3)
    entries = [_notice_html(item, i, i + 1) for i, item in enumerate(ranked)]
    entries.extend(_notice_html(item, i, None) for i, item in enumerate(excluded, len(ranked)))
    kind_options = "".join(f'<option value="{key}">{name}</option>' for key, name in KINDS.items())
    source = SOURCES.get(report["source"], report["source"])
    assets = files("radar").joinpath("assets")
    css = assets.joinpath("dashboard.css").read_text(encoding="utf-8")
    script = assets.joinpath("dashboard.js").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>수주 레이더 · {_html(report['profile'])}</title><style>{css}</style></head><body>
<header class="mast"><div class="shell mast-inner">
  <span class="brand"><span class="radar-mark" aria-hidden="true"></span>수주 레이더</span>
  <span class="source">{_html(source)}</span>
</div></header>
<main class="shell">
  <header class="heading"><div><p class="eyebrow">회사 프로필 · {_html(report['profile'])}</p>
    <h1>공고 우선순위</h1></div><p class="timestamp">분석 기준 <time datetime="{_html(report['generated_at'])}">{_date(report['generated_at'])}</time> 한국시간</p></header>
  <dl class="metrics"><div><dt>검토 대상</dt><dd>{len(ranked)}<small>건</small></dd></div>
    <div><dt>3일 이내 마감 <small>검토 대상 중</small></dt><dd>{urgent}<small>건</small></dd></div>
    <div><dt>부적합</dt><dd>{len(excluded)}<small>건</small></dd></div></dl>
  <section aria-labelledby="list-title"><div class="section-title"><h2 id="list-title">공고 목록</h2>
    <span id="count" role="status" aria-live="polite">{total}건 표시</span></div>
  <form class="filters" role="search">
    <label>검색<input id="query" type="search" placeholder="공고명, 발주처, 키워드" autocomplete="off"></label>
    <label>적합 여부<select id="state"><option value="">전체</option><option value="ranked">검토 대상</option><option value="excluded">부적합</option></select></label>
    <label>공고 유형<select id="kind"><option value="">전체 유형</option>{kind_options}</select></label>
    <label>정렬<select id="sort"><option value="priority">기본 우선순위</option><option value="score">점수 높은 순</option><option value="deadline">마감 빠른 순</option><option value="budget">예산 큰 순</option></select></label>
    <button type="reset">초기화</button>
  </form>
  <div class="columns" aria-hidden="true"><span>순위</span><span>공고 · 발주처</span><span>예산</span><span>마감 (한국시간)</span><span>점수</span><span></span></div>
  <ul id="notices" class="notices">{''.join(entries)}</ul>
  <p id="empty" class="empty" {('hidden' if total else '')}>표시할 공고가 없습니다.</p>
  </section>
</main><script>{script}</script></body></html>
"""


def write_reports(report: dict, out: Path) -> None:
    """Stage the full set; replace the JSON watch baseline after both views."""
    contents = {
        "radar.md": _render_markdown(report),
        "dashboard.html": _render_dashboard(report),
        "radar.json": json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
    }
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as stage:
        staged = Path(stage)
        for name, value in contents.items():
            (staged / name).write_text(value, encoding="utf-8")
        for name in contents:
            os.replace(staged / name, out / name)

import csv
import io


def render_csv(report: dict) -> str:
    """Render ranked & excluded notices as Excel-ready UTF-8-BOM CSV."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "상태", "순위", "유형", "공고명", "발주처", "예산_원", "마감일시_KST",
        "총점", "예산적합도", "마감여유", "사업유형_발주처", "수행이력매칭",
        "자격요건", "경쟁강도", "일치키워드_또는_제외사유", "원문URL"
    ])
    for idx, item in enumerate(report.get("ranked", []), 1):
        comp = item.get("components", {})
        writer.writerow([
            "검토대상",
            idx,
            KINDS.get(item.get("kind", ""), item.get("kind", "")),
            item.get("title", ""),
            item.get("agency", ""),
            item.get("budget") if item.get("budget") is not None else "",
            _date(item.get("deadline")),
            _points(item.get("score", 0.0)),
            _points(comp.get("budget", {}).get("points", 0.0)),
            _points(comp.get("deadline", {}).get("points", 0.0)),
            _points(comp.get("fit", {}).get("points", 0.0)),
            _points(comp.get("keywords", {}).get("points", 0.0)),
            _points(comp.get("qualification", {}).get("points", 0.0)),
            _points(comp.get("competition", {}).get("points", 0.0)),
            ", ".join(item.get("keywords", [])),
            item.get("url", ""),
        ])
    for item in report.get("excluded", []):
        reasons = "; ".join(item.get("reasons", [])) if isinstance(item.get("reasons"), list) else str(item.get("reason", ""))
        writer.writerow([
            "제외",
            "",
            KINDS.get(item.get("kind", ""), item.get("kind", "")),
            item.get("title", ""),
            item.get("agency", ""),
            item.get("budget") if item.get("budget") is not None else "",
            _date(item.get("deadline")),
            "",
            "", "", "", "", "", "",
            reasons,
            item.get("url", ""),
        ])
    return "\ufeff" + buf.getvalue()


def write_csv(report: dict, csv_path: Path) -> Path:
    target = Path(csv_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_csv(report), encoding="utf-8")
    return target
