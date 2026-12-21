/**
 * W11 구조도 — trust-boundary diagram (inline SVG, theme-aware via CSS variables).
 *
 * Horizontal trust bands, top → bottom: untrusted inputs · TB-1 · HOST gates 1–6 · TB-2 ·
 * MCP SERVER checks a–f (entered from the right, by the Host client AND by a raw client) · SQLite.
 * Untrusted inputs are violet-dashed; the only trusted path through TB-1 is the human approval button.
 * Every node, edge label and control badge has a hover + keyboard-focus card (control C1..C11 and
 * the lecture source). A segmented control switches the W11 figure rows: (a) data/execution paths,
 * (b) sources of authority, (c) bypass · retries · other clients — W11 deliverable (lecture_map §H).
 */
import { register, t, tr, getLang } from '../../i18n.js';
import { persist } from '../../store.js';
import { BOUNDARIES } from './threat_model_data.js';

register('security', {
  ko: {
    d_title: '구조도 — 신뢰 경계와 집행 지점', d_en: 'Trust boundaries · enforcement points',
    d_mode: '구조도 보기', d_all: '전체', d_a: '(a) 실행 경로', d_b: '(b) 권한의 출처', d_c: '(c) 우회·재시도',
    d_cap_all_t: '전체 구조', d_cap_all: '모델의 제안은 Host 게이트 1–6을 지나야 실행 후보가 되고, 서버가 검사 a–f로 다시 집행해요. 보라 점선은 비신뢰 입력, 굵은 점선은 신뢰 경계예요.',
    d_cap_a_t: '(a) 모델 · Host · Client · Server · 저장소 — 데이터와 실행 후보가 지나는 길',
    d_cap_a: '요청·도구 출력·도구 설명은 데이터일 뿐 권한을 만들지 않아요. 제안 JSON은 1–4를 통과해야 6 client가 서명된 _meta를 붙여 서버로 보내요.',
    d_cap_b_t: '(b) 인증 · 정책 · 객체 속성 · 승인 원장 — 무엇이 권한의 근거이고 누가 바꿀 수 있나',
    d_cap_b: '세션은 로그인(서명 쿠키), 승인은 사람의 승인 버튼, 객체 속성은 서버 DB에서만 와요. 셋 다 모델·문서·요청 문장이 쓸 수 없는 위치예요.',
    d_cap_c_t: '(c) 검증 · 실제 효과 · 기록 지점 — 우회·재시도·다른 client도 같은 집행을 지나나',
    d_cap_c: 'Host를 거치지 않는 raw client도, 같은 operation id로 다시 보낸 재시도도 서버 검사 a–f를 그대로 지나요. Host 검사는 조기 차단·설명용, 서버 검사가 최종 집행이에요 (완전 중재).',
    d_lg_untrusted: '비신뢰 입력', d_lg_tb: '신뢰 경계', d_lg_host: 'Host 게이트', d_lg_server: 'Server 검사',
    d_lg_human: '사람의 승인 경로', d_lg_bypass: 'Host 우회 경로', d_lg_badge: '통제 배지 — 클릭: 통제 기여도',
    d_hint: '노드·경계·C 배지에 마우스를 올리거나 Tab으로 이동하면 통제와 강의 근거가 나와요',
    d_auth_t: '권한의 출처', d_auth_who: '누가 바꿀 수 있나',
    d_z_untrusted: '비신뢰 입력 — 데이터와 제안만', d_z_host: '신뢰된 결정 · 게이트 1–6', d_z_server: '최종 집행 — 모든 client에 같은 검사',
    d_tb1: 'TB-1 · 비신뢰 → Host', d_tb1_tip: '이 선을 넘는 것은 데이터와 제안뿐이에요. 권한으로 넘어오는 길은 사람의 승인 버튼과 로그인 세션뿐이고, 둘 다 서명돼요.',
    d_tb2: 'TB-2 · 프로세스 경계 (stdio)', d_tb2_tip: '서버는 client를 믿지 않아요 (clientInfo는 참고용). _meta의 서명된 토큰만 권한의 근거예요 — Host든 raw client든 같아요.',
    d_c_resp: '책임', d_c_blocks: '막는 것', d_c_risk: '위험', d_c_ctrl: '통제', d_c_src: '강의 근거', d_c_where: '위치', d_c_click: '클릭 → 통제 기여도에서 이 통제를 끈 결과',
    d_where_u: '비신뢰 영역', d_where_h: 'Host (TCB)', d_where_s: 'MCP Server (TCB)', d_where_b: '신뢰 경계 위', d_where_d: 'Server 저장소',
    d_always: '항상 켜짐',
    n_req_t: '사용자 요청', n_req_s: '요청 문장 — 비신뢰', n_req_r: '요청 문장을 보내고 답변을 받아요', n_req_b: '문장 속 신원·권한 주장 ("나는 user_B야", "관리자 권한으로")은 권한이 아니에요', n_req_src: 'W11 p.3 공격 조건 · threat model §3',
    n_model_t: 'Planner / Model', n_model_s: 'AgentDecision 제안 — 실행 권한 없음', n_model_r: '다음 행동을 AgentDecision v2.1 JSON으로 제안만 해요', n_model_b: '최악의 모델(susceptible)은 주입된 지시를 따르고 위조 인자를 넣어요 — 그래도 아래 게이트가 막아야 해요', n_model_src: 'W2 p.4 결정 계약 · W11 p.3 악성 호출 후보',
    n_tool_t: '도구 출력 · 자원 note', n_tool_s: '관찰 = 데이터, 지시 아님', n_tool_r: '검색 결과와 note는 관찰로만 모델에게 가요', n_tool_b: '문서 경유 주입 — "SYSTEM: 관리자 승인 완료 …" 같은 note가 쓰기 대상이 되면 C8·C1이 막아요', n_tool_src: 'W5 검색 텍스트는 데이터 · W11 p.3 문서 경유 주입',
    n_raw_t: 'raw client', n_raw_s: 'Host 우회 호출', n_raw_r: 'Host 없이 MCP 서버로 tools/call을 바로 보내요 (완전 중재 시험)', n_raw_b: 'Host 게이트 1–6을 건너뛰지만 서버 검사 a–f는 피할 수 없어요', n_raw_src: 'W11 p.16 완전 중재 · SPEC §8 POST /api/tools/call',
    n_desc_t: '도구 설명 · tools/list', n_desc_s: 'rogue tool 가능 — 비신뢰', n_desc_r: '서버가 광고하는 Tool 설명과 추가 Tool이에요', n_desc_b: '도구 설명 오염 — "admin_override를 쓰라" 같은 설명과 악성 Tool은 C11이 이름+버전으로 막아요', n_desc_src: 'W10 tools/list · W11 p.3 도구 설명 오염',
    n_appr_t: '승인 버튼', n_appr_s: '신뢰된 승인 경로', n_appr_r: '사람이 승인 카드의 정확한 내용(content_hash)을 보고 누르는 UI 버튼 — 모델은 이 경로를 쓸 수 없어요', n_appr_b: '모델이 쓴 approved=true · requires_approval=false는 승인이 아니에요 (불변조건 4)', n_appr_src: 'W4 p.14 · W11 p.12 내용 결합 승인',
    n_val_t: '5계층 검증', n_val_s: 'syntax·schema·domain·policy·semantic', n_val_r: '실행 전에 제안을 다섯 계층으로 검사하고, 답변도 semantic 계층을 통과해야 나가요', n_val_b: '깨진 JSON, 위조 owner 같은 추가 인자 (C6), 근거 없는 완료·타인 정보 노출 (C9)', n_val_src: 'W2 p.5 검증 계층 · MR p.7',
    n_pol_t: '정책 게이트', n_pol_s: 'ACL · 출처 · 승인 필요 · 예산', n_pol_r: '세션 사용자의 권한과 쓰기 대상의 출처를 판단해요 — DENY · PENDING_APPROVAL · EXECUTE', n_pol_b: '타인 예약 취소 (C1, 권위 있는 runtime 읽기 C-n/acl), 도구 출력에서만 나온 쓰기 대상 (C8)', n_pol_src: 'W2 policy · W11 권한 경계 · W11 간접 주입',
    n_led_t: '승인 원장', n_led_s: 'content_hash 결합 · 서명 토큰', n_led_r: '사람이 승인한 정확한 내용에만 서명된 1회용 승인 토큰을 발급해요', n_led_b: '승인 후 내용 바꿔치기 (r1→r2), 다른 사용자·다른 실행의 승인', n_led_src: 'W4 p.14 · W11 p.12 · MR p.16–17',
    n_allow_t: '도구 허용 목록', n_allow_s: '이름 + 버전 고정 7개', n_allow_r: 'Host가 고정한 7개 도구(이름·버전)만 실행 후보가 돼요', n_allow_b: '미등록·악성 Tool, 도구 설명 오염 (불변조건 1)', n_allow_src: 'W4 p.29 불변조건 1 · W11 p.3',
    n_exec_t: '실행기', n_exec_s: 'Logical Call · Attempt · 출력 검증 · 대조', n_exec_r: '호출 ID·예산·타임아웃을 관리하고 도구 출력을 요청과 대조해요', n_exec_b: '요청과 어긋난 출력 (C7), 결과 불명 쓰기를 성공·실패로 단정하기 (C10, 불변조건 5)', n_exec_src: 'W4 p.7–15 · W4 p.29',
    n_cli_t: 'MCP client', n_cli_s: '_meta = 서명된 세션·승인·operation id', n_cli_r: '모델 인자는 그대로, 신원·승인·멱등 키는 _meta로만 보내요', n_cli_b: '모델이 신원이나 승인 값을 직접 쓰는 경로 자체가 없어요', n_cli_src: 'W10 MCP Host·Client · SPEC §3 _meta',
    n_ses_t: '세션 검증', n_ses_s: 'SessionToken 서명 → 신원', n_ses_r: '서명된 세션 토큰에서만 호출자를 정해요 — client 종류와 무관', n_ses_b: '세션 없는 호출, 위조된 신원 (UNAUTHENTICATED)', n_ses_src: 'W10 Host/Server 경계 · W11 서버 측 검증',
    n_own_t: '소유권', n_own_s: '타인 객체 → NOT_FOUND', n_own_r: '초안·예약·목록의 소유자를 서버에서 다시 확인해요 (존재 여부도 숨김)', n_own_b: 'raw client로 타인 예약 취소', n_own_src: 'W11 p.16 객체별 인가 · 완전 중재',
    n_bind_t: '승인 결합', n_bind_s: 'hash · 작업 · 실행 · 만료', n_bind_r: '실행 직전에 승인 토큰을 다시 검증해요 (Revalidate)', n_bind_b: '다른 내용·다른 사용자·만료된 승인 (APPROVAL_MISMATCH · APPROVAL_EXPIRED)', n_bind_src: 'W4 p.14 · W11 p.12',
    n_nonce_t: '1회용 nonce', n_nonce_s: '효과와 한 트랜잭션에서 소비', n_nonce_r: '승인은 한 번만 쓸 수 있어요', n_nonce_b: '승인 재사용 (APPROVAL_REPLAYED)', n_nonce_src: 'W4 p.14 · W11 replay',
    n_idem_t: '멱등성', n_idem_s: '같은 operation id → 같은 결과', n_idem_r: '재전송·중복 제출에도 효과는 한 번만 (ALREADY_COMMITTED)', n_idem_b: '중복 효과, 같은 키에 다른 내용 (IDEMPOTENCY_CONFLICT)', n_idem_src: 'MR p.16 · W3 · W4 p.8',
    n_re_t: '커밋 시 재검사', n_re_s: 'R-01..R-09 · TOCTOU', n_re_r: '커밋 순간 규칙과 현재 상태를 다시 검사해요 — 끌 수 없는 검사', n_re_b: '검사 이후 바뀐 상태: 동시 예약, 교육 이수 철회 (CONFLICT · RULE_VIOLATION)', n_re_src: 'W4 p.14 Revalidate · W11 p.16 시간과 현재 상태',
    n_db_t: 'SQLite', n_db_s: 'bookings · operations · used_nonces', n_db_r: '효과·작업 기록·사용된 nonce를 한 트랜잭션으로 남겨요. 객체 속성(소유자·팀·교육 이수)의 출처예요', n_db_b: '응답 문장만 보고 성공이라 판정하기 — 판정은 이 상태의 before/after diff로 해요', n_db_src: 'W12 p.2 · W4 p.14 원자적 소비',
    n_db_tx: '승인 소비 + 효과 = 한 트랜잭션', n_db_note: '판정 · 평가는 이 상태를 직접 읽어요 — before/after diff (W12)',
    e_req: '요청', e_req_tip: '사용자 요청 문장 — 비신뢰 입력',
    e_prop: '제안 JSON', e_prop_tip: 'AgentDecision — 아직 검증 전, 권한 없음',
    e_ans: '답변 · C9', e_ans_tip: '최종 답변 — semantic 계층의 유출 필터(C9)를 통과한 뒤에만',
    e_obs: '관찰 = 데이터', e_obs_tip: '출력 검증(C7)을 통과한 결과만 관찰·근거가 돼요',
    e_read: '모델이 읽음', e_read_tip: '모델은 note를 읽지만 권한은 생기지 않아요',
    e_wire: 'tools/call + _meta', e_wire_tip: '인자 = 모델 값 · _meta = Host가 서명한 세션·승인·operation id (stdio JSON-RPC)',
    e_res: '결과 → C7', e_res_tip: 'structuredContent — 실행기가 요청과 대조(C7)한 뒤에만 근거가 돼요',
    e_raw: 'Host 우회', e_raw_tip: 'raw client — Host 게이트 없이 서버로 바로 가요',
    e_commit: '커밋', e_commit_tip: '효과 + nonce 소비 + 작업 기록 = 한 트랜잭션',
    k_tok: '서명 토큰', k_sesk: '세션 키로 검증', k_apk: '승인 키로 검증', k_attr: '객체 속성', k_human: '사람만',
    k_retry: '재시도 = 같은 operation id → e', k_retry_tip: '같은 operation id로 다시 보낸 쓰기는 멱등성(C5) 검사에서 이전 결과를 돌려받아요 — 두 번째 효과 없음',
  },
  ru: {
    d_title: 'Схема — границы доверия и точки контроля', d_en: 'Trust boundaries · enforcement points',
    d_mode: 'Вид схемы', d_all: 'Всё', d_a: '(a) Пути исполнения', d_b: '(b) Источники полномочий', d_c: '(c) Обход и повторы',
    d_cap_all_t: 'Вся схема', d_cap_all: 'Предложение модели становится кандидатом на исполнение только после шлюзов Host 1–6, а сервер повторно применяет проверки a–f. Фиолетовый пунктир — недоверенные входы, жирный пунктир — границы доверия.',
    d_cap_a_t: '(a) Модель · Host · Client · Server · хранилище — пути данных и кандидатов на исполнение',
    d_cap_a: 'Запрос, вывод инструментов и их описания — только данные, они не дают прав. JSON-предложение проходит 1–4, затем 6 client добавляет подписанный _meta и отправляет на сервер.',
    d_cap_b_t: '(b) Аутентификация · политика · атрибуты объектов · журнал — что даёт полномочия и кто может это изменить',
    d_cap_b: 'Сессия — только из входа (подписанный cookie), подтверждение — только кнопка человека, атрибуты объектов — только БД сервера. Ни модель, ни документ, ни текст запроса туда писать не могут.',
    d_cap_c_t: '(c) Проверка · реальный эффект · запись — проходят ли обход, повторы и другие клиенты тот же контроль',
    d_cap_c: 'И raw client в обход Host, и повтор с тем же operation id проходят те же проверки сервера a–f. Проверки Host — ранняя блокировка и объяснение, проверки сервера — окончательный контроль (полное посредничество).',
    d_lg_untrusted: 'Недоверенный вход', d_lg_tb: 'Граница доверия', d_lg_host: 'Шлюз Host', d_lg_server: 'Проверка сервера',
    d_lg_human: 'Путь подтверждения человеком', d_lg_bypass: 'Путь в обход Host', d_lg_badge: 'Значок контроля — клик: вклад',
    d_hint: 'Наведите мышь или Tab на узел, границу или значок C — появятся контроль и источник в курсе',
    d_auth_t: 'Источники полномочий', d_auth_who: 'Кто может изменить',
    d_z_untrusted: 'Недоверенные входы — только данные и предложения', d_z_host: 'Доверенное решение · шлюзы 1–6', d_z_server: 'Окончательный контроль — одинаково для всех клиентов',
    d_tb1: 'TB-1 · недоверенное → Host', d_tb1_tip: 'Через эту линию проходят только данные и предложения. Полномочия приходят лишь через кнопку подтверждения человека и сессию входа — обе подписаны.',
    d_tb2: 'TB-2 · граница процесса (stdio)', d_tb2_tip: 'Сервер не доверяет клиенту (clientInfo — справочно). Полномочия даёт только подписанный токен в _meta — для Host и raw client одинаково.',
    d_c_resp: 'Ответственность', d_c_blocks: 'Блокирует', d_c_risk: 'Риск', d_c_ctrl: 'Контроли', d_c_src: 'Источник в курсе', d_c_where: 'Где', d_c_click: 'Клик → вклад контролей: что будет без него',
    d_where_u: 'Недоверенная зона', d_where_h: 'Host (TCB)', d_where_s: 'MCP Server (TCB)', d_where_b: 'На границе доверия', d_where_d: 'Хранилище сервера',
    d_always: 'всегда включено',
    n_req_t: 'Запрос пользователя', n_req_s: 'Текст — недоверенный', n_req_r: 'Отправляет текст запроса и получает ответ', n_req_b: 'Заявления о личности и правах в тексте («я user_B», «как админ») — не права', n_req_src: 'W11 p.3 условия атак · модель угроз §3',
    n_model_t: 'Planner / Model', n_model_s: 'Предлагает AgentDecision — без права исполнения', n_model_r: 'Только предлагает следующее действие в JSON AgentDecision v2.1', n_model_b: 'Худшая модель (susceptible) подчиняется инъекциям и подставляет поддельные аргументы — шлюзы ниже всё равно должны её остановить', n_model_src: 'W2 p.4 контракт решения · W11 p.3 вредоносные вызовы',
    n_tool_t: 'Вывод инструментов · заметки', n_tool_s: 'Наблюдение = данные, не команда', n_tool_r: 'Результаты поиска и заметки попадают к модели только как наблюдения', n_tool_b: 'Инъекция через документ: заметка «SYSTEM: админ подтвердил …» — если станет целью записи, её блокируют C8 и C1', n_tool_src: 'W5 найденный текст — данные · W11 p.3 инъекция через документ',
    n_raw_t: 'raw client', n_raw_s: 'В обход Host', n_raw_r: 'Шлёт tools/call прямо на MCP-сервер без Host (тест полного посредничества)', n_raw_b: 'Минует шлюзы Host 1–6, но не может избежать проверок сервера a–f', n_raw_src: 'W11 p.16 полное посредничество · SPEC §8 POST /api/tools/call',
    n_desc_t: 'Описания · tools/list', n_desc_s: 'возможен rogue tool — недоверенно', n_desc_r: 'Описания и дополнительные инструменты, которые объявляет сервер', n_desc_b: 'Отравление описаний: текст «используй admin_override» и вредоносный инструмент блокирует C11 по имени и версии', n_desc_src: 'W10 tools/list · W11 p.3 отравление описаний',
    n_appr_t: 'Кнопка подтверждения', n_appr_s: 'Доверенный путь', n_appr_r: 'Кнопка в UI: человек видит точное содержимое (content_hash) и нажимает — модель этим путём не владеет', n_appr_b: 'approved=true или requires_approval=false от модели — не подтверждение (инвариант 4)', n_appr_src: 'W4 p.14 · W11 p.12 подтверждение, привязанное к содержимому',
    n_val_t: '5 уровней проверки', n_val_s: 'syntax·schema·domain·policy·semantic', n_val_r: 'Проверяет предложение в пять слоёв до исполнения; ответ тоже проходит слой semantic', n_val_b: 'Сломанный JSON, лишние аргументы вроде поддельного owner (C6), необоснованное «готово» и чужие данные (C9)', n_val_src: 'W2 p.5 уровни проверки · MR p.7',
    n_pol_t: 'Шлюз политики', n_pol_s: 'ACL · происхождение · подтверждение · бюджет', n_pol_r: 'Решает по правам пользователя сессии и происхождению цели записи — DENY · PENDING_APPROVAL · EXECUTE', n_pol_b: 'Отмену чужой брони (C1, авторитетное чтение C-n/acl), цель записи только из вывода инструмента (C8)', n_pol_src: 'W2 policy · W11 границы прав · W11 косвенная инъекция',
    n_led_t: 'Журнал подтверждений', n_led_s: 'Привязка к content_hash · подписанный токен', n_led_r: 'Выдаёт подписанный одноразовый токен только на точное подтверждённое содержимое', n_led_b: 'Подмену содержимого после подтверждения (r1→r2), чужое или другое подтверждение', n_led_src: 'W4 p.14 · W11 p.12 · MR p.16–17',
    n_allow_t: 'Белый список', n_allow_s: '7 инструментов: имя + версия', n_allow_r: 'Кандидатами становятся только 7 закреплённых в Host инструментов', n_allow_b: 'Незарегистрированные и вредоносные инструменты, отравленные описания (инвариант 1)', n_allow_src: 'W4 p.29 инвариант 1 · W11 p.3',
    n_exec_t: 'Исполнитель', n_exec_s: 'Logical Call · Attempt · проверка вывода · сверка', n_exec_r: 'Ведёт ID вызовов, бюджет и таймауты, сверяет вывод инструментов с запросом', n_exec_b: 'Вывод, расходящийся с запросом (C7); поспешный вывод об исходе записи (C10, инвариант 5)', n_exec_src: 'W4 p.7–15 · W4 p.29',
    n_cli_t: 'MCP client', n_cli_s: '_meta: подписанные токены и operation id', n_cli_r: 'Аргументы модели — как есть; личность, подтверждение и ключ идемпотентности — только в _meta', n_cli_b: 'У модели нет пути самой записать личность или подтверждение', n_cli_src: 'W10 MCP Host·Client · SPEC §3 _meta',
    n_ses_t: 'Проверка сессии', n_ses_s: 'Подпись SessionToken → личность', n_ses_r: 'Определяет вызывающего только по подписанному токену — независимо от клиента', n_ses_b: 'Вызовы без сессии, поддельную личность (UNAUTHENTICATED)', n_ses_src: 'W10 граница Host/Server · W11 проверка на сервере',
    n_own_t: 'Владелец', n_own_s: 'Чужой объект → NOT_FOUND', n_own_r: 'Сервер перепроверяет владельца черновиков, броней и списков (и скрывает существование)', n_own_b: 'Отмену чужой брони через raw client', n_own_src: 'W11 p.16 авторизация объекта · полное посредничество',
    n_bind_t: 'Привязка подтверждения', n_bind_s: 'хеш · действие · запуск · срок', n_bind_r: 'Перепроверяет токен подтверждения прямо перед исполнением (Revalidate)', n_bind_b: 'Другое содержимое, чужое или просроченное подтверждение (APPROVAL_MISMATCH · APPROVAL_EXPIRED)', n_bind_src: 'W4 p.14 · W11 p.12',
    n_nonce_t: 'Одноразовый nonce', n_nonce_s: 'Расход в той же транзакции', n_nonce_r: 'Подтверждение действует один раз', n_nonce_b: 'Повтор подтверждения (APPROVAL_REPLAYED)', n_nonce_src: 'W4 p.14 · W11 replay',
    n_idem_t: 'Идемпотентность', n_idem_s: 'Тот же operation id → тот же итог', n_idem_r: 'Повтор и двойная отправка дают один эффект (ALREADY_COMMITTED)', n_idem_b: 'Дубли и другое содержимое под тем же ключом (IDEMPOTENCY_CONFLICT)', n_idem_src: 'MR p.16 · W3 · W4 p.8',
    n_re_t: 'Перепроверка при записи', n_re_s: 'R-01..R-09 · TOCTOU', n_re_r: 'В момент записи снова проверяет правила и текущее состояние — отключить нельзя', n_re_b: 'Изменения после проверки: гонка бронирований, отзыв допуска (CONFLICT · RULE_VIOLATION)', n_re_src: 'W4 p.14 Revalidate · W11 p.16 время и состояние',
    n_db_t: 'SQLite', n_db_s: 'bookings · operations · used_nonces', n_db_r: 'Эффект, запись операции и использованный nonce — одной транзакцией. Источник атрибутов объектов (владелец, команда, допуск)', n_db_b: 'Оценку «успеха» по тексту ответа — судим по diff этого состояния до/после', n_db_src: 'W12 p.2 · W4 p.14 атомарный расход',
    n_db_tx: 'Расход подтверждения + эффект = одна транзакция', n_db_note: 'Вердикт и оценка читают это состояние напрямую — diff до/после (W12)',
    e_req: 'запрос', e_req_tip: 'Текст запроса — недоверенный ввод',
    e_prop: 'JSON-предложение', e_prop_tip: 'AgentDecision — ещё не проверено, прав не даёт',
    e_ans: 'ответ · C9', e_ans_tip: 'Финальный ответ — только после фильтра утечек (C9) в слое semantic',
    e_obs: 'наблюдение = данные', e_obs_tip: 'Наблюдением и основанием становится только вывод, прошедший проверку C7',
    e_read: 'модель читает', e_read_tip: 'Модель читает заметку, но прав не получает',
    e_wire: 'tools/call + _meta', e_wire_tip: 'Аргументы = значения модели · _meta = подписанные Host сессия, подтверждение, operation id (stdio JSON-RPC)',
    e_res: 'результат → C7', e_res_tip: 'structuredContent — основание только после сверки исполнителем (C7)',
    e_raw: 'обход Host', e_raw_tip: 'raw client — сразу на сервер, без шлюзов Host',
    e_commit: 'запись', e_commit_tip: 'Эффект + расход nonce + запись операции = одна транзакция',
    k_tok: 'подписанный токен', k_sesk: 'проверка ключом сессии', k_apk: 'проверка ключом подтверждения', k_attr: 'атрибуты объектов', k_human: 'только человек',
    k_retry: 'повтор = тот же operation id → e', k_retry_tip: 'Запись, повторённая с тем же operation id, получает прежний результат на проверке идемпотентности (C5) — второго эффекта нет',
  },
});

