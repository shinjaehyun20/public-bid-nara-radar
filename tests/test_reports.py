import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from html.parser import HTMLParser

import pytest

from radar.models import Notice, Profile
from radar.reports import write_reports
from radar.service import scan_report


class DashboardParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.elements = defaultdict(list)
        self.text = []

    def handle_starttag(self, tag, attrs):
        self.elements[tag].append(dict(attrs))

    def handle_data(self, data):
        self.text.append(data)


@pytest.fixture
def snapshot():
    now = datetime.fromisoformat("2026-12-01T09:00:00+09:00")
    due = datetime.fromisoformat("2026-12-05T17:00:00+09:00")
    profile = Profile(
        "한빛 & 파트너스", ("PMO",), 10, 1000, ("서울",), None,
        {}, (), ("bid",), ("공단",),
    )
    settings = {
        "top_n": 1,
        "weights": {"budget": 20, "deadline": 15, "fit": 20, "keywords": 20,
                    "qualification": 15, "competition": 10},
    }
    notices = [
        Notice("bid:1", "bid", "통합 | 설계", "공단", due, 500,
               texts=("금융 PMO 수행 경험을 요구합니다.",),
               url="https://www.g2b.go.kr/detail?no=1&view=all"),
        Notice("prespec:2", "prespec", "모바일 개선", "교육원", None, None),
        Notice("support:3", "support", "<script>공고</script>", "교육원", due, 10,
               regions=("부산",), url="javascript:alert(1)"),
    ]
    return scan_report(notices, profile, settings, now)


def test_json_snapshot_schema(tmp_path, snapshot):
    write_reports(snapshot, tmp_path)
    assert {path.name for path in tmp_path.iterdir()} == {"radar.json", "radar.md", "dashboard.html"}
    data = json.loads((tmp_path / "radar.json").read_text(encoding="utf-8"))
    assert data == snapshot
    assert data["schema_version"] == 1 and data["top_n"] == 1 and data["source"] == "fixtures"
    assert datetime.fromisoformat(data["generated_at"]).utcoffset() is not None
    assert len(data["ranked"]) == 2 and len(data["excluded"]) == 1
    for item in data["ranked"] + data["excluded"]:
        assert {"id", "kind", "title", "agency", "deadline", "budget", "status", "regions",
                "url", "revision", "score", "components", "reasons", "keywords", "summary",
                "days_left"} <= set(item)
        assert 0 <= item["score"] <= 100 and item["summary"]
        assert set(item["components"]) == {"budget", "deadline", "fit", "keywords", "qualification", "competition"}
        for value in item["components"].values():
            assert 0 <= value["points"] <= value["weight"]
            assert isinstance(value["reason"], str) and isinstance(value["quotes"], list)
    assert all(not item["reasons"] for item in data["ranked"])
    assert all(item["reasons"] for item in data["excluded"])


def test_markdown_top_table_exclusions_and_verbatim_evidence(tmp_path, snapshot):
    write_reports(snapshot, tmp_path)
    md = (tmp_path / "radar.md").read_text(encoding="utf-8")
    top_section = md.split("## 우선순위 Top 1\n", 1)[1].split("## ", 1)[0]
    rows = [line for line in top_section.splitlines() if line.startswith("|")]
    assert len(rows) == 3
    assert rows[-1].startswith(r"| 1 | 통합 \| 설계 | 입찰공고 | 공단 | 500원 |")
    assert "금융 PMO 수행 경험을 요구합니다." in md
    assert "모바일 개선" not in md
    assert "&lt;script&gt;공고" in md.split("## 부적합 공고")[1]
    assert snapshot["excluded"][0]["reasons"][0] in md


def test_html_all_items_controls_evidence_and_safe_links(tmp_path, snapshot):
    write_reports(snapshot, tmp_path)
    page = DashboardParser()
    page.feed((tmp_path / "dashboard.html").read_text(encoding="utf-8"))
    tags = page.elements
    assert tags["html"] == [{"lang": "ko"}]
    assert len(tags["details"]) == len(tags["summary"]) == 3
    assert Counter(row["data-state"] for row in tags["li"]) == {"ranked": 2, "excluded": 1}
    assert [row["data-kind"] for row in tags["li"]] == ["bid", "prespec", "support"]
    assert {el["id"] for el in tags["select"]} == {"kind", "sort", "state"}
    assert tags["input"][0]["id"] == "query"
    assert {"score", "deadline", "budget", "priority"} <= {item["value"] for item in tags["option"]}
    assert len(tags["script"]) == 1 and "src" not in tags["script"][0]
    assert not tags["link"]
    assert [link["href"] for link in tags["a"]] == ["https://www.g2b.go.kr/detail?no=1&view=all"]
    assert "금융 PMO 수행 경험을 요구합니다." in page.text
    assert "<script>공고</script>" in page.text
    assert "미공개" in page.text


def test_empty_and_rerender_to_same_directory(tmp_path, snapshot):
    write_reports(snapshot, tmp_path)
    updated = dict(snapshot, ranked=[], excluded=[])
    write_reports(updated, tmp_path)
    assert json.loads((tmp_path / "radar.json").read_text(encoding="utf-8")) == updated
    page = DashboardParser()
    page.feed((tmp_path / "dashboard.html").read_text(encoding="utf-8"))
    assert not page.elements["li"]
    empty, = [p for p in page.elements["p"] if p.get("id") == "empty"]
    assert "hidden" not in empty
    assert "검토 대상 공고가 없습니다." in (tmp_path / "radar.md").read_text(encoding="utf-8")


def test_previous_watch_baseline_survives_view_write_failure(tmp_path, snapshot, monkeypatch):
    write_reports(snapshot, tmp_path)
    real_replace = os.replace

    def fail_on_html(src, dst):
        if dst.name == "dashboard.html":
            raise OSError("저장 공간 부족")
        real_replace(src, dst)

    monkeypatch.setattr("radar.reports.os.replace", fail_on_html)
    with pytest.raises(OSError):
        write_reports(dict(snapshot, ranked=[]), tmp_path)
    assert json.loads((tmp_path / "radar.json").read_text(encoding="utf-8")) == snapshot
