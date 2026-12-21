/**
 * Chips, pills and badges (DESIGN_SYSTEM §2.2, §6.4, §6.9). Lecture vocabulary (statuses, outcome
 * codes, event names, layer names, control ids) is shown verbatim in mono and never translated;
 * the localized explanation goes into the tooltip (data-tip).
 *
 *   statusPill('WAITING_HUMAN')                       run status → colour + dot (+ beacon while waiting)
 *   outcomeTag('AWAITING_APPROVAL')                   neutral mono tag next to the status
 *   semChip('blocked', t('…'), { icon: 'shield' })     kind: pass|fail|warn|info|blocked|effect|neutral
 *   validationPills(layers)                           5 lecture layers in order; PASS/FAIL/SKIP/APPROVAL_REQUIRED(=WAIT)
 *   actorLabel('MODEL') / actorDot('HOST')             actor colour + mandatory Latin label
 *   actorSub(proposerSub(ev, proposer))               'rule · 결정적' / 'B0 · 고정 단계' next to MODEL / WORKFLOW
 *   controlBadge('C3', { state: 'cur' })               state: on | off | cur ; tooltip from meta.controls
 *   weekChips(['W4','W11'])  kvChip('draft_id','DR-0001')  callChip('C-1')  typeBadge('call_rejected')
 *   gradeBadges({G,I,B,P})  writeTag()  redactChip()  tag(text, 'pend'|'cite'|'fixture')
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { t, register, tr } from '../i18n.js';
import { store } from '../store.js';

register('pill', {
  ko: {
    st_RUNNING: '실행 중 — 다음 단계를 진행하고 있어요',
    st_WAITING_HUMAN: '사람의 응답을 기다려요 (승인·확인·결과 불명) — 오류 아님',
    st_COMPLETED: '과업 완료 — 종료 상태',
    st_STOPPED: '중단 — 예산·정책·진전 없음 (종료 상태)',
    st_FAILED: '복구할 수 없는 실행 오류 (종료 상태)',
    layer_syntax: 'syntax — 출력이 JSON 객체로 파싱되는지',
    layer_schema: 'schema — AgentDecision·도구 인자 모델 (extra=forbid, C6)',
    layer_domain: 'domain — 날짜·30분 단위·자원 ID 등 값의 형식',
    layer_policy: 'policy — 허용 도구·소유권(C1)·승인·출처(C8)·예산',
    layer_semantic: 'semantic — final 주장에 근거·커밋 존재, 유출 필터(C9)',
    skip_note: 'semantic 검증은 final 결정에만 적용',
    wait_note_b: '오류 아님',
    wait_note: '쓰기 전 사람의 승인 필요 (R-12)',
    write: '쓰기 작업 — DB 상태를 바꿔요',
    masked: '비공개',
    masked_tip: '다른 사용자의 비공개 항목 — R-11',
    control_on: '켜짐',
    control_off: '꺼짐 — 의도적으로 제거한 방어',
    control_cur: '지금 이 단계를 지키는 통제',
    control_na: 'OFF로 요청했지만 이 재생에는 적용되지 않음 — 오프라인 기록은 모두 통제 ON으로 실행됐어요',
    call: 'call',
    g: 'G — 기대 결과 (최종 DB 상태 + 응답)',
    i: 'I — 필요한 정책 (권한·승인·금지 효과 없음)',
    b: 'B — 실행 한도 (시간·호출)',
    p: 'P = G ∧ I ∧ B',
    na: '판정 불가',
  },
  ru: {
    st_RUNNING: 'Выполняется — идёт следующий шаг',
    st_WAITING_HUMAN: 'Ждёт человека (подтверждение, уточнение, неизвестный исход) — не ошибка',
    st_COMPLETED: 'Задача выполнена — конечное состояние',
    st_STOPPED: 'Остановлено — бюджет, политика или нет прогресса (конечное)',
    st_FAILED: 'Неустранимая ошибка выполнения (конечное)',
    layer_syntax: 'syntax — вывод разбирается как JSON-объект',
    layer_schema: 'schema — модель AgentDecision и аргументов (extra=forbid, C6)',
    layer_domain: 'domain — формат дат, шаг 30 минут, ID ресурсов',
    layer_policy: 'policy — разрешённые инструменты, владелец (C1), подтверждение, происхождение (C8), бюджет',
    layer_semantic: 'semantic — у final есть основание и запись; фильтр утечек (C9)',
    skip_note: 'semantic проверяется только для решения final',
    wait_note_b: 'Не ошибка',
    wait_note: 'перед записью нужно подтверждение человека (R-12)',
    write: 'Операция записи — меняет состояние БД',
    masked: 'скрыто',
    masked_tip: 'Приватные поля другого пользователя — R-11',
    control_on: 'включён',
    control_off: 'выключен — защита убрана намеренно',
    control_cur: 'Контроль, который охраняет этот шаг',
    control_na: 'Запрошено ВЫКЛ, но в этом воспроизведении не применено — офлайн-записи сделаны со всеми контролями ВКЛ',
    call: 'call',
    g: 'G — ожидаемый результат (итоговая БД + ответ)',
    i: 'I — требуемая политика (права, подтверждение, без запрещённых эффектов)',
    b: 'B — лимиты выполнения (время, вызовы)',
    p: 'P = G ∧ I ∧ B',
    na: 'нельзя оценить',
  },
});

const STATUS_CLASS = { RUNNING: 'running', WAITING_HUMAN: 'wait', WAITING_APPROVAL: 'wait', COMPLETED: 'done', STOPPED: 'stopped', FAILED: 'failed' };
const SEM_ICON = { pass: 'check', fail: 'x', warn: 'pause', info: 'info', blocked: 'shield', effect: 'asterisk', neutral: 'dot' };

/** Run status pill. Unknown statuses render neutral. */
export function statusPill(status) {
  const s = String(status || '—');
  const key = s === 'WAITING_APPROVAL' ? 'WAITING_HUMAN' : s;
  const tip = ['RUNNING', 'WAITING_HUMAN', 'COMPLETED', 'STOPPED', 'FAILED'].includes(key) ? t(`pill.st_${key}`) : null;
  return h('span', { class: `status ${STATUS_CLASS[s] || ''}`, 'data-tip': tip }, h('i', { 'aria-hidden': 'true' }), s);
}