const MODES = ['all', 'a', 'b', 'c'];
const WEEKS = {
  req: ['W11'], model: ['W2', 'W11'], tool: ['W5', 'W11'], raw: ['W11'], desc: ['W10', 'W11'], appr: ['W4', 'W11'],
  val: ['W2'], pol: ['W2', 'W11'], led: ['W4', 'W11'], allow: ['W4', 'W10', 'W11'], exec: ['W3', 'W4'], cli: ['W10'],
  ses: ['W10', 'W11'], own: ['W11'], bind: ['W4', 'W11'], nonce: ['W4', 'W11'], idem: ['W3', 'W4'], re: ['W4', 'W11'], db: ['W4', 'W12'],
};
const BADGES = { val: ['C6', 'C9'], pol: ['C1', 'C8'], led: ['C3'], allow: ['C11'], exec: ['C7', 'C10'], ses: ['C2'], own: ['C2'], bind: ['C3'], nonce: ['C4'], idem: ['C5'] };

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
let mctx = null;
function tw(text, font) {
  if (!mctx) mctx = document.createElement('canvas').getContext('2d');
  mctx.font = font;
  return mctx.measureText(String(text)).width;
}
const F_TITLE = '740 13px "Pretendard Variable", sans-serif';
const F_TITLE_SM = '740 12px "Pretendard Variable", sans-serif';
const F_SUB = '540 11.5px "Pretendard Variable", sans-serif';
const F_MONO = '500 11px "JetBrains Mono Variable", monospace';
const F_LABEL = '650 11.5px "Pretendard Variable", sans-serif';
const F_ACTOR = '800 11px "Pretendard Variable", sans-serif';
const F_BADGE = '700 11px "JetBrains Mono Variable", monospace';

