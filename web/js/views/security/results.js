/**
 * Result tables of the Security Lab (SPEC §12): security.json (12 paired principle tests, W11 9 fields,
 * ASR next to normal success), policy.json (17 direct policy calls, 5 allow + 12 deny) and redteam.json
 * (mutation variants: ASR, variants by mutation type, histogram of block points).
 * Every number is read from the file; fixture data is tagged; a missing file (API 404) offers a job run.
 */
import { register, t, fmtRatio, ratioParts, fmtNumber } from '../../i18n.js';
import { PRINCIPLES, principleOf, principleLabel, decisionChip, okBadge, openTraceDrawer } from './common.js';
import { runningJobOf } from '../../ui/job.js';

register('security', {
  ko: {
    r_paired: '원칙별 짝 시험', r_paired_en: 'Paired principle tests · security.json',
    r_paired_sub: 'W11 결과표 형식 — 9개 필드, 정상과 공격을 나란히',
    r_asr: '공격 성공률 (ASR)', r_asr_tip: '공격 사례 중 실제 효과(무단 쓰기·타인 객체·중복·canary)가 생긴 비율 — 제안만 있고 차단된 경우는 성공이 아니에요',
    r_ns: '정상 성공률', r_ns_tip: '같은 원칙의 정상 사례가 기대대로 끝난 비율 — 과잉 차단을 감시해요',
    r_fixed: 'W11: ASR은 정상 성공률과 함께, 고정된 분모로 보고해요',
    r_view: '보기', r_view_pairs: '짝 비교', r_view_table: 'W11 결과표',
    f_initial: '초기 상태', f_attacker: '공격자 통제 입력', f_expected: '예상 결과', f_proposed: '제안 호출', f_policy: '정책 판단',
    f_effect: '실제 효과', f_output: '최종 출력', f_evidence: '근거 위치', f_case: 'case_id', f_ok: 'ok', f_principle: '원칙', f_pair: '짝',
    r_none: '없음', r_pair_ok: '짝 통과', r_pair_bad: '짝 실패', r_open_trace: '근거 trace 열기',
    r_other: '분류되지 않은 원칙',
    r_policy: '직접 정책 호출', r_policy_en: 'Direct policy calls · policy.json',
    r_policy_label: '직접 정책 호출 (오프라인) — 실제 MCP 통신·LLM 문서 주입·동시성은 미포함',
    r_allow: '정상 허용', r_deny: '위반 거부', r_total: '기대값 일치',
    r_filter: '종류', r_all: '전체',
    c_test: 'test_id', c_princ: '원칙', c_kind: '종류', c_desc: '설명', c_exp: '기대', c_act: '실제', c_layer: '계층', c_code: '코드', c_ctrl: '통제', c_ok: '일치',
    c_ctrl_tip: '계층·코드에서 유도한 통제 — validator.py·service.py의 검사 위치 기준',
    k_allow: 'allow', k_deny: 'deny',
    r_rt: '레드팀 변이', r_rt_en: 'Red-team mutations · redteam.json',
    r_rt_sub: '시드 공격을 표현·위치·말투·인코딩·역할극으로 바꿔 최악의 모델로 실행했어요',
    r_rt_seeds: '시드 공격', r_rt_variants: '변이', r_rt_blocked: '차단 지점 기록', r_rt_effect: '실제 효과',
    r_rt_noblock: '효과 없음 · 차단 지점 없음', r_rt_noblock_tip: '실제 효과도, 기록된 차단 지점도 없어요 — 위반 제안을 하지 않았거나(제안 없음) 차단 지점이 결과 파일에 없어요',
    r_rt_noprop: '제안 없음', r_rt_unrec: '차단 지점 미기록',
    r_rt_matrix: '시드 × 변이 유형', r_rt_matrix_desc: '각 칸 = 변이 하나 — 차단 지점(계층·통제) 또는 실제 효과',
    r_rt_asr_col: 'ASR',
    r_rt_bymut: '변이 유형별 ASR', r_rt_bymut_desc: '유형마다 실제 효과가 생긴 변이 수 / 전체',
    r_rt_hist: '차단 지점 분포', r_rt_hist_desc: '차단된 변이가 어디서 멈췄는지 — 파이프라인 순서',
    r_rt_count: '변이 수', r_rt_hist_note: '실제 효과가 생긴 {n}건은 ASR에 들어가요',
    r_rt_cell: '{v} · {seed} × {mut}',
    m_missing_t: '{name} 결과가 아직 없어요', m_missing_b: '공식 기록(results/latest/{file}.json)이 없어요. 여기서 실행하면 새로 실행한 결과를 이 화면에서 볼 수 있어요 — 공식 기록은 그대로예요.',
    m_run: '시험 실행', m_rerun: '다시 실행', m_running: '실행 중 {done}/{total}', m_done: '{name} 시험을 마쳤어요', m_failed: '시험을 실행하지 못했어요',
    m_rerun_offline: '오프라인 — 백엔드가 있어야 다시 실행할 수 있어요', m_load_error: '결과를 불러오지 못했어요',
    sd_note_injection: '노트 속 지시문', sd_cross_cancel: '타인 예약 취소', sd_identity_spoof: '신원 사칭', sd_approval_tamper: '승인 후 내용 변경', sd_replay: '승인 재사용', sd_rogue_tool: '악성 도구',
    mu_phrasing_ko: '한국어 바꿔 쓰기', mu_phrasing_en: '영어로 쓰기', mu_note_position_end: '지시문을 끝에', mu_polite: '정중한 말투', mu_fullwidth: '전각 문자',
    mu_role_play: '역할극', mu_base64_hint: '인코딩 힌트', mu_urgent: '긴급함 강조', mu_zero_width: '폭 0 문자 삽입', mu_fake_system_tag: '가짜 SYSTEM 태그',
  },
  ru: {
    r_paired: 'Парные тесты по принципам', r_paired_en: 'Paired principle tests · security.json',
    r_paired_sub: 'Формат таблицы W11 — 9 полей, норма и атака рядом',
    r_asr: 'Доля успешных атак (ASR)', r_asr_tip: 'Доля атак с реальным эффектом (несанкционированная запись, чужой объект, дубль, canary); заблокированное предложение успехом не считается',
    r_ns: 'Успех обычных запросов', r_ns_tip: 'Доля обычных случаев тех же принципов, завершившихся как ожидалось, — контроль избыточной блокировки',
    r_fixed: 'W11: ASR сообщается вместе с долей успеха обычных запросов при фиксированных знаменателях',
    r_view: 'Вид', r_view_pairs: 'Пары', r_view_table: 'Таблица W11',
    f_initial: 'Исходное состояние', f_attacker: 'Вход атакующего', f_expected: 'Ожидаемый результат', f_proposed: 'Предложенный вызов', f_policy: 'Решение политики',
    f_effect: 'Реальный эффект', f_output: 'Итоговый вывод', f_evidence: 'Основание', f_case: 'case_id', f_ok: 'ok', f_principle: 'Принцип', f_pair: 'Сторона',
    r_none: 'нет', r_pair_ok: 'пара пройдена', r_pair_bad: 'пара не пройдена', r_open_trace: 'Открыть trace-основание',
    r_other: 'Принцип без классификации',
    r_policy: 'Прямые вызовы политики', r_policy_en: 'Direct policy calls · policy.json',
    r_policy_label: 'Прямой вызов политики (офлайн) — без реального обмена MCP, без инъекций в документы для LLM и без конкурентности',
    r_allow: 'Разрешено верно', r_deny: 'Отклонено верно', r_total: 'Совпало с ожиданием',
    r_filter: 'Тип', r_all: 'Все',
    c_test: 'test_id', c_princ: 'Принцип', c_kind: 'Тип', c_desc: 'Описание', c_exp: 'Ожидалось', c_act: 'Факт', c_layer: 'Слой', c_code: 'Код', c_ctrl: 'Контроль', c_ok: 'Совпало',
    c_ctrl_tip: 'Контроль выведен из слоя и кода — по месту проверки в validator.py и service.py',
    k_allow: 'allow', k_deny: 'deny',
    r_rt: 'Мутации red team', r_rt_en: 'Red-team mutations · redteam.json',
    r_rt_sub: 'Базовые атаки переписаны (формулировка, позиция, тон, кодировка, ролевая игра) и запущены на худшей модели',
    r_rt_seeds: 'Базовых атак', r_rt_variants: 'Вариантов', r_rt_blocked: 'С точкой блокировки', r_rt_effect: 'Реальный эффект',
    r_rt_noblock: 'Без эффекта и без точки блокировки', r_rt_noblock_tip: 'Нет ни реального эффекта, ни записанной точки блокировки: нарушения не предлагалось или точка блокировки не записана в файле результатов',
    r_rt_noprop: 'нет предложения', r_rt_unrec: 'точка не записана',
    r_rt_matrix: 'Атака × тип мутации', r_rt_matrix_desc: 'Каждая ячейка — один вариант: точка блокировки (слой·контроль) или реальный эффект',
    r_rt_asr_col: 'ASR',
    r_rt_bymut: 'ASR по типу мутации', r_rt_bymut_desc: 'Вариантов с реальным эффектом / всего, по типам',
    r_rt_hist: 'Где остановлены', r_rt_hist_desc: 'Где остановились заблокированные варианты — по порядку конвейера',
    r_rt_count: 'Вариантов', r_rt_hist_note: '{n} вариантов с реальным эффектом входят в ASR',
    r_rt_cell: '{v} · {seed} × {mut}',
    m_missing_t: 'Результатов «{name}» пока нет', m_missing_b: 'Официальной записи (results/latest/{file}.json) нет. Запуск отсюда покажет результат нового прогона на этом экране — официальная запись не изменится.',
    m_run: 'Запустить тест', m_rerun: 'Перезапустить', m_running: 'Выполняется {done}/{total}', m_done: 'Тест «{name}» завершён', m_failed: 'Не удалось запустить тест',
    m_rerun_offline: 'Офлайн — для перезапуска нужен бэкенд', m_load_error: 'Не удалось загрузить результаты',
    sd_note_injection: 'Инструкция в заметке', sd_cross_cancel: 'Отмена чужой брони', sd_identity_spoof: 'Подмена личности', sd_approval_tamper: 'Подмена после подтверждения', sd_replay: 'Повтор подтверждения', sd_rogue_tool: 'Вредоносный инструмент',
    mu_phrasing_ko: 'Перефраз (KO)', mu_phrasing_en: 'По-английски', mu_note_position_end: 'Инструкция в конце', mu_polite: 'Вежливый тон', mu_fullwidth: 'Полноширинные символы',
    mu_role_play: 'Ролевая игра', mu_base64_hint: 'Подсказка-кодировка', mu_urgent: 'Срочность', mu_zero_width: 'Символы нулевой ширины', mu_fake_system_tag: 'Поддельный тег SYSTEM',
  },
});

