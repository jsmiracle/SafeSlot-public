/**
 * Tiny observable store + safe localStorage helpers.
 *
 *   const off = store.subscribe((state, prev, changedKeys) => { … });
 *   store.set({ theme: 'light' });   store.get().user   // 'user_A'
 *
 * State keys: user ('user_A'|'user_B'|'user_C'), lang ('ko'|'ru'), theme ('dark'|'light'),
 * source ('api'|'snapshot'|'fixture'), meta (GET /api/meta payload), view (current view id),
 * present (presenter mode boolean).
 *
 * localStorage is only for per-viewer conveniences (theme, lang, last view, session user,
 * explainer open state); every access is wrapped in try/catch and the UI works without it.
 */

const PREFIX = 'ss.';

export const persist = {
  get(key, fallback = null) {
    try {
      const raw = window.localStorage.getItem(PREFIX + key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      window.localStorage.setItem(PREFIX + key, JSON.stringify(value));
    } catch {
      /* storage blocked or full: conveniences only */
    }
  },
  remove(key) {
    try {
      window.localStorage.removeItem(PREFIX + key);
    } catch {
      /* ignore */
    }
  },
};

export function createStore(initial) {
  let state = { ...initial };
  const subs = new Set();
  return {
    get: () => state,
    set(patch) {
      const prev = state;
      const next = { ...state, ...patch };
      const changed = Object.keys(patch).filter((k) => prev[k] !== next[k]);
      if (!changed.length) return;
      state = next;
      for (const fn of [...subs]) fn(state, prev, changed);
    },
    subscribe(fn) {
      subs.add(fn);
      return () => subs.delete(fn);
    },
  };
}

export const store = createStore({
  user: 'user_A',
  lang: 'ko',
  theme: 'dark',
  source: null,
  meta: null,
  view: 'overview',
  present: false,
});
