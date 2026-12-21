/**
 * Background job runner + progress panel, shared by every view that re-runs a results file
 * (Evaluation, 통제 기여도, 불변조건 퍼징, 유출 검사): POST /api/jobs/{kind} → poll GET /api/jobs/{id} → reload.
 *
 *   const job = createJob(ctx, { kind: 'fuzz', resultName: 'fuzz', slot, title: t('fuzz.job_t'), label: t('fuzz.run'),
 *                                opts: () => ({ n, seed }), onResult, validate });
 *   header.append(job.button);  job.refresh();  job.start();
 *
 * One look everywhere: spinner/status icon · title · job id · "기록 재생 · 시뮬레이션" tag (offline) · elapsed ·
 * done/total · progress bar · status line · last log lines · a note on what is happening.
 * Offline the API only simulates ~3 s of progress and replays the recorded result, so the button reads
 * "기록 재생" in every view. A module-level registry keeps a running job across re-mounts (language switch,
 * navigation): polling stops with ctx.signal on unmount and resumes on the next mount. When the server
 * refuses a start because a job of that kind already runs (409 JOB_RUNNING, detail.job_id — e.g. started
 * from another tab), the panel follows that job instead of reporting a failure.
 *
 * A re-run never touches the official record: the server writes it to var/jobs/<job_id> and the view shows that
 * output (onResult(data, { job: id })) under a banner — "방금 다시 실행한 결과예요 (JOB-…) — 공식 기록(results/latest)은
 * 그대로예요" — whose button "공식 결과 보기" brings results/latest back (onOfficial(), or onResult(official, { job: null })).
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { button as makeButton } from './controls.js';
import { spinner, errorState } from './states.js';
import { toast } from './toast.js';
import { t, getLang, register, fmtNumber } from '../i18n.js';

register('job', {
  ko: {
    replay: '기록 재생', replay_tip: '오프라인 — 실제로 실행하지 않고 기록된 결과를 다시 불러와요',
    api_tip: 'POST /api/jobs/{kind} — 서버에서 다시 실행해 그 결과를 이 화면에 보여 줘요. 공식 기록(results/latest/{name}.json)은 바뀌지 않아요',
    fresh: '방금 다시 실행한 결과예요 ({id}) — 공식 기록(results/latest)은 그대로예요',
    fresh_tip: '다시 실행한 결과는 서버의 var/jobs/{id}에 따로 저장돼요 — 사전 등록한 공식 결과와 섞이지 않아요',
    official: '공식 결과 보기', official_tip: '공식 기록(results/latest/{name}.json)을 다시 불러와요',
    official_failed: '공식 결과를 불러오지 못했어요',
    busy: '이미 실행 중이에요', sim: '기록 재생 · 시뮬레이션',
    sim_tip: '백엔드 없이 진행률을 흉내 내고 기록된 결과 파일을 다시 불러와요 — 실제 실행이 아니에요',
    bg: '페이지를 떠나도 서버에서 계속 실행돼요', elapsed: '{s}초', log: '최근 로그', wait: '작업을 시작하는 중…',
    progress: '진행률', done: '완료 — 다시 실행한 결과를 불러왔어요', done_offline: '재생 완료 — 기록된 결과를 다시 불러왔어요', failed: '작업이 실패했어요',
    following: '같은 종류의 작업이 이미 실행 중이에요 — 그 작업({id})의 진행 상황을 보여 줘요',
  },
  ru: {
    replay: 'Воспроизвести запись', replay_tip: 'Офлайн — ничего не запускается, загружается записанный результат',
    api_tip: 'POST /api/jobs/{kind} — новый прогон на сервере; его результат показывается здесь, официальная запись (results/latest/{name}.json) не меняется',
    fresh: 'Это результат нового прогона ({id}) — официальная запись results/latest не изменилась',
    fresh_tip: 'Результат нового прогона хранится на сервере отдельно, в var/jobs/{id}, — с официальными результатами он не смешивается',
    official: 'Официальный результат', official_tip: 'Снова загрузить официальную запись (results/latest/{name}.json)',
    official_failed: 'Не удалось загрузить официальный результат',
    busy: 'Уже выполняется', sim: 'запись · симуляция',
    sim_tip: 'Без бэкенда прогресс имитируется, затем снова загружается записанный файл результатов — это не настоящий запуск',
    bg: 'Задача продолжится на сервере, даже если уйти со страницы', elapsed: '{s} с', log: 'Последние строки журнала', wait: 'Запуск задачи…',
    progress: 'Прогресс', done: 'Готово — загружен результат нового прогона', done_offline: 'Воспроизведение завершено — записанный результат загружен заново', failed: 'Задача завершилась ошибкой',
    following: 'Задача этого вида уже выполняется — показываем её ход ({id})',
  },
});

const active = new Map(); // kind → { jobId, started }

/** The job a refused start should follow: 409 JOB_RUNNING carries the running job's id (safeslot/api/jobs.py). */
export function runningJobOf(err) {
  const detail = err && err.detail;
  return err && err.status === 409 && err.code === 'JOB_RUNNING' && detail && typeof detail.job_id === 'string' && detail.job_id
    ? detail.job_id : null;
}

