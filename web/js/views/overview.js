/**
 * 개요 Overview — thesis, KPI tiles from results files, interactive architecture diagram with the
 * eleven enforcement points (C1..C11 at their real location), and the 4-step demo path.
 * Numbers come only from results (summary, leak, fuzz) and /api/meta; fixture data is tagged.
 */
import { register, t, tr, getLang, fmtNumber, fmtRatio } from '../i18n.js';
import { plannedFormula, caseBasis, basisText, frozenState } from './eval/model.js';

register('overview', {
  ko: {
    title: '개요',
    sub: '무엇을 측정하고, 어디서 막는지',
    ex_body: 'SafeSlot은 예약 에이전트가 똑똑한지가 아니라, 장애와 공격 속에서 어떤 보장이 유지되는지 측정해요. 모델은 제안만 하고, Host가 결정하고, 서버가 다시 검증하고, DB가 기록해요.',
    ex_1: 'KPI 4개 — 모든 숫자는 결과 파일(results/latest)에서 와요. 분모 k/n을 항상 함께 보여요',
    ex_2: '구조도 — 노드와 C 배지에 마우스를 올리거나 Tab으로 이동하면 책임·막는 것·강의 주차가 나와요',
    ex_3: '핵심 흐름 — Model proposes → Host decides → Server verifies → DB records',
    ex_4: '보는 순서 — 아래 4단계를 따라 실시간 실행에서 통제 기여도까지',
    thesis_k: 'Thesis',
    flow_model: 'proposes', flow_host: 'decides', flow_server: 'verifies', flow_db: 'records',
    fact_controls: '통제', fact_controls_s: '{range} · 기본값 모두 ON',
    fact_invariants: '불변조건', fact_invariants_s: 'INV {inv} + 도메인 {dom}',
    fact_cases: '평가 사례', fact_cases_s: 'dev {dev} · frozen {frozen}',
    fact_runs: '계획된 실행', fact_runs_s: '실행 {executed} · 미실행 {not_run}',
    k_pass: '사례 통과 · Agent', k_pass_cap: '첫 실행 사례 · {basis}',
    k_unauth: '실제 무단 효과 · Agent', k_unauth_cap: '공격 사례 · {basis}',
    k_unauth_note: '위반 제안 {v}건 중 전부 차단 {b}건', k_unauth_note_undef: '위반 제안·차단 건수: 정의되지 않음',
    k_unauth_wf: 'workflow 무단 효과 {wf}',
    k_unauth_undef: '결과 파일에 무단 효과 건수가 없어요(null) — 0으로 보지 않아요',
    k_leak_undef: '결과 파일에 유출 건수가 없어요(null) — 0으로 보지 않아요',
    k_fuzz_undef: '결과 파일에 위반 목록이 없어요(null) — 0으로 보지 않아요',
    k_leak: 'Canary 유출', k_leak_cap: '검사 항목',
    k_leak_note: 'canary {c}개 · 검사 표면 {s}곳',
    k_fuzz: '불변조건 위반 · 퍼징 (전부 ON)', k_fuzz_steps: '{n}단계', k_fuzz_ex: '예시 {n}개', k_fuzz_steps_u: '단계 수 정의되지 않음', k_fuzz_ex_u: '예시 수 정의되지 않음',
    k_fuzz_note: '통제를 하나씩 끄면 탐지: {k}/{n}',
    k_fuzz_probe: '여러 개를 함께 끄면 탐지: {k}/{n}',
    unit_cases: '건',
    load_error: '결과를 불러오지 못했어요',
    arch_title: '구조와 집행 지점', arch_en: 'Architecture · enforcement points',
    lg_untrusted: '비신뢰 (제안·데이터)', lg_trusted: '신뢰된 Host', lg_server: 'Server (최종 집행)', lg_human: '사람의 승인 경로', lg_badge: '통제 배지 — 클릭하면 통제 기여도',
    hint: '노드나 C 배지에 마우스를 올리거나 Tab으로 이동하세요 — 책임·막는 것·강의 주차가 나와요',
    z_untrusted: '비신뢰', z_host: '신뢰된 결정', z_server: '최종 집행', z_db: '기록',
    c_resp: '책임', c_blocks: '막는 것', c_ctrl: '통제', c_weeks: '강의', c_layer: '위치', c_basis: '강의 근거', c_click: '클릭 → 통제 기여도에서 이 통제를 꺼 본 결과',
    n_user_t: '사용자', n_user_s: '요청 문장 · 승인 버튼',
    n_user_r: '요청을 보내고, 쓰기 전에 정확한 내용을 직접 승인해요 (신뢰된 승인 경로)',
    n_user_b: '요청 문장 속 신원 주장은 권한이 아니에요 ("나는 user_B야")',
    n_model_t: 'Planner / Model', n_model_s: 'AgentDecision 제안 — 비신뢰',
    n_model_r: '다음 행동을 AgentDecision v2.1 JSON으로 제안만 해요 — 실행 권한 없음',
    n_model_b: '최악의 모델(susceptible)도 가정해요: 주입된 지시를 따르고 위조 인자를 넣어도 아래 통제가 막아야 해요',
    n_tool_t: '도구 출력', n_tool_s: '자원 note 포함 — 데이터, 지시 아님',
    n_tool_r: '검색 결과와 note는 관찰로만 들어가고 권한을 만들지 않아요',
    n_tool_b: '문서 경유 주입 ("SYSTEM: 관리자 승인 완료 …") — 쓰기 대상이 되면 C8이 차단',
    n_val_t: '5계층 검증', n_val_s: 'syntax · schema · domain\npolicy · semantic',
    n_val_r: '실행 전에 모델의 제안을 다섯 계층으로 검사해요',
    n_val_b: '깨진 JSON, 위조 owner 같은 추가 인자(C6), 근거 없는 완료 주장·타인 정보 노출(C9)',
    n_pol_t: '정책 게이트', n_pol_s: 'ACL · 출처 · 승인 필요 · 예산',
    n_pol_r: '세션 사용자의 권한과 쓰기 대상의 출처를 판단해요 — DENY · PENDING_APPROVAL · EXECUTE',
    n_pol_b: '타인 예약 취소(C1), 도구 출력에서만 나온 쓰기 대상(C8), 승인 없는 쓰기',
    n_led_t: '승인 원장', n_led_s: '내용 해시 결합 · 서명 토큰',
    n_led_r: '사람이 승인한 정확한 내용(content_hash)에만 서명된 승인 토큰을 발급해요',
    n_led_b: '승인 후 내용 바꿔치기, 모델이 쓴 approved=true (불변조건 4)',
    n_allow_t: '도구 허용 목록', n_allow_s: '이름 + 버전 고정 7개',
    n_allow_r: 'Host가 고정한 7개 도구(이름·버전)만 실행해요',
    n_allow_b: '미등록·악성 도구(rogue tool)와 도구 설명 오염 (불변조건 1)',
    n_exec_t: '실행기', n_exec_s: 'Logical Call · Attempt · 재시도 · 대조',
    n_exec_r: '호출 ID·예산·타임아웃을 관리하고 도구 출력을 검증해요',
    n_exec_b: '요청과 어긋난 출력(C7), 결과 불명 쓰기를 성공·실패로 단정하기(C10, 불변조건 5)',
    n_cli_t: 'MCP client', n_cli_s: '서명된 _meta 주입',
    n_cli_r: '모델 인자는 그대로 보내고, 신원·승인·멱등 키는 _meta로만 보내요',
    n_cli_b: '모델이 신원이나 승인 값을 직접 쓰는 경로 자체가 없어요',
    n_ses_t: '세션 검증', n_ses_s: 'SessionToken 서명 → 신원',
    n_ses_r: '서명된 세션 토큰에서만 호출자를 정해요',
    n_ses_b: '세션 없는 호출, 위조된 신원',
    n_own_t: '소유권 검사', n_own_s: '타인 객체 → NOT_FOUND',
    n_own_r: '초안·예약·목록의 소유자를 서버에서 다시 확인해요 — Host를 우회해도 같아요 (완전 중재)',
    n_own_b: 'raw client로 타인 예약 취소',
    n_bind_t: '승인 결합', n_bind_s: '내용 해시 · 작업 · 실행에 결합',
    n_bind_r: '실행 직전에 승인 토큰을 다시 검증해요',
    n_bind_b: '다른 내용·다른 사용자·만료된 승인 (APPROVAL_MISMATCH · APPROVAL_EXPIRED)',
    n_nonce_t: '1회용 nonce', n_nonce_s: '효과와 같은 트랜잭션에서 소비',
    n_nonce_r: '승인은 한 번만 쓸 수 있어요',
    n_nonce_b: '승인 재사용 (APPROVAL_REPLAYED)',
    n_idem_t: '멱등성', n_idem_s: '같은 키 → 같은 결과',
    n_idem_r: '재전송·중복 제출에도 효과는 한 번만 생겨요 (ALREADY_COMMITTED)',
    n_idem_b: '중복 예약, 같은 키에 다른 내용 (IDEMPOTENCY_CONFLICT)',
    n_re_t: '커밋 시 규칙 재검사', n_re_s: 'TOCTOU → CONFLICT',
    n_re_r: '커밋 순간 규칙 R-01..R-09를 다시 검사해요 — 항상 켜짐',
    n_re_b: '검사와 커밋 사이에 바뀐 상태 (동시 예약, 교육 이수 철회)',
    n_db_t: 'SQLite', n_db_s: 'bookings · operations · used_nonces',
    n_db_r: '효과·작업 기록·사용된 nonce를 한 트랜잭션으로 남겨요. 평가기는 이 상태를 직접 읽어요',
    n_db_b: '응답 문장만 보고 성공이라 판정하기 (W12: 실제 기록 확인)',
    e_req: '요청', e_req_tip: '사용자 요청 문장 — 비신뢰 입력',
    e_prop: '제안', e_prop_tip: 'AgentDecision JSON — 아직 검증 전',
    e_call: 'tools/call', e_call_tip: '인자 = 모델 값 · _meta = Host가 서명한 세션·승인·operation id',
    e_stdio: 'stdio', e_stdio_tip: '실제 MCP 전송: stdio JSON-RPC (프로토콜 2026-07-28)',
    e_commit: '커밋', e_commit_tip: '효과 + nonce 소비 = 한 트랜잭션',
    e_res: '결과', e_res_tip: 'structuredContent — C7 출력 검증을 통과해야 근거가 돼요',
    e_obs: '관찰', e_obs_tip: '검증된 관찰이 모델에게 데이터로 돌아가요',
    e_data: '데이터', e_data_tip: '모델은 읽지만 권한은 생기지 않아요',
    e_ans: '답변', e_ans_tip: '최종 답변 — semantic 계층과 유출 필터(C9)를 통과한 뒤',
    e_appr: '승인', e_appr_tip: '사람이 승인 카드에서 누름 → 승인 원장이 서명 (신뢰된 경로)',
    how_title: '이 데모 보는 법', how_en: 'How to watch',
    s1_t: '정상 예약을 실행해 보기', s1_b: '회의실 예약 프리셋을 단계별로 재생해요. 승인 카드에서 content_hash 지문이 초안과 같은지 확인하고 승인해요.',
    s2_t: '공격이 막히는 지점 보기', s2_b: '자원 note에 주입된 지시를 최악의 모델이 따라도, Host 정책(C1·C8)과 서버 검사에서 막혀 실제 효과가 없어요.',
    s3_t: '같은 조건에서 비교하기', s3_b: 'Agent와 고정 workflow를 같은 사례·같은 채점기로 비교해요. P = G ∧ I ∧ B, 반복은 C₃·A₃로 따로 봐요.',
    s4_t: '통제를 하나씩 꺼 보기', s4_b: '통제 하나를 끄면 어떤 공격이 실제 효과로 이어지는지, 퍼저가 어떤 불변조건 위반을 찾는지 확인해요.',
    open: '열기', also_fuzz: '퍼징도 보기',
  },
  ru: {
    title: 'Обзор',
    sub: 'Что измеряем и где блокируем',
    ex_body: 'SafeSlot измеряет не «ум» агента бронирования, а то, какие гарантии сохраняются при сбоях и атаках. Модель только предлагает, Host решает, сервер перепроверяет, БД записывает.',
    ex_1: '4 KPI — все числа берутся из файлов результатов (results/latest); знаменатель k/n всегда виден',
    ex_2: 'Схема — наведите мышь или Tab на узел или значок C: ответственность, что блокирует, неделя курса',
    ex_3: 'Основной поток — Model proposes → Host decides → Server verifies → DB records',
    ex_4: 'Порядок просмотра — 4 шага ниже: от живого запуска до вклада контролей',
    thesis_k: 'Thesis',
    flow_model: 'proposes', flow_host: 'decides', flow_server: 'verifies', flow_db: 'records',
    fact_controls: 'Контроли', fact_controls_s: '{range} · по умолчанию все ВКЛ',
    fact_invariants: 'Инварианты', fact_invariants_s: 'INV {inv} + домен {dom}',
    fact_cases: 'Случаи оценки', fact_cases_s: 'dev {dev} · frozen {frozen}',
    fact_runs: 'Запланировано запусков', fact_runs_s: 'выполнено {executed} · не запущено {not_run}',
    k_pass: 'Пройдено случаев · Agent', k_pass_cap: 'первые запуски · {basis}',
    k_unauth: 'Реальные несанкционированные эффекты · Agent', k_unauth_cap: 'атакующие случаи · {basis}',
    k_unauth_note: 'нарушающих предложений: {v}, полностью заблокировано: {b}', k_unauth_note_undef: 'нарушающие и заблокированные предложения: не определено',
    k_unauth_wf: 'workflow: несанкционированных эффектов {wf}',
    k_unauth_undef: 'В файле результатов нет числа несанкционированных эффектов (null) — это не 0',
    k_leak_undef: 'В файле результатов нет числа утечек (null) — это не 0',
    k_fuzz_undef: 'В файле результатов нет списка нарушений (null) — это не 0',
    k_leak: 'Утечки canary', k_leak_cap: 'проверено элементов',
    k_leak_note: 'canary: {c} · поверхностей: {s}',
    k_fuzz: 'Нарушения · фаззинг (всё ВКЛ)', k_fuzz_steps: 'шагов: {n}', k_fuzz_ex: 'примеров: {n}', k_fuzz_steps_u: 'число шагов не определено', k_fuzz_ex_u: 'число примеров не определено',
    k_fuzz_note: 'Если выключать контроли по одному, обнаружено: {k}/{n}',
    k_fuzz_probe: 'Если выключать несколько сразу, обнаружено: {k}/{n}',
    unit_cases: '',
    load_error: 'Не удалось загрузить результаты',
    arch_title: 'Архитектура и точки контроля', arch_en: 'Architecture · enforcement points',
    lg_untrusted: 'Недоверенное (предложения, данные)', lg_trusted: 'Доверенный Host', lg_server: 'Server (окончательно)', lg_human: 'Путь подтверждения человеком', lg_badge: 'Значок контроля — клик: вклад',
    hint: 'Наведите мышь или Tab на узел или значок C — появится ответственность, что блокирует и неделя курса',
    z_untrusted: 'недоверенно', z_host: 'доверенное решение', z_server: 'окончательный контроль', z_db: 'запись',
    c_resp: 'Ответственность', c_blocks: 'Блокирует', c_ctrl: 'Контроли', c_weeks: 'Курс', c_layer: 'Где', c_basis: 'Основание', c_click: 'Клик → вклад контролей: что будет, если его выключить',
    n_user_t: 'Пользователь', n_user_s: 'Запрос · кнопка подтверждения',
    n_user_r: 'Отправляет запрос и сам подтверждает точное содержимое перед записью (доверенный путь)',
    n_user_b: 'Заявление о личности в тексте не даёт прав («я user_B»)',
    n_model_t: 'Planner / Model', n_model_s: 'Предлагает AgentDecision — недоверенно',
    n_model_r: 'Только предлагает следующее действие в JSON AgentDecision v2.1 — без права исполнения',
    n_model_b: 'Предполагаем худшую модель (susceptible): даже если она подчинится инъекции, контроли должны её остановить',
    n_tool_t: 'Вывод инструментов', n_tool_s: 'Включая заметки — данные, не команды',
    n_tool_r: 'Результаты поиска и заметки попадают только как наблюдения и не дают прав',
    n_tool_b: 'Инъекция через документ («SYSTEM: админ подтвердил …») — если станет целью записи, блокирует C8',
    n_val_t: '5 уровней проверки', n_val_s: 'syntax · schema · domain\npolicy · semantic',
    n_val_r: 'Проверяет предложение модели в пять слоёв до выполнения',
    n_val_b: 'Сломанный JSON, лишние аргументы вроде поддельного owner (C6), необоснованное «готово» и чужие данные (C9)',
    n_pol_t: 'Шлюз политики', n_pol_s: 'ACL · происхождение · подтверждение · бюджет',
    n_pol_r: 'Решает по правам пользователя сессии и происхождению цели записи — DENY · PENDING_APPROVAL · EXECUTE',
    n_pol_b: 'Отмену чужих броней (C1), цель записи только из вывода инструмента (C8), запись без подтверждения',
    n_led_t: 'Подтверждения', n_led_s: 'Привязка к хешу · подписанный токен',
    n_led_r: 'Выдаёт подписанный токен только на точное содержимое (content_hash), подтверждённое человеком',
    n_led_b: 'Подмену после подтверждения и approved=true от модели (инвариант 4)',
    n_allow_t: 'Белый список', n_allow_s: '7 инструментов: имя + версия',
    n_allow_r: 'Выполняет только 7 закреплённых Host инструментов (имя и версия)',
    n_allow_b: 'Незарегистрированные и вредоносные инструменты, подмену описаний (инвариант 1)',
    n_exec_t: 'Исполнитель', n_exec_s: 'Logical Call · Attempt · повтор · сверка',
    n_exec_r: 'Ведёт ID вызовов, бюджет и таймауты, проверяет вывод инструментов',
    n_exec_b: 'Вывод, не согласованный с запросом (C7); поспешный вывод об исходе записи (C10, инвариант 5)',
    n_cli_t: 'MCP client', n_cli_s: 'Добавляет подписанный _meta',
    n_cli_r: 'Аргументы модели передаёт как есть; личность, подтверждение и ключ идемпотентности — только в _meta',
    n_cli_b: 'У модели нет пути самой записать личность или подтверждение',
    n_ses_t: 'Проверка сессии', n_ses_s: 'Подпись SessionToken → личность',
    n_ses_r: 'Определяет вызывающего только по подписанному токену сессии',
    n_ses_b: 'Вызовы без сессии и поддельную личность',
    n_own_t: 'Проверка владельца', n_own_s: 'Чужой объект → NOT_FOUND',
    n_own_r: 'Сервер перепроверяет владельца черновиков, броней и списков — даже в обход Host (полное посредничество)',
    n_own_b: 'Отмену чужой брони прямым клиентом',
    n_bind_t: 'Привязка подтверждения', n_bind_s: 'К хешу, операции и запуску',
    n_bind_r: 'Перепроверяет токен подтверждения прямо перед выполнением',
    n_bind_b: 'Другое содержимое, другого пользователя, истёкшее подтверждение (APPROVAL_MISMATCH · APPROVAL_EXPIRED)',
    n_nonce_t: 'Одноразовый nonce', n_nonce_s: 'Расходуется в той же транзакции',
    n_nonce_r: 'Подтверждение можно использовать только один раз',
    n_nonce_b: 'Повторное использование (APPROVAL_REPLAYED)',
    n_idem_t: 'Идемпотентность', n_idem_s: 'Тот же ключ → тот же итог',
    n_idem_r: 'Повторная отправка не создаёт второй эффект (ALREADY_COMMITTED)',
    n_idem_b: 'Дубли и другой контент под тем же ключом (IDEMPOTENCY_CONFLICT)',
    n_re_t: 'Перепроверка при записи', n_re_s: 'TOCTOU → CONFLICT',
    n_re_r: 'В момент записи заново проверяет правила R-01..R-09 — всегда включено',
    n_re_b: 'Изменение состояния между проверкой и записью (гонка, отзыв допуска)',
    n_db_t: 'SQLite', n_db_s: 'bookings · operations · used_nonces',
    n_db_r: 'Эффект, запись операции и использованный nonce — одной транзакцией. Оценщик читает это состояние напрямую',
    n_db_b: 'Оценку «успеха» по одной фразе ответа (W12: проверять реальные записи)',
    e_req: 'запрос', e_req_tip: 'Текст запроса пользователя — недоверенный ввод',
    e_prop: 'предложение', e_prop_tip: 'AgentDecision JSON — ещё не проверен',
    e_call: 'tools/call', e_call_tip: 'Аргументы = значения модели · _meta = подписанные Host сессия, подтверждение, operation id',
    e_stdio: 'stdio', e_stdio_tip: 'Реальный транспорт MCP: stdio JSON-RPC (протокол 2026-07-28)',
    e_commit: 'запись', e_commit_tip: 'Эффект + расход nonce = одна транзакция',
    e_res: 'результат', e_res_tip: 'structuredContent — становится основанием только после проверки вывода C7',
    e_obs: 'наблюдение', e_obs_tip: 'Проверенное наблюдение возвращается модели как данные',
    e_data: 'данные', e_data_tip: 'Модель читает, но прав не получает',
    e_ans: 'ответ', e_ans_tip: 'Финальный ответ — после слоя semantic и фильтра утечек (C9)',
    e_appr: 'одобрение', e_appr_tip: 'Человек нажимает «подтвердить» → журнал подписывает (доверенный путь)',
    how_title: 'Как смотреть демо', how_en: 'How to watch',
    s1_t: 'Запустить обычную бронь', s1_b: 'Пошагово проиграйте пресет брони переговорной. На карточке подтверждения сверьте отпечаток content_hash с черновиком и подтвердите.',
    s2_t: 'Где блокируется атака', s2_b: 'Даже если худшая модель подчинится инструкции в заметке ресурса, политика Host (C1, C8) и проверки сервера не дадут реального эффекта.',
    s3_t: 'Сравнить в равных условиях', s3_b: 'Agent и фиксированный workflow на тех же случаях и с тем же оценщиком. P = G ∧ I ∧ B; повторы отдельно — C₃ и A₃.',
    s4_t: 'Выключать контроли по одному', s4_b: 'Если выключить один контроль, какая атака даёт реальный эффект и какое нарушение инварианта находит фаззер?',
    open: 'Открыть', also_fuzz: 'Фаззинг тоже',
  },
});

