# Public Bid Nara Radar (`radar`)

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-2563eb)](https://www.python.org/)
[![Tests](https://img.shields.io/badge/pytest-121%20passed-16a34a)](tests/)
[![License: MIT](https://img.shields.io/badge/License-MIT-0f172a)](LICENSE)

나라장터(공공데이터포털) 입찰공고·사전규격·지원사업 데이터를 회사 역량 프로필(`profile.yaml`) 기준으로 자동 채점해 **검토 우선순위 대시보드(`dashboard.html`), 근거 리포트(`radar.md`), 감시 스냅샷(`radar.json`), 엑셀 검토표(`--csv`)**를 생성하는 수주 의사결정 도구입니다.

![Public Bid Nara Radar Dashboard](assets/dashboard-preview.png)

## 핵심 기능

- **6축 정량 적합도 채점**: 예산 적합도, 마감 여유, 사업 유형·발주처 적합성, 수행이력 키워드 매칭, 자격요건 충족 여부, 경쟁 강도 추정을 각각 점수와 원문 인용 근거로 분리 기록합니다.
- **즉시 제외(Hard Filter) 사유 추적**: 면허 미보유, 지역 제한, 예산 하한 미달 등 부적합 공고를 점수 왜곡 없이 분리하고 제외 근거를 명시합니다.
- **마감 임박 변경 감시 (`radar watch`)**: 직전 스냅샷(`radar.json`)과 비교해 신규 등록·마감 임박·변경 공고만 원자적으로 추출합니다.
- **오프라인 대시보드 & 엑셀 CSV 내보내기**: 외부 CDN 없는 단일 HTML 필터 대시보드와 한글 깨짐 없는 UTF-8-BOM CSV(`--csv`)를 동시에 출력합니다.

## 아키텍처 흐름

```mermaid
flowchart LR
  A["공공데이터포털 API / 오프라인 샘플"] --> B["Ingest 정규화 (KST 시간대·예산)"]
  P["회사 역량 프로필 (profile.yaml)"] --> C["6축 채점 및 자격 필터 엔진"]
  B --> C
  C --> D["dashboard.html (오프라인 필터 UI)"]
  C --> E["radar.md / radar.json (근거·감시 기준선)"]
  C --> F["ranked.csv (--csv 엑셀 검토표)"]
```

## 빠른 시작 (30초 실행)

```bash
pip install -e .
pip install pytest

# 1) 오프라인 샘플 공고로 리포트 3종 + 엑셀 CSV 동시 생성
python -m radar scan --source fixtures --out out/demo --csv out/demo/ranked_bids.csv

# 2) 내 회사 프로필 템플릿 복사 후 맞춤 편집
python -m radar profile init --out my_company_profile.yaml

# 3) 공공데이터포털 API 실데이터 조회 (환경변수 DATA_GO_KR_SERVICE_KEY 설정 후)
python -m radar scan --source api --profile my_company_profile.yaml --out out/live --csv out/live/bids.csv
```

## 명령어 요약

| 명령 | 설명 | 주요 옵션 |
| --- | --- | --- |
| `radar scan` | 공고 수집·6축 채점 및 리포트 생성 | `--source {fixtures,api}`, `--profile`, `--out`, `--csv` |
| `radar watch` | 직전 스냅샷 대비 신규·마감임박 공고 대조 | `--source {fixtures,api}`, `--out` |
| `radar profile` | 회사 역량 프로필 초기 양식 생성 및 검증 | `init --out <파일>` |

## 테스트

```bash
pytest
```

## 라이선스

[MIT License](LICENSE)