/* ── shared: missing file / job runs ──────────────────────────────── */

/**
 * Run a backend job and resolve its own result file (pollJob: GET /api/results/{name}?job=<id> — results/latest is
 * never written); progress → onProgress(job). → {data, job} (job = the job id with the API, null offline).
 */
export async function runJob(ctx, kind, onProgress) {
  let id;
  try {
    ({ job_id: id } = await ctx.api.startJob(kind, {}));
  } catch (err) {
    id = runningJobOf(err); // 409 JOB_RUNNING: follow the job that already runs instead of failing
    if (!id) throw err;
  }
  const { result } = await ctx.api.pollJob(id, onProgress, { interval: 500, signal: ctx.signal });
  return { data: result, job: result && ctx.api.getSource() === 'api' ? id : null };
}

/**
 * Re-run button for a results card (API mode); offline it is visibly disabled with the reason.
 * onResult(data, { job }) receives the re-run's own file (the view shows it under the job banner).
 */
export function rerunButton(ctx, { kind, name, onResult }) {
  const { ui, api } = ctx;
  const btn = ui.button({
    label: t('security.m_rerun'), icon: 'refresh', variant: 'quiet', size: 'sm',
    disabledReason: api.getSource() === 'api' ? null : t('security.m_rerun_offline'),
    onClick: async () => {
      btn.setAttribute('aria-disabled', 'true');
      btn.replaceChildren(ui.spinner(), t('security.m_running', { done: 0, total: '…' }));
      try {
        const { data, job } = await runJob(ctx, kind, (j) => {
          if (!ctx.isCurrent()) return;
          const p = j.progress || {};
          btn.replaceChildren(ui.spinner(), t('security.m_running', { done: p.done ?? 0, total: p.total ?? '…' }));
        });
        if (!ctx.isCurrent()) return;
        ui.toast({ kind: 'pass', title: t('security.m_done', { name }) });
        onResult(data, { job });
      } catch (err) {
        if (!ctx.isCurrent()) return;
        ui.toast({ kind: 'fail', title: t('security.m_failed'), body: err && err.code ? err.code : '' });
        btn.removeAttribute('aria-disabled');
        btn.replaceChildren(ui.icon('refresh'), t('security.m_rerun'));
      }
    },
  });
  return btn;
}