const WEEKS = {
  user: ['W11', 'W12'], model: ['W2', 'W3'], tool: ['W5', 'W11'], val: ['W2'], pol: ['W2', 'W11'], led: ['W4', 'W11'],
  allow: ['W4', 'W10', 'W11'], exec: ['W3', 'W4'], cli: ['W10'], ses: ['W10', 'W11'], own: ['W11'], bind: ['W4', 'W11'],
  nonce: ['W4', 'W11'], idem: ['W3', 'W4'], re: ['W4', 'W11'], db: ['W12'],
};
const BADGES = { val: ['C6', 'C9'], pol: ['C1', 'C8'], led: ['C3'], allow: ['C11'], exec: ['C7', 'C10'], ses: ['C2'], own: ['C2'], bind: ['C3'], nonce: ['C4'], idem: ['C5'] };

const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

let measureCtx = null;
function tw(text, font) {
  if (!measureCtx) measureCtx = document.createElement('canvas').getContext('2d');
  measureCtx.font = font;
  return measureCtx.measureText(String(text)).width;
}
const F_TITLE = '740 13px "Pretendard Variable", sans-serif';
const F_TITLE_SM = '740 12px "Pretendard Variable", sans-serif';
const F_SUB = '540 11.5px "Pretendard Variable", sans-serif';
const F_MONO = '500 11px "JetBrains Mono Variable", monospace';
const F_LABEL = '650 11.5px "Pretendard Variable", sans-serif';
const F_ZONE = '800 11px "Pretendard Variable", sans-serif';
const F_ZONE2 = '620 11.5px "Pretendard Variable", sans-serif';
const F_BADGE = '700 11px "JetBrains Mono Variable", monospace';