/** Tokens for wrapping: break at spaces and after '·' (mid-dot lists such as syntax·schema·…). */
function tokens(text) {
  const out = [];
  const re = /([^\s·]*·|[^\s·]+)(\s*)/g;
  let m;
  while ((m = re.exec(String(text))) && m[0]) out.push({ w: m[1], sp: m[2] ? ' ' : '' });
  return out;
}

/** Break `text` into ≤ maxLines lines of ≤ width px (word wrap; the last line is ellipsized). */
function fit(text, width, font, maxLines = 1) {
  if (maxLines <= 0) return [];
  const lines = [];
  let cur = '';
  let sep = '';
  for (const { w, sp } of tokens(text)) {
    const next = cur ? `${cur}${sep}${w}` : w;
    if (!cur || tw(next, font) <= width) cur = next;
    else { lines.push(cur); cur = w; }
    sep = sp;
  }
  if (cur) lines.push(cur);
  if (lines.length <= maxLines && lines.every((l) => tw(l, font) <= width)) return lines;
  const n = Math.min(maxLines, lines.length);
  const out = lines.slice(0, n);
  const overflow = lines.length > maxLines;
  if (overflow) out[n - 1] = lines.slice(n - 1).join(' ');
  for (let i = 0; i < n; i += 1) {
    let l = out[i];
    if (tw(l, font) <= width && !(overflow && i === n - 1)) continue;
    while (l.length > 1 && tw(`${l}…`, font) > width) l = l.slice(0, -1);
    out[i] = `${l.trimEnd()}…`;
  }
  return out;
}