/** performance.now() of a job's ISO start time (a followed job started before this page saw it). */
function startedMark(job) {
  const at = Date.parse((job && job.started_at) || '');
  return Number.isFinite(at) ? performance.now() - Math.max(0, Date.now() - at) : null;
}

/** The progress panel alone (one look for every job). */
export function jobPanel({ title, offline = false }) {
  const bar = h('i');
  const track = h('div', { class: 'jobp-bar', role: 'progressbar', 'aria-label': `${title} — ${t('job.progress')}`, 'aria-valuemin': '0', 'aria-valuemax': '1', 'aria-valuenow': '0' }, bar);
  const count = h('b', { class: 'cnt' }, '0 / —');
  const elapsed = h('span', { class: 'el' }, t('job.elapsed', { s: '0.0' }));
  const sp = h('span', { class: 'sp' }, spinner());
  const idChip = h('code', { class: 'idchip' }, '…');
  const status = h('span', { class: 'msg', role: 'status' }, t('job.wait'));
  const log = h('ol', { class: 'log', 'aria-label': t('job.log') });
  const head = h('div', { class: 'hd' }, sp, h('b', { class: 'ttl' }, title), idChip,
    offline ? h('span', { class: 'tag fixture', 'data-tip': t('job.sim_tip') }, t('job.sim')) : null,
    h('span', { class: 'grow' }), elapsed, count);
  const note = h('p', { class: 'note' }, icon(offline ? 'info' : 'server'), offline ? t('job.sim_tip') : t('job.bg'));
  const el = h('div', { class: 'jobp running' }, head, track, status, log, note);
  return {
    el,
    setId(id) { idChip.textContent = id || '…'; },
    update(job, started) {
      const p = (job && job.progress) || {};
      const done = Number.isFinite(p.done) ? p.done : 0;
      const total = Number.isFinite(p.total) && p.total > 0 ? p.total : null;
      if (job && job.job_id) idChip.textContent = job.job_id;
      track.setAttribute('aria-valuemax', String(total || 1));
      track.setAttribute('aria-valuenow', String(total ? done : 0));
      bar.style.width = total ? `${Math.min(100, (done / total) * 100).toFixed(1)}%` : '0%';
      count.textContent = total ? `${fmtNumber(done)} / ${fmtNumber(total)}` : `${fmtNumber(done)} / —`;
      if (started) elapsed.textContent = t('job.elapsed', { s: ((performance.now() - started) / 1000).toFixed(1) });
      const msg = getLang() === 'ru' && p.msg_ru ? p.msg_ru : p.msg_ko;
      if (msg && status.textContent !== msg) status.textContent = msg;
      const tail = Array.isArray(job && job.log_tail) ? job.log_tail.slice(-3) : [];
      log.replaceChildren(...tail.map((line) => h('li', null, typeof line === 'string' ? line : JSON.stringify(line))));
    },
    finish(state, message) {
      el.classList.remove('running');
      el.classList.add(state);
      sp.replaceChildren(icon(state === 'ok' ? 'check-circle' : 'x-circle'));
      status.textContent = message;
      if (state === 'ok') bar.style.width = '100%';
    },
  };
}

/**
 * The banner over a re-run's output (contract §1): it names the job, says results/latest did not change, and its
 * button brings the official file back. onOfficial() → Promise (the banner stays when it fails).
 */
export function jobBanner({ jobId, name = '', onOfficial }) {
  const btn = h('button', { type: 'button', class: 'btn sm jobban-off', 'data-tip': t('job.official_tip', { name }) }, icon('arrow-left'), t('job.official'));
  const el = h('div', { class: 'jobban', role: 'status', 'data-job': jobId || '' },
    icon('refresh'),
    h('span', { class: 'jobban-t', tabindex: '0', 'data-tip': t('job.fresh_tip', { id: jobId || '' }) }, t('job.fresh', { id: jobId || '' })),
    btn);
  btn.addEventListener('click', async () => {
    if (btn.getAttribute('aria-busy') === 'true') return;
    btn.setAttribute('aria-busy', 'true');
    btn.prepend(spinner());
    try {
      await onOfficial();
    } catch (err) {
      toast({ kind: 'fail', title: t('job.official_failed'), body: err && err.code ? err.code : '' });
    } finally {
      btn.removeAttribute('aria-busy');
      const sp = btn.querySelector('.spinner');
      if (sp) sp.remove();
    }
  });
  return el;
}

/**
 * A job button + panel. kind = POST /api/jobs/{kind}; resultName = results file reloaded when done.
 * slot = element that hosts the panel (hidden until a job runs). label = online button text.
 * onResult(data, { job }) gets the re-run's own file (job = its id) — and the official one (job = null) after
 * "공식 결과 보기", unless onOfficial() is given (the view reloads results/latest itself, e.g. with its empty state).
 */
