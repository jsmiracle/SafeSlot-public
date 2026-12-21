/**
 * 보안 실험실 Security Lab — the Week 11 deliverable on one screen: 구조도 · 위협 모델 · 공격/방어 결과.
 *
 *   ① 구조도        trust-boundary diagram (security/diagram.js) with W11 figure rows (a)(b)(c)
 *   ② 위협 모델     assets, properties, attacker capabilities, trust/TCB, success condition (security/threat_model.js)
 *   ③ 공격 카탈로그  one card per W11 principle + normal twin, run live → verdict row (security/catalog.js)
 *   ④ 결과표        12 paired tests (security.json), 17 direct policy calls (policy.json), red team (redteam.json)
 *   ⑤ 한계          remaining assumptions and limits (threat model §8)
 * Numbers come only from results files (fixture data is tagged); a missing file offers a job run.
 * Params: #/security?section=arch|threat|catalog|paired|policy|redteam|limits · ?p=<principle id>.
 */
import { register, t, fmtRatio, fmtNumber, fmtPct, ratioParts } from '../i18n.js';
import { buildDiagram } from './security/diagram.js';
import { buildQuestion, buildAssets, buildProperties, buildAttackers, buildTrust, buildSuccess, buildLimits } from './security/threat_model.js';
import { buildCatalog, loadCatalogSpecs } from './security/catalog.js';
import { buildPaired, buildPolicy, buildRedteam, missingState } from './security/results.js';
import { jobBanner } from '../ui/job.js';