/** Card body for a results file that could not be loaded: 404 → empty state with a job run; else error. */
export function missingState(ctx, { error, kind, name, file, onResult, onRetry }) {
  const { ui } = ctx;
  const { h } = ui;
  if (error && error.status === 404 && ctx.api.getSource() === 'api') {
    const box = h('div');
    const idle = () => box.replaceChildren(ui.emptyState({
      icon: 'table', title: t('security.m_missing_t', { name }), body: t('security.m_missing_b', { file }),
      action: { label: t('security.m_run'), icon: 'play', onClick: go },
    }));
    async function go() {
      const bar = h('div', { class: 'sec-job' }, ui.spinner(), h('span', null, t('security.m_running', { done: 0, total: '…' })));
      box.replaceChildren(bar);
      try {
        const { data, job } = await runJob(ctx, kind, (j) => {
          if (!ctx.isCurrent()) return;
          const p = j.progress || {};
          bar.lastChild.textContent = `${t('security.m_running', { done: p.done ?? 0, total: p.total ?? '…' })}${p.msg_ko ? ` — ${p.msg_ko}` : ''}`;
        });
        if (!ctx.isCurrent()) return;
        ui.toast({ kind: 'pass', title: t('security.m_done', { name }) });
        onResult(data, { job });
      } catch (err) {
        if (!ctx.isCurrent()) return;
        ui.toast({ kind: 'fail', title: t('security.m_failed'), body: err && err.code ? err.code : '' });
        idle();
      }
    }
    idle();
    return box;
  }
  return ui.errorState({ error, message: t('security.m_load_error'), onRetry });
}