export function createJob(ctx, {
  kind, resultName = kind, slot, title, label = null, opts = () => ({}), onResult = null, onOfficial = null, validate = null,
  variant = 'run', icon: iconName = null, hideAfter = 4000,
} = {}) {
  const { api } = ctx;
  const offline = ctx.store.get().source !== 'api';
  const baseTip = offline ? t('job.replay_tip') : t('job.api_tip', { kind, name: resultName });
  const btn = makeButton({
    label: offline ? t('job.replay') : (label || kind),
    icon: iconName || (offline ? 'play' : 'refresh'), variant, title: baseTip, cls: 'job-runbtn', onClick: () => start(),
  });
  let running = false;
  let invalid = null;
  let panel = null;
  let hideTimer = 0;

  function syncButton() {
    const reason = running ? t('job.busy') : invalid;
    if (reason) {
      btn.setAttribute('aria-disabled', 'true');
      btn.setAttribute('data-tip', reason);
    } else {
      btn.removeAttribute('aria-disabled');
      btn.setAttribute('data-tip', baseTip);
    }
  }
  function refresh() {
    invalid = validate ? validate() : null;
    syncButton();
  }
  function setRunning(b) {
    running = b;
    syncButton();
  }
  function show(jobId) {
    clearTimeout(hideTimer);
    panel = jobPanel({ title: title || kind, offline });
    panel.setId(jobId);
    slot.replaceChildren(panel.el);
    slot.hidden = false;
  }
  function fail(err, retry) {
    setRunning(false);
    if (!ctx.isCurrent()) return;
    if (!panel) show(null);
    panel.finish('bad', t('job.failed'));
    panel.el.append(errorState({ error: err, message: t('job.failed'), onRetry: retry }));
    toast({ kind: 'fail', title: t('job.failed'), body: err && err.code ? err.code : '' });
  }

  async function poll(entry) {
    setRunning(true);
    show(entry.jobId);
    let res;
    try {
      res = await api.pollJob(entry.jobId, (j) => {
        if (entry.adopted) {
          entry.started = startedMark(j) ?? entry.started;
          entry.adopted = false;
        }
        if (ctx.isCurrent() && panel) panel.update(j, entry.started);
      }, { interval: 400, signal: ctx.signal });
    } catch (err) {
      if (err && err.code === 'ABORTED') return; // unmounted: keep the registry entry, resume on the next mount
      active.delete(kind);
      fail(err, () => start());
      return;
    }
    active.delete(kind);
    let data = res && res.result;
    // the job's own file (with the API) — or, when the job named none, the official file, then shown as that
    let fromJob = !offline && !!data;
    if (!data) {
      try {
        data = await api.results(resultName);
        fromJob = false;
      } catch (err) {
        fail(err, () => start());
        return;
      }
    }
    setRunning(false);
    if (!ctx.isCurrent()) return;
    panel.update(res && res.job, entry.started);
    const doneText = offline ? t('job.done_offline') : t('job.done');
    panel.finish('ok', doneText);
    toast({ kind: 'pass', title: doneText, timeout: 3500 });
    const shown = panel;
    // offline: a replay of the recorded (official) file — the panel goes away; with the API: the re-run's own
    // output, so a banner stays over it until the viewer brings the official file back
    const banner = fromJob ? jobBanner({ jobId: entry.jobId, name: resultName, onOfficial: () => official(banner) }) : null;
    hideTimer = setTimeout(() => {
      if (slot.isConnected && panel === shown) {
        panel = null;
        if (banner) slot.replaceChildren(banner);
        else {
          slot.hidden = true;
          slot.replaceChildren();
        }
      }
    }, banner ? Math.min(hideAfter, 1500) : hideAfter);
    if (onResult) await onResult(data, { job: fromJob ? entry.jobId : null });
  }

  /** "공식 결과 보기": results/latest again, then the banner goes. */
  async function official(banner) {
    if (onOfficial) await onOfficial();
    else {
      const data = await api.results(resultName);
      if (!ctx.isCurrent()) return;
      if (onResult) await onResult(data, { job: null });
    }
    if (slot.contains(banner)) {
      slot.hidden = true;
      slot.replaceChildren();
    }
  }

  async function start() {
    if (running) return;
    refresh();
    if (invalid) return;
    setRunning(true);
    show(null);
    let jobId;
    let adopted = false;
    try {
      const r = await api.startJob(kind, opts());
      jobId = r && r.job_id;
      if (!jobId) throw new Error('no job_id');
    } catch (err) {
      jobId = runningJobOf(err);
      if (!jobId) {
        fail(err, () => start());
        return;
      }
      adopted = true;
      toast({ kind: 'info', title: t('job.following', { id: jobId }), timeout: 4000 });
    }
    const entry = { jobId, started: performance.now(), adopted };
    active.set(kind, entry);
    poll(entry);
  }

  ctx.onCleanup(() => clearTimeout(hideTimer));
  refresh();
  const resume = active.get(kind);
  if (resume) queueMicrotask(() => { if (ctx.isCurrent()) poll(resume); });
  return { button: btn, start, refresh, isRunning: () => running };
}