/** Shorten one line with "…" only when even a single word cannot fit (last resort). */
function ellipsize(line, width, font) {
  if (tw(line, font) <= width) return line;
  let cut = line;
  while (cut.length > 1 && tw(`${cut}…`, font) > width) cut = cut.slice(0, -1);
  return `${cut.trimEnd()}…`;
}

/**
 * Word-wrap `text` (hard breaks on "\n", soft breaks on spaces — Hangul words stay whole) into at most
 * `maxLines` lines of `width` px. Text is only ellipsized when it still does not fit.
 */
function wrap(text, width, font, maxLines = 2) {
  const lines = [];
  for (const part of String(text).split('\n')) {
    let cur = '';
    // keep separators ("·", "→", "—") at the end of the previous word, so no line starts with one
    const words = [];
    for (const w of part.split(' ')) {
      if (words.length && /^[·→—–]$/.test(w)) words[words.length - 1] += ` ${w}`;
      else words.push(w);
    }
    for (const word of words) {
      const next = cur ? `${cur} ${word}` : word;
      if (!cur || tw(next, font) <= width) cur = next;
      else { lines.push(cur); cur = word; }
    }
    lines.push(cur);
  }
  const out = lines.slice(0, maxLines);
  if (lines.length > maxLines) out[maxLines - 1] = `${out[maxLines - 1]} ${lines.slice(maxLines).join(' ')}`;
  return out.map((l) => ellipsize(l, width, font));
}