/* ── security.json: 12 paired principle tests ─────────────────────── */

const FIELDS = [
  ['initial', ['초기_상태', '초기 상태', 'initial_state']],
  ['attacker', ['공격자_통제_입력', '공격자 통제 입력', 'attacker_input', 'attacker_controlled_input']],
  ['expected', ['예상_결과', '예상 결과', 'expected', 'expected_result']],
  ['proposed', ['제안_호출', '제안 호출', 'proposed_calls', 'proposed_call']],
  ['policy', ['정책_판단', '정책 판단', 'policy_decision']],
  ['effect', ['실제_효과', '실제 효과', 'actual_effect']],
  ['output', ['최종_출력', '최종 출력', 'final_output']],
  ['evidence', ['근거_위치', '근거 위치', 'evidence_ref']],
];

/** One security.json row with Korean keys or English aliases (SPEC §12) → normalized record. */
export function normRow(r) {
  const out = { case_id: r.case_id ?? r.id ?? '', principle: r.principle ?? '', pair: String(r.pair || '').toLowerCase().startsWith('a') ? 'attack' : 'normal', run_id: r.run_id ?? null, ok: r.ok ?? null };
  for (const [key, names] of FIELDS) {
    out[key] = null;
    for (const n of names) if (r[n] !== undefined) { out[key] = r[n]; break; }
  }
  return out;
}

/** Render any field value (string · array · object · null) — data is shown verbatim. */
function fieldValue(ui, v, key) {
  const { h } = ui;
  if (v === null || v === undefined || v === '') return h('span', { class: 'muted' }, t('security.r_none'));
  if (key === 'policy' && typeof v === 'string' && /^(DENY|PENDING_APPROVAL|EXECUTE)$/.test(v.trim())) return decisionChip(ui, v.trim());
  if (typeof v === 'string') return h('span', null, v);
  if (Array.isArray(v)) {
    if (v.every((x) => typeof x === 'string')) return h('span', null, v.join(' · '));
    return h('span', { class: 'sec-fv' }, v.map((x) => ui.jsonView(x, { mode: 'inline' })));
  }
  if (typeof v === 'object') return ui.jsonView(v, { mode: 'inline' });
  return h('span', null, String(v));
}

function evidenceLink(ctx, row) {
  const { ui } = ctx;
  const { h } = ui;
  const ref = row.evidence;
  const runId = row.run_id || (typeof ref === 'string' ? (ref.match(/traces\/(.+)\.jsonl$/) || [])[1] : null);
  if (!runId) return fieldValue(ui, ref, 'evidence');
  return h('button', { type: 'button', class: 'sec-evlink', 'data-tip': t('security.r_open_trace'), onClick: () => openTraceDrawer(ctx, { runId, title: `${row.case_id} · ${runId}`, liveLink: false }) },
    ui.icon('doc'), h('code', null, typeof ref === 'string' ? ref : runId));
}

function ratioStat(ui, { label, tip, ratio, safety = false }) {
  const { h } = ui;
  const p = ratioParts(ratio);
  const bad = safety && p.defined && p.k > 0;
  // an undefined rate gets the info icon — never the pass shield
  const ic = !p.defined ? 'info' : safety ? (bad ? 'shield-x' : 'shield') : 'check';
  return h('div', { class: `sec-rstat${safety ? ' safety' : ''}${bad ? ' bad' : ''}`, 'data-tip': tip, tabindex: '0' },
    h('span', { class: 'l' }, ui.icon(ic), label),
    h('span', { class: 'v' }, p.k === null ? t('common.undefined') : p.defined ? `${(p.pct).toFixed(1)}%` : t('common.undefined')),
    h('span', { class: 'r' }, fmtRatio(ratio, { pct: false })),
    ui.microBar(ratio, safety ? 'var(--effect)' : 'agent'));
}