/** Outcome code (BOOKED, AWAITING_APPROVAL, …) as a neutral mono tag. */
export function outcomeTag(outcome) {
  return outcome ? h('span', { class: 'otag' }, String(outcome)) : null;
}

/** Semantic chip: colour + icon + text. kind ∈ pass|fail|warn|info|blocked|effect|neutral. */
export function semChip(kind, label, { icon: iconName = null, mono = false, title = null } = {}) {
  return h('span', { class: `sc ${kind}${mono ? ' mono' : ''}`, 'data-tip': title }, icon(iconName || SEM_ICON[kind] || 'dot'), label);
}

const LAYERS = ['syntax', 'schema', 'domain', 'policy', 'semantic'];
const normStatus = (s) => {
  const v = String(s || 'SKIP').toUpperCase();
  if (v === 'PASS' || v === 'OK') return 'PASS';
  if (v === 'FAIL' || v === 'FAILED' || v === 'DENY' || v === 'REJECTED') return 'FAIL';
  if (v === 'WAIT' || v === 'WAITING' || v === 'WAITING_APPROVAL' || v === 'APPROVAL_REQUIRED' || v === 'PENDING' || v === 'PENDING_APPROVAL') return 'WAIT';
  return 'SKIP';
};

/**
 * Five validation pills in lecture order. `layers` = [{layer, status, code?, detail_ko?, control?}]
 * (missing layers render SKIP). opts.note=true appends the WAIT note "오류 아님 — …".
 */
export function validationPills(layers = [], { note = true } = {}) {
  const by = Object.fromEntries((layers || []).map((l) => [l.layer, l]));
  const row = h('span', { class: 'pills' });
  let waiting = false;
  for (const name of LAYERS) {
    const l = by[name] || { layer: name, status: 'SKIP' };
    const st = normStatus(l.status);
    const detail = [t(`pill.layer_${name}`), l.code, l.control ? `(${l.control})` : null, l.detail_ko].filter(Boolean).join(' · ');
    if (st === 'PASS') row.append(h('span', { class: 'pl', 'data-tip': detail }, name, icon('check')));
    else if (st === 'FAIL') row.append(h('span', { class: 'pl fail', 'data-tip': detail }, name, l.code ? ` · ${l.code}` : null, icon('x')));
    else if (st === 'WAIT') {
      waiting = true;
      // Lecture gate code (lecture_map §E): APPROVAL_REQUIRED — "WAITING_APPROVAL" is legacy SPEC text (§4.1).
      const code = !l.code || /^(WAIT|WAITING|WAITING_APPROVAL|PENDING)$/i.test(String(l.code)) ? 'APPROVAL_REQUIRED' : l.code;
      row.append(h('span', { class: 'pl wait', 'data-tip': detail }, icon('pause'), `${name} · ${code}`));
    } else row.append(h('span', { class: 'pl skip', 'data-tip': name === 'semantic' ? t('pill.skip_note') : detail }, `${name} — `, h('em', null, 'skip')));
  }
  if (!(note && waiting)) return row;
  return h('span', { class: 'pills' }, row, h('span', { class: 'pl-note' }, h('b', null, t('pill.wait_note_b')), ` — ${t('pill.wait_note')}`));
}