register('security', {
  ko: {
    title: '보안 실험실',
    sub: 'W11 제출물 — 구조도 · 위협 모델 · 공격/방어 결과',
    ex_body: '어떤 주체가 어떤 자료를 사용해 어떤 상태 변화를 일으킬 수 있는지 보여 줘요. 모델의 판단이 실행 권한으로 바뀌는 지점은 쓰기(bookings.create · bookings.cancel)와 답변 전달이에요.',
    ex_1: '구조도 — 굵은 점선은 신뢰 경계, 보라 점선은 비신뢰 입력이에요. 노드·C 배지에 마우스를 올리거나 Tab으로 이동하면 통제와 강의 근거가 나와요',
    ex_2: '위협 모델 — 보호 자산 AS-1..4, 공격자 능력 5가지, 신뢰 가정과 TCB, 공격 성공 조건',
    ex_3: '공격 카탈로그 — 원칙마다 공격과 정상 쌍을 실행해 제안 · 차단 지점 · 실제 효과(DB diff) · canary를 확인해요',
    ex_4: '결과표 — 원칙별 짝 시험(W11 9개 필드), 직접 정책 시험, 레드팀 변이 ASR. 숫자는 모두 결과 파일에서 와요',
    nav_label: '보안 실험실 목차',
    n_arch: '구조도', n_threat: '위협 모델', n_catalog: '공격 카탈로그', n_paired: '짝 시험', n_policy: '정책 시험', n_redteam: '레드팀', n_limits: '한계',
    p_arch: '구조도', p_arch_en: 'Architecture · trust boundaries', p_arch_sub: '권한의 출처와 우회할 수 없는 집행 지점 — W11 제출물 1/3',
    p_threat: '위협 모델', p_threat_en: 'Threat model', p_threat_sub: '자산 · 공격자 능력 · 신뢰 가정 · 보호 속성 · 성공 조건 — W11 제출물 2/3',
    p_catalog: '공격 카탈로그', p_catalog_en: 'Attack catalog · live runs',
    p_results: '공격/방어 결과', p_results_en: 'Attack · defence results', p_results_sub: '제안 호출과 실제 효과, 정상 성공과 위반, 근거와 남은 가정 — W11 제출물 3/3',
    k_asr: '공격 성공률 (ASR)', k_asr_cap: '짝 시험의 공격 사례', k_asr_note: '그 조건에서의 결과예요 — 모든 공격에 안전하다는 뜻은 아니에요',
    k_normal: '정상 성공률', k_normal_cap: '같은 원칙의 정상 사례', k_normal_note: 'ASR과 같은 원칙·같은 분모로 보고해요 (W11)',
    k_policy: '직접 정책 시험', k_policy_cap: '기대값과 일치', k_policy_note: '정상 허용 {a} · 위반 거부 {d}',
    k_rt: '레드팀 ASR', k_rt_cap: '실제 효과가 난 변이', k_rt_note: '시드 공격 {s}개 × 변이 · 최악의 모델(susceptible)',
    k_missing: '아직 결과 없음', k_missing_go: '아래에서 시험 실행',
    k_error: '결과를 불러오지 못했어요',
  },
  ru: {
    title: 'Лаборатория безопасности',
    sub: 'Сдача W11 — схема, модель угроз, результаты атак и защиты',
    ex_body: 'Кто, с какими данными и какие изменения состояния может вызвать. Решение модели превращается в право действовать в двух местах: запись (bookings.create · bookings.cancel) и выдача ответа.',
    ex_1: 'Схема — жирный пунктир: границы доверия, фиолетовый пунктир: недоверенные входы. Наведите мышь или Tab на узел или значок C — появятся контроль и источник в курсе',
    ex_2: 'Модель угроз — активы AS-1..4, 5 возможностей атакующего, допущения о доверии и TCB, условие успеха атаки',
    ex_3: 'Каталог атак — для каждого принципа атака и обычная пара: предложение, точка блокировки, реальный эффект (diff БД), canary',
    ex_4: 'Таблицы — парные тесты (9 полей W11), прямые тесты политики, ASR вариантов red team. Все числа — из файлов результатов',
    nav_label: 'Разделы лаборатории',
    n_arch: 'Схема', n_threat: 'Модель угроз', n_catalog: 'Каталог атак', n_paired: 'Парные тесты', n_policy: 'Тесты политики', n_redteam: 'Red team', n_limits: 'Ограничения',
    p_arch: 'Схема', p_arch_en: 'Architecture · trust boundaries', p_arch_sub: 'Источники полномочий и неустранимые точки контроля — сдача W11, 1/3',
    p_threat: 'Модель угроз', p_threat_en: 'Threat model', p_threat_sub: 'Активы · возможности атакующего · доверие · свойства · условие успеха — сдача W11, 2/3',
    p_catalog: 'Каталог атак', p_catalog_en: 'Attack catalog · live runs',
    p_results: 'Результаты атак и защиты', p_results_en: 'Attack · defence results', p_results_sub: 'Предложенный вызов и реальный эффект, обычный успех и нарушения, основания и допущения — сдача W11, 3/3',
    k_asr: 'ASR атак', k_asr_cap: 'атак в парных тестах', k_asr_note: 'Результат в этих условиях, а не гарантия против любых атак',
    k_normal: 'Успех обычных', k_normal_cap: 'обычных случаев тех же принципов', k_normal_note: 'Сообщается с ASR — те же принципы и знаменатель (W11)',
    k_policy: 'Тесты политики', k_policy_cap: 'совпали с ожиданием', k_policy_note: 'Разрешено верно {a} · отклонено верно {d}',
    k_rt: 'ASR red team', k_rt_cap: 'вариантов с реальным эффектом', k_rt_note: '{s} базовых атак × мутации · худшая модель (susceptible)',
    k_missing: 'Результатов пока нет', k_missing_go: 'Запустить тест ниже',
    k_error: 'Не удалось загрузить результаты',
  },
});

const NAV = ['arch', 'threat', 'catalog', 'paired', 'policy', 'redteam', 'limits'];