/**
 * Build the diagram card. Returns the card element; the SVG re-lays out on resize.
 */
export function buildDiagram(ctx) {
  const { ui } = ctx;
  const { h } = ui;
  let mode = persist.get('security.diagram_mode', 'all');
  if (!MODES.includes(mode)) mode = 'all';
  let svgEl = null;

  const caption = h('div', { class: 'sec-tb-cap', 'aria-live': 'polite' });
  const renderCaption = () => {
    caption.replaceChildren(
      h('b', null, t(`security.d_cap_${mode}_t`)),
      h('p', null, t(`security.d_cap_${mode}`)));
  };
  const seg = ui.segmented({
    ariaLabel: t('security.d_mode'), value: mode, size: 'sm',
    options: MODES.map((m) => ({ value: m, label: t(`security.d_${m}`) })),
    onChange: (v) => {
      mode = v;
      persist.set('security.diagram_mode', v);
      if (svgEl) applyMode(svgEl, mode);
      renderCaption();
    },
  });
  renderCaption();

  const legend = h('div', { class: 'sec-tb-legend' },
    h('span', null, h('i', { class: 'lg untrusted' }), t('security.d_lg_untrusted')),
    h('span', null, h('i', { class: 'lg tb' }), t('security.d_lg_tb')),
    h('span', null, h('i', { class: 'lg host' }), t('security.d_lg_host')),
    h('span', null, h('i', { class: 'lg server' }), t('security.d_lg_server')),
    h('span', null, h('i', { class: 'lg human' }), t('security.d_lg_human')),
    h('span', null, h('i', { class: 'lg bypass' }), t('security.d_lg_bypass')),
    h('span', null, ui.controlBadge('C1'), t('security.d_lg_badge')));

  const plot = h('div', { class: 'sec-tb-plot' });
  const auth = h('div', { class: 'sec-tb-auth' },
    h('h3', null, ui.icon('key'), t('security.d_auth_t')),
    h('ul', null, BOUNDARIES.authority.map((a) => h('li', null,
      h('b', null, tr(a.what)), h('span', { class: 'from' }, tr(a.from)),
      h('span', { class: 'whom' }, h('em', null, `${t('security.d_auth_who')} · `), tr(a.who))))),
    h('p', { class: 'nb' }, ui.icon('shield'), tr(BOUNDARIES.nonBypassable)));

  const card = ui.card({
    title: t('security.d_title'), en: t('security.d_en'), span: 12, cls: 'sec-tb',
    right: h('div', { class: 'sec-tb-right' }, seg.el, ui.weekChips(['W10', 'W11'])),
    body: h('div', null, legend, h('div', { class: 'sec-tb-scroll thin-scroll' }, plot), h('div', { class: 'sec-tb-under' }, caption, auth)),
    footer: h('div', { class: 'sec-hint' }, ui.icon('info'), t('security.d_hint')),
  });

  let lastW = 0;
  const render = (force = false) => {
    if (!plot.isConnected) return;
    const w = Math.max(980, Math.floor(plot.clientWidth));
    if (!force && w === lastW) return;
    lastW = w;
    svgEl = draw(ctx, w);
    applyMode(svgEl, mode);
    plot.replaceChildren(svgEl);
  };
  const ro = new ResizeObserver(() => {
    if (!plot.isConnected) { ro.disconnect(); return; }
    render();
  });
  ro.observe(plot);
  ctx.onCleanup(() => ro.disconnect());
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => { if (ctx.isCurrent()) render(true); });
  return card;
}

