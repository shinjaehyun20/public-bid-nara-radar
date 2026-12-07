import csv
import io
import subprocess
import sys
from pathlib import Path

from radar.cli import main


def test_scan_csv_option_writes_utf8_bom_csv(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    csv_file = tmp_path / "ranked_bids.csv"
    rc = main(["scan", "--source", "fixtures", "--out", str(out_dir), "--csv", str(csv_file)])
    assert rc == 0
    raw = csv_file.read_text(encoding="utf-8")
    assert raw.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(raw.lstrip("\ufeff"))))
    assert rows[0][0] == "상태"
    assert any(r[0] == "검토대상" for r in rows[1:])


def test_python_m_radar_help() -> None:
    root = Path(__file__).resolve().parents[1]
    res = subprocess.run([sys.executable, "-m", "radar", "--help"], cwd=root, capture_output=True, text=True, check=True)
    assert "사용법:" in res.stdout