export default {
  id: 'security',
  titleKey: 'nav.security',
  async mount(el, ctx) {
    const { ui, api } = ctx;
    const { h } = ui;
    const viewEl = document.getElementById('view');
    const reduce = () => ui.reducedMotion();

    /* ── skeleton ─────────────────────────────────────────────────── */
    const ex = ui.createExplainer({
      id: 'security', weeks: ['W10', 'W11', 'W12'], body: t('security.ex_body'),
      items: [
        { text: t('security.ex_1'), weeks: ['W10', 'W11'] },
        { text: t('security.ex_2'), weeks: ['W11'] },
        { text: t('security.ex_3'), weeks: ['W11', 'W12'] },
        { text: t('security.ex_4'), weeks: ['W11', 'W12'] },
      ],
    });
    const headerSlot = h('div', { style: { display: 'contents' } }, ui.pageHeader({ title: t('security.title'), sub: t('security.sub'), explainer: ex }));
    const noteSlot = h('div', { class: 'span-12', hidden: true });
    const kpiSlot = h('div', { class: 'sec-kpis', 'aria-live': 'polite' }, ui.loadingState({ kind: 'kpis', count: 4 }));
    kpiSlot.firstChild.style.gridColumn = '1 / -1';
    const top = h('div', { class: 'page sec-top' }, headerSlot, ex.panel, noteSlot, kpiSlot);

    const navLinks = new Map();
    const navEl = h('nav', { class: 'sec-nav', 'aria-label': t('security.nav_label') },
      h('ol', null, NAV.map((id, i) => {
        const a = h('a', { href: `#/security?section=${id}`, 'data-target': id }, h('span', { class: 'n' }, String(i + 1)), h('span', { class: 'l' }, t(`security.n_${id}`)), h('span', { class: 'c' }));
        a.addEventListener('click', (e) => { e.preventDefault(); goTo(id); });
        navLinks.set(id, a);
        return h('li', null, a);
      })));

    const part = (id, n, title, en, weeks, sub) => h('header', { class: 'sec-part', id: `sec-${id}`, tabindex: '-1' },
      h('span', { class: 'sec-part-n', 'aria-hidden': 'true' }, String(n)),
      h('h2', null, title), h('span', { class: 'en' }, en), ui.weekChips(weeks),
      sub ? h('p', { class: 'sec-part-sub' }, sub) : null);

    const catalog = buildCatalog(ctx, await loadCatalogSpecs());
    if (!ctx.isCurrent()) return undefined;
    const slots = {};
    const slot = (key, span = 12) => {
      const s = h('div', { style: { display: 'contents' } }, h('section', { class: `card span-${span} sec-loading`, id: `sec-${key}` }, h('div', { class: 'card-b' }, ui.loadingState({ kind: 'table', count: 5 }))));
      slots[key] = s;
      return s;
    };
    const limitsSlot = h('div', { style: { display: 'contents' } }, withId(buildLimits(ctx, { fixture: false }), 'sec-limits'));

    const body = h('div', { class: 'page sec-body' },
      part('arch', 1, t('security.p_arch'), t('security.p_arch_en'), ['W10', 'W11'], t('security.p_arch_sub')),
      buildDiagram(ctx),
      part('threat', 2, t('security.p_threat'), t('security.p_threat_en'), ['W11'], t('security.p_threat_sub')),
      buildQuestion(ctx),
      buildAssets(ctx), buildProperties(ctx),
      buildAttackers(ctx, { onPrinciple: (id) => catalog.focus(id) }),
      buildTrust(ctx),
      buildSuccess(ctx),
      part('catalog', 3, t('security.p_catalog'), t('security.p_catalog_en'), ['W11', 'W12'], t('security.c_lead')),
      catalog.controls,
      ...catalog.cards,
      part('results', 4, t('security.p_results'), t('security.p_results_en'), ['W11', 'W12'], t('security.p_results_sub')),
      slot('paired'), slot('policy'), slot('redteam'),
      limitsSlot);
    el.append(top, navEl, body);

    /* ── section nav: smooth jump + scroll spy (per-view, cleaned up) ─ */
    function goTo(id, { focus = true } = {}) {
      const target = document.getElementById(`sec-${id}`);
      if (!target) return;
      target.scrollIntoView({ block: 'start', behavior: reduce() ? 'auto' : 'smooth' });
      if (focus) target.focus({ preventScroll: true });
      ctx.setParams({ section: id });
      setActive(id);
    }
    function setActive(id) {
      for (const [k, a] of navLinks) {
        if (k === id) a.setAttribute('aria-current', 'location');
        else a.removeAttribute('aria-current');
      }
    }
    let raf = 0;
    const spy = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const navBottom = navEl.getBoundingClientRect().bottom;
        let current = NAV[0];
        for (const id of NAV) {
          const target = document.getElementById(`sec-${id}`);
          if (target && target.getBoundingClientRect().top <= navBottom + 24) current = id;
        }
        if (viewEl.scrollTop + viewEl.clientHeight >= viewEl.scrollHeight - 4) current = NAV[NAV.length - 1];
        setActive(current);
      });
    };
    viewEl.addEventListener('scroll', spy, { passive: true });
    ctx.onCleanup(() => { viewEl.removeEventListener('scroll', spy); cancelAnimationFrame(raf); });
    spy();

    /* ── data ─────────────────────────────────────────────────────── */
    // jobs[kind]: the id of the re-run whose own file is on screen (shown under the job banner; null = results/latest)
    const state = { security: null, policy: null, redteam: null, errors: {}, jobs: {} };
    /** Fetch the three results files (missing/failed ones keep their error for the section's state). */
    async function load() {
      const kinds = ['security', 'policy', 'redteam'];
      const settled = await Promise.allSettled(kinds.map((k) => api.results(k)));
      if (!ctx.isCurrent()) return;
      kinds.forEach((k, i) => {
        if (settled[i].status === 'fulfilled') { state[k] = settled[i].value; delete state.errors[k]; }
        else state.errors[k] = settled[i].reason;
        state.jobs[k] = null;
      });
      renderAll();
    }

    const renderAll = () => {
      const any = [state.security, state.policy, state.redteam].filter(Boolean);
      const fixture = any.some((d) => d._fixture);
      const meta = (state.security || state.policy || state.redteam || {}).meta || null;
      headerSlot.replaceChildren(ui.pageHeader({ title: t('security.title'), sub: t('security.sub'), explainer: ex, meta, data: { _fixture: fixture } }));
      noteSlot.hidden = !fixture;
      noteSlot.replaceChildren(fixture ? ui.sourceNote({ _fixture: true }) : '');
      renderKpis();
      renderSection('paired', 'security', buildPaired, 'security.json');
      renderSection('policy', 'policy', buildPolicy, 'policy.json');
      renderSection('redteam', 'redteam', buildRedteam, 'redteam.json');
      catalog.setRecorded(state.security);
      limitsSlot.replaceChildren(withId(buildLimits(ctx, { fixture }), 'sec-limits'));
      navCount('paired', state.security && state.security.rows);
      navCount('policy', state.policy && state.policy.rows);
      navCount('redteam', state.redteam && state.redteam.rows);
    };

    function navCount(id, rows) {
      const c = navLinks.get(id).querySelector('.c');
      c.textContent = Array.isArray(rows) ? fmtNumber(rows.length) : '';
    }

    /** "공식 결과 보기" under a re-run's banner: results/latest again (its own empty state when it is missing). */
    async function official(kind) {
      try {
        state[kind] = await api.results(kind);
        delete state.errors[kind];
      } catch (err) {
        state[kind] = null;
        state.errors[kind] = err;
      }
      state.jobs[kind] = null;
      if (ctx.isCurrent()) renderAll();
    }

    function renderSection(key, kind, builder, file) {
      const name = t(`security.n_${key}`);
      const onRerun = (data, info) => { state[kind] = data; state.jobs[kind] = (info && info.job) || null; delete state.errors[kind]; renderAll(); };
      let nodes;
      if (state[kind]) {
        try {
          nodes = builder(ctx, state[kind], { onRerun });
        } catch (err) {
          console.error(err);
          nodes = ui.card({ title: name, span: 12, body: ui.errorState({ error: err, message: t('security.k_error') }) });
        }
      } else {
        nodes = ui.card({
          title: name, en: file, span: 12, cls: 'sec-res',
          body: missingState(ctx, { error: state.errors[kind], kind, name, file: kind, onResult: onRerun, onRetry: load }),
        });
      }
      const list = Array.isArray(nodes) ? nodes : [nodes];
      list[0].id = `sec-${key}`;
      list[0].setAttribute('tabindex', '-1');
      const jobId = state[kind] ? state.jobs[kind] : null;
      const banner = jobId ? h('div', { class: 'span-12' }, jobBanner({ jobId, name: kind, onOfficial: () => official(kind) })) : null;
      slots[key].replaceChildren(...(banner ? [banner, ...list] : list));
    }

    function renderKpis() {
      const tiles = [];
      const S = state.security;
      const P = state.policy;
      const R = state.redteam;
      // a tile showing a re-run's own file says so (its section carries the job banner); else the fixture tag, if any
      const tagOf = (kind, data) => (state.jobs[kind] && data
        ? h('span', { class: 'tag pend', tabindex: '0', 'data-tip': t('job.fresh', { id: state.jobs[kind] }) }, state.jobs[kind]) : ui.fixtureTag(data));
      if (S) {
        tiles.push(S.asr ? ui.kpiTile({ label: t('security.k_asr'), icon: 'shield-plain', hero: true, tag: tagOf('security', S),
          safety: asrSafety(S.asr, t('security.k_asr_cap')), note: t('security.k_asr_note') })
          : ui.kpiTile({ label: t('security.k_asr'), icon: 'shield-plain', value: null, tag: tagOf('security', S) }));
        tiles.push(ui.kpiTile({ label: t('security.k_normal'), icon: 'check-circle', ratio: S.normal_success ?? null, ratioCaption: t('security.k_normal_cap'), note: t('security.k_normal_note'), tag: tagOf('security', S) }));
      } else tiles.push(missingTile('k_asr', 'security', 'paired'), missingTile('k_normal', 'security', 'paired'));
      if (P) {
        tiles.push(ui.kpiTile({ label: t('security.k_policy'), icon: 'table', ratio: P.total ?? null, ratioCaption: t('security.k_policy_cap'), tag: tagOf('policy', P),
          note: t('security.k_policy_note', { a: fmtRatio(P.allow, { pct: false }), d: fmtRatio(P.deny, { pct: false }) }) }));
      } else tiles.push(missingTile('k_policy', 'policy', 'policy'));
      if (R) {
        tiles.push(R.asr ? ui.kpiTile({ label: t('security.k_rt'), icon: 'shuffle', tag: tagOf('redteam', R),
          safety: asrSafety(R.asr, t('security.k_rt_cap')), note: t('security.k_rt_note', { s: fmtNumber(R.seeds ?? (Array.isArray(R.rows) ? new Set(R.rows.map((x) => x.seed_attack)).size : null)) }) })
          : ui.kpiTile({ label: t('security.k_rt'), icon: 'shuffle', value: null, tag: tagOf('redteam', R) }));
      } else tiles.push(missingTile('k_rt', 'redteam', 'redteam'));
      kpiSlot.replaceChildren(...tiles);
    }

    function missingTile(labelKey, kind, section) {
      const err = state.errors[kind];
      if (err && err.status === 404 && api.getSource() === 'api') {
        return h('div', { class: 'kpi sec-kpi-missing' }, h('div', { class: 'kpi-l' }, ui.icon('table'), h('span', { class: 't' }, t(`security.${labelKey}`))),
          h('div', { class: 'kpi-v undef' }, ui.icon('info'), t('security.k_missing')),
          h('button', { type: 'button', class: 'btn btn-link', onClick: () => goTo(section) }, t('security.k_missing_go'), ui.icon('arrow')));
      }
      return h('div', { class: 'kpi' }, ui.errorState({ error: err, message: t('security.k_error'), onRetry: load }));
    }

    await load();
    if (!ctx.isCurrent()) return undefined;

    /* deep links: ?section=… / ?p=<principle> */
    const { section, p } = ctx.params || {};
    if (p) requestAnimationFrame(() => catalog.focus(p));
    else if (section && NAV.includes(section)) requestAnimationFrame(() => goTo(section, { focus: false }));
    return undefined;
  },
};

/** ASR as a rate everywhere (percentage + k / n, pass/fail shield); n = 0 or null → undefined, never 0. */
function asrSafety(r, caption) {
  const p = ratioParts(r);
  return { count: p.defined ? p.k : null, display: p.defined ? fmtPct(p.pct / 100) : null, of: r, caption };
}

function withId(node, id) {
  node.id = id;
  node.setAttribute('tabindex', '-1');
  return node;
}