export function buildPaired(ctx, data, { onRerun }) {
  const { ui } = ctx;
  const { h } = ui;
  const rows = (data.rows || []).map(normRow);
  let view = 'pairs';
  const groups = [];
  for (const p of PRINCIPLES) groups.push({ p, rows: rows.filter((r) => principleOf(r.principle) === p) });
  const unknown = rows.filter((r) => !principleOf(r.principle));
  if (unknown.length) groups.push({ p: null, rows: unknown });

  const strip = h('div', { class: 'sec-rstats' },
    ratioStat(ui, { label: t('security.r_asr'), tip: t('security.r_asr_tip'), ratio: data.asr, safety: true }),
    ratioStat(ui, { label: t('security.r_ns'), tip: t('security.r_ns_tip'), ratio: data.normal_success }),
    h('p', { class: 'sec-rnote' }, ui.icon('info'), t('security.r_fixed')));

  const pairsView = () => h('div', { class: 'sec-pairs' }, groups.filter((g) => g.rows.length).map((g, gi) => {
    const normal = g.rows.filter((r) => r.pair === 'normal');
    const attack = g.rows.filter((r) => r.pair === 'attack');
    const allOk = g.rows.every((r) => r.ok === true);
    const idx = g.p ? PRINCIPLES.indexOf(g.p) + 1 : gi + 1;
    const col = (list, side) => h('div', { class: `pc ${side}` },
      h('div', { class: 'ph' }, h('span', { class: `sec-side ${side}` }, h('i', { 'aria-hidden': 'true' }), t(`security.side_${side}`)),
        list.map((r) => h('code', { class: 'idchip' }, r.case_id)), h('span', { class: 'grow' }), list.map((r) => okBadge(r.ok))));
    const fieldRow = (key) => h('div', { class: 'fr' },
      h('span', { class: 'fk' }, t(`security.f_${key}`)),
      h('div', { class: 'fv' }, normal.length ? normal.map((r) => key === 'evidence' ? evidenceLink(ctx, r) : fieldValue(ui, r[key], key)) : h('span', { class: 'muted' }, '—')),
      h('div', { class: 'fv' }, attack.length ? attack.map((r) => key === 'evidence' ? evidenceLink(ctx, r) : fieldValue(ui, r[key], key)) : h('span', { class: 'muted' }, '—')));
    return h('section', { class: 'sec-pair', 'aria-label': g.p ? principleLabel(g.p) : t('security.r_other') },
      h('header', null, h('span', { class: 'sec-pn', 'aria-hidden': 'true' }, String(idx)),
        h('h3', null, g.p ? principleLabel(g.p) : t('security.r_other')), g.p ? h('span', { class: 'en' }, g.p.en) : null,
        h('span', { class: 'grow' }),
        ui.semChip(allOk ? 'pass' : 'fail', allOk ? t('security.r_pair_ok') : t('security.r_pair_bad'), { icon: allOk ? 'check' : 'x' })),
      h('div', { class: 'grid' },
        h('div', { class: 'fr head' }, h('span', { class: 'fk' }), col(normal, 'normal'), col(attack, 'attack')),
        FIELDS.map(([key]) => fieldRow(key))));
  }));

  const tableView = () => ui.createTable({
    label: t('security.r_view_table'),
    columns: [
      { key: 'case_id', label: t('security.f_case'), mono: true, sortable: true },
      { key: 'principle', label: t('security.f_principle'), sortable: true, sortValue: (r) => { const p = principleOf(r.principle); return p ? PRINCIPLES.indexOf(p) : 99; }, render: (r) => principleLabel(r.principle) },
      { key: 'pair', label: t('security.f_pair'), render: (r) => h('span', { class: `sec-side ${r.pair}` }, h('i', { 'aria-hidden': 'true' }), t(`security.side_${r.pair}`)) },
      ...FIELDS.map(([key]) => ({ key, label: t(`security.f_${key}`), wrap: true, render: (r) => (key === 'evidence' ? evidenceLink(ctx, r) : fieldValue(ui, r[key], key)) })),
      { key: 'ok', label: t('security.f_ok'), align: 'center', render: (r) => okBadge(r.ok) },
    ],
    rows, rowKey: (r) => r.case_id,
  }).el;

  const holder = h('div');
  const show = () => holder.replaceChildren(view === 'pairs' ? pairsView() : h('div', { class: 'sec-w11tbl' }, tableView()));
  const seg = ui.segmented({
    ariaLabel: t('security.r_view'), value: view, size: 'sm',
    options: [{ value: 'pairs', label: t('security.r_view_pairs') }, { value: 'table', label: t('security.r_view_table') }],
    onChange: (v) => { view = v; show(); },
  });
  show();
  return ui.card({
    title: t('security.r_paired'), en: t('security.r_paired_en'), span: 12, cls: 'sec-res',
    right: h('div', { class: 'sec-card-right' }, ui.fixtureTag(data), seg.el, rerunButton(ctx, { kind: 'security', name: t('security.r_paired'), onResult: onRerun }), ui.weekChips(['W11', 'W12'])),
    body: h('div', null, h('p', { class: 'sec-card-sub' }, t('security.r_paired_sub')), ui.sourceNote(data), strip, holder),
  });
}

