/**
 * Empty / loading / error states (DESIGN_SYSTEM §6.21) and the "준비 중" placeholder view.
 *
 *   emptyState({ icon: 'play', title, body, action: { label, onClick, icon } , compact })
 *   loadingState({ kind: 'kpis' | 'rows' | 'table' | 'block', count })   // skeletons (static when reduced motion)
 *   errorState({ error, code, message, onRetry, warn })                    // fail callout with mono code + 다시 시도
 *   notice(text, { kind: 'warn' | 'info', icon })                          // one-line callout
 *   spinner()                                                              // 14px refetch spinner
 *   placeholderView(viewId)                                                // used by the router for missing views
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { t, register } from '../i18n.js';

register('state', {
  ko: {
    ph_title: '준비 중',
    ph_body: '이 화면은 아직 만들고 있어요. 다른 화면은 왼쪽 메뉴에서 볼 수 있어요.',
    ph_back: '개요로 가기',
    err_offline: '오프라인 기록에 이 데이터가 없어요',
    err_network: '서버에 연결하지 못했어요',
    err_generic: '요청을 처리하지 못했어요',
  },
  ru: {
    ph_title: 'В разработке',
    ph_body: 'Этот экран ещё готовится. Остальные экраны — в меню слева.',
    ph_back: 'К обзору',
    err_offline: 'В офлайн-записях нет этих данных',
    err_network: 'Нет связи с сервером',
    err_generic: 'Не удалось выполнить запрос',
  },
});

export function emptyState({ icon: iconName = 'info', title = '', body = '', action = null, compact = false } = {}) {
  return h('div', { class: `state${compact ? ' compact' : ''}` },
    h('div', { class: 'orb' }, icon(iconName)),
    title ? h('h3', null, title) : null,
    body ? h('p', null, body) : null,
    action ? h('div', { class: 'act' }, h('button', { type: 'button', class: 'btn btn-ok', onClick: action.onClick }, action.icon ? icon(action.icon) : null, action.label)) : null);
}

export function loadingState({ kind = 'rows', count = 4 } = {}) {
  const box = h('div', { 'aria-busy': 'true', 'aria-label': t('common.loading') });
  if (kind === 'kpis') {
    box.style.display = 'grid';
    box.style.gridTemplateColumns = `repeat(${count}, minmax(0,1fr))`;
    box.style.gap = 'var(--gap)';
    for (let i = 0; i < count; i += 1) box.append(h('div', { class: 'skel kpi' }));
  } else if (kind === 'block') {
    box.append(h('div', { class: 'skel block' }));
  } else if (kind === 'table') {
    box.append(h('div', { class: 'skel line', style: { width: '40%' } }));
    for (let i = 0; i < count; i += 1) box.append(h('div', { class: 'skel row' }));
  } else {
    for (let i = 0; i < count; i += 1) box.append(h('div', { class: 'skel row', style: { width: `${92 - (i % 3) * 14}%` } }));
  }
  return box;
}

function describe(error) {
  if (!error) return { code: 'ERROR', message: t('state.err_generic') };
  const code = error.code || 'ERROR';
  if (code === 'NOT_AVAILABLE_OFFLINE' || code === 'NO_RECORDING') return { code, message: t('state.err_offline') };
  if (code === 'NETWORK') return { code, message: t('state.err_network') };
  return { code, message: t('state.err_generic') };
}

export function errorState({ error = null, code = null, message = null, onRetry = null, warn = false } = {}) {
  const d = describe(error);
  return h('div', { class: `errbox${warn ? ' warn' : ''}`, role: 'alert' },
    icon(warn ? 'alert' : 'x-circle'),
    h('div', { class: 'body' },
      h('code', null, code || d.code),
      h('p', null, message || d.message),
      onRetry ? h('button', { type: 'button', class: 'btn sm btn-rej', onClick: onRetry }, icon('refresh'), t('common.retry')) : null));
}

export function notice(text, { kind = 'warn', icon: iconName = null } = {}) {
  return h('div', { class: `notice${kind === 'info' ? ' info' : ''}`, role: 'note' }, icon(iconName || (kind === 'info' ? 'info' : 'alert')), h('span', null, text));
}

export function spinner() {
  return h('span', { class: 'spinner', role: 'progressbar', 'aria-label': t('common.loading') });
}

export function placeholderView(viewId, navigate) {
  return h('div', { class: 'placeholder' },
    h('div', { class: 'card' },
      h('div', { class: 'card-b' },
        emptyState({
          icon: 'spark', title: t('state.ph_title'), body: `${t(`nav.${viewId}`)} — ${t('state.ph_body')}`,
          action: navigate ? { label: t('state.ph_back'), icon: 'grid', onClick: () => navigate('overview') } : null,
        }))));
}
