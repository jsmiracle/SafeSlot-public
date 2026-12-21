/**
 * The demo PIN form (contract §10 · W14 authentication): a small overlay — never window.prompt — shown when
 * POST /api/login answers 401 PIN_REQUIRED or PIN_WRONG (the server runs with SAFESLOT_DEMO_PIN set). api.js asks it
 * through setPinProvider and keeps a PIN that worked in sessionStorage (this tab only) for later user switches.
 *
 *   askPin({ reason: 'PIN_REQUIRED' | 'PIN_WRONG', name }) → Promise<string | null>   (null = closed, Esc or 닫기)
 *
 * One form at a time (logins that meet the PIN together share it). Keyboard: the PIN field has focus, Enter sends,
 * Esc closes, Tab stays inside; focus goes back to where it was. Works on the white booking page and the expert shell.
 */
import { h } from './dom.js';
import { icon } from './icons.js';
import { t, register } from '../i18n.js';

register('pin', {
  ko: {
    title: '데모 PIN', body: '이 서버는 데모 PIN을 물어요 — 발표자에게 받은 PIN을 넣어 주세요.', for: '{name}(으)로 들어가요',
    label: 'PIN', wrong: 'PIN이 맞지 않아요 — 다시 넣어 주세요', ok: '들어가기', cancel: '닫기',
    note: 'PIN은 이 탭에서만 기억해요 (sessionStorage)', empty: 'PIN을 넣어 주세요',
  },
  ru: {
    title: 'PIN демо', body: 'Этот сервер спрашивает PIN демо — введите PIN, который дал ведущий.', for: 'Вход как {name}',
    label: 'PIN', wrong: 'Неверный PIN — введите снова', ok: 'Войти', cancel: 'Закрыть',
    note: 'PIN запоминается только в этой вкладке (sessionStorage)', empty: 'Введите PIN',
  },
});

let current = null;

/** Show the PIN form; resolves the PIN typed (trimmed) or null when the viewer closes the form. */
export function askPin({ reason = 'PIN_REQUIRED', name = '' } = {}) {
  if (current) return current.promise;
  let resolveIt = null;
  const promise = new Promise((resolve) => { resolveIt = resolve; });
  const before = document.activeElement;
  const wrong = reason === 'PIN_WRONG';
  const input = h('input', {
    type: 'password', class: 'pin-in', id: 'pin-in', name: 'pin', autocomplete: 'off', inputmode: 'numeric', maxlength: '64',
    spellcheck: 'false', 'aria-describedby': 'pin-msg pin-note', 'aria-invalid': wrong ? 'true' : null,
  });
  const msg = h('p', { class: `pin-msg${wrong ? ' bad' : ''}`, id: 'pin-msg', role: wrong ? 'alert' : null }, wrong ? icon('alert') : null, h('span', null, wrong ? t('pin.wrong') : t('pin.body')));
  const ok = h('button', { type: 'submit', class: 'btn btn-ok pin-ok' }, icon('key'), t('pin.ok'));
  const cancel = h('button', { type: 'button', class: 'btn btn-quiet pin-cancel' }, t('pin.cancel'));
  const form = h('form', { class: 'pin-box', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'pin-t', 'aria-describedby': 'pin-msg', novalidate: true },
    h('div', { class: 'pin-h' }, icon('lock'), h('h2', { id: 'pin-t' }, t('pin.title'))),
    name ? h('p', { class: 'pin-who' }, t('pin.for', { name })) : null,
    msg,
    h('label', { class: 'pin-l', for: 'pin-in' }, t('pin.label')),
    input,
    h('p', { class: 'pin-note', id: 'pin-note' }, t('pin.note')),
    h('div', { class: 'pin-act' }, cancel, ok));
  const overlay = h('div', { class: 'pin-ov' }, form);

  function close(value) {
    if (!current) return;
    current = null;
    document.removeEventListener('keydown', onKey, true);
    overlay.remove();
    if (before instanceof HTMLElement && before.isConnected) before.focus({ preventScroll: true });
    resolveIt(value);
  }
  function onKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      close(null);
    } else if (e.key === 'Tab') {
      const items = [input, cancel, ok];
      const i = items.indexOf(document.activeElement);
      e.preventDefault();
      items[(i + (e.shiftKey ? -1 : 1) + items.length) % items.length].focus();
    }
  }
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const value = input.value.trim();
    if (!value) {
      msg.classList.add('bad');
      msg.replaceChildren(icon('alert'), h('span', null, t('pin.empty')));
      input.focus();
      return;
    }
    close(value);
  });
  cancel.addEventListener('click', () => close(null));
  current = { promise };
  document.addEventListener('keydown', onKey, true);
  document.body.append(overlay);
  requestAnimationFrame(() => input.focus());
  return promise;
}