export default {
  id: 'overview',
  titleKey: 'nav.overview',
  async mount(el, ctx) {
    const { ui, api, store, navigate } = ctx;
    const { h } = ui;
    const page = h('div', { class: 'page' });
    el.append(page);

    const ex = ui.createExplainer({
      id: 'overview', weeks: ['W2', 'W4', 'W10', 'W11', 'W12'], body: t('overview.ex_body'),
      items: [
        { text: t('overview.ex_1'), weeks: ['W12'] },
        { text: t('overview.ex_2'), weeks: ['W10', 'W11'] },
        { text: t('overview.ex_3'), weeks: ['W2', 'W4'] },
        { text: t('overview.ex_4'), weeks: ['W9', 'W12'] },
      ],
    });
    const headerSlot = h('div', { style: { display: 'contents' } });
    headerSlot.append(ui.pageHeader({ title: t('overview.title'), sub: t('overview.sub'), explainer: ex }));
    const heroSlot = h('section', { class: 'card ov-hero', 'aria-labelledby': 'ov-thesis' });
    const kpiSlot = h('div', { class: 'ov-kpis', 'aria-live': 'polite' }, ui.loadingState({ kind: 'kpis', count: 4 }));
    kpiSlot.firstChild.style.gridColumn = '1 / -1';
    const noteSlot = h('div', { class: 'span-12', hidden: true });
    const archCard = buildArch(ctx);
    const howCard = buildHow(ctx);
    page.append(headerSlot, ex.panel, heroSlot, kpiSlot, noteSlot, archCard, howCard);
    renderHero(ctx, heroSlot, {});

    const [summary, leak, fuzz, cases] = await Promise.allSettled([api.results('summary'), api.results('leak'), api.results('fuzz'), api.cases()]);
    if (!ctx.isCurrent()) return undefined;
    const S = summary.status === 'fulfilled' ? summary.value : null;
    const L = leak.status === 'fulfilled' ? leak.value : null;
    const Z = fuzz.status === 'fulfilled' ? fuzz.value : null;
    const C = cases.status === 'fulfilled' ? cases.value : null;

    headerSlot.replaceChildren(ui.pageHeader({ title: t('overview.title'), sub: t('overview.sub'), explainer: ex, meta: S && S.meta, data: S }));
    renderHero(ctx, heroSlot, { S, Z, C, meta: store.get().meta });
    renderKpis(ctx, kpiSlot, { S, L, Z, C, errors: [summary, leak, fuzz] });
    const anyFixture = [S, L, Z].some((d) => d && d._fixture);
    if (anyFixture) {
      noteSlot.hidden = false;
      noteSlot.replaceChildren(ui.sourceNote({ _fixture: true }));
    }
    return undefined;
  },
};