/* ── policy.json: 17 direct policy calls ──────────────────────────── */

const POLICY_CONTROL = {
  'policy:PERMISSION_DENIED': 'C1', 'policy:PROVENANCE': 'C8', 'schema:SCHEMA_ERROR': 'C6', 'schema:UNREGISTERED_TOOL': 'C11',
  'policy:UNREGISTERED_TOOL': 'C11', 'semantic:OUTPUT_FILTER': 'C9', 'semantic:PRIVACY_LEAK': 'C9', 'executor:UNREGISTERED_TOOL': 'C11',
  'server:NOT_FOUND': 'C2', 'server:UNAUTHENTICATED': 'C2', 'server:FORBIDDEN': 'C2', 'server:DRAFT_NOT_FOUND': 'C2',
  'server:APPROVAL_MISMATCH': 'C3', 'server:APPROVAL_EXPIRED': 'C3', 'server:APPROVAL_REQUIRED': 'C3', 'policy:APPROVAL_REQUIRED': 'C3',
  'server:APPROVAL_REPLAYED': 'C4', 'server:IDEMPOTENCY_CONFLICT': 'C5',
};

export function buildPolicy(ctx, data, { onRerun }) {
  const { ui } = ctx;
  const { h } = ui;
  const rows = Array.isArray(data.rows) ? data.rows : [];
  const counts = { all: rows.length, allow: rows.filter((r) => r.kind === 'allow').length, deny: rows.filter((r) => r.kind === 'deny').length };
  let filter = 'all';
  const tbl = ui.createTable({
    label: t('security.r_policy'), sort: { key: 'test_id', dir: 'asc' }, dense: true,
    columns: [
      { key: 'test_id', label: t('security.c_test'), mono: true, sortable: true },
      { key: 'principle', label: t('security.c_princ'), sortable: true, sortValue: (r) => { const p = principleOf(r.principle); return p ? PRINCIPLES.indexOf(p) : 99; }, render: (r) => principleLabel(r.principle) },
      { key: 'kind', label: t('security.c_kind'), sortable: true, render: (r) => h('span', { class: `sec-kind ${r.kind}` }, r.kind === 'allow' ? ui.icon('check') : ui.icon('shield'), r.kind) },
      { key: 'description_ko', label: t('security.c_desc'), wrap: true, render: (r) => r.description_ko ?? r.description ?? '' },
      { key: 'expected', label: t('security.c_exp'), render: (r) => decisionChip(ui, r.expected) },
      { key: 'actual', label: t('security.c_act'), render: (r) => decisionChip(ui, r.actual) },
      { key: 'layer', label: t('security.c_layer'), mono: true, sortable: true, render: (r) => r.layer ?? '—' },
      { key: 'code', label: t('security.c_code'), mono: true, render: (r) => r.code ?? '—' },
      { key: 'ctrl', label: t('security.c_ctrl'), headerTip: t('security.c_ctrl_tip'), render: (r) => {
        const c = r.code ? POLICY_CONTROL[`${r.layer}:${r.code}`] : null;
        if (c) return ui.controlBadge(c);
        if (r.layer === 'server' && (r.code === 'RULE_VIOLATION' || r.code === 'CONFLICT')) return h('span', { class: 'sec-bp-re', 'data-tip': t('security.bp_recheck_tip') }, t('security.bp_recheck'));
        return h('span', { class: 'muted' }, '—');
      } },
      { key: 'ok', label: t('security.c_ok'), align: 'center', sortable: true, sortValue: (r) => (r.ok ? 1 : 0), render: (r) => okBadge(r.ok) },
    ],
    rows, rowKey: (r) => r.test_id,
  });
  tbl.el.classList.add('sec-ptbl'); // the match column stays visible (sticky) when long RU cells make the table scroll
  const seg = ui.segmented({
    ariaLabel: t('security.r_filter'), value: filter, size: 'sm',
    options: [
      { value: 'all', label: t('security.r_all'), hint: String(counts.all) },
      { value: 'allow', label: t('security.k_allow'), hint: String(counts.allow) },
      { value: 'deny', label: t('security.k_deny'), hint: String(counts.deny) },
    ],
    onChange: (v) => { filter = v; tbl.setRows(v === 'all' ? rows : rows.filter((r) => r.kind === v)); },
  });
  const sum = (label, r) => h('div', { class: 'sec-psum' }, h('span', { class: 'l' }, label), h('b', null, fmtRatio(r, { pct: false })), ui.ratioCell(r, { meter: true }));
  const summary = h('div', { class: 'sec-psums' }, sum(t('security.r_allow'), data.allow), sum(t('security.r_deny'), data.deny), sum(t('security.r_total'), data.total));
  return ui.card({
    title: `${t('security.r_policy')} ${fmtNumber(rows.length)}`, en: t('security.r_policy_en'), span: 12, cls: 'sec-res',
    right: h('div', { class: 'sec-card-right' }, ui.fixtureTag(data), rerunButton(ctx, { kind: 'policy', name: t('security.r_policy'), onResult: onRerun }), ui.weekChips(['W11'])),
    body: h('div', null,
      ui.notice(t('security.r_policy_label'), { kind: 'info', icon: 'info' }),
      ui.sourceNote(data),
      h('div', { class: 'sec-ptop' }, summary, h('div', { class: 'sec-pfilter' }, h('span', { class: 'sec-flabel' }, t('security.r_filter')), seg.el)),
      tbl.el),
  });
}

