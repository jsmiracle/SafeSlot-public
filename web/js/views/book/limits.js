/**
 * 쉬운 예약 · the booking limits the simple view mirrors — the ONE place in the UI that holds them.
 *
 * A convenience for the form and the free-time grid, never authority: the Host validator and the MCP server
 * check every rule again, whatever the form allowed (a request the form warns about can still be sent, so the
 * refusal itself can be seen). tests/test_api_ui.py checks that every value here equals safeslot.config.LIMITS,
 * so they cannot drift. Capacity, training and team are not constants: they come from GET /api/world
 * (resources) and GET /api/meta (users); "now" is /api/meta now (= fixed_now), moving on with the wall clock when
 * /api/meta says clock "live" (pageClock below), standing still otherwise (the fixed simulation clock, offline).
 *
 *   R-01 HOURS        open_time · close_time       bookable from 09:00, ending by 22:00
 *   R-02 DAILY_LIMIT  daily_minutes                at most 120 minutes per user per day (rooms + equipment)
 *   R-03 HORIZON      horizon_days                 today … today + 14 days, nothing already started
 *   R-07 CANCEL_OWN   cancel_cutoff_minutes        a cancel at least 60 minutes before the start
 *   R-08 CAPACITY     attendees_max                contract cap of the head count (the room's capacity is lower)
 *   R-09 GRID         grid_minutes · min_minutes   30-minute grid, at least 30 minutes
 *   purpose_max       the request parser cuts a longer purpose (PURPOSE_TRUNCATED)
 */
export const BOOKING_LIMITS = Object.freeze({
  open_time: '09:00', // R-01
  close_time: '22:00', // R-01
  daily_minutes: 120, // R-02
  horizon_days: 14, // R-03
  cancel_cutoff_minutes: 60, // R-07
  attendees_max: 50, // R-08 (contract cap)
  grid_minutes: 30, // R-09
  min_minutes: 30, // R-09
  purpose_max: 80,
});

const L = BOOKING_LIMITS;
const KST_OFFSET_MIN = 9 * 60; // Asia/Seoul has no DST (safeslot.config.TZ is a fixed +09:00)

/** 'HH:MM' → minutes after midnight (NaN when malformed). */
export function toMin(hm) {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(hm || ''));
  return m ? Number(m[1]) * 60 + Number(m[2]) : NaN;
}

/** minutes after midnight → 'HH:MM'. */
export function fromMin(min) {
  const h = Math.floor(min / 60);
  const m = min % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

/** Every grid point from opening to closing: '09:00', '09:30', …, '22:00' (R-01 · R-09). */
export function gridPoints() {
  const out = [];
  for (let m = toMin(L.open_time); m <= toMin(L.close_time); m += L.grid_minutes) out.push(fromMin(m));
  return out;
}

/** Start times of the 30-minute cells: '09:00' … '21:30'. */
export function cellStarts() {
  return gridPoints().slice(0, -1);
}

/** 'YYYY-MM-DD' + n days (calendar arithmetic in UTC, no time-zone drift). */
export function addDays(ymd, n) {
  const [y, m, d] = String(ymd).split('-').map(Number);
  const t = new Date(Date.UTC(y, m - 1, d + n));
  return t.toISOString().slice(0, 10);
}

/** 'YYYY-MM-DD' → weekday 0 (Sunday) … 6 (Saturday), calendar arithmetic in UTC. */
export function weekdayOf(ymd) {
  const [y, m, d] = String(ymd).split('-').map(Number);
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
}

/** An ISO instant → {date: 'YYYY-MM-DD', minutes} in Korea time. null when unparsable. */
export function kstOf(iso) {
  const t = Date.parse(iso || '');
  if (!Number.isFinite(t)) return null;
  const k = new Date(t + KST_OFFSET_MIN * 60000);
  return { date: k.toISOString().slice(0, 10), minutes: k.getUTCHours() * 60 + k.getUTCMinutes() };
}

/**
 * The R-03 booking window from /api/meta fixed_now: {today, last, nowMin, dates[]} — today … today + 14 days.
 * null without a clock.
 */
export function bookingWindow(fixedNow) {
  const now = kstOf(fixedNow);
  if (!now) return null;
  const last = addDays(now.date, L.horizon_days);
  const dates = [];
  for (let i = 0; i <= L.horizon_days; i += 1) dates.push(addDays(now.date, i));
  return { today: now.date, last, nowMin: now.minutes, dates };
}

/**
 * The page's clock from GET /api/meta. `clock: "live"` (the served app follows the wall clock, Asia/Seoul): the
 * instant moves on from the server's `now` — this browser's own clock is used while it agrees with the server within
 * two minutes, otherwise the server's offset is kept, so a wrong local clock does not matter. The offset is measured
 * against the moment the answer arrived (`meta._received_at`, stamped by main.js), never against the moment a view
 * asks: /api/meta is read once, and a clock built from it an hour later must still read an hour later. Anything else
 * (the fixed simulation clock, an offline recording — `fixed_now` only): that instant, standing still.
 * → {live, iso()} — iso(): the current instant (ISO 8601, minute precision when live), null without a clock.
 */
export function pageClock(meta, wall = () => Date.now()) {
  const iso = (meta && (meta.now || meta.fixed_now)) || null;
  const t = Date.parse(iso || '');
  if (!Number.isFinite(t)) return { live: false, iso: () => null };
  if (!meta || meta.clock !== 'live') return { live: false, iso: () => iso };
  const at = Number.isFinite(meta._received_at) ? meta._received_at : wall();
  const skew = t - at;
  const offset = Math.abs(skew) < 2 * 60000 ? 0 : skew;
  return { live: true, iso: () => new Date(Math.floor((wall() + offset) / 60000) * 60000).toISOString() };
}

/** True when the slot starting at `start` on `date` has already started at fixed_now (R-03). */
export function isPast(win, date, start) {
  if (!win) return false;
  if (date < win.today) return true;
  return date === win.today && toMin(start) < win.nowMin;
}

/** Minutes from fixed_now until `date start` (negative once started); null without a window. */
export function minutesUntil(win, date, start) {
  if (!win) return null;
  const days = Math.round((Date.parse(`${date}T00:00:00Z`) - Date.parse(`${win.today}T00:00:00Z`)) / 86400000);
  return days * 1440 + toMin(start) - win.nowMin;
}