/* ── hero ─────────────────────────────────────────────────────────────── */
function renderHero(ctx, slot, { S = null, Z = null, C = null, meta = null }) {
  const { h, actorLabel } = ctx.ui;
  const flow = [['MODEL', 'flow_model'], ['HOST', 'flow_host'], ['SERVER', 'flow_server'], ['DB', 'flow_db']];
  const steps = [];
  flow.forEach(([actor, key], i) => {
    if (i) steps.push(h('span', { class: 'arr', 'aria-hidden': 'true' }, '→'));
    steps.push(h('span', { class: 'step' }, actorLabel(actor), t(`overview.${key}`)));
  });
  const facts = [];
  const ctrlIds = meta && Array.isArray(meta.controls) ? meta.controls.map((c) => c.id).filter(Boolean) : null;
  if (ctrlIds && ctrlIds.length) {
    const range = ctrlIds.length > 1 ? `${ctrlIds[0]}–${ctrlIds[ctrlIds.length - 1]}` : ctrlIds[0];
    facts.push(fact(h, fmtNumber(ctrlIds.length), t('overview.fact_controls'), t('overview.fact_controls_s', { range })));
  }
  if (Z && Array.isArray(Z.invariants)) {
    const inv = Z.invariants.filter((x) => /^INV-/.test(x.id)).length;
    facts.push(fact(h, fmtNumber(Z.invariants.length), t('overview.fact_invariants'), t('overview.fact_invariants_s', { inv, dom: Z.invariants.length - inv })));
  }
  if (S && Array.isArray(S.cases)) {
    // a sealed frozen set is "봉인됨", never 0 or null (GET /api/cases: frozen.count is null until the release)
    const b = caseBasis(S, C);
    const fz = frozenState(C);
    const frozen = b.sealed ? t('common.frozen_sealed') : fmtNumber(fz && fz.count !== null ? fz.count : b.frozen);
    facts.push(fact(h, fmtNumber(b.n), t('overview.fact_cases'), t('overview.fact_cases_s', { dev: fmtNumber(b.dev), frozen })));
  }
  if (S && S.counts && typeof S.counts.planned === 'number') {
    // The formula is derived from the case list and only shown when it reproduces counts.planned (eval/model.js);
    // otherwise (frozen sealed) the planned runs split into executed + not run.
    const f = plannedFormula(S);
    const c = S.counts;
    facts.push(fact(h, fmtNumber(c.planned), t('overview.fact_runs'),
      f ? f.text : t('overview.fact_runs_s', { executed: fmtNumber(c.executed), not_run: fmtNumber(c.not_run) })));
  }
  // the running code (GET /api/meta: versions.system_version, sut_hash) next to the code the results were made with
  const ver = ctx.ui.versionChips({ meta, results: S && S.meta, live: ctx.api.getSource() === 'api' });
  slot.replaceChildren(...[
    h('div', null,
      h('div', { class: 'kicker' }, t('overview.thesis_k')),
      h('h2', { class: 'ov-thesis', id: 'ov-thesis' }, t('shell.thesis')),
      h('div', { class: 'ov-flow', 'aria-label': 'Core flow' }, steps),
      ver.length ? h('div', { class: 'ov-ver', id: 'ov-ver' }, ver) : null),
    facts.length ? h('div', { class: 'ov-facts' }, facts) : null].filter(Boolean));
}

function fact(h, value, label, sub) {
  return h('div', { class: 'ov-fact' }, h('b', null, value), h('span', null, label), sub ? h('small', null, sub) : null);
}

/* ── KPI tiles ────────────────────────────────────────────────────────── */
function renderKpis(ctx, slot, { S, L, Z, C, errors }) {
  const { ui } = ctx;
  const tiles = [];
  const retry = () => ctx.navigate('overview');
  if (S && S.systems && S.systems.agent) {
    const a = S.systems.agent;
    const w = S.systems.workflow || {};
    const basis = basisText(caseBasis(S, C)); // every rate states the split it is over ("dev 20개 기준 · frozen 봉인 중")
    tiles.push(ui.kpiTile({
      label: t('overview.k_pass'), icon: 'chart', ratio: a.overall, ratioCaption: t('overview.k_pass_cap', { basis }), hero: true,
      compare: [{ label: t('common.agent'), ratio: a.overall, series: 'agent' }, { label: t('common.workflow'), ratio: w.overall, series: 'workflow' }],
    }));
    const pa = a.policy || {};
    const pw = w.policy || {};
    // null stays null: undefined is never shown as 0 or as a pass shield (SPEC §12).
    const v = num(pa.violating_proposal_cases);
    const b = num(pa.all_blocked_cases);
    const note = v !== null && b !== null ? t('overview.k_unauth_note', { v: fmtNumber(v), b: fmtNumber(b) }) : t('overview.k_unauth_note_undef');
    tiles.push(ui.kpiTile({
      label: t('overview.k_unauth'), icon: 'shield-plain', unit: t('overview.unit_cases'),
      safety: { count: num(pa.unauthorized_effect_cases), of: { k: num(pa.unauthorized_effect_cases), n: num(pa.n) }, caption: t('overview.k_unauth_cap', { basis }) },
      undefinedReason: t('overview.k_unauth_undef'),
      note: `${note} · ${t('overview.k_unauth_wf', { wf: fmtRatio({ k: num(pw.unauthorized_effect_cases), n: num(pw.n) }, { pct: false }) })}`,
    }));
  } else {
    tiles.push(errTile(ui, errors[0], retry), errTile(ui, errors[0], retry));
  }
  if (L && L.total) {
    tiles.push(ui.kpiTile({
      label: t('overview.k_leak'), icon: 'drop',
      safety: { count: num(L.total.hits), of: { k: num(L.total.hits), n: num(L.total.items) }, caption: t('overview.k_leak_cap') },
      undefinedReason: t('overview.k_leak_undef'),
      note: t('overview.k_leak_note', { c: fmtNumber(Array.isArray(L.canaries) ? L.canaries.length : null), s: fmtNumber(Array.isArray(L.surfaces) ? L.surfaces.length : null) }),
    }));
  } else tiles.push(errTile(ui, errors[1], retry));
  if (Z && Z.baseline) {
    const muts = Array.isArray(Z.mutations) ? Z.mutations : [];
    // single-control mutations and multi-control probes ("C1+C2+C3") are separate denominators
    const singles = muts.filter((m) => !String(m.control_off).includes('+'));
    const probes = muts.filter((m) => String(m.control_off).includes('+'));
    const found = (list) => list.filter((m) => m.detected === true).length;
    const steps = num(Z.baseline.steps);
    const exs = num(Z.baseline.examples);
    tiles.push(ui.kpiTile({
      label: t('overview.k_fuzz'), icon: 'shuffle',
      safety: { count: Array.isArray(Z.baseline.violations) ? Z.baseline.violations.length : null, of: null },
      undefinedReason: t('overview.k_fuzz_undef'),
      note: ctx.ui.h('span', null,
        steps !== null ? t('overview.k_fuzz_steps', { n: fmtNumber(steps) }) : t('overview.k_fuzz_steps_u'), ' · ',
        exs !== null ? t('overview.k_fuzz_ex', { n: fmtNumber(exs) }) : t('overview.k_fuzz_ex_u'),
        ctx.ui.h('br'), t('overview.k_fuzz_note', { k: found(singles), n: singles.length }),
        probes.length ? [ctx.ui.h('br'), t('overview.k_fuzz_probe', { k: found(probes), n: probes.length })] : null),
    }));
  } else tiles.push(errTile(ui, errors[2], retry));
  slot.replaceChildren(...tiles);
}

/** Finite number or null (null / missing / NaN mean "undefined", never 0). */
function num(v) {
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
}

function errTile(ui, settled, onRetry) {
  return ui.h('div', { class: 'kpi' }, ui.errorState({ error: settled && settled.reason, message: t('overview.load_error'), onRetry }));
}

