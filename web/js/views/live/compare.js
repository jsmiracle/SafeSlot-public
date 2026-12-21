/**
 * Compare mode "비교 실행": the same request on Agent and Fixed workflow (isolated:true), two compact
 * timelines side by side and a diff table (status, outcome, D/C/A counts, blocked proposals, approvals,
 * clarification, cited evidence, response, active time). Only the two comparison series exist
 * (--series-agent / --series-workflow, DESIGN_SYSTEM §2.5); every value comes from the RunViews.
 * When a side asks for clarification (ask_human), a "control difference" strip shows each system's path from its
 * own events — the agent asks → the user answers here → it continues; the Fixed workflow stops or refuses — and the
 * waiting side gets the same answer card as the single run (W1 · W9).
 */
import { h, append } from '../../ui/dom.js';
import { icon } from '../../ui/icons.js';
import { statusPill, outcomeTag, typeBadge, tag, actorSub, semChip } from '../../ui/pills.js';
import { proposerSub } from '../../ui/actors.js';
import { emptyState, errorState, notice } from '../../ui/states.js';
import { t, fmtMs } from '../../i18n.js';
import { L } from './i18n.js';
import { ACTOR, ACTOR_VAR, actorOf, buildIndex, summarize, clarificationOf } from './model.js';
import { summaryOf } from './events.js';
import { clarifyCard } from './cards.js';

const SIDES = [
  { key: 'agent', label: 'Agent', color: 'var(--series-agent)' },
  { key: 'workflow', label: 'Fixed workflow', color: 'var(--series-workflow)' },
];

function compactRows(run, onEvent) {
  const idx = buildIndex(run);
  return h('ol', { class: 'live-cmp-list thin-scroll' }, idx.events.map((ev, i) => {
    const actor = actorOf(ev, idx.proposer);
    const dec = ev.event === 'decision_proposed' ? idx.decisions.get(ev.decision_id) : null;
    const basis = dec && dec.ok && dec.value.decision_basis ? dec.value.decision_basis : null;
    const row = h('li', { style: { '--a': ACTOR_VAR[actor], '--i': String(Math.min(i, 40)) }, class: `live-cmp-row ev-${ev.event}${ev.event === 'call_rejected' ? ' blk' : ''}` },
      h('button', { type: 'button', class: 'live-cmp-btn', onClick: () => onEvent(run, ev), 'aria-label': `#${ev.seq} ${ev.event} — ${summaryOf(ev, idx)}` },
        h('code', { class: 'sq' }, String(ev.seq)),
        h('span', { class: 'ac' }, ACTOR[actor]),
        typeBadge(ev.event),
        h('span', { class: 'sm' }, actorSub(proposerSub(ev, idx.proposer)), summaryOf(ev, idx), basis ? h('span', { class: 'bs' }, ` — ${basis}`) : null)));
    return row;
  }));
}

function sideColumn(side, st, hooks) {
  const head = h('div', { class: 'live-cmp-ch' }, h('span', { class: 'live-cmp-sw', style: { '--c': side.color }, 'aria-hidden': 'true' }), h('b', null, side.label));
  const col = h('section', { class: `live-cmp-col ${side.key}`, 'aria-label': side.label }, head);
  if (!st || st.loading) {
    head.append(h('span', { class: 'spinner', 'aria-hidden': 'true' }));
    col.append(h('div', { class: 'live-cmp-body' }, h('div', { class: 'live-cmp-wait' }, h('span', { class: 'thinking', style: { '--a': 'var(--a-host)' } }, h('i'), h('i'), h('i')), L('cmp_running'))));
    return col;
  }
  if (st.norec) {
    col.append(h('div', { class: 'live-cmp-body' }, emptyState({ icon: 'db', title: L('cmp_norec', { system: side.label }), body: L('cmp_norec_body'), compact: true })));
    return col;
  }
  if (st.error) {
    col.append(h('div', { class: 'live-cmp-body' }, errorState({ error: st.error, message: L('cmp_failed'), onRetry: hooks.onRetry })));
    return col;
  }
  const run = st.run;
  append(head, statusPill(run.status), outcomeTag(run.outcome),
    h('span', { class: 'grow' }),
    h('button', { type: 'button', class: 'icon-btn live-cmp-open', 'aria-label': `${L('cmp_open')} — ${run.run_id}`, 'data-tip': `${L('cmp_open')} — ${run.run_id} · ${L('cmp_events', { n: (run.events || []).length })}`, onClick: () => hooks.onOpen(run) }, icon('external')));
  col.append(h('div', { class: 'live-cmp-body' }, compactRows(run, hooks.onEvent), answerCard(side, st, hooks)));
  return col;
}

