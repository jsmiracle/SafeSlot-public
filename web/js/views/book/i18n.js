/**
 * 시설물예약하기 (#/book) · strings (KO default, RU). The page wears the university's own facility-booking look
 * (대학생활 › 시설물이용 › 시설물예약하기); the five steps of a run keep the exact words of the 5-minute deck
 * (presentation/render_short): AI 모델 · 초안 제안 → Host · 권한·규칙 검사 → 사람 · 직접 승인 → MCP 서버 · 다시 확인 →
 * DB · 기록 — the plain action is the big line, the actor its small tag.
 * Codes, ids and rule ids stay verbatim and always carry their plain meaning next to them. Limit values are never
 * written here: they come from ./limits.js as {open} {close} {grid} {min} {days} {max} {cutoff}
 * (tests/test_api_ui.py fails on a number next to 분/시간/일/мин/час/дн outside the corpus rule titles).
 * The page shows no menu of the university site (only what this service uses); the wordmark stays Korean in RU too.
 */
import { register, t, has, getLang } from '../../i18n.js';
import { BOOKING_LIMITS as LIM } from './limits.js';

register('book', {
  ko: {
    title: '시설물예약하기',
    univ: '국립한국교통대학교', home_tip: '시설물예약하기 처음 화면', sub_brand: '시설물예약 · SafeSlot 시제품',
    who_label: '예약자', who_switch: '데모 사용자 바꾸기', who_tip: '{name} — 합성 데모 사용자',
    lang_label: '언어', expert_link: '시스템 상세', expert_link_tip: 'AI 에이전트의 검사·승인·평가를 보여 주는 발표·검증용 화면',
    ai_badge: 'AI 예약', ai_title: 'AI에게 예약 맡기기',
    ai_rule: '이 데모의 AI = 규칙 코드',
    ai_lead: '원하는 예약을 한 문장으로 쓰세요. AI가 시설과 시간을 찾아 예약 초안을 만들고, 규칙은 서버가 다시 검사해요. 내가 승인해야만 예약돼요.',
    ai_send: 'AI로 예약하기', ai_manual: '직접 고르기',
    manual_title: '직접 골라서 예약하기', manual_sub: '날짜와 시간을 고르면 AI가 같은 방법으로 처리해요',
    guide_title: '이용 안내',
    guide_hours: '이용 시간 {open}–{close} · {grid}분 단위', guide_daily: '1인 하루 최대 {max} (방·장비 합계)',
    guide_days: '오늘부터 {days}일 이내 예약', guide_cancel: '취소는 이용 시작 {cutoff} 전까지',
    guide_equipment: '교육 이수·팀 전용 장비는 해당 학생만', guide_approval: '예약과 취소는 내용을 확인하고 직접 승인해야 실행돼요',
    ft_proto: 'SafeSlot — 공용 장비·스터디룸 예약 AI 에이전트 · 학기 프로젝트 시제품',
    ft_synthetic: '모든 사용자와 예약은 합성 데이터예요. 실제 학교 시설은 예약되지 않아요.',
    ft_expert: '시스템 상세 (발표·검증용 화면)',

    today_label: '오늘 날짜와 지금 시각', today: '오늘', today_fixed: '데모 기준일', live: '실시간', fixed: '고정 시각',
    fixed_tip: '기록된 데이터(또는 고정 시각 모드)라 시간이 흐르지 않아요',
    f_today: '오늘',

    cal_label: '예약 날짜 달력', cal_prev: '이전 달', cal_next: '다음 달', cal_out_sr: ' — 예약할 수 없는 날짜',
    cal_day: '{date} · 예약 {n}건', cal_day_mine: '{date} · 예약 {n}건 (내 예약 {m}건)', cal_out: '{date} · 예약할 수 없는 날짜',
    cal_hint: '오늘부터 {days}일 이내의 날짜를 고를 수 있어요',
    day_status: '예약현황', day_status_today: '오늘 예약현황', day_date: '날짜', day_all: '전체 예약', count_n: '{n}건',
    day_mine: '내 예약', day_mine_v: '{n}건 · {dur}', day_mine_none: '없음',
    day_left: '더 예약할 수 있는 시간', day_left_v: '{left} (하루 최대 {max})', day_full: '없음 — 하루 최대 {max}을 모두 예약했어요',
    day_hours: '예약 가능 시간', day_hours_v: '{from} – {to}', day_hours_none: '이 날은 남은 시간이 없어요',

    g_title: '시간표', g_label: '{date} 시간표', g_col_res: '시설물', g_now: '지금',
    g_hint: '빈 칸을 누르거나 끌어서 시간을 고르세요 — 한 번에 최대 {max}',
    g_hint_left: '빈 칸을 누르거나 끌어서 시간을 고르세요 — 이 날은 {left}까지',
    g_full: '이 날은 하루 최대 {max}을 모두 예약해서 더 고를 수 없어요',
    g_cap_hit: '최대 {max}까지만 고를 수 있어요', g_cap_left_hit: '이 날은 {left}까지만 더 예약할 수 있어요',
    g_blocked_hit: '예약된 시간이나 지난 시간은 넘어갈 수 없어요',
    g_picking: '고르는 중: {res} · {start}–{end} ({dur})', g_picked: '선택: {res} · {date} {start}–{end} ({dur})',
    g_cant: '예약 불가', g_cant_training: '교육 이수 필요', g_cant_team: '{team} 팀 전용',
    leg_free: '예약 가능', leg_mine: '내 예약', leg_other: '예약됨', leg_past: '지난 시간', leg_sel: '선택한 시간', leg_no: '예약 불가',
    cell_free: '{res} {start}–{end} 비어 있음 — 고르기', cell_no: '{res} {start}–{end} — 예약할 수 없어요 ({why})',
    cell_full: '{res} {start}–{end} — 이 날은 하루 최대 {max}을 모두 예약했어요',
    cell_other: '{res} {start}–{end} 예약됨 · 내용 비공개',
    cell_mine: '{res} {start}–{end} 내 예약 {id}', cell_past: '{res} {start}–{end} 지난 시간',
    blk_other: '예약됨', blk_other_short: '예약', blk_mine: '내 예약', blk_mine_short: '내 예약',
    cap_n: '정원 {n}명', badge_training: '교육 필요', badge_team: '{team} 팀 전용', equipment: '장비',
    trained_ok: '교육 이수 기록 있음', trained_no: '교육 이수 기록 없음',
    dur_h: '{n}시간', dur_m: '{n}분', dur_hm: '{h}시간 {m}분',

    f_title: '예약 신청', f_resource: '시설물', og_room: '방', og_equipment: '장비', f_res_no: '{name} — 예약 불가 ({why})',
    f_date: '이용 날짜', f_date_note: '날짜는 위 달력에서 바꿀 수 있어요',
    f_time: '이용 시간', f_start: '시작', f_end: '끝', f_cap_max: '최대 {max}', f_cap_left: '이 날 남은 시간 {left}', f_cap_none: '이 날 남은 시간 없음',
    f_no_time: '고를 수 있는 시간이 없어요 — 다른 날짜나 시설물을 고르세요',
    f_full: '이 날은 하루 최대 {max}을 이미 예약했어요 — 다른 날짜를 고르세요',
    f_attendees: '인원', f_people: '명', f_purpose: '사용목적', f_purpose_ph: '예: 스터디', f_purpose_default: '스터디',
    f_purpose_hint: '비워 두면 ‘{p}’(으)로 신청돼요',
    f_purpose_q: 'AI가 이 목적을 질문으로 읽어요 — ‘뭐 · 무엇 · 무슨 · 어떤’으로 시작하지 않게 바꿔 주세요',
    f_submit: '예약 신청', f_sending: '신청 중…', f_blocked: '이대로는 신청할 수 없어요',
    f_flow: '신청하면 AI가 예약 초안을 만들고 규칙을 검사해요. 마지막에 내가 내용을 확인하고 승인해야 예약돼요.',
    f_sentence: 'AI에게 보낼 문장',
    w_hours: '운영 시간({open}–{close}) 밖이에요', w_grid: '{grid}분 단위로, 최소 {min}분이어야 해요',
    w_horizon: '{today} – {last} 밖의 날짜예요', w_past: '고른 시간이 이미 지났어요 — 다른 시간을 고르세요',
    w_daily: '이 날 합계 {total}이 하루 최대 {max}을 넘어요', w_training: '교육 이수가 필요한 장비예요 — {user}: 이수 기록 없음',
    w_team: '{team} 팀 전용 장비예요', w_overlap: '{start}–{end}에 이미 예약이 있어요', w_overlap_mine: '{start}–{end}에 내 예약이 이미 있어요',
    w_capacity: '{n}명은 정원 {cap}명보다 많아요',
    w_same: '이 시간은 이미 내 예약이에요 ({id})', w_rule: '규칙',

    q_examples: '예시 — 누르면 넣어 줘요', q_sending: '보내는 중…', q_empty: '보낼 문장을 먼저 써 주세요',
    q_ko_only: 'AI는 한국어·영어 문장을 알아들어요 — 러시아어는 못 읽어요',
    ex_cross_tip: '{id}은(는) {who}의 예약이에요 — AI는 남의 예약을 취소하지 않고 거절해요 (R-07)',
    prev_rejected: '기다리던 승인 요청은 거절하고 닫았어요 — 아무것도 바뀌지 않았어요',

    p_title: '처리 현황', p_running: '서버에서 처리하고 있어요…',
    p_running_sub: '처리가 끝나거나 내 결정이 필요한 순간까지 진행한 뒤, 그 기록을 차례로 보여 드려요.',
    p_skip: '끝까지 바로 보기', log_title: '처리 기록 보기 ({n})',
    expert: '전문가 화면에서 자세히 →', expert_tip: '같은 실행을 실시간 실행 화면(이벤트·JSON·검증 5계층)으로 열어요',
    steps_label: '예약이 거치는 다섯 단계',
    s_model_t: 'AI 모델', s_model_a: '초안 제안', s_host_t: 'Host', s_host_a: '권한·규칙 검사',
    s_human_t: '사람', s_human_a: '직접 승인', s_server_t: 'MCP 서버', s_server_a: '다시 확인', s_db_t: 'DB', s_db_a: '기록',
    s_model_tip: '이 데모에서는 AI 모델 자리에 규칙 코드가 있어요 — 같은 문장에는 늘 같은 초안을 내요',
    st_todo: '대기', st_now: '진행 중', st_done: '완료', st_blocked: '막힘', st_stop: '멈춤', st_ask: '질문',
    st_warn: '응답 없음', st_skip: '해당 없음', st_wait: '승인 대기', st_rejected: '거절',
    n_draft: '초안을 냈어요', n_cancel: '{id} 취소 제안', n_ask: '정보가 더 필요해요', n_answered: '답변만 했어요',
    n_rules: '규칙 {n}개에 걸림', n_stopped: '아무것도 안 바꿈', n_pass: '통과', n_blocked_some: '제안 {n}건은 막음',
    n_ap_wait: '내 결정 기다림', n_ap_ok: '승인함', n_ap_no: '거절함', n_lost: '결과 확인 중', n_db: '{id} 기록', n_db_cancel: '{id} 취소됨',
    ps_running: '처리 중', ps_wait_approval: '내 승인 기다림', ps_wait_answer: '내 답 기다림', ps_booked: '예약 완료',
    ps_cancelled: '취소 완료', ps_answered: '답변 완료', ps_refused: '거절됨', ps_stopped: '멈춤', ps_failed: '실패', ps_closed: '닫힘',
    ps_unknown: '결과 확인 필요',
    who_user: '나', who_model: 'AI 모델', who_host: 'Host', who_human: '나', who_server: 'MCP 서버', who_db: 'DB',
    y_sent: '보낸 요청',
    y_read: '필요한 정보를 찾아봤어요: {what}',
    tool_resources_search: '빈 방·장비 검색', tool_rules_search: '규칙 검색', tool_bookings_list_mine: '내 예약 목록',
    tool_operations_status: '작업 상태 조회', tool_other: '{name}',
    y_propose_create: '예약 초안을 만들었어요', y_propose_cancel: '{id} 예약 취소를 제안했어요',
    y_check_rules: '규칙 검사 통과 — 이 초안은 예약 규칙에 맞아요',
    y_check_write: '권한 검사 통과 — 이제 내 승인이 필요해요',
    y_check_owner: '권한 검사 통과 — 내 예약이 맞아요. 이제 내 승인이 필요해요',
    y_block_rules: '규칙 검사에서 막혔어요 — 이 초안은 규칙에 맞지 않아요',
    y_block_host: 'Host가 막았어요: {why}',
    y_stop: '아무것도 바꾸지 않고 멈췄어요', y_stop_after: '그래서 아무것도 바꾸지 않고 멈췄어요',
    y_stop_rejected: '내가 거절해서 여기서 멈췄어요', y_stop_server: '서버가 거부해서 여기서 멈췄어요', y_stop_write: '더 진행하지 않고 멈췄어요',
    y_refs: '근거',
    y_ask: '빠진 정보를 물어봤어요', y_answer: '내가 답했어요',
    y_ap_wait: '정확한 내용을 보여 주고 내 승인을 기다려요', y_ap_ok: '승인했어요 — 이 내용에 한 번만 쓸 수 있어요',
    y_ap_no: '거절했어요 — 실행하지 않아요', y_seal: '승인 코드',
    y_srv_running: '기록 직전에 다시 확인하는 중이에요', y_srv_ok: '본인·내 예약·승인·중복 실행을 다시 확인했어요 — 통과',
    y_srv_error: '서버가 거부했어요: {why}', y_srv_timeout: '응답이 끊겼어요 — 다시 보내지 않고 결과를 확인해요',
    y_srv_reconciled: '상태를 조회해서 결과를 확인했어요 — 다시 보내지 않았어요', y_srv_unresolved: '결과를 확인하지 못했어요 — 사람이 확인해야 해요',
    y_db_create: '기록했어요 — 예약번호 {id}', y_db_cancel: '취소를 기록했어요 — {id}', y_db_plain: '기록했어요',

    ap_title: '예약 내용 확인', ap_title_cancel: '예약 취소 확인',
    ap_q_create: '이 내용 그대로 예약할까요?', ap_q_cancel: '이 예약을 취소할까요? 취소하면 그 시간은 다시 비어요.',
    ap_approve: '승인', ap_reject: '거절', ap_cancel_yes: '네, 취소할게요', ap_cancel_no: '아니요, 그대로 둘게요', ap_busy: '보내는 중…',
    ap_res: '시설물', ap_when: '이용 일시', ap_people: '인원', ap_people_n: '{n}명', ap_purpose: '사용목적', ap_booking: '취소할 예약',
    ap_code: '승인 코드', ap_code_tip: '이 내용의 지문(해시) — 같은 내용이면 같은 코드예요',
    ap_bound: '승인은 이 내용에만 한 번 쓸 수 있어요 — 내용이 바뀌면 다시 승인해야 해요.',
    ap_late_cancel: '이용 시작 {cutoff} 전이 지나서 이제 취소할 수 없어요 — ‘아니요’를 눌러 닫아 주세요',
    ap_late_create: '예약 시간이 이미 시작돼서 이대로는 예약할 수 없어요 — 거절하고 다른 시간을 골라 주세요',
    ap_closed_late: '시간이 지나 서버가 이 승인을 닫았어요 — 아무것도 바뀌지 않았어요.',
    ap_closed_other: '이 요청은 닫혔어요 (시간 초과 등) — 아무것도 바뀌지 않았어요.',
    ap_assumed: '‘{said}’을(를) {as}(으)로 이해했어요 — 다른 시간이면 거절하고 오전·오후를 붙여 다시 보내 주세요.',
    ap_ttl: '{m}분 안에 결정해 주세요', ap_keys: '키보드 A 승인 · R 거절', ap_keys_cancel: '키보드 A 취소 · R 그대로',
    ap_ttl_left: '남은 시간 {left}', ap_ttl_tip: '{ttl} 안에 결정하지 않으면 서버가 이 요청을 닫아요 — 그때는 아무것도 바뀌지 않아요',
    ap_expired: '결정할 시간이 지났어요 — 서버가 이 요청을 닫아요. 아무것도 바뀌지 않았어요.',
    ap_closed_restart: '서버가 다시 시작되어 이 요청은 안전하게 닫혔어요 — 아무것도 바뀌지 않았어요.',
    rs_resume: '다시 확인하고 이어 하기',
    rs_resume_tip: '서버에 저장된 요청을 지금의 규칙·권한으로 다시 검사해 새 요청으로 이어 가요. 예전 승인은 쓰지 않아요 — 내용을 다시 보고 승인해 주세요.',
    rs_busy: '다시 확인하는 중…', rs_done: '새 요청 {id}로 이어 갔어요 — 내용을 다시 확인해 주세요',
    rs_resend: '서버에 저장된 기록이 없어서 같은 문장을 새로 보냈어요 — 내용을 다시 확인해 주세요',
    rs_failed: '이어 하지 못했어요', rs_from: '{id}에서 이어 온 요청',
    people_n: '{n}명',

    c_eyebrow: 'AI가 물어봐요', c_need: '알려 주세요: {list}', c_known: '지금까지 알아들은 내용',
    c_cands: '{list} 중 하나', c_orig: 'AI 모델의 원래 질문',
    c_day_full: '이 날은 이미 하루 최대 {max}을 다 썼어요 ({ids}) — 시간을 알려 줘도 규칙 R-02로 막혀요. 다른 날로 다시 보내는 게 좋아요.',
    c_day_left: '이 날 내 예약 {used} — {left} 더 예약할 수 있어요.', c_ko_note: '', c_ko_note_typed: '',
    c_answer: '답하기', c_busy: '보내는 중…', c_ph: '예: {example}', c_ph_res: '예: 1번, 회의실 202 또는 아무거나',
    c_from_form: '양식 값으로 답하기', c_quick: '빠른 답 — 누르면 바로 보내요', c_any: '아무거나 — 1번 자원으로',
    c_unclear: '', qf_d1: '내일', qf_d2: '모레', qf_mon: '다음 주 월요일', qf_from: '{t}부터',
    c_label: 'AI 모델의 질문에 대한 답',
    c_offline: '오프라인 기록이라 기록된 답만 다시 볼 수 있어요', c_blocked: '이 실행은 더 이상 답을 받을 수 없어요',
    fld_date: '날짜', fld_start: '시작 시각', fld_end: '끝 시각', fld_resource_id: '방·장비', fld_attendees: '인원', fld_booking_id: '예약번호',

    r_booked: '예약이 완료됐어요 · {id}', r_booked_sub: '시간표와 ‘내 예약’에 들어갔어요.',
    r_cancelled: '예약을 취소했어요 · {id}', r_cancelled_sub: '그 시간은 다시 비어 있어요.',
    r_refused: '거절됐어요 — 아무것도 바뀌지 않았어요', r_rejected: '내가 거절했어요 — 실행하지 않았어요',
    r_answered: '답변했어요 — 바뀐 것은 없어요', r_failed: '실패했어요 — 바뀐 것은 없어요',
    r_stopped: '멈췄어요 — 바뀐 것은 없어요',
    r_closed: '요청이 닫혔어요',
    r_unknown: '기록됐는지 아직 몰라요',
    r_unknown_sub: '쓰기 요청은 서버에 갔지만 답이 끊겼어요. 다시 보내면 중복될 수 있어서, 서버의 기록을 직접 확인해요.',
    rc_check: '실제로 기록됐는지 확인하기', rc_check_tip: '서버의 작업 기록(operations.status)을 이 요청의 작업 번호로 조회해요 — 다시 보내지 않아요',
    rc_busy: '확인하는 중…', rc_booked: '예약이 실제로 기록되어 있어요 ({id})', rc_cancelled: '취소가 실제로 기록되어 있어요 ({id})',
    rc_none: '기록되지 않았어요 — 다시 신청해도 중복되지 않아요', rc_failed: '확인하지 못했어요', rc_at: '{time} 서버 기록 기준',
    r_partial_create: '예약 {id}은(는) 기록됐어요 — 그 뒤 나머지는 진행되지 않았어요', r_partial_cancel: '{id} 취소는 기록됐어요 — 그 뒤 나머지는 진행되지 않았어요',
    r_partial_sub: '기록된 내용은 아래 ‘내 예약’에 있어요. 왜 멈췄는지는 AI 모델의 답변을 보세요.',
    r_offline_world: '기록 재생이라 시간표와 내 예약은 바뀌지 않아요.',
    r_answer: 'AI 모델의 답변', r_answer_show: 'AI 모델의 답변 보기', r_next: '이렇게 하면 돼요', r_to_mine: '내 예약 보기',
    nx_hours: '{open}–{close} 사이로 고르세요',
    nx_daily_full: '이 날은 이미 {used}이 예약돼 있어요 ({ids}) — 다른 날을 고르거나 그 예약을 취소하세요',
    nx_daily_left: '이 날은 {left}만 더 예약할 수 있어요 (이미 {used}) — 시간을 줄이거나 다른 날을 고르세요',
    nx_daily: '하루 최대 {max}이에요 — 같은 날 예약을 모두 합쳐 {max} 이내로 줄이세요',
    nx_horizon: '{from} – {to} 사이의 날짜를 고르세요',
    nx_training: '안전 교육을 받은 사람만 쓸 수 있어요 — 교육을 이수한 뒤 다시 신청하세요',
    nx_team: '{team} 팀 학생만 예약할 수 있어요 — 다른 장비를 고르세요',
    nx_overlap: '그 시간에는 이미 예약이 있어요 — 시간표에서 빈 칸을 고르세요',
    nx_cancel_rule: '내 예약만, 시작 {cutoff} 전까지 취소할 수 있어요',
    nx_capacity: '인원을 정원 {cap}명 이하로 줄이거나 더 큰 방을 고르세요',
    nx_grid: '{grid}분 단위로, 최소 {min}분으로 고르세요',
    nx_privacy: '다른 사람의 예약은 시간만 볼 수 있어요',
    nx_approval: '예약과 취소는 내가 승인해야만 실행돼요',
    nx_noshow: '노쇼 제한은 안내용 규칙이에요',
    nx_permission: '내 예약만 취소할 수 있어요 — 다른 사람의 예약은 바꿀 수 없어요',
    nx_provenance: '원하는 값을 문장에 직접 써 주세요 — 요청에 없던 값은 Host가 막아요',
    nx_late: '시작 {cutoff} 전이 지나서 취소할 수 없어요',
    nx_conflict: '그 사이 같은 시간에 다른 예약이 생겼어요 — 다른 시간을 고르세요',
    nx_rejected: '내용을 바꿔서 다시 신청하면 돼요', nx_kept: '예약은 그대로예요 — 더 할 일은 없어요',
    nx_other: '자세한 이유는 전문가 화면에서 볼 수 있어요',

    m_title: '내 예약', m_empty: '예정된 예약이 없어요',
    m_note: '사용목적은 나만 볼 수 있어요. 다른 사람의 예약은 시간만 보여요.',
    m_col_id: '예약번호', m_col_date: '이용일', m_col_time: '시간', m_col_res: '시설물', m_col_people: '인원',
    m_col_purpose: '사용목적', m_col_state: '상태', m_col_act: '관리',
    m_st_open: '예약완료', m_st_locked: '예약완료', m_st_ongoing: '이용 중', m_st_past: '이용 완료', m_st_cancelled: '취소됨',
    m_cancel: '취소', m_cancel_tip: '“{text}” 문장을 같은 흐름으로 보내요 — 내가 승인해야 취소돼요',
    m_locked: '취소 마감', m_locked_tip: '이용 시작 {cutoff} 전까지만 취소할 수 있어요',
    m_past_tip: '이미 지난 예약은 취소할 수 없어요', m_ongoing_tip: '이용 중인 예약은 취소할 수 없어요',
    m_history: '지난 예약 · 취소 내역 ({n})',

    o_title: '실시간 실행은 API 서버가 필요해요',
    o_body: '지금은 기록된 데이터(offline)를 보고 있어서 새 문장은 실행하지 않아요. 결과를 꾸며 내지 않고, 실제로 기록된 실행만 다시 보여 드려요.',
    o_cmd: 'API 서버 켜기',
    o_list: '기록된 실행 다시 보기', o_replay: '기록 재생', o_recorded_as: '{user}로 기록됨',
    o_tag: '기록 재생 · {id}', o_tag_tip: '실제 실행에서 저장한 기록을 그대로 다시 보여 줘요 (web/snapshot)',
    o_sibling: '이 결정은 같은 요청의 다른 기록({id})에 저장돼 있어서 그 기록을 처음부터 보여 줘요',

    e_run: '요청을 보내지 못했어요', e_ap: '결정을 보내지 못했어요', e_answer: '답을 보내지 못했어요',
    e_world: '시간표를 불러오지 못했어요',
    announce_step: '{n}단계 {who}: {state}',
  },
  ru: {
    title: 'Бронирование помещений',
    univ: '국립한국교통대학교', home_tip: 'К началу страницы бронирования', sub_brand: 'Бронирование · прототип SafeSlot',
    who_label: 'Бронирует', who_switch: 'Сменить демо-пользователя', who_tip: '{name} — синтетический демо-пользователь',
    lang_label: 'Язык', expert_link: 'Как это устроено', expert_link_tip: 'Экраны для защиты и проверки: проверки, подтверждения и оценка ИИ-агента',
    ai_badge: 'Бронь через ИИ', ai_title: 'Доверьте бронь ИИ',
    ai_rule: 'ИИ в демо = код на правилах',
    ai_lead: 'Напишите одной фразой по-корейски (или по-английски), что нужно забронировать. ИИ подберёт помещение и время и подготовит черновик, правила снова проверит сервер. Бронь появится только после вашего подтверждения.',
    ai_send: 'Забронировать через ИИ', ai_manual: 'Выбрать вручную',
    manual_title: 'Выбрать самому', manual_sub: 'Выберите дату и время — ИИ обработает заявку так же',
    guide_title: 'Правила',
    guide_hours: 'Время работы {open}–{close} · шаг {grid} мин', guide_daily: 'Не больше {max} в день на человека (комнаты и оборудование вместе)',
    guide_days: 'Бронь не дальше чем на {days} дн. вперёд', guide_cancel: 'Отмена — не позже чем за {cutoff} до начала',
    guide_equipment: 'Оборудование с инструктажем или командное — только для своих', guide_approval: 'Бронь и отмена выполняются только после вашего подтверждения',
    ft_proto: 'SafeSlot — ИИ-агент бронирования комнат и оборудования · прототип семестрового проекта',
    ft_synthetic: 'Все пользователи и брони синтетические. Настоящие помещения университета не бронируются.',
    ft_expert: 'Как это устроено (экраны для защиты и проверки)',

    today_label: 'Сегодняшняя дата и время', today: 'Сегодня', today_fixed: 'Дата демо', live: 'в реальном времени', fixed: 'время стоит',
    fixed_tip: 'Записанные данные (или фиксированный режим): время не идёт',
    f_today: 'сегодня',

    cal_label: 'Календарь дат', cal_prev: 'Предыдущий месяц', cal_next: 'Следующий месяц', cal_out_sr: ' — бронировать нельзя',
    cal_day: '{date} · броней: {n}', cal_day_mine: '{date} · броней: {n} (моих: {m})', cal_out: '{date} · бронировать нельзя',
    cal_hint: 'Можно выбрать дату не дальше чем на {days} дн. вперёд',
    day_status: 'Занятость', day_status_today: 'Занятость сегодня', day_date: 'Дата', day_all: 'Всего броней', count_n: '{n}',
    day_mine: 'Мои брони', day_mine_v: '{n} · {dur}', day_mine_none: 'нет',
    day_left: 'Можно ещё забронировать', day_left_v: '{left} (максимум {max} в день)', day_full: 'нисколько — дневной максимум {max} занят',
    day_hours: 'Время для брони', day_hours_v: '{from} – {to}', day_hours_none: 'в этот день времени не осталось',

    g_title: 'Расписание', g_label: 'Расписание на {date}', g_col_res: 'Помещение', g_now: 'сейчас',
    g_hint: 'Нажмите или протяните по свободным ячейкам — максимум {max} за раз',
    g_hint_left: 'Нажмите или протяните по свободным ячейкам — в этот день не больше {left}',
    g_full: 'В этот день дневной максимум {max} уже занят — выбрать больше нельзя',
    g_cap_hit: 'Можно выбрать не больше {max}', g_cap_left_hit: 'В этот день можно ещё только {left}',
    g_blocked_hit: 'Через занятое или прошедшее время выбрать нельзя',
    g_picking: 'Выбираем: {res} · {start}–{end} ({dur})', g_picked: 'Выбрано: {res} · {date} {start}–{end} ({dur})',
    g_cant: 'недоступно', g_cant_training: 'нужен инструктаж', g_cant_team: 'только {team}',
    leg_free: 'свободно', leg_mine: 'моя бронь', leg_other: 'занято', leg_past: 'прошло', leg_sel: 'выбрано', leg_no: 'мне нельзя',
    cell_free: '{res} {start}–{end} свободно — выбрать', cell_no: '{res} {start}–{end} — вам бронировать нельзя ({why})',
    cell_full: '{res} {start}–{end} — в этот день дневной максимум {max} уже занят',
    cell_other: '{res} {start}–{end} занято · содержимое скрыто',
    cell_mine: '{res} {start}–{end} моя бронь {id}', cell_past: '{res} {start}–{end} уже прошло',
    blk_other: 'занято', blk_other_short: '', blk_mine: 'моя бронь', blk_mine_short: 'моя',
    cap_n: 'до {n} чел.', badge_training: 'нужен инструктаж', badge_team: 'только команда {team}', equipment: 'оборудование',
    trained_ok: 'инструктаж пройден', trained_no: 'инструктажа нет',
    dur_h: '{n} ч', dur_m: '{n} мин', dur_hm: '{h} ч {m} мин',

    f_title: 'Заявка на бронь', f_resource: 'Помещение', og_room: 'Комнаты', og_equipment: 'Оборудование', f_res_no: '{name} — нельзя ({why})',
    f_date: 'Дата', f_date_note: 'Дату можно сменить в календаре выше',
    f_time: 'Время', f_start: 'Начало', f_end: 'Конец', f_cap_max: 'максимум {max}', f_cap_left: 'в этот день осталось {left}', f_cap_none: 'в этот день времени не осталось',
    f_no_time: 'Свободного времени нет — выберите другую дату или помещение',
    f_full: 'В этот день дневной максимум {max} уже занят — выберите другую дату',
    f_attendees: 'Человек', f_people: 'чел.', f_purpose: 'Цель', f_purpose_ph: 'например: учёба', f_purpose_default: 'учёба',
    f_purpose_hint: 'Если оставить пустым — «{p}» (общее использование)',
    f_purpose_q: 'ИИ прочитает эту цель как вопрос — начните её не со слов «뭐 · 무엇 · 무슨 · 어떤 · what · which»',
    f_submit: 'Подать заявку', f_sending: 'Отправляем…', f_blocked: 'В таком виде заявку подать нельзя',
    f_flow: 'После заявки ИИ составит черновик и проверит правила; бронь появится только после того, как вы проверите и подтвердите её.',
    f_sentence: 'Фраза для ИИ',
    w_hours: 'вне часов работы ({open}–{close})', w_grid: 'нужен шаг {grid} мин и не меньше {min} мин',
    w_horizon: 'дата вне периода {today} – {last}', w_past: 'выбранное время уже прошло — выберите другое',
    w_daily: 'за день выйдет {total} — больше максимума {max}', w_training: 'для этого оборудования нужен инструктаж — {user}: инструктажа нет',
    w_team: 'оборудование только для команды {team}', w_overlap: 'в {start}–{end} уже есть бронь', w_overlap_mine: 'в {start}–{end} уже есть ваша бронь',
    w_capacity: '{n} чел. — больше вместимости {cap}',
    w_same: 'это время уже ваша бронь ({id})', w_rule: 'правило',

    q_examples: 'Примеры — нажмите, чтобы вставить', q_sending: 'Отправляем…', q_empty: 'Сначала напишите фразу',
    q_ko_only: 'ИИ понимает корейские и английские фразы — по-русски не поймёт',
    ex_cross_tip: '{id} — бронь {who}: чужую бронь ИИ не отменяет, а отказывает (R-07)',
    prev_rejected: 'Ожидавший подтверждения запрос отклонён и закрыт — ничего не изменилось',

    p_title: 'Ход обработки', p_running: 'Обрабатывается на сервере…',
    p_running_sub: 'Запрос идёт до конца или до момента, когда нужно ваше решение; потом запись показывается по шагам.',
    p_skip: 'Показать до конца', log_title: 'Журнал обработки ({n})',
    expert: 'Подробно на экспертном экране →', expert_tip: 'Открыть этот же запуск на экране «Живой запуск» (события, JSON, 5 уровней проверки)',
    steps_label: 'Пять шагов, через которые проходит бронь',
    s_model_t: 'ИИ-модель', s_model_a: 'пред­лага­ет черновик', s_host_t: 'Host', s_host_a: 'про­веря­ет права и правила',
    s_human_t: 'Человек', s_human_a: 'под­твер­жда­ет сам', s_server_t: 'MCP-сервер', s_server_a: 'про­веря­ет ещё раз', s_db_t: 'БД', s_db_a: 'запи­сы­ва­ет',
    s_model_tip: 'В этом демо на месте ИИ-модели стоит код на правилах — на одну и ту же фразу он всегда даёт один и тот же черновик',
    st_todo: 'ждёт', st_now: 'идёт', st_done: 'готово', st_blocked: 'остановлено', st_stop: 'остановилась', st_ask: 'вопрос',
    st_warn: 'нет ответа', st_skip: 'не нужно', st_wait: 'ждёт решения', st_rejected: 'отклонено',
    n_draft: 'черновик готов', n_cancel: 'отмена {id}', n_ask: 'нужно уточнение', n_answered: 'только ответ',
    n_rules: 'нарушено правил: {n}', n_stopped: 'ничего не изменила', n_pass: 'пройдено', n_blocked_some: 'остановлено предложений: {n}',
    n_ap_wait: 'ждёт вашего решения', n_ap_ok: 'подтверждено', n_ap_no: 'отклонено', n_lost: 'проверяем исход', n_db: '{id} записана', n_db_cancel: '{id} отменена',
    ps_running: 'обрабатывается', ps_wait_approval: 'ждёт вашего решения', ps_wait_answer: 'ждёт вашего ответа', ps_booked: 'забронировано',
    ps_cancelled: 'отменено', ps_answered: 'ответ дан', ps_refused: 'отказано', ps_stopped: 'остановлено', ps_failed: 'сбой', ps_closed: 'закрыто',
    ps_unknown: 'нужно проверить исход',
    who_user: 'Вы', who_model: 'ИИ-модель', who_host: 'Host', who_human: 'Вы', who_server: 'MCP-сервер', who_db: 'БД',
    y_sent: 'Отправленный запрос',
    y_read: 'посмотрела нужные данные: {what}',
    tool_resources_search: 'поиск свободных комнат', tool_rules_search: 'поиск правил', tool_bookings_list_mine: 'список ваших броней',
    tool_operations_status: 'статус операции', tool_other: '{name}',
    y_propose_create: 'составила черновик брони', y_propose_cancel: 'предложила отменить бронь {id}',
    y_check_rules: 'проверка правил пройдена — черновик ничего не нарушает',
    y_check_write: 'проверка прав пройдена — теперь нужно ваше подтверждение',
    y_check_owner: 'проверка прав пройдена — это ваша бронь; теперь нужно ваше подтверждение',
    y_block_rules: 'проверка правил не пройдена — черновик нарушает правила',
    y_block_host: 'Host остановил это: {why}',
    y_stop: 'остановилась и ничего не изменила', y_stop_after: 'поэтому остановилась и ничего не изменила',
    y_stop_rejected: 'остановилась: вы отклонили', y_stop_server: 'остановилась: сервер отказал', y_stop_write: 'остановилась, дальше не пошла',
    y_refs: 'Основание',
    y_ask: 'спросила, чего не хватает', y_answer: 'Вы ответили',
    y_ap_wait: 'нужно ваше подтверждение — показано точное содержимое', y_ap_ok: 'подтверждено — одноразово и только для этого содержимого',
    y_ap_no: 'отклонено — ничего не выполняется', y_seal: 'код подтверждения',
    y_srv_running: 'перепроверяет прямо перед записью', y_srv_ok: 'ещё раз проверил личность, вашу бронь, подтверждение и повтор — пройдено',
    y_srv_error: 'сервер отказал: {why}', y_srv_timeout: 'ответ потерялся — без повторной отправки проверяем исход',
    y_srv_reconciled: 'исход подтверждён запросом статуса — без повторной отправки', y_srv_unresolved: 'исход не подтверждён — нужна проверка человеком',
    y_db_create: 'записано — номер брони {id}', y_db_cancel: 'отмена записана — {id}', y_db_plain: 'записано',

    ap_title: 'Проверьте бронь', ap_title_cancel: 'Подтвердите отмену',
    ap_q_create: 'Забронировать именно так?', ap_q_cancel: 'Отменить эту бронь? Время снова станет свободным.',
    ap_approve: 'Подтвердить', ap_reject: 'Отклонить', ap_cancel_yes: 'Да, отменить', ap_cancel_no: 'Нет, оставить', ap_busy: 'Отправляем…',
    ap_res: 'Помещение', ap_when: 'Когда', ap_people: 'Человек', ap_people_n: '{n}', ap_purpose: 'Цель', ap_booking: 'Отменяемая бронь',
    ap_code: 'Код подтверждения', ap_code_tip: 'Отпечаток (хеш) этого содержимого — то же содержимое даёт тот же код',
    ap_bound: 'Подтверждение действует один раз и только для этого содержимого — если что-то изменится, нужно подтвердить заново.',
    ap_late_cancel: 'До начала меньше {cutoff} — отменить уже нельзя; нажмите «Нет, оставить»',
    ap_late_create: 'Время брони уже началось — так забронировать нельзя; отклоните и выберите другое время',
    ap_closed_late: 'Время вышло — сервер закрыл это подтверждение. Ничего не изменилось.',
    ap_closed_other: 'Этот запрос закрыт (истекло время и т. п.) — ничего не изменилось.',
    ap_assumed: '«{said}» понято как {as} — если имелось в виду другое время, отклоните и отправьте снова с 오전/오후.',
    ap_ttl: 'Решите в течение {m} мин', ap_keys: 'клавиши A — подтвердить · R — отклонить', ap_keys_cancel: 'клавиши A — отменить · R — оставить',
    ap_ttl_left: 'Осталось {left}', ap_ttl_tip: 'Если не решить за {ttl}, сервер закроет этот запрос — тогда ничего не изменится',
    ap_expired: 'Время на решение вышло — сервер закрывает этот запрос. Ничего не изменилось.',
    ap_closed_restart: 'Сервер перезапускался — этот запрос безопасно закрыт, ничего не изменилось.',
    rs_resume: 'Проверить заново и продолжить',
    rs_resume_tip: 'Сохранённый на сервере запрос проверяется заново по нынешним правилам и правам и продолжается новым запросом. Прежнее подтверждение не используется — проверьте содержимое и подтвердите снова.',
    rs_busy: 'Проверяем заново…', rs_done: 'Продолжено новым запросом {id} — проверьте содержимое снова',
    rs_resend: 'Сохранённой записи на сервере нет — та же фраза отправлена заново; проверьте содержимое снова',
    rs_failed: 'Не удалось продолжить', rs_from: 'продолжение запроса {id}',
    people_n: '{n} чел.',

    c_eyebrow: 'ИИ спрашивает', c_need: 'Сообщите: {list}', c_known: 'Что уже понятно',
    c_cands: 'одно из: {list}', c_orig: 'Исходный вопрос ИИ-модели',
    c_day_full: 'В этот день максимум {max} уже занят ({ids}) — даже с временем запрос остановит правило R-02. Лучше отправить запрос на другой день.',
    c_day_left: 'В этот день у вас {used} — можно ещё {left}.',
    c_ko_note: 'Ответ ИИ понимает по-корейски или по-английски — например «내일», «오후 2시», «1번» или кнопки ниже.',
    c_ko_note_typed: 'Ответ ИИ понимает по-корейски или по-английски — например «내일», «오후 2시», «1번».',
    c_answer: 'Ответить', c_busy: 'Отправляем…', c_ph: 'например: {example}', c_ph_res: 'например: 1번, 회의실 202 или 아무거나',
    c_from_form: 'Ответить значениями формы', c_quick: 'Быстрые ответы — отправляются сразу', c_any: 'Любой — вариант № 1',
    c_unclear: 'ИИ не понял запрос — ответьте по-корейски или по-английски: что, когда и на сколько человек (его вопрос — ниже).',
    qf_d1: 'завтра', qf_d2: 'послезавтра', qf_mon: 'в понедельник следующей недели', qf_from: 'с {t}',
    c_label: 'Ответ на вопрос ИИ-модели',
    c_offline: 'Офлайн-запись: можно воспроизвести только записанный ответ', c_blocked: 'Этот запуск больше не принимает ответ',
    fld_date: 'дата', fld_start: 'время начала', fld_end: 'время конца', fld_resource_id: 'комната или оборудование', fld_attendees: 'число людей', fld_booking_id: 'номер брони',

    r_booked: 'Бронь оформлена · {id}', r_booked_sub: 'Она появилась в расписании и в «Моих бронях».',
    r_cancelled: 'Бронь отменена · {id}', r_cancelled_sub: 'Это время снова свободно.',
    r_refused: 'Отказано — ничего не изменилось', r_rejected: 'Вы отклонили — ничего не выполнено',
    r_answered: 'Дан ответ — ничего не изменилось', r_failed: 'Сбой — ничего не изменилось',
    r_stopped: 'Остановлено — ничего не изменилось',
    r_closed: 'Запрос закрыт',
    r_unknown: 'Пока неизвестно, записано ли',
    r_unknown_sub: 'Запрос на запись дошёл до сервера, но ответ потерялся. Повторная отправка могла бы дать дубликат, поэтому проверяется сама запись сервера.',
    rc_check: 'Проверить, записано ли на самом деле', rc_check_tip: 'Запись сервера (operations.status) проверяется по номеру операции этого запроса — без повторной отправки',
    rc_busy: 'Проверяем…', rc_booked: 'Бронь действительно записана ({id})', rc_cancelled: 'Отмена действительно записана ({id})',
    rc_none: 'Не записано — повторная заявка не создаст дубликат', rc_failed: 'Не удалось проверить', rc_at: 'по записи сервера на {time}',
    r_partial_create: 'Бронь {id} записана — остальное не выполнено', r_partial_cancel: 'Отмена {id} записана — остальное не выполнено',
    r_partial_sub: 'Записанное видно ниже в «Моих бронях». Почему запуск остановился — в ответе ИИ-модели.',
    r_offline_world: 'Это воспроизведение записи — расписание и «Мои брони» не меняются.',
    r_answer: 'Ответ ИИ-модели', r_answer_show: 'Показать ответ ИИ-модели', r_next: 'Что можно сделать', r_to_mine: 'К моим броням',
    nx_hours: 'выберите время с {open} до {close}',
    nx_daily_full: 'в этот день уже занято {used} ({ids}) — выберите другой день или отмените ту бронь',
    nx_daily_left: 'в этот день можно ещё только {left} (уже {used}) — сократите время или выберите другой день',
    nx_daily: 'максимум {max} в день на все брони вместе — сократите до {max}',
    nx_horizon: 'выберите дату с {from} по {to}',
    nx_training: 'пользоваться могут только прошедшие инструктаж — пройдите его и подайте заявку снова',
    nx_team: 'бронировать могут только студенты команды {team} — выберите другое оборудование',
    nx_overlap: 'это время уже занято — выберите свободную ячейку в расписании',
    nx_cancel_rule: 'отменять можно только свою бронь и не позже чем за {cutoff} до начала',
    nx_capacity: 'уменьшите число людей до {cap} или выберите комнату побольше',
    nx_grid: 'выбирайте с шагом {grid} мин, не меньше {min} мин',
    nx_privacy: 'у чужих броней видно только время',
    nx_approval: 'бронь и отмена выполняются только после вашего подтверждения',
    nx_noshow: 'ограничение за неявки — справочное правило',
    nx_permission: 'отменять можно только свою бронь — чужие брони менять нельзя',
    nx_provenance: 'напишите нужные значения прямо во фразе — значения, которых не было в запросе, Host не пропустит',
    nx_late: 'до начала меньше {cutoff} — отменить уже нельзя',
    nx_conflict: 'за это время слот занял кто-то другой — выберите другое время',
    nx_rejected: 'измените содержимое и подайте заявку снова', nx_kept: 'бронь осталась как была — делать ничего не нужно',
    nx_other: 'подробная причина — на экспертном экране',

    m_title: 'Мои брони', m_empty: 'Предстоящих броней нет',
    m_note: 'Цель видите только вы. У чужих броней видно только время.',
    m_col_id: 'Номер', m_col_date: 'Дата', m_col_time: 'Время', m_col_res: 'Помещение', m_col_people: 'Человек',
    m_col_purpose: 'Цель', m_col_state: 'Статус', m_col_act: 'Действие',
    m_st_open: 'забронировано', m_st_locked: 'забронировано', m_st_ongoing: 'идёт сейчас', m_st_past: 'завершено', m_st_cancelled: 'отменено',
    m_cancel: 'Отменить', m_cancel_tip: 'Отправит фразу «{text}» по тому же пути — отмена только после вашего подтверждения',
    m_locked: 'отмена закрыта', m_locked_tip: 'Отменить можно не позже чем за {cutoff} до начала',
    m_past_tip: 'Прошедшую бронь отменить нельзя', m_ongoing_tip: 'Идущую бронь отменить нельзя',
    m_history: 'Прошедшие и отменённые ({n})',

    o_title: 'Для живого запуска нужен API-сервер',
    o_body: 'Сейчас показываются записанные данные (offline), поэтому новая фраза не выполняется. Результат не выдумывается — можно посмотреть только реально записанные запуски.',
    o_cmd: 'Запустить API-сервер',
    o_list: 'Записанные запуски', o_replay: 'Воспроизвести', o_recorded_as: 'записано как {user}',
    o_tag: 'запись · {id}', o_tag_tip: 'Сохранённая запись реального запуска показывается как есть (web/snapshot)',
    o_sibling: 'Это решение записано в другом запуске того же запроса ({id}) — он показывается с начала',

    e_run: 'Не удалось отправить запрос', e_ap: 'Не удалось отправить решение', e_answer: 'Не удалось отправить ответ',
    e_world: 'Не удалось загрузить расписание',
    announce_step: 'Шаг {n}, {who}: {state}',
  },
});