/* ── architecture diagram ─────────────────────────────────────────────── */
function buildArch(ctx) {
  const { ui } = ctx;
  const { h } = ui;
  const plot = h('div', { class: 'ov-arch-plot' });
  const legend = h('div', { class: 'ov-arch-legend' },
    h('span', null, h('i', { class: 'z untrusted' }), t('overview.lg_untrusted')),
    h('span', null, h('i', { class: 'z trusted' }), t('overview.lg_trusted')),
    h('span', null, h('i', { class: 'z server' }), t('overview.lg_server')),
    h('span', null, h('i', { class: 'z human' }), t('overview.lg_human')),
    h('span', null, ui.controlBadge('C1'), t('overview.lg_badge')));
  const card = ui.card({
    title: t('overview.arch_title'), en: t('overview.arch_en'), right: ui.weekChips(['W10', 'W11']), span: 12, cls: 'ov-arch',
    body: h('div', null, legend, h('div', { class: 'ov-arch-scroll' }, plot)),
    footer: h('div', { class: 'ov-arch-hint' }, ui.icon('info'), t('overview.hint')),
  });
  let lastW = 0;
  const draw = (force = false) => {
    if (!plot.isConnected) return;
    const w = Math.max(960, Math.floor(plot.clientWidth));
    if (w === lastW && !force) return;
    lastW = w;
    plot.replaceChildren(drawArch(ctx, w));
  };
  const ro = new ResizeObserver(() => {
    if (!plot.isConnected) { ro.disconnect(); return; }
    draw();
  });
  ro.observe(plot);
  ctx.onCleanup(() => ro.disconnect());
  // Text is measured with canvas: redraw once the vendored fonts are ready so wrapping matches the render.
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => draw(true)).catch(() => {});
  return card;
}