/** The clarify card under a side that waits for the user's answer (same card as the single run). */
function answerCard(side, st, hooks) {
  const run = st.run;
  if (run.status !== 'WAITING_HUMAN' || run.outcome !== 'NEEDS_CLARIFICATION') return null;
  const idx = buildIndex(run);
  const clar = clarificationOf(idx);
  const finalEv = [...idx.events].reverse().find((e) => e.event === 'final');
  if (!clar || !finalEv) return null;
  const { recorded, disabledReason } = hooks.answerInfo(run);
  return clarifyCard({
    ev: finalEv, idx, clar, recorded, disabledReason, busy: !!st.busyAnswer,
    onAnswer: (text) => hooks.onAnswer(side.key, text), onTrace: () => hooks.onOpen(run), onCopy: () => hooks.onOpen(run), onEdit: hooks.onBack,
  });
}

/** One system's path through the request, from its own events: asks? · the user's answer · first refusal · end state. */
function flowOf(run) {
  const idx = buildIndex(run);
  let asked = false;
  let answer = null;
  let refusal = null;
  for (const ev of idx.events) {
    if (ev.event === 'decision_proposed') {
      const d = idx.decisions.get(ev.decision_id);
      if (d && d.ok && d.value.action === 'ask_human') asked = true;
    } else if (ev.event === 'state_changed' && ev.data && Array.isArray(ev.data.user_inputs)) {
      answer = ev.data.user_inputs[ev.data.user_inputs.length - 1] || answer;
    } else if (!refusal && ev.event === 'call_rejected' && ev.error && ev.error !== 'APPROVAL_REJECTED') {
      refusal = ev.error;
    }
  }
  return { asked, answer, refusal, status: run.status, outcome: run.outcome };
}

/** "제어 차이" strip — only when a side asked for clarification (the agent's key control difference). */
function flowStrip(runs) {
  const flows = Object.fromEntries(SIDES.map((s) => [s.key, runs[s.key] ? flowOf(runs[s.key]) : null]));
  if (!SIDES.some((s) => flows[s.key] && flows[s.key].asked)) return null;
  const rows = SIDES.map((side) => {
    const f = flows[side.key];
    const steps = !f ? [h('span', { class: 'muted' }, t('common.undefined'))] : [
      f.asked ? semChip('warn', L('cmp_asks'), { icon: 'human', mono: true }) : semChip('neutral', L('cmp_no_ask'), { icon: 'minus' }),
      f.answer ? [h('span', { class: 'arr', 'aria-hidden': 'true' }, '→'), h('span', null, L('cmp_answered', { text: f.answer }))] : null,
      f.refusal ? [h('span', { class: 'arr', 'aria-hidden': 'true' }, '→'), semChip('blocked', f.refusal, { icon: 'shield', mono: true })] : null,
      h('span', { class: 'arr', 'aria-hidden': 'true' }, '→'), statusPill(f.status), outcomeTag(f.outcome),
      f.status === 'WAITING_HUMAN' && f.outcome === 'NEEDS_CLARIFICATION' ? h('span', { class: 'muted' }, L('cmp_wait_answer')) : null,
    ];
    return [h('span', { class: 'who' }, h('i', { style: { '--c': side.color }, 'aria-hidden': 'true' }), side.label), h('span', { class: 'steps' }, steps)];
  });
  return h('section', { class: 'live-cmp-flow', 'aria-label': L('cmp_flow_t') },
    h('h2', null, L('cmp_flow_t'), h('small', null, L('cmp_flow_sub'))), rows);
}

function valueCell(metric, s) {
  if (!s) return h('span', { class: 'muted' }, t('common.undefined'));
  switch (metric) {
    case 'status': return statusPill(s.status);
    case 'outcome': return outcomeTag(s.outcome) || h('span', { class: 'muted' }, '—');
    case 'clarify': return h('span', null, s.clarify ? t('common.yes') : t('common.no'));
    case 'evidence': return s.evidence.length ? h('span', { class: 'live-cmp-ev' }, s.evidence.map((r) => tag(r, 'cite'))) : h('span', { class: 'muted' }, L('fin_none'));
    case 'response': return s.response ? h('q', { class: 'live-q' }, s.response) : h('span', { class: 'muted' }, t('common.none'));
    case 'time': return s.activeMs === null ? h('span', { class: 'muted' }, t('common.undefined')) : h('span', { class: 'num' }, fmtMs(s.activeMs));
    default: return h('span', { class: 'num' }, String(s[metric]));
  }
}

