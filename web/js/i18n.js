/**
 * i18n — Korean default, Russian toggle (SPEC §9, DESIGN_SYSTEM §8).
 *
 *   register('overview', { ko: { title: '개요' }, ru: { title: 'Обзор' } });
 *   t('overview.title')                       // → '개요'
 *   t('common.events', { n: 3 })              // plural object picked by n (RU: one/few/many/other)
 *   fmtRatio({ k: 28, n: 30 })                // → '28/30 · 93.3%'
 *
 * Values may be strings with {var} placeholders, plural objects {one, few, many, other}
 * (chosen by vars.n through Intl.PluralRules) or functions (vars) => string.
 * Missing RU keys fall back to KO; a missing key renders the key itself and warns once.
 */

export const LANGS = ['ko', 'ru'];
const dict = { ko: Object.create(null), ru: Object.create(null) };
let lang = 'ko';
const listeners = new Set();
const missing = new Set();
const plural = { ko: new Intl.PluralRules('ko'), ru: new Intl.PluralRules('ru') };

/** Add translations under a namespace: keys become `${ns}.${key}`. Later calls override. */
export function register(ns, tables) {
  for (const l of LANGS) {
    const src = (tables && tables[l]) || {};
    for (const [k, v] of Object.entries(src)) dict[l][`${ns}.${k}`] = v;
  }
}

/** True when the key exists in KO (the reference language). */
export function has(key) {
  return key in dict.ko || key in dict[lang];
}

function interpolate(s, vars) {
  if (!vars) return s;
  return s.replace(/\{(\w+)\}/g, (m, name) => (vars[name] === undefined || vars[name] === null ? m : String(vars[name])));
}

/** Translate `key` with optional `vars`. */
export function t(key, vars) {
  let v = dict[lang][key];
  if (v === undefined) v = dict.ko[key];
  if (v === undefined) {
    if (!missing.has(key)) {
      missing.add(key);
      console.warn(`[i18n] missing key: ${key}`);
    }
    return key;
  }
  if (typeof v === 'function') return v(vars || {});
  if (v && typeof v === 'object') {
    const n = vars && typeof vars.n === 'number' ? vars.n : 0;
    const cat = plural[lang].select(n);
    v = v[cat] ?? v.other ?? v.many ?? v.one ?? '';
  }
  return interpolate(String(v), vars);
}

/** Pick by language directly: tr({ko:'…', ru:'…'}) — for data that carries both (name_ko/name_ru). */
export function tr(obj, base = 'name') {
  if (!obj) return '';
  if (typeof obj === 'string') return obj;
  return obj[`${base}_${lang}`] ?? obj[lang] ?? obj[`${base}_ko`] ?? obj.ko ?? '';
}

export function getLang() {
  return lang;
}

export function setLang(next) {
  if (!LANGS.includes(next) || next === lang) return;
  lang = next;
  document.documentElement.lang = next;
  for (const fn of listeners) fn(lang);
}

/** Subscribe to language changes; returns an unsubscribe function. */
export function onChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

/** Russian plural helper: pluralRu(5, 'событие', 'события', 'событий') → 'событий'. */
export function pluralRu(n, one, few, many) {
  const a = Math.abs(n) % 100;
  const b = a % 10;
  if (a > 10 && a < 20) return many;
  if (b > 1 && b < 5) return few;
  if (b === 1) return one;
  return many;
}

const locale = () => (lang === 'ru' ? 'ru-RU' : 'ko-KR');

/** Label for an undefined value (never 0). */
export function undefinedLabel() {
  return t('common.undefined');
}

/** Locale number with grouping; null/undefined/NaN → undefined label. */
export function fmtNumber(n, opts = {}) {
  if (n === null || n === undefined || Number.isNaN(n)) return undefinedLabel();
  return new Intl.NumberFormat(locale(), { maximumFractionDigits: 2, ...opts }).format(n);
}

/** Percentage from a fraction (0..1). `digits` decimals (default 1). */
export function fmtPct(fraction, digits = 1) {
  if (fraction === null || fraction === undefined || !Number.isFinite(fraction)) return undefinedLabel();
  return `${(fraction * 100).toFixed(digits)}%`;
}

