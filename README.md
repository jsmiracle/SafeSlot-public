# SafeSlot — 공용 장비·스터디룸 예약 AI 에이전트

Agentic AI Systems 개인 학기 프로젝트.
모델은 **제안만** 하고 → Host가 5단계로 검사하고 → 학생이 **정확한 내용**을 승인하고 → MCP 서버가 다시 확인한 뒤 → SQLite에 한 트랜잭션으로 기록합니다.
데이터는 모두 합성이고, LLM·API 키 없이 돌아갑니다 (planner = 결정적 규칙 코드).

| 파일 | 내용 |
|---|---|
| [`SafeSlot_최종보고서.pdf`](SafeSlot_최종보고서.pdf) | 최종 보고서 (표지 + 6쪽) |
| [`SafeSlot_발표_5분.pptx`](SafeSlot_발표_5분.pptx) | 발표 자료 (7장, 5분) |
| 나머지 | 코드 (아래) |

## 실행 — 명령 하나

필요한 것: macOS 또는 Linux (Windows는 WSL), **Python 3.12**, `make`, 처음 설치할 때만 인터넷.

```bash
git clone https://github.com/jsmiracle/SafeSlot-public.git
cd SafeSlot-public
make start
```

처음 한 번 `.venv`를 만들고 고정 버전을 설치한 뒤(1–2분) 서버를 켭니다 → 브라우저에서 **http://127.0.0.1:8000**. 끝낼 때 Ctrl+C. 포트가 쓰이고 있으면 `make start PORT=8010`.

화면에서: 맨 위 **AI에게 예약 맡기기**의 예시 버튼 → **AI로 예약하기** → **예약 내용 확인** 카드에서 `A`(승인) → 예약 완료. 예시 "타인 예약 취소"는 서버가 거절합니다.

## 검증 — 명령 하나

```bash
make check         # 약 8분
make check-quick   # 약 1–2분 (pytest 제외)
```

| # | 확인하는 것 | 기대 결과 |
|---|---|---|
| 1 | 봉인한 frozen 사례 10개 파일이 그대로인지 (sha256) | `55384def…ab86` 일치 |
| 2 | 평가 다시 실행: 사례 30개 · 실행 100개 | 에이전트 27/30 · 고정 워크플로 18/30, 승인 없는 실제 효과 0 |
| 3 | 새 판정 vs 기록된 결과 `results/latest` | 같은 판정 100/100 |
| 4 | pytest 전체 | `1487 passed` |

끝에 항목마다 PASS/FAIL이 나오고, 하나라도 실패하면 종료 코드 1입니다.

## 코드 구조

| 폴더 | 내용 |
|---|---|
| `safeslot/host/` | **설계의 중심**: 결정 계약 `AgentDecision` v2.1, 5단계 검사(`validator.py`), 승인 원장, 실행기(재시도 ≤ 1 · 대조), planner, 에이전트 / 고정 워크플로 |
| `safeslot/server/` | MCP 서버 (stdio, 도구 7개) — 서버 쪽 재확인 |
| `safeslot/domain/` | SQLite 저장소, 규칙 엔진, 규칙 검색, 예약 서비스 |
| `safeslot/security/` | 서명 토큰(세션 · 승인), 통제 C1–C11 |
| `safeslot/eval/` | 사례 30개, 채점기, 시험 스위트, 사전 등록 기록 |
| `safeslot/api/`, `web/` | 웹 서버와 화면 |
| `tests/` | pytest |
| `results/latest/` | 보고서 숫자의 출처 (평가 기록 + trace) |
| `scripts/check.py` · `docs/w5_retrieval_eval.py` | 검증 스크립트 · W5 검색 측정 |

---

**Русский.** Учебный проект SafeSlot: агент бронирования, где модель только предлагает, а Host, подтверждение студента и MCP-сервер решают, что выполнится. Запуск: `make start` → http://127.0.0.1:8000. Проверка: `make check` (~8 мин) — хеш frozen, повтор оценки (27/30 против 18/30), сравнение с записью 100/100, все тесты. Отчёт — `SafeSlot_최종보고서.pdf`, презентация — `SafeSlot_발표_5분.pptx`.