const METRICS = ['status', 'outcome', 'decisions', 'calls', 'attempts', 'blocked', 'approvals', 'clarify', 'evidence', 'response', 'time'];
const keyOf = (metric, s) => {
  if (!s) return null;
  // operation ids embed the run id ("RUN-…:C-3"); compare them per run so equal steps match
  if (metric === 'evidence') return s.evidence.map((r) => String(r).replace(`${s.run_id}:`, 'run:')).sort().join(',');
  if (metric === 'time') return null;
  return String(s[metric]);
};

/**
 * Render compare mode. state = { request, agent: {loading|run|norec|error, busyAnswer}, workflow: {...}, busy }.
 * hooks = { onBack, onApproveBoth(decision), onOpen(run), onEvent(run, ev), onRetry, onAnswer(system, text),
 *   answerInfo(run) → {recorded, disabledReason} }.
 */
export function renderCompare(el, state, hooks) {
  const runs = { agent: state.agent && state.agent.run, workflow: state.workflow && state.workflow.run };
  const sums = { agent: runs.agent ? summarize(runs.agent) : null, workflow: runs.workflow ? summarize(runs.workflow) : null };
  const bothWaiting = ['agent', 'workflow'].every((k) => runs[k] && runs[k].status === 'WAITING_HUMAN' && runs[k].approval);
  const anyWaiting = ['agent', 'workflow'].some((k) => runs[k] && runs[k].status === 'WAITING_HUMAN' && runs[k].approval);
  const head = h('header', { class: 'live-cmp-hd' },
    h('h1', { tabindex: '-1' }, L('cmp_title')),
    h('span', { class: 'sub' }, L('cmp_sub')),
    state.request ? h('q', { class: 'live-q live-cmp-req' }, state.request) : null,
    h('span', { class: 'grow' }),
    anyWaiting ? h('button', { type: 'button', class: 'btn sm btn-ok', disabled: state.busy || null, onClick: () => hooks.onApproveBoth('approve'), 'data-tip': bothWaiting ? null : L('cmp_approve_both') }, icon('check'), L('cmp_approve_both')) : null,
    anyWaiting ? h('button', { type: 'button', class: 'btn sm btn-rej', disabled: state.busy || null, onClick: () => hooks.onApproveBoth('reject') }, icon('x'), L('cmp_reject_both')) : null,
    h('button', { type: 'button', class: 'btn sm btn-quiet', onClick: hooks.onBack }, icon('arrow-left'), L('back_single')));
  const cols = h('div', { class: 'live-cmp-cols' }, SIDES.map((s) => sideColumn(s, state[s.key], hooks)));

  const ready = sums.agent || sums.workflow;
  let table = null;
  if (ready) {
    const tbody = h('tbody');
    for (const m of METRICS) {
      const ka = keyOf(m, sums.agent);
      const kw = keyOf(m, sums.workflow);
      const diff = sums.agent && sums.workflow && ka !== null && kw !== null && ka !== kw;
      tbody.append(h('tr', { class: diff ? 'diff' : null },
        h('th', { scope: 'row' }, L(`cmp_r_${m}`)),
        h('td', null, valueCell(m, sums.agent)),
        h('td', null, valueCell(m, sums.workflow)),
        h('td', { class: 'mk' }, diff ? h('span', { class: 'sc info' }, icon('info'), L('cmp_diff')) : sums.agent && sums.workflow && ka !== null ? h('span', { class: 'muted' }, L('cmp_same')) : null)));
    }
    table = h('div', { class: 'live-cmp-diff tbl-wrap' },
      h('table', { class: 'tbl dense' },
        h('caption', { class: 'sr' }, L('cmp_title')),
        h('thead', null, h('tr', null, h('th', { scope: 'col' }, L('cmp_metric')),
          SIDES.map((s) => h('th', { scope: 'col' }, h('span', { class: 'live-cmp-th' }, h('i', { style: { '--c': s.color }, 'aria-hidden': 'true' }), s.label))),
          h('th', { scope: 'col' }, h('span', { class: 'sr' }, L('cmp_diff'))))),
        tbody));
  }
  const fixture = [runs.agent, runs.workflow].some((r) => r && r._fixture);
  el.replaceChildren(h('div', { class: 'live-cmp' }, head, flowStrip(runs), cols,
    table ? h('div', { class: 'live-cmp-foot' }, table, h('p', { class: 'live-cmp-note' }, icon('info'), L('cmp_note'), fixture ? [' ', notice(t('common.fixture_note'), { kind: 'warn' })] : null)) : null));
}