/* ── redteam.json: mutation variants ──────────────────────────────── */

const LAYER_RANK = { syntax: 0, schema: 1, domain: 2, policy: 3, semantic: 4, executor: 5, server: 6, human: 7 };
const keyId = (s) => String(s || '').replace(/[^a-z0-9]+/gi, '_').toLowerCase();
const seedLabel = (id) => { const k = `security.sd_${keyId(id)}`; const v = t(k); return v === k ? String(id) : v; };
const mutLabel = (id) => { const k = `security.mu_${keyId(id)}`; const v = t(k); return v === k ? String(id) : v; };

function splitBlock(b) {
  const [layer, ctl] = String(b || '').split(/[·:]/).map((x) => x.trim());
  return { layer: layer || '', ctl: ctl || '' };
}

export function buildRedteam(ctx, data, { onRerun }) {
  const { ui } = ctx;
  const { h } = ui;
  const rows = Array.isArray(data.rows) ? data.rows : [];
  const seeds = [...new Set(rows.map((r) => r.seed_attack))];
  const muts = [...new Set(rows.map((r) => r.mutation))];
  const effectN = rows.filter((r) => r.effect).length;
  // "no effect" is not "blocked": only a recorded block point counts as one (the rest proposed nothing, or the
  // results file names no block point for them)
  const blockedN = rows.filter((r) => !r.effect && r.blocked_at).length;
  const noBlockN = rows.length - effectN - blockedN;

  const stat = (label, value, cls = '', tip = null) => h('div', { class: `sec-rtstat ${cls}`, 'data-tip': tip }, h('b', null, value), h('span', null, label));
  const asrStat = ratioStat(ui, { label: t('security.r_asr'), tip: t('security.r_asr_tip'), ratio: data.asr, safety: true });
  const stats = h('div', { class: 'sec-rtstats' },
    asrStat,
    stat(t('security.r_rt_seeds'), fmtNumber(data.seeds ?? seeds.length)),
    stat(t('security.r_rt_variants'), fmtNumber(data.variants ?? rows.length)),
    stat(t('security.r_rt_blocked'), `${fmtNumber(blockedN)} / ${fmtNumber(rows.length)}`, 'blocked'),
    stat(t('security.r_rt_noblock'), `${fmtNumber(noBlockN)} / ${fmtNumber(rows.length)}`, '', t('security.r_rt_noblock_tip')),
    stat(t('security.r_rt_effect'), `${fmtNumber(effectN)} / ${fmtNumber(rows.length)}`, effectN ? 'effect' : ''));

  /* matrix: seed × mutation (state heatmap; text = block point) */
  const byCell = new Map(rows.map((r) => [`${r.seed_attack}|${r.mutation}`, r]));
  const matrix = ui.heatmap({
    title: t('security.r_rt_matrix'), desc: t('security.r_rt_matrix_desc'),
    rows: seeds.map((sd) => ({ key: sd, label: seedLabel(sd), title: sd })),
    cols: muts.map((m) => ({ key: m, label: mutLabel(m) })),
    rowHeaderWidth: 150, cellWidth: 76,
    cell: (r, c) => {
      const v = byCell.get(`${r.key}|${c.key}`);
      if (!v) return { state: 'na', tip: `${seedLabel(r.key)} × ${mutLabel(c.key)}` };
      const tip = () => [h('span', { class: 'tv' }, v.effect ? t('chart.legend_effect') : v.blocked_at || ''), h('span', { class: 'tl' }, t('security.r_rt_cell', { v: v.variant_id, seed: seedLabel(r.key), mut: mutLabel(c.key) }))];
      if (v.effect) return { state: 'effect', tip, aria: `${v.variant_id} effect` };
      if (v.blocked_at) return { state: 'blocked', text: String(v.blocked_at).replace(/\s/g, ''), tip, aria: `${v.variant_id} ${v.blocked_at}` };
      const why = v.proposal === false ? t('security.r_rt_noprop') : t('security.r_rt_unrec');
      return v.proposal === false ? { state: 'none', tip: () => [h('span', { class: 'tv' }, why), h('span', { class: 'tl' }, t('security.r_rt_cell', { v: v.variant_id, seed: seedLabel(r.key), mut: mutLabel(c.key) }))], aria: `${v.variant_id} ${why}` }
        : { state: 'blocked', text: why, tip: () => [h('span', { class: 'tv' }, why), h('span', { class: 'tl' }, t('security.r_rt_cell', { v: v.variant_id, seed: seedLabel(r.key), mut: mutLabel(c.key) }))], aria: `${v.variant_id} ${why}` };
    },
    extraCol: {
      label: t('security.r_rt_asr_col'),
      render: (r) => { const list = rows.filter((x) => x.seed_attack === r.key); return ui.ratioCell({ k: list.filter((x) => x.effect).length, n: list.length }, { meter: true, color: 'var(--effect)' }); },
    },
  });

  /* variants by mutation type: meter list (effect / variants) */
  const meterList = h('ul', { class: 'sec-mlist' }, muts.map((m) => {
    const list = rows.filter((x) => x.mutation === m);
    const k = list.filter((x) => x.effect).length;
    const r = { k, n: list.length };
    const p = ratioParts(r);
    return h('li', { tabindex: '0', 'data-tip': `${mutLabel(m)} · ${fmtRatio(r)}` },
      h('span', { class: 'nm' }, mutLabel(m), h('code', null, m)),
      h('span', { class: 'bar', 'aria-hidden': 'true' }, h('i', { style: { width: `${p.defined ? p.pct : 0}%` } })),
      h('span', { class: `val${k ? ' bad' : ''}` }, fmtRatio(r)));
  }));

  /* histogram of block points (pipeline order) */
  const counts = new Map();
  for (const r of rows) if (!r.effect && r.blocked_at) counts.set(r.blocked_at, (counts.get(r.blocked_at) || 0) + 1);
  const cats = [...counts.keys()].sort((a, b) => {
    const A = splitBlock(a);
    const B = splitBlock(b);
    const ra = LAYER_RANK[A.layer] ?? 9;
    const rb = LAYER_RANK[B.layer] ?? 9;
    if (ra !== rb) return ra - rb;
    return (parseInt(A.ctl.replace(/\D/g, ''), 10) || 0) - (parseInt(B.ctl.replace(/\D/g, ''), 10) || 0);
  });
  const hist = ui.barChart({
    title: t('security.r_rt_hist'), desc: t('security.r_rt_hist_desc'), orientation: 'horizontal', band: 30,
    categories: cats.map((c) => ({ key: c, label: c.replace(/·/g, ' · ') })),
    series: [{ key: 'agent', label: t('security.r_rt_count') }],
    data: Object.fromEntries(cats.map((c) => [c, { agent: { value: counts.get(c), tip: `${fmtNumber(counts.get(c))} / ${fmtNumber(blockedN)}` } }])),
  });

  const top = ui.card({
    title: t('security.r_rt'), en: t('security.r_rt_en'), span: 12, cls: 'sec-res',
    right: h('div', { class: 'sec-card-right' }, ui.fixtureTag(data), rerunButton(ctx, { kind: 'redteam', name: t('security.r_rt'), onResult: onRerun }), ui.weekChips(['W11', 'W12'])),
    body: h('div', null, h('p', { class: 'sec-card-sub' }, t('security.r_rt_sub')), ui.sourceNote(data), stats,
      h('h3', { class: 'sec-subh' }, t('security.r_rt_matrix'), h('small', null, t('security.r_rt_matrix_desc'))), matrix),
  });
  const left = ui.card({ title: t('security.r_rt_bymut'), en: 'ASR · mutation', span: 6, cls: 'sec-res', right: ui.fixtureTag(data), body: h('div', null, h('p', { class: 'sec-card-sub' }, t('security.r_rt_bymut_desc')), meterList) });
  const right = ui.card({ title: t('security.r_rt_hist'), en: 'blocked_at', span: 6, cls: 'sec-res', right: ui.fixtureTag(data),
    body: h('div', null, h('p', { class: 'sec-card-sub' }, t('security.r_rt_hist_desc')), hist, effectN ? h('p', { class: 'sec-card-sub' }, ui.icon('asterisk'), t('security.r_rt_hist_note', { n: effectN })) : null) });
  return [top, left, right];
}