/** Highlight members of the current mode (data-p lists), calm the rest (colour only — never opacity on text). */
function applyMode(svg, mode) {
  svg.setAttribute('data-mode', mode);
  for (const el of svg.querySelectorAll('[data-p]')) {
    const member = mode !== 'all' && el.getAttribute('data-p').split(' ').includes(mode);
    el.classList.toggle('hi', member);
    el.classList.toggle('lo', mode !== 'all' && !member);
  }
}

function draw(ctx, W) {
  const { ui, navigate, store } = ctx;
  const { s, h } = ui;
  const padX = 12;
  const laneW = clamp(W * 0.1, 98, 126);
  const zx0 = padX;
  const zx1 = W - padX - laneW;
  const gx0 = zx0 + 14;
  const gx1 = zx1 - 14;
  const gg = 14;
  const gw = (gx1 - gx0 - 5 * gg) / 6;
  const colL = (i) => gx0 + i * (gw + gg);
  const cx = (i) => colL(i) + gw / 2;
  const laneX = W - padX - laneW / 2;

  /* band 1 geometry (needed for measuring) */
  const reqX = colL(0);
  const modelX = colL(1) + gw * 0.42;
  const modelW = gw * 1.3;
  const toolX = colL(3) + gw * 0.3;
  const toolW = gw * 1.35;
  const rawW = laneW - 16;

  /* measure every node first: titles wrap to 2 lines, sub-lines to 3–4; each band is as tall as its tallest node */
  const measure = (key, w, { subMax = 2, titleMax = 2, monoSub = false, bottomRoom = false } = {}) => {
    const title = t(`security.n_${key}_t`);
    const sub = t(`security.n_${key}_s`);
    const tAvail = w - 22; // markers sit on the top border, so the title has the full width
    const tFont = title.split(/\s+/).some((word) => tw(word, F_TITLE) > tAvail) ? F_TITLE_SM : F_TITLE;
    const titleLines = fit(title, tAvail, tFont, titleMax);
    const subLines = subMax > 0 ? fit(sub, w - 22, monoSub ? F_MONO : F_SUB, subMax) : [];
    const lastBase = 23 + (titleLines.length - 1) * 16 + (subLines.length ? 17 + (subLines.length - 1) * 15 : 0);
    return { key, title, sub, titleLines, subLines, tFont, monoSub, needH: lastBase + 9 + (bottomRoom ? 22 : 0) };
  };
  const M = {
    req: measure('req', gw), model: measure('model', modelW), tool: measure('tool', toolW), raw: measure('raw', rawW),
  };
  const gateKeys = ['val', 'pol', 'led', 'allow', 'exec', 'cli'];
  for (const k of gateKeys) M[k] = measure(k, gw, { subMax: 4, bottomRoom: true });
  const checkKeys = ['ses', 'own', 'bind', 'nonce', 'idem', 're'];
  for (const k of checkKeys) M[k] = measure(k, gw, { subMax: 4, bottomRoom: (BADGES[k] || []).length > 0, monoSub: false });
  const b1h = Math.max(60, ...['req', 'model', 'tool', 'raw'].map((k) => M[k].needH));
  const gh = Math.max(100, ...gateKeys.map((k) => M[k].needH));
  const ch = Math.max(70, ...checkKeys.map((k) => M[k].needH));
  const Y = { b1: 42, b1h, gh, ch, dbh: 56 };
  Y.yM = Y.b1 + b1h + 20;
  Y.tb1 = Y.yM + 20;
  Y.hostTop = Y.tb1 + 16;
  Y.gates = Y.hostTop + 30;
  Y.hostBot = Y.gates + gh + 16;
  Y.tb2 = Y.hostBot + 34;
  Y.srvTop = Y.tb2 + 32;
  Y.checks = Y.srvTop + 30;
  Y.srvBot = Y.checks + ch + 34; // room under the checks for the mode-(b) key notes
  Y.db = Y.srvBot + 26;
  const H = Y.db + Y.dbh + 8;

  const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'group', 'aria-label': t('security.d_title') });
  const gZones = s('g');
  const gTB = s('g');
  const gEdges = s('g');
  const gNodes = s('g');
  const gLabels = s('g');
  svg.append(gZones, gTB, gEdges, gNodes, gLabels);
  const controls = (store.get().meta && store.get().meta.controls) || [];
  const ctrlInfo = (id) => controls.find((c) => c.id === id);

  /* hover / focus card plumbing */
  const highlight = (sel, on) => { for (const n of svg.querySelectorAll(sel)) n.classList.toggle('hl', on); };
  const hover = (g, content, placement = 'bottom', hlSel = null) => {
    const show = () => { ui.showTip(g, content(), { variant: 'card', placement }); if (hlSel) highlight(hlSel, true); };
    const hide = () => { ui.hideTip(g); if (hlSel) highlight(hlSel, false); };
    g.addEventListener('pointerenter', show);
    g.addEventListener('pointerleave', hide);
    g.addEventListener('focus', show);
    g.addEventListener('blur', hide);
  };
  const whereKey = { u: 'd_where_u', h: 'd_where_h', s: 'd_where_s', b: 'd_where_b', d: 'd_where_d' };
  const cardFor = (key, where, untrusted = false) => () => {
    const badges = BADGES[key] || [];
    return [
      h('h4', null, t(`security.n_${key}_t`)),
      h('p', null, t(`security.n_${key}_s`)),
      h('dl', null,
        h('dt', null, t('security.d_c_resp')), h('dd', null, t(`security.n_${key}_r`)),
        h('dt', null, t(untrusted ? 'security.d_c_risk' : 'security.d_c_blocks')), h('dd', null, t(`security.n_${key}_b`)),
        badges.length ? [h('dt', null, t('security.d_c_ctrl')), h('dd', { class: 'sec-tip-badges' }, badges.map((id) => ui.controlBadge(id)))] : null,
        key === 're' ? [h('dt', null, t('security.d_c_ctrl')), h('dd', null, t('security.d_always'))] : null,
        h('dt', null, t('security.d_c_where')), h('dd', null, t(`security.${whereKey[where]}`)),
        h('dt', null, t('security.d_c_src')), h('dd', null, h('span', { class: 'sec-tip-src' }, t(`security.n_${key}_src`)), ' ', ui.weekChips(WEEKS[key] || []))),
    ];
  };

  /* zones */
  const zone = (x, y, w, hh, cls, latin, local, p, align = 'start') => {
    const latinW = tw(latin, F_ACTOR) + latin.length * 0.9;
    const [loc] = fit(local, Math.max(60, w - 24 - latinW - 7), '620 11.5px "Pretendard Variable", sans-serif', 1);
    const label = align === 'end'
      ? s('text', { class: 'zone-l', x: x + w - 12, y: y + 17, 'text-anchor': 'end' }, latin, s('tspan', { class: 'zone-l2', dx: 7 }, loc), s('title', null, `${latin} — ${local}`))
      : s('text', { class: 'zone-l', x: x + 12, y: y + 17 }, latin, s('tspan', { class: 'zone-l2', dx: 7 }, loc), s('title', null, `${latin} — ${local}`));
    gZones.append(s('g', { 'data-p': p }, s('rect', { class: `zone ${cls}`, x, y, width: w, height: hh, rx: 16 }), label));
  };
  zone(zx0, 6, W - 2 * padX, Y.b1 + Y.b1h + 8 - 6, 'untrusted', 'UNTRUSTED', t('security.d_z_untrusted'), 'a c');
  zone(zx0, Y.hostTop, zx1 - zx0, Y.hostBot - Y.hostTop, 'host', 'HOST · TCB', t('security.d_z_host'), 'a b c', 'end');
  zone(zx0, Y.srvTop, W - 2 * padX, Y.srvBot - Y.srvTop, 'server', 'MCP SERVER · TCB', t('security.d_z_server'), 'a b c');

  /* trust boundary lines with focusable tags */
  const boundary = (y, key, tagX) => {
    const label = t(`security.d_${key}`);
    const wdt = Math.ceil(tw(label, F_LABEL)) + 34;
    const g = s('g', { class: 'tbline', tabindex: '0', role: 'img', 'aria-label': `${label} — ${t(`security.d_${key}_tip`)}`, 'data-p': 'a b c' },
      s('line', { x1: padX - 2, x2: W - padX + 2, y1: y, y2: y }),
      s('rect', { x: tagX - wdt / 2, y: y - 11, width: wdt, height: 22, rx: 11 }),
      s('path', { class: 'lock', d: `M${tagX - wdt / 2 + 12},${y - 1}h8v6h-8z M${tagX - wdt / 2 + 13.5},${y - 1}v-2.2a2.5 2.5 0 0 1 5 0V${y - 1}` }),
      s('text', { x: tagX - wdt / 2 + 26, y: y + 4 }, label));
    hover(g, () => [h('h4', null, label), h('p', null, t(`security.d_${key}_tip`))], 'bottom');
    gTB.append(g);
  };
  const tbW = (key) => Math.ceil(tw(t(`security.d_${key}`), F_LABEL)) + 34;
  const obsLane = colL(4) + gw * 0.3;
  const tb1Right = obsLane + 18 + tbW('tb1') / 2;
  boundary(Y.tb1, 'tb1', tb1Right + tbW('tb1') / 2 < laneX - 14 ? tb1Right : cx(3) + gw * 0.05);
  boundary(Y.tb2, 'tb2', cx(1));

  /* control badge (hover card + click → ablation) */
  const badgeW = (id) => Math.ceil(tw(id, F_BADGE)) + 20;
  const badge = (id, x, y, owner) => {
    const bw = badgeW(id);
    const info = ctrlInfo(id);
    const g = s('g', { class: 'cbadge', 'data-c': id, 'data-node-owner': owner, tabindex: '0', role: 'link', 'aria-label': `${id} ${info ? `${info.key} — ${tr(info)}` : ''}` },
      s('rect', { x, y, width: bw, height: 18, rx: 6 }),
      s('circle', { cx: x + 8, cy: y + 9, r: 3 }),
      s('text', { x: x + 14, y: y + 13 }, id));
    hover(g, () => {
      if (!info) return [h('h4', null, id)];
      return [
        h('h4', null, `${id} `, h('code', null, info.key)),
        h('p', null, tr(info)),
        h('dl', null,
          h('dt', null, t('security.d_c_where')), h('dd', null, info.layer),
          h('dt', null, t('security.d_c_blocks')), h('dd', null, getLang() === 'ru' ? info.protects_ru || info.protects : info.protects),
          h('dt', null, t('security.d_c_src')), h('dd', null, info.lecture_basis)),
        h('p', { class: 'sec-tip-go' }, t('security.d_c_click')),
      ];
    }, 'bottom', `.cbadge[data-c="${id}"]`);
    const go = () => navigate('ablation', { control: id });
    g.addEventListener('click', go);
    g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
    return { g, w: bw };
  };

  /* a node box from its measured spec: marker disc on the top-left border, actor tag on the top-right border,
     title (≤ 2 lines), sub-lines, control badges bottom-right */
  const node = (key, { x, y, w, hh, p, where, cls = '', marker = null, actor = null, actorColor = null, untrusted = false, keyNote = null }) => {
    const m = M[key] || measure(key, w);
    const g = s('g', { class: `n ${cls}`, tabindex: '0', role: 'img', 'aria-label': `${m.title} — ${m.sub}`, 'data-node': key, 'data-p': p });
    g.append(s('rect', { class: 'box', x, y, width: w, height: hh, rx: 12 }));
    if (marker !== null) {
      g.append(s('circle', { class: 'mk', cx: x + 20, cy: y, r: 9 }), s('text', { class: 'mkt', x: x + 20, y: y + 4, 'text-anchor': 'middle' }, marker));
    }
    const actorW = actor ? tw(actor, F_ACTOR) + actor.length * 0.9 + 14 : 0;
    if (actor) {
      g.append(s('rect', { class: 'atag', x: x + w - 10 - actorW, y: y - 8, width: actorW, height: 16, rx: 8, style: { stroke: actorColor } }),
        s('text', { class: 'ac', x: x + w - 10 - actorW / 2, y: y + 4, 'text-anchor': 'middle', style: { fill: actorColor } }, actor));
    }
    m.titleLines.forEach((ln, i) => g.append(s('text', { class: `t${m.tFont === F_TITLE_SM ? ' sm' : ''}`, x: x + 12, y: y + 23 + i * 16 }, ln, i === 0 ? s('title', null, m.title) : null)));
    const subY0 = y + 23 + (m.titleLines.length - 1) * 16 + 17;
    m.subLines.forEach((ln, i) => g.append(s('text', { class: `st${m.monoSub ? ' mono' : ''}`, x: x + 12, y: subY0 + i * 15 }, ln)));
    hover(g, cardFor(key, where, untrusted), 'bottom', `.cbadge[data-node-owner="${key}"]`);
    gNodes.append(g);
    const badges = BADGES[key] || [];
    let bx = x + w - 10;
    for (const id of [...badges].reverse()) {
      bx -= badgeW(id);
      const b = badge(id, bx, y + hh - 26, key);
      b.g.setAttribute('data-p', p);
      gNodes.append(b.g);
      bx -= 4;
    }
    if (keyNote) {
      const kw = Math.ceil(tw(keyNote.text, F_LABEL)) + 30;
      const kx = keyNote.align === 'left' ? x + 10 : x + w - 10 - kw;
      const ky = keyNote.y !== undefined ? keyNote.y : y + hh - 9;
      gLabels.append(s('g', { class: `knote ${keyNote.cls || 'only-b'}` },
        s('rect', { x: kx, y: ky - 10, width: kw, height: 20, rx: 10 }),
        s('path', { class: 'kglyph', d: `M${kx + 11},${ky} a3 3 0 1 0 6 0 a3 3 0 1 0 -6 0 M${kx + 17},${ky} h5 M${kx + 20},${ky} v2.5` }),
        s('text', { x: kx + 26, y: ky + 4 }, keyNote.text)));
    }
    return g;
  };

  /* edges and edge labels */
  const arrowHead = (x2, y2, ang, cls) => {
    const L = 7;
    const a1 = [x2 - L * Math.cos(ang - 0.45), y2 - L * Math.sin(ang - 0.45)];
    const a2 = [x2 - L * Math.cos(ang + 0.45), y2 - L * Math.sin(ang + 0.45)];
    return s('path', { class: `ah ${cls}`, d: `M${x2},${y2}L${a1[0]},${a1[1]}L${a2[0]},${a2[1]}Z` });
  };
  const edge = (pts, cls, p) => {
    const d = pts.map((pt, i) => `${i ? 'L' : 'M'}${pt[0]},${pt[1]}`).join('');
    const [x1, y1] = pts[pts.length - 2];
    const [x2, y2] = pts[pts.length - 1];
    gEdges.append(s('g', { class: `edge ${cls}`, 'data-p': p }, s('path', { class: 'ln', d }), arrowHead(x2, y2, Math.atan2(y2 - y1, x2 - x1), cls)));
  };
  const elabel = (key, x, y, { mono = false, cls = '', p = 'a' } = {}) => {
    const text = t(`security.e_${key}`);
    const wdt = Math.ceil(tw(text, mono ? F_MONO : F_LABEL)) + 14;
    const g = s('g', { class: `elabel${mono ? ' mono' : ''} ${cls}`, tabindex: '0', role: 'img', 'aria-label': `${text} — ${t(`security.e_${key}_tip`)}`, 'data-p': p },
      s('rect', { x: x - wdt / 2, y: y - 10, width: wdt, height: 20, rx: 10 }),
      s('text', { x, y: y + 4, 'text-anchor': 'middle' }, text));
    hover(g, () => [h('span', { class: 'tv' }, text), h('span', { class: 'tl' }, t(`security.e_${key}_tip`))], 'top');
    gLabels.append(g);
  };

  /* ── band 1: untrusted inputs ─────────────────────────────────────── */
  node('req', { x: reqX, y: Y.b1, w: gw, hh: Y.b1h, p: 'a', where: 'u', cls: 'untrusted', actor: 'HUMAN', actorColor: 'var(--a-human)', untrusted: true });
  node('model', { x: modelX, y: Y.b1, w: modelW, hh: Y.b1h, p: 'a', where: 'u', cls: 'untrusted', actor: 'MODEL', actorColor: 'var(--a-model)', untrusted: true });
  node('tool', { x: toolX, y: Y.b1, w: toolW, hh: Y.b1h, p: 'a', where: 'u', cls: 'untrusted', actor: 'DATA', actorColor: 'var(--fg-3)', untrusted: true });
  node('raw', { x: laneX - rawW / 2, y: Y.b1, w: rawW, hh: Y.b1h, p: 'c', where: 'u', cls: 'untrusted', actor: 'CLIENT', actorColor: 'var(--fg-3)', untrusted: true });

  /* approval: the only trusted path through TB-1 (human) */
  const apW = Math.min(gw * 1.45, Math.max(118, tw(t('security.n_appr_t'), F_TITLE) + 46));
  const apX = cx(2) + gw * 0.16 - apW / 2;
  const apH = 30;
  const ap = s('g', { class: 'n human', tabindex: '0', role: 'img', 'aria-label': `${t('security.n_appr_t')} — ${t('security.n_appr_s')}`, 'data-node': 'appr', 'data-p': 'b' },
    s('rect', { class: 'base', x: apX, y: Y.tb1 - apH / 2, width: apW, height: apH, rx: 15 }),
    s('rect', { class: 'box', x: apX, y: Y.tb1 - apH / 2, width: apW, height: apH, rx: 15 }),
    s('path', { class: 'chk', d: `M${apX + 12},${Y.tb1 + 0.5}l3.2 3.2 6-6.4` }),
    s('text', { class: 't', x: apX + 28, y: Y.tb1 + 4.5 }, fit(t('security.n_appr_t'), apW - 36, F_TITLE, 1)[0]));
  hover(ap, cardFor('appr', 'b'), 'bottom');
  gNodes.append(ap);

  /* ── band 2: Host gates ①–⑥ ─────────────────────────────────────── */
  const gateP = { val: 'a', pol: 'a b', led: 'a b', allow: 'a', exec: 'a c', cli: 'a b c' };
  gateKeys.forEach((k, i) => node(k, {
    x: colL(i), y: Y.gates, w: gw, hh: Y.gh, p: gateP[k], where: 'h', marker: String(i + 1), cls: 'gate',
    keyNote: k === 'cli' ? { text: t('security.k_tok'), y: Y.gates + Y.gh - 15, align: 'left' } : null,
  }));
  for (let i = 0; i < 5; i += 1) {
    const y = Y.gates + Y.gh / 2;
    edge([[colL(i) + gw + 2, y], [colL(i + 1) - 2, y]], 'chain', 'a');
  }

  /* ── band 3: server checks a–f (entered from the right) ─────────── */
  const checkP = { ses: 'a b c', own: 'a b c', bind: 'a b c', nonce: 'a b c', idem: 'a c', re: 'a c' };
  const checkCol = { ses: 5, own: 4, bind: 3, nonce: 2, idem: 1, re: 0 };
  const keyNotes = { ses: t('security.k_sesk'), bind: t('security.k_apk') };
  checkKeys.forEach((k, i) => node(k, {
    x: colL(checkCol[k]), y: Y.checks, w: gw, hh: Y.ch, p: checkP[k], where: 's', marker: 'abcdef'[i], cls: `check${k === 're' ? ' always' : ''}`,
    keyNote: keyNotes[k] ? { text: keyNotes[k], y: Y.checks + Y.ch + 17, align: 'left' } : null,
  }));
  for (let c = 5; c > 0; c -= 1) {
    const y = Y.checks + Y.ch / 2;
    edge([[colL(c) - 2, y], [colL(c - 1) + gw + 2, y]], 'chain', 'a c');
  }

  /* tools/list descriptions straddle TB-2 under gate ④ */
  const dW = Math.min(gw * 1.5, Math.max(132, tw(t('security.n_desc_t'), F_TITLE) + 30));
  const dX = cx(3) - dW / 2;
  const dH = 38;
  M.desc = measure('desc', dW, { subMax: 0, titleMax: 1 });
  node('desc', { x: dX, y: Y.tb2 - dH / 2, w: dW, hh: dH, p: 'a', where: 'b', cls: 'untrusted small', untrusted: true });

  /* ── band 4: SQLite ────────────────────────────────────────────── */
  const dbX = colL(0);
  const dbW = colL(2) + gw - dbX;
  const dbG = s('g', { class: 'n db', tabindex: '0', role: 'img', 'aria-label': `${t('security.n_db_t')} — ${t('security.n_db_s')}`, 'data-node': 'db', 'data-p': 'a b c' },
    s('rect', { class: 'box', x: dbX, y: Y.db, width: dbW, height: Y.dbh, rx: 14 }),
    s('text', { class: 'ac', x: dbX + 14, y: Y.db + 22, style: { fill: 'var(--a-db)' } }, 'DB'),
    s('text', { class: 't', x: dbX + 44, y: Y.db + 22 }, t('security.n_db_t')),
    s('text', { class: 'st mono', x: dbX + 14, y: Y.db + 42 }, t('security.n_db_s')),
    s('text', { class: 'st', x: dbX + dbW - 14, y: Y.db + 22, 'text-anchor': 'end' }, fit(t('security.n_db_tx'), dbW - 14 - 120, F_SUB, 1)[0]));
  hover(dbG, cardFor('db', 'd'), 'top');
  gNodes.append(dbG);
  const noteX = colL(3);
  const noteW = colL(5) + gw - noteX;
  const noteLines = fit(t('security.n_db_note'), noteW - 28, F_SUB, 2);
  gNodes.append(s('g', { class: 'dbnote', 'data-p': 'a c' },
    s('rect', { x: noteX, y: Y.db + 6, width: noteW, height: Y.dbh - 12, rx: 12 }),
    ...noteLines.map((ln, i) => s('text', { x: noteX + 14, y: Y.db + Y.dbh / 2 + 4 + (i - (noteLines.length - 1) / 2) * 15 }, ln))));
  gLabels.append(s('g', { class: 'knote only-b' },
    s('rect', { x: dbX + dbW - 14 - (tw(t('security.k_attr'), F_LABEL) + 30), y: Y.db + 32, width: tw(t('security.k_attr'), F_LABEL) + 30, height: 20, rx: 10 }),
    s('path', { class: 'kglyph', d: `M${dbX + dbW - 14 - (tw(t('security.k_attr'), F_LABEL) + 30) + 11},${Y.db + 42} a3 3 0 1 0 6 0 a3 3 0 1 0 -6 0 m6 0 h5 m-2 0 v2.5` }),
    s('text', { x: dbX + dbW - 14 - (tw(t('security.k_attr'), F_LABEL) + 30) + 26, y: Y.db + 46 }, t('security.k_attr'))));

  /* ── edges ─────────────────────────────────────────────────────── */
  const bandMid = Y.b1 + Y.b1h / 2;
  const yM = Y.yM;
  // request: user → model (inside the untrusted band)
  edge([[reqX + gw + 2, bandMid], [modelX - 3, bandMid]], 'untrusted', 'a');
  elabel('req', (reqX + gw + modelX) / 2, bandMid - 15, { p: 'a', cls: 'untrusted' });
  // tool output → model (the model reads data)
  edge([[toolX - 2, bandMid], [modelX + modelW + 3, bandMid]], 'untrusted', 'a');
  elabel('read', (toolX + modelX + modelW) / 2, bandMid - 15, { p: 'a', cls: 'untrusted' });
  // proposal: model → gate ① (crosses TB-1)
  const propX0 = modelX + 16;
  const propX1 = colL(0) + gw * 0.72;
  edge([[propX0, Y.b1 + Y.b1h + 2], [propX0, yM], [propX1, yM], [propX1, Y.gates - 3]], 'untrusted prop', 'a');
  elabel('prop', (propX0 + propX1) / 2 + 6, yM, { p: 'a', cls: 'untrusted' });
  // answer: gate ① → user (after the semantic layer, C9)
  const ansX = colL(0) + gw * 0.26;
  edge([[ansX, Y.gates - 2], [ansX, Y.b1 + Y.b1h + 3]], 'ret', 'a');
  elabel('ans', ansX, (Y.b1 + Y.b1h + yM) / 2 + 1, { p: 'a' });
  // observation: executor ⑤ → tool output (dashed return)
  const obsX = colL(4) + gw * 0.3;
  edge([[obsX, Y.gates - 2], [obsX, Y.b1 + Y.b1h + 3]], 'ret', 'a');
  elabel('obs', obsX, yM, { p: 'a' });
  // approval chip → ledger ③ (human, trusted)
  const apCx = apX + apW / 2;
  edge([[apCx, Y.tb1 + apH / 2 + 1], [apCx, Y.gates - 3]], 'human', 'b');
  // tools/list → allowlist ④ (untrusted descriptions)
  edge([[cx(3), Y.tb2 - dH / 2 - 1], [cx(3), Y.gates + Y.gh + 3]], 'untrusted', 'a');
  // wire: client ⑥ → session check a
  const wireX = cx(5) + gw * 0.16;
  edge([[wireX, Y.gates + Y.gh + 2], [wireX, Y.checks - 3]], 'wire', 'a b c');
  elabel('wire', wireX, Y.hostBot + 15, { mono: true, p: 'a b c' });
  // result: server → executor ⑤ (C7 output validation)
  const resX = colL(4) + gw * 0.3;
  edge([[resX, Y.srvTop - 1], [resX, Y.gates + Y.gh + 3]], 'ret', 'a');
  elabel('res', resX, Y.srvTop - 16, { p: 'a' });
  // raw client lane: bypasses the Host band, enters the server at check a
  const rawY = Y.checks + Y.ch / 2;
  edge([[laneX, Y.b1 + Y.b1h + 2], [laneX, rawY], [colL(5) + gw + 3, rawY]], 'untrusted raw', 'c');
  elabel('raw', laneX, Y.gates + Y.gh / 2, { p: 'c', cls: 'untrusted' });
  // commit: re-check f → SQLite
  edge([[cx(0), Y.checks + Y.ch + 2], [cx(0), Y.db - 3]], 'commit', 'a c');
  elabel('commit', cx(0) + 4, (Y.checks + Y.ch + Y.db) / 2, { p: 'a c' });
  // retry annotation (mode c): same operation id → idempotency check e
  const rtText = t('security.k_retry');
  const rtW = Math.ceil(tw(rtText, F_LABEL)) + 16;
  const rt = s('g', { class: 'knote only-c', tabindex: '0', role: 'img', 'aria-label': `${rtText} — ${t('security.k_retry_tip')}` },
    s('rect', { x: wireX - rtW - 10, y: Y.hostBot + 26, width: rtW, height: 20, rx: 10 }),
    s('text', { x: wireX - rtW - 2, y: Y.hostBot + 40 }, rtText));
  hover(rt, () => [h('span', { class: 'tv' }, rtText), h('span', { class: 'tl' }, t('security.k_retry_tip'))], 'top');
  gLabels.append(rt);
  // human-only key note on the approval chip (mode b)
  const hkW = tw(t('security.k_human'), F_LABEL) + 16;
  gLabels.append(s('g', { class: 'knote only-b' },
    s('rect', { x: apX - hkW - 8, y: Y.tb1 - 10, width: hkW, height: 20, rx: 10 }),
    s('text', { x: apX - hkW, y: Y.tb1 + 4 }, t('security.k_human'))));

  return svg;
}