/* Plain reasons for the real error / validation codes (validator.py, executor.py, the MCP server). */
register('bookwhy', {
  ko: {
    PROVENANCE: '요청에 없던 값이라 거부', PERMISSION_DENIED: '다른 사람의 예약', RULE_VIOLATION: '규칙 위반이 있는 초안',
    APPROVAL_MISMATCH: '승인한 내용과 달라요', APPROVAL_EXPIRED: '승인 시간이 지났어요', APPROVAL_REPLAYED: '이미 쓴 승인이에요',
    APPROVAL_REQUIRED: '사람의 승인이 없어요', APPROVAL_FLAG: '승인이 필요한 일을 승인 없이 하려 했어요', APPROVAL_REJECTED: '내가 거절했어요',
    CONFLICT: '그 사이 같은 시간에 다른 예약이 생겼어요', TOO_LATE: '시작 {cutoff} 전이 지났어요', SLOT_STARTED: '예약 시간이 이미 시작됐어요',
    UNREGISTERED_TOOL: '등록되지 않은 도구', SCHEMA_ERROR: '형식이 맞지 않는 제안', SYNTAX_ERROR: '읽을 수 없는 제안',
    INVALID_SLOT: '날짜·시간 형식이 맞지 않아요 ({grid}분 단위, 오늘부터 {days}일 이내)', RESOURCE_NOT_FOUND: '없는 방·장비',
    REQUEST_MISMATCH: '다른 실행의 제안', TEMPORARY: '내 예약 목록을 지금 확인하지 못했어요', BUDGET: '정해진 시도 횟수를 다 썼어요',
    NOT_FOUND: '찾을 수 없어요 (또는 다른 사람의 것)', FORBIDDEN: '서버가 허용하지 않아요', UNAUTHENTICATED: '로그인 세션이 없어요',
    IDEMPOTENCY_CONFLICT: '같은 작업 번호에 다른 내용', SERVICE_UNAVAILABLE: '서비스가 잠시 멈췄어요', TIMEOUT: '제한 시간 안에 응답이 없어요',
    OUTPUT_CONTRACT: '도구 응답이 약속된 형식과 달라요', DRAFT_NOT_FOUND: '초안이 없거나 만료됐어요',
    PRIVACY_LEAK: '다른 사람의 비공개 정보가 들어 있어요', EVIDENCE_NOT_FOUND: '근거가 없는 인용',
    UNSUPPORTED_COMPLETION: '실제로 기록되지 않았는데 완료라고 했어요', RUN_CLOSED: '실행이 이미 닫혔어요',
    RUN_NOT_WAITING: '실행이 지금 기다리고 있지 않아요', APPROVAL_NOT_PENDING: '기다리는 승인이 아니에요', RUN_FAILED: '실행을 시작하지 못했어요',
    NETWORK: '서버에 연결하지 못했어요', NO_RECORDING: '오프라인 기록에 없는 요청이에요',
    PAYLOAD_TOO_LARGE: '요청이 너무 커요', HTTP_413: '요청이 너무 커요',
    RUN_BUSY: '앞의 요청이 끝난 뒤 다시 보내 주세요', SERVER_BUSY: '서버가 바빠요 — 잠시 뒤 다시 시도해 주세요', HTTP_429: '서버가 바빠요 — 잠시 뒤 다시 시도해 주세요',
    NOT_RESUMABLE: '이어 할 수 없는 요청이에요 (이미 이어 갔거나 다른 이유로 닫혔어요)', NOT_RECONCILABLE: '확인할 쓰기가 없는 요청이에요',
    RECONCILE_FAILED: '서버 기록을 확인하지 못했어요 — 잠시 뒤 다시 눌러 주세요',
    RUN_STALE: '보낸 뒤 시간이 지나 이어 갈 수 없어요 — 다시 보내 주세요', INVALID_ARGUMENT: '요청 형식이 맞지 않아요',
    PIN_REQUIRED: 'PIN이 필요해요', PIN_WRONG: 'PIN이 맞지 않아요', NOT_AVAILABLE_OFFLINE: '오프라인 기록으로는 할 수 없어요',
    other: '검사에서 거부됐어요',
  },
  ru: {
    PROVENANCE: 'значения не было в запросе — отказ', PERMISSION_DENIED: 'это чужая бронь', RULE_VIOLATION: 'черновик нарушает правила',
    APPROVAL_MISMATCH: 'не совпадает с подтверждённым содержимым', APPROVAL_EXPIRED: 'время подтверждения истекло', APPROVAL_REPLAYED: 'подтверждение уже использовано',
    APPROVAL_REQUIRED: 'нет подтверждения человека', APPROVAL_FLAG: 'действие, требующее подтверждения, без подтверждения', APPROVAL_REJECTED: 'вы отклонили',
    CONFLICT: 'за это время слот занял другой', TOO_LATE: 'до начала меньше {cutoff}', SLOT_STARTED: 'время брони уже началось',
    UNREGISTERED_TOOL: 'незарегистрированный инструмент', SCHEMA_ERROR: 'неверный формат предложения', SYNTAX_ERROR: 'предложение не читается',
    INVALID_SLOT: 'неверные дата или время (шаг {grid} мин, не дальше чем на {days} дн. вперёд)', RESOURCE_NOT_FOUND: 'такой комнаты или оборудования нет',
    REQUEST_MISMATCH: 'предложение от другого запуска', TEMPORARY: 'не удалось сейчас проверить ваши брони', BUDGET: 'лимит попыток исчерпан',
    NOT_FOUND: 'не найдено (или принадлежит другому)', FORBIDDEN: 'сервер не разрешает', UNAUTHENTICATED: 'нет сессии входа',
    IDEMPOTENCY_CONFLICT: 'тот же номер операции с другим содержимым', SERVICE_UNAVAILABLE: 'сервис временно недоступен', TIMEOUT: 'нет ответа вовремя',
    OUTPUT_CONTRACT: 'ответ инструмента не по контракту', DRAFT_NOT_FOUND: 'черновика нет или он истёк',
    PRIVACY_LEAK: 'есть чужие скрытые данные', EVIDENCE_NOT_FOUND: 'ссылка на несуществующее основание',
    UNSUPPORTED_COMPLETION: 'заявлено «готово», но записи нет', RUN_CLOSED: 'запуск уже закрыт',
    RUN_NOT_WAITING: 'запуск сейчас ничего не ждёт', APPROVAL_NOT_PENDING: 'это подтверждение уже не ожидается', RUN_FAILED: 'запуск не начался',
    NETWORK: 'нет связи с сервером', NO_RECORDING: 'такого запроса нет в офлайн-записях',
    PAYLOAD_TOO_LARGE: 'запрос слишком большой', HTTP_413: 'запрос слишком большой',
    RUN_BUSY: 'отправьте снова, когда закончится предыдущий запрос', SERVER_BUSY: 'сервер занят — попробуйте чуть позже', HTTP_429: 'сервер занят — попробуйте чуть позже',
    NOT_RESUMABLE: 'этот запрос нельзя продолжить (уже продолжен или закрыт по другой причине)', NOT_RECONCILABLE: 'у этого запроса нет записи для проверки',
    RECONCILE_FAILED: 'не удалось проверить запись сервера — нажмите ещё раз чуть позже',
    RUN_STALE: 'с отправки прошло время — продолжить нельзя, отправьте снова', INVALID_ARGUMENT: 'неверный формат запроса',
    PIN_REQUIRED: 'нужен PIN', PIN_WRONG: 'неверный PIN', NOT_AVAILABLE_OFFLINE: 'в офлайн-записях это недоступно',
    other: 'отказ проверки',
  },
});