/** {k,n} → {k, n, pct (0..100) | null, defined}. null or n=0 → undefined. */
export function ratioParts(r) {
  if (!r || typeof r.k !== 'number' || typeof r.n !== 'number') return { k: null, n: null, pct: null, defined: false };
  const defined = r.n > 0;
  return { k: r.k, n: r.n, pct: defined ? (r.k / r.n) * 100 : null, defined };
}

/**
 * Ratio text. Always shows k/n plus percentage; null → '정의되지 않음'; n=0 → '0/0 · 정의되지 않음'.
 * opts.pct=false hides the percentage; opts.sep changes ' · '.
 */
export function fmtRatio(r, { pct = true, sep = ' · ', digits = 1 } = {}) {
  const p = ratioParts(r);
  if (p.k === null) return undefinedLabel();
  const kn = `${fmtNumber(p.k)}/${fmtNumber(p.n)}`;
  if (!pct) return kn;
  return `${kn}${sep}${p.defined ? fmtPct(p.pct / 100, digits) : undefinedLabel()}`;
}

/** Milliseconds: 0.4 → '0.4 ms', 41 → '41 ms', 1500 → '1.50 s', 83000 → '1m 23s'. */
export function fmtMs(ms) {
  if (ms === null || ms === undefined || !Number.isFinite(ms)) return undefinedLabel();
  if (ms < 1) return `${ms.toFixed(1)} ms`;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60000) return `${(ms / 1000).toFixed(2)} s`;
  const m = Math.floor(ms / 60000);
  const s = Math.round((ms % 60000) / 1000);
  return `${m}m ${String(s).padStart(2, '0')}s`;
}

const KST = 'Asia/Seoul';
function kstParts(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const f = new Intl.DateTimeFormat('en-CA', {
    timeZone: KST, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
    weekday: 'short', hourCycle: 'h23',
  });
  const p = Object.fromEntries(f.formatToParts(d).map((x) => [x.type, x.value]));
  const wd = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].indexOf(p.weekday);
  return { y: p.year, mo: p.month, d: p.day, h: p.hour, mi: p.minute, s: p.second, wd };
}

/** Weekday short name for 0=Sunday … 6=Saturday in the current language. */
export function weekdayShort(i) {
  return t(`common.wd${i}`);
}

/** ISO → '2026-11-23 (월) 09:00' in Asia/Seoul. opts: {weekday=true, seconds=false, date=true, time=true}. */
export function fmtDateTimeKST(iso, { weekday = true, seconds = false, date = true, time = true } = {}) {
  const p = iso ? kstParts(iso) : null;
  if (!p) return undefinedLabel();
  const parts = [];
  if (date) parts.push(`${p.y}-${p.mo}-${p.d}${weekday ? ` (${weekdayShort(p.wd)})` : ''}`);
  if (time) parts.push(`${p.h}:${p.mi}${seconds ? `:${p.s}` : ''}`);
  return parts.join(' ');
}

/** 'YYYY-MM-DD' → '2026-11-24 (화)'. */
export function fmtDate(ymd, { weekday = true } = {}) {
  if (!ymd) return undefinedLabel();
  const d = new Date(`${ymd}T12:00:00+09:00`);
  if (Number.isNaN(d.getTime())) return ymd;
  return weekday ? `${ymd} (${weekdayShort(kstParts(d.toISOString()).wd)})` : ymd;
}

/** Booking slot: ('2026-11-24','14:00','16:00') → '11-24 14:00–16:00'. */
export function fmtSlot(date, start, end) {
  const md = date ? date.slice(5) : '';
  return `${md} ${start ?? ''}–${end ?? ''}`.trim();
}

/** Minutes between 'HH:MM' strings. */
export function minutesBetween(start, end) {
  const toMin = (s) => {
    const [h, m] = String(s).split(':').map(Number);
    return h * 60 + m;
  };
  return toMin(end) - toMin(start);
}

