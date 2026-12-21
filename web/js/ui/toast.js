/**
 * Toasts (DESIGN_SYSTEM §6.18): bottom-right, max 3, info/pass auto-dismiss after 5 s, warn/fail stay.
 *
 *   toast({ kind: 'pass', title: t('…'), body: t('…') });
 *   const tt = toast({ kind: 'fail', title, body, action: { label: t('common.retry'), onClick: retry } });
 *   tt.close();
 *
 * kind: 'info' | 'pass' | 'warn' | 'fail'. role="alert" for fail, role="status" otherwise.
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { t } from '../i18n.js';

const ICON = { info: 'info', pass: 'check-circle', warn: 'alert', fail: 'x-circle' };
let host = null;

function ensureHost() {
  if (!host) {
    host = h('div', { class: 'toasts' });
    document.body.append(host);
  }
  return host;
}

export function toast({ kind = 'info', title = '', body = '', action = null, timeout } = {}) {
  const root = ensureHost();
  let timer = null;
  const el = h('div', { class: `toast ${kind}`, role: kind === 'fail' ? 'alert' : 'status', 'aria-live': kind === 'fail' ? 'assertive' : 'polite' });
  const close = () => {
    if (!el.isConnected) return;
    clearTimeout(timer);
    el.classList.add('leaving');
    setTimeout(() => el.remove(), 120);
  };
  el.append(
    icon(ICON[kind] || 'info'),
    h('div', { class: 'body' },
      title ? h('h4', null, title) : null,
      body ? h('p', null, body) : null,
      action ? h('button', { class: 'btn btn-link', type: 'button', onClick: () => { action.onClick(); close(); } }, action.label) : null),
    h('button', { class: 'icon-btn sm', type: 'button', 'aria-label': t('common.close'), onClick: close }, icon('x')),
  );
  root.append(el);
  while (root.children.length > 3) root.firstElementChild.remove();
  const ms = timeout !== undefined ? timeout : kind === 'info' || kind === 'pass' ? 5000 : 0;
  if (ms > 0) timer = setTimeout(close, ms);
  return { close, el };
}