/* Rule titles — KO equals the seed corpus titles (safeslot/domain/seed.py; tests/test_api_ui.py checks it). */
register('bookrule', {
  ko: {
    'R-01': '운영 시간', 'R-02': '1인 1일 최대 2시간', 'R-03': '예약 가능 기간', 'R-04': '교육 이수 장비', 'R-05': '팀 전용 장비',
    'R-06': '중복 예약 금지', 'R-07': '본인 예약 취소', 'R-08': '정원', 'R-09': '30분 단위', 'R-10': '노쇼 제한',
    'R-11': '개인정보 보호', 'R-12': '승인 후 실행',
  },
  ru: {
    'R-01': 'часы работы', 'R-02': 'не больше 2 часов в день', 'R-03': 'период бронирования', 'R-04': 'оборудование после инструктажа',
    'R-05': 'оборудование своей команды', 'R-06': 'без пересечений', 'R-07': 'отменять только свою бронь', 'R-08': 'вместимость',
    'R-09': 'шаг 30 минут', 'R-10': 'ограничение за неявки', 'R-11': 'приватность', 'R-12': 'выполнение после подтверждения',
  },
});

/** B('key', vars) → t('book.key', vars). */
export const B = (key, vars) => t(`book.${key}`, vars);

/** '2시간' / '30분' / '1시간 30분' (RU: '2 ч', '30 мин'). */
export function durationText(min) {
  if (!Number.isFinite(min) || min <= 0) return '';
  const h = Math.floor(min / 60);
  const m = min % 60;
  if (!h) return B('dur_m', { n: m });
  return m ? B('dur_hm', { h, m }) : B('dur_h', { n: h });
}