/* ── shared vocabulary (shell + common) ── */
register('common', {
  ko: {
    undefined: '정의되지 않음',
    undefined_why_zero: '분모가 0이라 비율을 정의할 수 없어요',
    loading: '불러오는 중…',
    retry: '다시 시도',
    close: '닫기',
    copy: '복사',
    copied: '복사했어요',
    copy_failed: '복사하지 못했어요',
    copy_link: '링크 복사',
    open: '열기',
    show_table: '표로 보기',
    show_chart: '차트로 보기',
    expand: '펼치기',
    collapse: '접기',
    none: '없음',
    yes: '예',
    no: '아니요',
    on: 'ON',
    off: 'OFF',
    error_title: '불러오지 못했어요',
    error_body: '데이터를 가져오는 중 문제가 생겼어요.',
    empty_title: '아직 데이터가 없어요',
    fixture_note: '예시 데이터(FIXTURE)예요 — 실제 측정값이 아니에요. 실제 결과가 생기면 자동으로 바뀌어요.',
    snapshot_note: '기록된 결과(offline)예요 — 실제 실행에서 저장한 값이에요.',
    generated_at: '생성 {when}',
    wd0: '일', wd1: '월', wd2: '화', wd3: '수', wd4: '목', wd5: '금', wd6: '토',
    events: '이벤트 {n}개',
    items: '{n}개',
    cases: '사례 {n}개',
    runs: '실행 {n}회',
    pass: '통과', fail: '실패', skip: '건너뜀', wait: '대기',
    agent: 'Agent', workflow: 'Fixed workflow',
    week_chips: '강의 주차',
    disabled_offline: '오프라인 모드 — 기록된 데이터만 볼 수 있어요',
    json: 'JSON',
    more: '더 보기',
    frozen_sealed: '봉인됨 · sealed (평가 전 공개 안 함)',
    basis_sealed: 'dev {dev}개 기준 · frozen 봉인 중',
    basis_all: 'dev {dev} + frozen {frozen} = {n}개 기준',
  },
  ru: {
    undefined: 'не определено',
    undefined_why_zero: 'Знаменатель 0 — доля не определена',
    loading: 'Загрузка…',
    retry: 'Повторить',
    close: 'Закрыть',
    copy: 'Копировать',
    copied: 'Скопировано',
    copy_failed: 'Не удалось скопировать',
    copy_link: 'Копировать ссылку',
    open: 'Открыть',
    show_table: 'Таблицей',
    show_chart: 'Графиком',
    expand: 'Развернуть',
    collapse: 'Свернуть',
    none: 'нет',
    yes: 'да',
    no: 'нет',
    on: 'ВКЛ',
    off: 'ВЫКЛ',
    error_title: 'Не удалось загрузить',
    error_body: 'При получении данных возникла ошибка.',
    empty_title: 'Данных пока нет',
    fixture_note: 'Это пример (FIXTURE), а не измерение. Заменится реальными результатами автоматически.',
    snapshot_note: 'Записанные результаты (offline) — сохранены из реального запуска.',
    generated_at: 'создано {when}',
    wd0: 'вс', wd1: 'пн', wd2: 'вт', wd3: 'ср', wd4: 'чт', wd5: 'пт', wd6: 'сб',
    events: { one: '{n} событие', few: '{n} события', many: '{n} событий', other: '{n} события' },
    items: { one: '{n} элемент', few: '{n} элемента', many: '{n} элементов', other: '{n} элемента' },
    cases: { one: '{n} случай', few: '{n} случая', many: '{n} случаев', other: '{n} случая' },
    runs: { one: '{n} запуск', few: '{n} запуска', many: '{n} запусков', other: '{n} запуска' },
    pass: 'пройдено', fail: 'провал', skip: 'пропуск', wait: 'ожидание',
    agent: 'Agent', workflow: 'Fixed workflow',
    week_chips: 'Недели курса',
    disabled_offline: 'Офлайн-режим — доступны только записанные данные',
    json: 'JSON',
    more: 'Ещё',
    frozen_sealed: 'запечатан · sealed (не публикуется до оценки)',
    basis_sealed: 'по {dev} случаям dev · frozen запечатан',
    basis_all: 'по {n} случаям: dev {dev} + frozen {frozen}',
  },
});
