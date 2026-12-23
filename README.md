# SOXL AI 급등·급락 조기경보 연구소

SOXL 일봉 OHLCV와 보조지표로 큰 변동 가능성을 조기에 탐지하려 한 **연구 시스템**이다.
경보는 확률적 추정이며 매매 지시가 아니다. **주문·계좌 연동 기능은 없고 만들지 않는다.**

## 연구 상태 (2026-11-05, 종료)

| 항목 | 값 |
|---|---|
| 최종 모델 | `T7-F6-20261104T235208Z` (방향 없는 대형 변동 경보, 로지스틱 회귀, Feature 10개) |
| 최종 OOS (2024-01-02 ~ 2026-10-29, 1회 평가) | **FAIL**. ECE 0.068 > 0.05로 보정 기준 실패. 순위 성능 기준(PR-AUC, precision, 연도별 lift)은 통과 |
| 운영 추천 / 운영 승인 | **HOLD** / **NOT_GRANTED** |
| 전향적 검증 | 시작하지 않음 (FAIL이면 시작 대상 아님) |

- 결과 원본: [`experiments/oos/result.json`](experiments/oos/result.json) (커밋 `a849979`, 이후 변경 없음)
- 최종 감사·후속 연구 정책: [`reports/phase7_final_audit.md`](reports/phase7_final_audit.md)
- OOS 보고서: [`reports/oos_final_report.md`](reports/oos_final_report.md)
- MTS 스크린샷 진단: [`reports/mts_diagnostic_report.md`](reports/mts_diagnostic_report.md) (판정과 무관)

**T7은 실패한 연구 모델로 보존한다.** 기존 OOS 기간은 새 모델 평가에 다시 쓰지 않는다. 새 연구는 새 등록과
2026-11-04 이후의 독립 데이터가 필요하다.

## 매일 받는 통합 시장 리포트

매일 텔레그램으로 오는 리포트는 하나다. 미국 시장 위험 점검, SOXL 브리핑, 매일 갱신하는 SOXL 쟁점, AgentNews를 함께 해석해 이미지 3장을 한 묶음으로 보낸다.

- 실행 절차: [`docs/daily_report_runbook.md`](docs/daily_report_runbook.md) (Claude 예약 실행이 이 문서를 따른다)
- 코드: `src/market_risk/`. SOXL 수치는 `live-brief` 워크플로가 계산해 `live-log` 브랜치에 남긴 것을 읽는다.
- SOXL 쟁점: 매일 새 쟁점을 찾아 목록을 갱신하고, SOXL이 급변했거나 중요한 새 쟁점이 나온 날은 그날 깊게 조사한다. 전체 조사는 매주 한 번([`docs/weekly_research_runbook.md`](docs/weekly_research_runbook.md)). 결과는 `report-state` 브랜치에 저장한다.
- 과거 SOXL 조사 보고서: [`research/soxl_reports/`](research/soxl_reports/README.md)

## 문서

- 마스터 계획서: [`docs/SOXL_AI_Alert_ClaudeCode_Plan.md`](docs/SOXL_AI_Alert_ClaudeCode_Plan.md)
- 진행 상황: [`docs/PROGRESS.md`](docs/PROGRESS.md)
- 최종 OOS 프로토콜: [`docs/oos_protocol.md`](docs/oos_protocol.md)
- 전향적 검증 프로토콜(사전 등록): [`docs/prospective_protocol.md`](docs/prospective_protocol.md)
- 데이터 수급: [`docs/data_sources.md`](docs/data_sources.md)
- 지표 정의: [`docs/indicator_definitions.md`](docs/indicator_definitions.md)
- Phase별 문서:
  - [`docs/phase2_labels_features.md`](docs/phase2_labels_features.md), [`docs/feature_catalog.md`](docs/feature_catalog.md)
  - [`docs/phase3_baselines.md`](docs/phase3_baselines.md)
  - [`docs/phase4_agents.md`](docs/phase4_agents.md)
  - [`docs/phase5_plan.md`](docs/phase5_plan.md), [`docs/phase5_results.md`](docs/phase5_results.md)
  - [`docs/phase6_plan.md`](docs/phase6_plan.md), [`docs/phase6_rate_study.md`](docs/phase6_rate_study.md)
  - [`docs/alert_schema.md`](docs/alert_schema.md)
- 환경 점검: [`docs/phase0_environment_audit.md`](docs/phase0_environment_audit.md)

## 설치

```bash
uv venv .venv && uv pip install --python .venv/bin/python -r requirements-lock.txt
uv pip install --python .venv/bin/python --no-deps -e . && uv pip install --python .venv/bin/python pytest ruff pillow
```