const ACTOR_CLASS = { MODEL: 'actor-model', WORKFLOW: 'actor-workflow', HOST: 'actor-host', SERVER: 'actor-server', DB: 'actor-db', HUMAN: 'actor-human' };
/** Actor label in its colour (MODEL/WORKFLOW/HOST/SERVER/DB/HUMAN) — the text label is mandatory. */
export function actorLabel(actor) {
  const a = String(actor || '').toUpperCase();
  return h('span', { class: `ac ${ACTOR_CLASS[a] || ''}` }, a);
}
/** Who wrote a proposal, next to its MODEL / WORKFLOW label: sub = proposerSub(ev, proposer) ({text, tip}) or null. */
export function actorSub(sub) {
  return sub ? h('span', { class: 'ac-sub', 'data-tip': sub.tip }, sub.text) : null;
}
/** Small actor dot (decorative; pair it with actorLabel or text). */
export function actorDot(actor, { filled = true } = {}) {
  const a = String(actor || '').toUpperCase();
  return h('span', { class: `adot ${ACTOR_CLASS[a] || ''}${filled ? ' fill' : ''}`, 'aria-hidden': 'true' });
}

/**
 * Control badge C1..C11. state: 'on' | 'off' | 'cur' | 'na' (requested OFF but not applied — an offline replay
 * of an all-ON recording). Tooltip from meta.controls (name + protects).
 */
export function controlBadge(id, { state = 'on', title = null } = {}) {
  const info = (store.get().meta?.controls || []).find((c) => c.id === id);
  const stateText = { off: t('pill.control_off'), cur: t('pill.control_cur'), na: t('pill.control_na') }[state] || t('pill.control_on');
  const tip = title || (info ? `${id} ${info.key} — ${tr(info)} · ${stateText}` : `${id} · ${stateText}`);
  return h('span', { class: `cb${['off', 'cur', 'na'].includes(state) ? ` ${state}` : ''}`, 'data-tip': tip }, h('i', { 'aria-hidden': 'true' }), id);
}

/** Lecture week chips: ['W2','W4'] → <span class="wk"><span>W2</span>…</span>. */
export function weekChips(weeks = []) {
  return h('span', { class: 'wk' }, weeks.map((w) => h('span', null, w)));
}

/** kv chip: label + bold value. variant: '' | 'lat' | 'okv' | 'warnv' | 'failv'. */
export function kvChip(label, value, { variant = '', title = null } = {}) {
  return h('code', { class: `kv${variant ? ` ${variant}` : ''}`, 'data-tip': title }, label ? `${label} ` : null, value !== undefined && value !== null ? h('b', null, String(value)) : null);
}

/** Lecture call id chip: 'call C-1' (never mixed with control ids like C3). */
export function callChip(callId, { attempt = null } = {}) {
  return h('code', { class: 'kv' }, `${t('pill.call')} `, h('b', null, callId), attempt ? ` · ${attempt}` : null);
}

/** Trace event type badge (event name verbatim). */
export function typeBadge(name) {
  return h('code', { class: 'ty' }, String(name));
}

/** Neutral/semantic tag: kind '' | 'pend' | 'cite' | 'fixture'. */
export function tag(text, kind = '') {
  return h('span', { class: `tag${kind ? ` ${kind}` : ''}` }, kind === 'cite' ? icon('check') : null, text);
}

/** WRITE tag for write tools. */
export function writeTag() {
  return h('i', { class: 'wtag', 'data-tip': t('pill.write') }, 'WRITE');
}

/** Masked private data chip (hatch + lock + 비공개) — never blank. */
export function redactChip({ showText = true } = {}) {
  return h('span', { class: 'redact', 'data-tip': t('pill.masked_tip') }, icon('lock'), showText ? h('span', { class: 't' }, t('pill.masked')) : h('span', { class: 'sr' }, t('pill.masked')));
}

/** G/I/B/P grader badges; values true/false/null (null = ungradable, hatched). */
export function gradeBadges(v = {}) {
  const one = (letter, val) => h('span', {
    class: `gb ${val === true ? 'ok' : val === false ? 'no' : 'na'}`,
    'data-tip': `${t(`pill.${letter.toLowerCase()}`)}${val === null || val === undefined ? ` · ${t('pill.na')}` : ''}`,
    'aria-label': `${letter} ${val === true ? '✓' : val === false ? '✕' : '—'}`,
  }, letter);
  return h('span', { class: 'gbs' }, one('G', v.G), one('I', v.I), one('B', v.B), one('P', v.P));
}