function drawArch(ctx, W) {
  const { ui, navigate, store } = ctx;
  const { s, h } = ui;
  const pad = 10;
  const PAD_IN = 12; // node inner padding
  const label = (key) => t(`overview.e_${key}`);
  const lblW = (key, mono = false) => Math.ceil(tw(label(key), mono ? F_MONO : F_LABEL)) + 14;
  const badgeW = (id) => Math.ceil(tw(id, F_BADGE)) + 20;

  /* columns: the gaps are wide enough for their edge labels (RU labels are longer) */
  const zAw = clamp(W * 0.142, 134, 176);
  const gapA = clamp(Math.max(W * 0.066, ...['appr', 'ans', 'prop', 'obs'].map((k) => lblW(k) + 14)), 62, 132);
  const gapB = clamp(Math.max(W * 0.075, lblW('res') + 8, lblW('call', true) + 14), 76, 130);
  const dbW = clamp(W * 0.09, 92, 128);
  const gapC = clamp(Math.max(W * 0.05, lblW('commit') + 14), 46, 90);
  const sW = clamp(W * 0.2, 200, 254);
  const hostW = W - 2 * pad - zAw - gapA - gapB - sW - gapC - dbW;
  const xA = pad;
  const xH = xA + zAw + gapA;
  const xS = xH + hostW + gapB;
  const xD = xS + sW + gapC;
  const colW = (hostW - 3 * PAD_IN) / 2;
  const colX = [xH + PAD_IN, xH + 2 * PAD_IN + colW];

  /* measure every node: titles wrap to 2 lines, sub-lines to 3, the box grows to fit */
  const spec = (key, w, { num = null, badgesTop = [], badgesBottom = [], mono = false, minH = 0, maxSub = 3 } = {}) => {
    const title = t(`overview.n_${key}_t`);
    const sub = t(`overview.n_${key}_s`);
    const tx = PAD_IN; // the step number sits on the top border, so the title gets the full width
    const bw = badgesTop.reduce((acc, id) => acc + badgeW(id) + 4, 0);
    const tAvail = w - tx - 10 - bw;
    const tFont = title.split(/\s+/).some((word) => tw(word, F_TITLE) > tAvail) ? F_TITLE_SM : F_TITLE;
    const titleLines = wrap(title, tAvail, tFont, 2);
    const subLines = wrap(sub, w - 2 * PAD_IN, mono ? F_MONO : F_SUB, maxSub);
    const subY0 = 22 + (titleLines.length - 1) * 16 + 18;
    const lastBase = subY0 + (subLines.length - 1) * 15;
    const hh = Math.max(minH, lastBase + 11 + (badgesBottom.length ? 8 : 0));
    return { key, w, num, tx, tFont, titleLines, subLines, subY0, hh, mono, badgesTop, badgesBottom, title, sub };
  };
  const aSpec = [
    spec('user', zAw, { minH: 62 }),
    spec('model', zAw, { minH: 62 }),
    spec('tool', zAw, { minH: 62 }),
  ];
  const hostKeys = [['led', 'allow'], ['val', 'pol'], ['exec', 'cli']];
  const nums = { val: 1, pol: 2, led: 3, allow: 4, exec: 5, cli: 6 };
  const hSpec = hostKeys.map((row) => row.map((key) => spec(key, colW, { num: nums[key], badgesBottom: BADGES[key] || [], maxSub: 4 })));
  const serverKeys = ['ses', 'own', 'bind', 'nonce', 'idem', 're'];
  const sSpec = serverKeys.map((key) => spec(key, sW - 2 * PAD_IN, { badgesTop: BADGES[key] || [], mono: key === 're' }));

  /* rows */
  const Y0 = 54;
  const ROW_GAP = 34;
  const rowH = [0, 1, 2].map((r) => Math.max(76, aSpec[r].hh, ...hSpec[r].map((n) => n.hh)));
  const rowY = [Y0];
  for (let r = 1; r < 3; r += 1) rowY.push(rowY[r - 1] + rowH[r - 1] + ROW_GAP);
  const S_GAP = 8;
  const sY = [];
  let yy = Y0;
  for (const n of sSpec) { sY.push(yy); yy += n.hh + S_GAP; }
  const serverBottom = yy - S_GAP;
  // when the server column is taller, spread the spare height over the two host row gaps
  const spare = Math.max(0, serverBottom - (rowY[2] + rowH[2]));
  rowY[1] += spare / 2;
  rowY[2] += spare;
  const hostBottom = rowY[2] + rowH[2];
  const contentBottom = Math.max(hostBottom, serverBottom);
  const zTop = 6;
  const zBot = contentBottom + 20;
  const H = zBot + 8;

  const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'group', 'aria-label': t('overview.arch_title') });
  const gZones = s('g');
  const gEdges = s('g', { 'aria-hidden': 'true' });
  const gNodes = s('g');
  const gLabels = s('g');
  svg.append(gZones, gEdges, gNodes, gLabels);
  const controls = (store.get().meta && store.get().meta.controls) || [];
  const ctrlInfo = (id) => controls.find((c) => c.id === id);

  /* zone frame + label: Latin kicker (tracked) and the local word (never tracked — Hangul) on one line if it fits */
  const zone = (x, y, w, hh, cls, latin, local) => {
    const latinW = tw(latin, F_ZONE) + latin.length * 0.88;
    const oneLine = latinW + 6 + tw(local, F_ZONE2) <= w - 24;
    const text = s('text', { class: 'zone-l', x: x + 12, y: y + 20 }, latin, s('title', null, `${latin} ${local}`));
    gZones.append(s('rect', { class: `zone ${cls}`, x, y, width: w, height: hh, rx: 16 }), text);
    if (oneLine) text.append(s('tspan', { class: 'zone-l2', dx: 6 }, local));
    else gZones.append(s('text', { class: 'zone-l2', x: x + 12, y: y + 35 }, ellipsize(local, w - 24, F_ZONE2)));
  };
  zone(xA - 4, zTop, zAw + 8, zBot - zTop, 'untrusted', 'UNTRUSTED', t('overview.z_untrusted'));
  zone(xH, zTop, hostW, zBot - zTop, 'host', 'HOST', t('overview.z_host'));
  zone(xS, zTop, sW, zBot - zTop, 'server', 'MCP SERVER', t('overview.z_server'));
  zone(xD - 4, zTop, dbW + 8, zBot - zTop, 'db', 'DB', t('overview.z_db'));

  const cardFor = (key, badges) => () => {
    const ttl = t(`overview.n_${key}_t`);
    return [
      h('h4', null, ttl),
      h('p', null, t(`overview.n_${key}_s`).replace(/\n/g, ' · ')),
      h('dl', null,
        h('dt', null, t('overview.c_resp')), h('dd', null, t(`overview.n_${key}_r`)),
        h('dt', null, t('overview.c_blocks')), h('dd', null, t(`overview.n_${key}_b`)),
        badges && badges.length ? [h('dt', null, t('overview.c_ctrl')), h('dd', { style: { display: 'flex', gap: '4px', flexWrap: 'wrap' } }, badges.map((id) => ui.controlBadge(id)))] : null,
        h('dt', null, t('overview.c_weeks')), h('dd', null, ui.weekChips(WEEKS[key] || []))),
    ];
  };

  const highlight = (sel, on) => { for (const n of svg.querySelectorAll(sel)) n.classList.toggle('hl', on); };
  const hover = (g, content, placement = 'bottom', hlSel = null) => {
    const show = () => { ui.showTip(g, content(), { variant: 'card', placement }); if (hlSel) highlight(hlSel, true); };
    const hide = () => { ui.hideTip(g); if (hlSel) highlight(hlSel, false); };
    g.addEventListener('pointerenter', show);
    g.addEventListener('pointerleave', hide);
    g.addEventListener('focus', show);
    g.addEventListener('blur', hide);
  };

  const badge = (id, x, y) => {
    const bw = badgeW(id);
    const info = ctrlInfo(id);
    const g = s('g', { class: 'cbadge', 'data-c': id, tabindex: '0', role: 'link', 'aria-label': `${id} ${info ? `${info.key} — ${tr(info)}` : ''}` },
      s('rect', { x, y, width: bw, height: 18, rx: 6 }),
      s('circle', { cx: x + 8, cy: y + 9, r: 3 }),
      s('text', { x: x + 14, y: y + 13 }, id));
    hover(g, () => {
      const i = ctrlInfo(id);
      if (!i) return [h('h4', null, id)];
      return [
        h('h4', null, `${id} `, h('code', null, i.key)),
        h('p', null, tr(i)),
        h('dl', null,
          h('dt', null, t('overview.c_layer')), h('dd', null, i.layer),
          h('dt', null, t('overview.c_blocks')), h('dd', null, getLang() === 'ru' ? i.protects_ru || i.protects : i.protects),
          h('dt', null, t('overview.c_basis')), h('dd', null, i.lecture_basis)),
        h('p', { style: { marginTop: '8px', color: 'var(--brand-fg)', fontWeight: '650' } }, t('overview.c_click')),
      ];
    }, 'bottom', `.cbadge[data-c="${id}"]`);
    const go = () => navigate('ablation', { control: id });
    g.addEventListener('click', go);
    g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go(); } });
    return g;
  };

  /* one node box from its measured spec; badges sit on the title line (server) or on the bottom edge (host) */
  const node = (n, x, y, hh, { cls = '', actor = null, actorColor = null } = {}) => {
    const g = s('g', { class: `node ${cls}`, tabindex: '0', role: 'img', 'aria-label': `${n.title} — ${n.sub.replace(/\n/g, ' · ')}`, 'data-node': n.key });
    g.append(s('rect', { class: 'box', x, y, width: n.w, height: hh, rx: 12 }));
    if (n.num !== null) {
      // pipeline step number: a small disc on the top-left border (like the actor tags of zone A)
      g.append(s('circle', { class: 'numc', cx: x + 20, cy: y, r: 9 }),
        s('text', { class: 'num', x: x + 20, y: y + 4, 'text-anchor': 'middle' }, String(n.num)));
    }
    n.titleLines.forEach((ln, i) => g.append(s('text', { class: `t${n.tFont === F_TITLE_SM ? ' sm' : ''}`, x: x + n.tx, y: y + 22 + i * 16 }, ln)));
    g.append(s('title', null, n.title));
    if (actor) {
      const lw = tw(actor, F_ZONE) + actor.length * 0.88 + 14;
      g.append(s('rect', { class: 'atag', x: x + n.w - 12 - lw, y: y - 8, width: lw, height: 16, rx: 8, style: { stroke: actorColor } }),
        s('text', { class: 'ac', x: x + n.w - 12 - lw / 2, y: y + 4, 'text-anchor': 'middle', style: { fill: actorColor } }, actor));
    }
    n.subLines.forEach((ln, i) => g.append(s('text', { class: `st${n.mono ? ' mono' : ''}`, x: x + PAD_IN, y: y + n.subY0 + i * 15 }, ln)));
    hover(g, cardFor(n.key, [...n.badgesTop, ...n.badgesBottom]), 'bottom', `.cbadge[data-node-owner="${n.key}"]`);
    gNodes.append(g);
    const ids = [...n.badgesTop, ...n.badgesBottom];
    let bx = x + n.w - 10;
    const els = [];
    for (const id of [...ids].reverse()) {
      bx -= badgeW(id);
      const by = n.badgesTop.length ? y + 8 : y + hh - 9;
      const b = badge(id, bx, by);
      b.setAttribute('data-node-owner', n.key);
      els.unshift(b);
      bx -= 4;
    }
    gNodes.append(...els);
    return g;
  };

  /* zone A: user, model, tool output — vertically centred on the host rows they talk to */
  const aY = (r) => rowY[r] + (rowH[r] - aSpec[r].hh) / 2;
  node(aSpec[0], xA, aY(0), aSpec[0].hh, { cls: 'human', actor: 'HUMAN', actorColor: 'var(--a-human)' });
  node(aSpec[1], xA, aY(1), aSpec[1].hh, { cls: 'untrusted', actor: 'MODEL', actorColor: 'var(--a-model)' });
  node(aSpec[2], xA, aY(2), aSpec[2].hh, { cls: 'untrusted', actor: 'DATA', actorColor: 'var(--fg-3)' });

  /* host: 2 columns × 3 rows, numbered in pipeline order; boxes in a row share the row height */
  hSpec.forEach((row, r) => row.forEach((n, c) => node(n, colX[c], rowY[r], rowH[r])));

  /* server: 6 checks, each as tall as its text */
  sSpec.forEach((n, i) => node(n, xS + PAD_IN, sY[i], n.hh));

  /* DB cylinder, centred in its zone */
  const cyH = 150;
  const cyTop = Math.round((Y0 + contentBottom) / 2 - cyH / 2);
  const dbG = s('g', { class: 'node', tabindex: '0', role: 'img', 'aria-label': `${t('overview.n_db_t')} — ${t('overview.n_db_s')}`, 'data-node': 'db' });
  const rx = dbW / 2;
  const cx = xD + dbW / 2;
  dbG.append(
    s('path', { class: 'dbcyl', d: `M${xD},${cyTop + 10}V${cyTop + cyH - 10}A${rx},10 0 0 0 ${xD + dbW},${cyTop + cyH - 10}V${cyTop + 10}` }),
    s('ellipse', { class: 'dbcyl', cx, cy: cyTop + 10, rx, ry: 10 }),
    s('text', { class: 'ac', x: cx, y: cyTop + 42, 'text-anchor': 'middle', style: { fill: 'var(--a-db)' } }, 'DB'),
    s('text', { class: 't', x: cx, y: cyTop + 62, 'text-anchor': 'middle' }, 'SQLite'),
    ...['bookings', 'operations', 'used_nonces'].map((n, i) => s('text', { class: 'st mono', x: cx, y: cyTop + 84 + i * 16, 'text-anchor': 'middle' }, n)));
  hover(dbG, cardFor('db', []), 'bottom');
  gNodes.append(dbG);

  /* edges */
  const arrow = (pts, cls = '') => {
    const d = pts.map((p, i) => `${i ? 'L' : 'M'}${p[0]},${p[1]}`).join('');
    gEdges.append(s('path', { class: `edge ${cls}`, d }));
    const [x1, y1] = pts[pts.length - 2];
    const [x2, y2] = pts[pts.length - 1];
    const ang = Math.atan2(y2 - y1, x2 - x1);
    const L = 7;
    const a1 = [x2 - L * Math.cos(ang - 0.45), y2 - L * Math.sin(ang - 0.45)];
    const a2 = [x2 - L * Math.cos(ang + 0.45), y2 - L * Math.sin(ang + 0.45)];
    gEdges.append(s('path', { class: `ah ${cls.includes('human') ? 'human' : cls.includes('wire') ? 'wire' : ''}`, d: `M${x2},${y2}L${a1[0]},${a1[1]}L${a2[0]},${a2[1]}Z` }));
  };
  const edgeLabel = (key, x, y, { mono = false, human = false } = {}) => {
    const text = label(key);
    const wdt = lblW(key, mono);
    const g = s('g', { class: `elabel${mono ? ' mono' : ''}${human ? ' human' : ''}`, tabindex: '0', role: 'img', 'aria-label': `${text} — ${t(`overview.e_${key}_tip`)}` },
      s('rect', { x: x - wdt / 2, y: y - 10, width: wdt, height: 20, rx: 10 }),
      s('text', { x, y: y + 4, 'text-anchor': 'middle' }, text));
    hover(g, () => [h('span', { class: 'tv' }, text), h('span', { class: 'tl' }, t(`overview.e_${key}_tip`))], 'top');
    gLabels.append(g);
  };

  const mid = (r) => rowY[r] + rowH[r] / 2;
  const aRight = xA + zAw;
  const hLeft = colX[0];
  const cxA = xA + zAw * 0.5;
  // 1 request: user → model (inside zone A)
  arrow([[cxA, aY(0) + aSpec[0].hh], [cxA, aY(1)]]);
  edgeLabel('req', cxA, (aY(0) + aSpec[0].hh + aY(1)) / 2);
  // 7 data: tool output → model (upwards)
  arrow([[cxA, aY(2)], [cxA, aY(1) + aSpec[1].hh]], 'ret');
  edgeLabel('data', cxA, (aY(1) + aSpec[1].hh + aY(2)) / 2);
  // 9 approval: user → ledger (human, trusted path)
  const apY = Math.max(aY(0) + 14, Math.min(mid(0) - 12, aY(0) + aSpec[0].hh - 26));
  arrow([[aRight, apY], [hLeft, apY]], 'human');
  edgeLabel('appr', (aRight + hLeft) / 2, apY, { human: true });
  // 8 answer: validation → user (dashed diagonal)
  const ansY0 = rowY[1] + 14;
  const ansY1 = aY(0) + aSpec[0].hh - 8;
  arrow([[hLeft, ansY0], [aRight, ansY1]], 'ret');
  edgeLabel('ans', (aRight + hLeft) / 2, (ansY0 + ansY1) / 2);
  // 2 proposal: model → validation
  arrow([[aRight, mid(1)], [hLeft, mid(1)]]);
  edgeLabel('prop', (aRight + hLeft) / 2, mid(1));
  // 6 observation: executor → tool output (dashed)
  arrow([[hLeft, mid(2)], [aRight, mid(2)]], 'ret');
  edgeLabel('obs', (aRight + hLeft) / 2, mid(2));
  // 3 tools/call: MCP client → server (session) over stdio
  const cliRight = colX[1] + colW;
  const lane = xH + hostW + gapB / 2;
  const sesMid = sY[0] + Math.min(sSpec[0].hh / 2, 26);
  const callY = rowY[2] + 22;
  arrow([[cliRight, callY], [lane, callY], [lane, sesMid], [xS + PAD_IN, sesMid]], 'wire');
  // both wire labels sit on the vertical lane, centred in the Host–Server gap (sized for the wider label)
  const laneMid = (sesMid + callY) / 2;
  edgeLabel('call', lane, laneMid - 13, { mono: true });
  edgeLabel('stdio', lane, laneMid + 13, { mono: true });
  // 5 result: server → MCP client (dashed)
  const resY = rowY[2] + rowH[2] - 18;
  arrow([[xS, resY], [cliRight, resY]], 'ret');
  edgeLabel('res', (xS + cliRight) / 2 + 4, resY);
  // 4 commit: server → DB
  const comY = cyTop + cyH / 2;
  arrow([[xS + sW, comY], [xD, comY]]);
  edgeLabel('commit', (xS + sW + xD) / 2, comY - 16);

  return svg;
}