`requirements-lock.txt`가 정확한 버전(Python 3.13, numpy 2.5.4, pandas 3.1.0, scikit-learn 1.9.1, optuna 5.0.0 등)을 고정한다.

## 데이터

주 시계열은 사용자의 `Jinzin71/SOXL_Alert` 저장소가 매일 수집하는 Yahoo 일봉이다. 원본 가격 파일은 Git에 올리지 않는다.
로더는 SHA-256이 다르면 읽기를 거부한다. 자세한 내용은 `docs/data_sources.md`에 있다.

| 저장소 | 경로 | 원천 커밋 | 용도 |
|---|---|---|---|
| 개발 저장소 (고정) | `data/raw/soxl_alert_store` | `eb9fce2` | 학습·검증 (2023-12-29까지) |
| OOS 저장소 | `data/raw/soxl_alert_store_oos` | `5dbaaeb` | 최종 OOS 평가 (2024-01-02부터) |

- `sync-store`는 기본적으로 OOS 저장소에 쓴다.
- 개발 저장소를 덮어쓰려면 `--role dev --allow-dev-resync`와 사용자 결정이 필요하다.

## 사용법

```bash
.venv/bin/soxl-alert sync-store --from ../SOXL_Alert   # 최신 데이터 동기화 (기본: OOS 저장소)
.venv/bin/soxl-alert data-report --as-of 2026-11-04   # 데이터 검증 → reports/data_quality_report.{md,json}
.venv/bin/soxl-alert indicator-report                 # 지표 계산·비교 → reports/indicator_report.{md,json}
.venv/bin/soxl-alert build-dataset                    # Phase 2: Feature·개발 라벨
.venv/bin/soxl-alert baselines                        # Phase 3: 기준 모델 walk-forward
.venv/bin/soxl-alert phase5                           # Phase 5: 중첩 Optuna 탐색과 강건성 통제 (개발 구간)
.venv/bin/soxl-alert phase6                           # Phase 6-2~6-4: 경보율 연구 (개발 구간)
.venv/bin/soxl-alert phase6-freeze                    # Phase 6-5: 최종 모델 고정 (개발 구간)
.venv/bin/soxl-alert alert --as-of 2023-12-29         # 경보 1회 출력 (docs/alert_schema.md)
.venv/bin/soxl-alert oos-report                       # 커밋된 OOS 기록에서 보고서 생성 (평가 재실행 없음)
.venv/bin/python -m pytest -q                         # 테스트 (MTS 진단은 기본 건너뜀)
SOXL_RUN_MTS_DIAGNOSTIC=1 .venv/bin/python -m pytest -q tests/test_vendor_chart.py   # MTS 진단만
ruff check src tests && ruff format --check src tests # 린트
```

**최종 OOS 평가 명령은 다시 쓸 수 없다.** `oos-register`, `oos-issue-approval`, `oos-evaluate`는 평가 이력이 있어서 모두 거부된다.

`data/raw/` 파일이 없으면 실제 데이터를 쓰는 테스트는 건너뛴다.

## 구조

```text
config/default.yaml          설정 (데이터 소스, 지표, 라벨, 연구 기간, Phase별 설정)
data/manifest.yaml           데이터 출처·체크섬; store_manifest*.json은 두 저장소의 파일 목록·체크섬
src/soxl_alert/
  data/                      거래일 달력, CSV 로더(봉인 포함), 저장소 동기화, 데이터 품질 검사
  indicators/                메리츠 차트 지표(E밴드, RSI Cutler, Signal EMA9, Sto EMA5/EMA5), 거래량
  research/periods.py        개발 / 최종 OOS 구간 분리와 봉인(seal_cutoff)
  labels/events.py           급등·급락·큰 변동 라벨
  features/                  Feature 74개 + 메타데이터, 확정 시각 검사, 데이터셋 생성
  validation/                purged walk-forward / k-fold, 지표·블록 부트스트랩, 평가 실행기
  models/baselines.py        naive / 규칙 / 로지스틱 회귀 기준 모델
  agents/                    Phase 4 다중 에이전트 토론 기록·판정
  optimize/                  Phase 5 중첩 Optuna 탐색, 보정, 통제
  alerting/                  Phase 6 경보율 연구, 상태 단계, 모델 고정, 경보 엔진
  final/oos.py               최종 OOS 1회 평가기 (등록·승인 문구·커밋된 lock·git 이력 검사)
  reports/                   보고서 생성, OOS 보고서, MTS 스크린샷 대조
  cli.py                     soxl-alert 명령
models/registry/             고정 모델 카드
experiments/                 실험 로그, Phase별 실행 기록, OOS 등록·lock·결과
tests/                       단위·참조값·누수·봉인·단일 실행 테스트 (fixtures/ 에 외부 기준값)
reports/                     생성된 보고서
```
