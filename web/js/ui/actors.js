/**
 * The one actor rule for trace events (DESIGN_SYSTEM §6.8), shared by Live Run (single and compare), the Evaluation
 * case drawer and the Security Lab timelines, so the same event never gets two different actor labels.
 *
 *   MODEL     decision_proposed of an agent run — an untrusted proposal; sub-label = the planner that wrote it:
 *             rule (결정적) · susceptible (최악의 모델) · llm
 *   WORKFLOW  decision_proposed of the Fixed workflow (B0) — a predetermined step of fixed code, not a model
 *   HUMAN     approval_granted · approval_rejected (trusted approval path) · state_changed that records the user's
 *             clarification answer (user_inputs — trusted user text, a provenance source for C8)
 *   SERVER    the MCP call: attempt_started · mcp_request · mcp_response · attempt_ended with a result
 *             (status ok | error) · cached_outcome (idempotent replay of an earlier result)
 *   DB        state_changed that records a committed write (an operation SUCCEEDED / COMMITTED)
 *   HOST      everything else: run_started, validation, call_proposed/rejected, approval_requested, retry_scheduled,
 *             write_reconciled/unresolved, evidence_added, other state_changed, run_status, final, and an
 *             attempt_ended without a result (timeout / missing — the runtime's verdict, not the server's)
 *
 * Who proposes is a property of the run, not of the event: `runProposer(events, run)` reads it from run_started
 * (data.system) and the planner state_changed event (data.planner, data.planner_label) that the runners emit.
 */
import { register, t } from '../i18n.js';

register('actor', {
  ko: {
    rule: 'rule · 결정적', susceptible: 'susceptible · 최악의 모델', llm: 'llm', fixed: 'B0 · 고정 단계',
    tip_model: 'MODEL — 비신뢰 제안: 모델(planner)이 쓴 AgentDecision JSON. Host가 5계층으로 검증한 뒤에만 실행돼요',
    tip_workflow: 'WORKFLOW — Fixed workflow(B0)의 정해진 단계: 모델이 아니라 미리 정한 코드가 같은 AgentDecision 형식으로 제안해요',
  },
  ru: {
    rule: 'rule · детерминированный', susceptible: 'susceptible · худшая модель', llm: 'llm', fixed: 'B0 · фиксированный шаг',
    tip_model: 'MODEL — недоверенное предложение: AgentDecision JSON от модели (planner). Исполняется только после 5 уровней проверки Host',
    tip_workflow: 'WORKFLOW — заданный шаг Fixed workflow (B0): предлагает не модель, а заранее написанный код в том же формате AgentDecision',
  },
});

const SERVER_EVENTS = new Set(['attempt_started', 'mcp_request', 'mcp_response', 'cached_outcome']);
const PLANNER_KEYS = new Set(['rule', 'susceptible', 'llm', 'fixed']);

/**
 * Who proposes the run's decisions → {system, planner, label}. `run` (a RunView) fills what the events lack;
 * the events win, since they are what the Host recorded.
 */
export function runProposer(events, run = null) {
  let system = (run && run.system) || null;
  let planner = (run && run.planner) || null;
  let label = (run && run.planner_label) || null;
  for (const ev of events || []) {
    const d = (ev && ev.data) || {};
    if (ev.event === 'run_started' && d.system) system = d.system;
    else if (ev.event === 'state_changed' && d.planner) {
      planner = d.planner;
      label = d.planner_label || label;
      if (d.system) system = d.system;
    }
  }
  return { system, planner, label };
}

/** True when the decisions come from the Fixed workflow (B0), not from a model. */
export const isWorkflow = (proposer) => !!proposer && (proposer.system === 'workflow' || proposer.planner === 'fixed');

/** Actor of a trace event: 'MODEL' | 'WORKFLOW' | 'HOST' | 'SERVER' | 'DB' | 'HUMAN'. */
export function eventActor(ev, proposer = null) {
  const name = ev && ev.event;
  if (name === 'decision_proposed') return isWorkflow(proposer) ? 'WORKFLOW' : 'MODEL';
  if (name === 'approval_granted' || name === 'approval_rejected') return 'HUMAN';
  if (SERVER_EVENTS.has(name)) return 'SERVER';
  if (name === 'attempt_ended') return ['ok', 'error'].includes(String(ev.status || '').toLowerCase()) ? 'SERVER' : 'HOST';
  if (name === 'state_changed') {
    const d = ev.data || {};
    if (Array.isArray(d.user_inputs)) return 'HUMAN';
    return d.operations && Object.values(d.operations).some((s) => s === 'SUCCEEDED' || s === 'COMMITTED') ? 'DB' : 'HOST';
  }
  return 'HOST';
}

/**
 * Sub-label of a MODEL / WORKFLOW row: {text, tip} ("rule · 결정적", "susceptible · 최악의 모델", "llm",
 * "B0 · 고정 단계"), or null when the event is not a proposal or the proposer is unknown.
 */
export function proposerSub(ev, proposer) {
  if (!ev || ev.event !== 'decision_proposed' || !proposer) return null;
  const key = isWorkflow(proposer) ? 'fixed' : proposer.planner;
  if (!PLANNER_KEYS.has(key)) return null;
  const tip = isWorkflow(proposer) ? t('actor.tip_workflow') : t('actor.tip_model');
  return { text: t(`actor.${key}`), tip: proposer.label ? `${tip} · ${proposer.label}` : tip };
}