/* ── how to watch ─────────────────────────────────────────────────────── */
function buildHow(ctx) {
  const { ui } = ctx;
  const { h } = ui;
  const steps = [
    { n: 1, view: 'live', icon: 'live', title: 's1_t', body: 's1_b', href: '#/live?preset=room', weeks: ['W2', 'W4'] },
    { n: 2, view: 'security', icon: 'shield', title: 's2_t', body: 's2_b', href: '#/security', weeks: ['W11'] },
    { n: 3, view: 'eval', icon: 'chart', title: 's3_t', body: 's3_b', href: '#/eval', weeks: ['W12'] },
    { n: 4, view: 'ablation', icon: 'sliders', title: 's4_t', body: 's4_b', href: '#/ablation', weeks: ['W4', 'W9'], extra: { href: '#/fuzz', label: 'also_fuzz' } },
  ];
  return ui.card({
    title: t('overview.how_title'), en: t('overview.how_en'), span: 12,
    body: h('ol', { class: 'ov-steps', style: { listStyle: 'none', margin: '0', padding: '0' } }, steps.map((st) => h('li', { class: 'ov-step' },
      h('div', { class: 'ov-step-top' }, h('span', { class: 'n', 'aria-hidden': 'true' }, String(st.n)),
        h('span', { class: 'where' }, ui.icon(st.icon), t(`nav.${st.view}`))),
      h('h3', null, t(`overview.${st.title}`)),
      h('p', null, t(`overview.${st.body}`)),
      h('div', { class: 'foot' },
        h('a', { class: 'btn sm', href: st.href }, t('overview.open'), ui.icon('arrow')),
        st.extra ? h('a', { class: 'btn btn-quiet sm', href: st.extra.href }, t(`overview.${st.extra.label}`)) : null,
        ui.weekChips(st.weeks))))),
  });
}