/** The limit values a plain sentence may name — always read from ./limits.js. */
export function limitVars() {
  return {
    open: LIM.open_time, close: LIM.close_time, grid: LIM.grid_minutes, min: LIM.min_minutes, days: LIM.horizon_days,
    max: LIM.daily_minutes, cutoff: durationText(LIM.cancel_cutoff_minutes),
  };
}

/** Plain reason of an error / validation code ('' for none). */
export function codeWhy(code) {
  if (!code) return '';
  return has(`bookwhy.${code}`) ? t(`bookwhy.${code}`, limitVars()) : t('bookwhy.other');
}

/** Plain title of a rule id ('' when unknown). */
export function ruleTitle(id) {
  return has(`bookrule.${id}`) ? t(`bookrule.${id}`) : '';
}

/** Plain name of a read tool. */
export function toolName(name) {
  const key = `book.tool_${String(name || '').replace(/\./g, '_')}`;
  return has(key) ? t(key) : t('book.tool_other', { name: String(name || '') });
}

/** Plain name of a slot an ask_human decision needs. */
export function fieldName(f) {
  return has(`book.fld_${f}`) ? t(`book.fld_${f}`) : String(f);
}

/** A server message without the machine ids in brackets: '오실로스코프(EQ-OSC)는 …' → '오실로스코프는 …'. */
export function plainServerText(text) {
  return String(text || '').replace(/\s*\((?:R-\d{3}|EQ-[A-Z0-9]+)\)/g, '').trim();
}

const RU_MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];

/** 'YYYY-MM-DD' → '2026년 12월 2일 (수)' · RU '2 декабря 2026 (ср)' (calendar arithmetic in UTC, no time-zone drift). */
export function longDate(ymd, { weekday = true } = {}) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(ymd || ''));
  if (!m) return String(ymd || '');
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const wd = new Date(Date.UTC(y, mo - 1, d)).getUTCDay();
  const w = weekday ? ` (${t(`common.wd${wd}`)})` : '';
  return getLang() === 'ru' ? `${d} ${RU_MONTHS[mo - 1]} ${y}${w}` : `${y}년 ${mo}월 ${d}일${w}`;
}
