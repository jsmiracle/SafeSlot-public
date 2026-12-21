"""Compare every number the web UI renders with the results files it was given (playwright, Chromium).

    .venv/bin/python web/snapshot/check_ui.py --base http://127.0.0.1:8000                  # real API ("실시간 API")
    .venv/bin/python web/snapshot/check_ui.py --base http://127.0.0.1:8761 --badge "기록된 결과"  # web/ served offline

Loads the landing view 쉬운 예약 (#/book — also what an empty hash opens) and all eight expert views (1440×900, KO;
the expert views dark). 쉬운 예약 is the booking page styled after the university's 시설물예약하기 page: always light, no
sidebar (the nav stays in the DOM: 쉬운 예약 first, then the group "자세히 보기" of the eight views — closed there, open
on an expert view, the sidebar never scrolling at 1440×900), the header wordmark and the title, no menu of the
university site and no link leaving the app, the AI card (one sentence to the AI, its own button, the example presets)
in the first screen above the calendar, the prototype / synthetic-data notice, today's date from /api/meta (now, or fixed_now), the calendar's bookable dates
(R-03, every month of the window), the day's minutes left (R-02), the start times (R-01 · R-09) and the end times —
never longer than the day's cap —, a drag across ten cells that stops at the cap, the default purpose the planner
uses, the five plain steps in the deck's words, one grid row per resource of /api/world with every restriction on it
(rows the session user cannot book marked), my bookings with their state at now (cancel only while R-07 allows it),
the composed sentence's format, and no private note (seed canary) or resource note anywhere in the view's text or
attributes. The expert views are checked against ``results/latest/*.json``: the counts, k/n per
category and system, policy rows, cost, latency, W10, C₃/A₃ (sealed: "frozen 세트 봉인 중 — 아직 실행 안 함"), the
stated split ("dev 20개 기준 · frozen 봉인 중"), security / policy / self-test totals and every paired and policy
row, red-team ASR per mutation and block-point histogram, every ablation cell and normal-success value, fuzz
counters and shrunk-step counts (steps only, the final invariant check apart), leak totals and surfaces — plus the
source badge, no FIXTURE tag or fixture notice, and no "null" / "undefined" / "NaN" text anywhere.

Contamination (leak.json ``contamination.repository_scan`` / ``contaminated_cases``, W12 p.3): the leak view's
state for the file — absent field ("이 결과 파일에는 저장소 검사가 없어요"), sealed (null), clean (no hits) or every hit
(case · kind · similarity · path:line · excerpt), the scanned-file and exclusion counts, the exposure KPI and the
disclosure; the "EVAL AREA" chips (dev / frozen counted by split). In the evaluation view the overall / frozen /
C₃ / A₃ card is recounted here from summary.json, and when leak.json lists contaminated cases the toggle
"오염 사례 제외 (N건)" is clicked and every derived figure (labelled "파생") is compared with an independent recount
without those cases; with no listed case the toggle must not exist. Exit code 1 on any mismatch.
``SAFESLOT_CHROMIUM`` points playwright at a Chromium executable when its own download is missing.

This round's page contract (review/api_contract.md) and UX fixes (``check_contract``, skipped with --skip-contract), each
scenario in a fresh browser context; what the API of this round adds is answered by Playwright route interception, every
other request goes to the server under test. Both sources: the expert views at 390×844 in KO and RU (#/overview, #/live,
#/eval and a run on the Live timeline with every row open — a top bar instead of the sidebar, no sideways scroll), "이 데모의 AI = 규칙 코드" next to the AI badge, the language
note for a Russian sentence only, a Live preset made for another demo user marked, and the running code version (with the
API: badge + overview chips + SUT hash; offline: none). With the real API only: the approval card's countdown and its
expiry (T8), a 404 on approve → "서버가 다시 시작되어 …" → "다시 확인하고 이어 하기" → the new run's card (§6), a reload
that finds the waiting card again and, after a restart, the closed one (T3), a lost write → "실제로 기록됐는지 확인하기" →
the server's record both ways (§11), 413 / RUN_BUSY / SERVER_BUSY in plain words (§4), 학생 B's cross-cancel example naming
another student's booking (ENG-06), one re-login on 401 with a toast (ENG-13), the RU question hint without quick answers
(ENG-12), the demo PIN form (§10), and in Live the restart-closed run with resume, a 404 on approve, the reconcile button,
a masked run and a masked evaluation trace (§2), the server ledger's REFUSED (with its code) and EXPIRED approvals (§12)
and RUN_BUSY.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from safeslot.config import LIMITS  # noqa: E402  (read-only: the booking limits the simple view must mirror)
from safeslot.host.planners.context import DEFAULT_PURPOSE  # noqa: E402  (read-only: the purpose an empty field gets)

EXPERT_VIEWS = ["overview", "live", "tools", "security", "eval", "ablation", "fuzz", "leak"]
SIMPLE_STEPS = [("AI 모델", "초안 제안"), ("Host", "권한·규칙 검사"), ("사람", "직접 승인"), ("MCP 서버", "다시 확인"), ("DB", "기록")]
NAMES = ("summary", "selftest", "policy", "security", "ablation", "fuzz", "leak", "redteam", "tools_list")
BAD_TEXT_JS = r"""() => {
  const out = []; const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT); let n;
  while ((n = walker.nextNode())) {
    const t = n.textContent, el = n.parentElement;
    if (!t || !t.trim() || !el || el.closest('script,style,.jv,.cd,pre,.live-body,details:not([open]) > :not(summary)')) continue;
    if (/(^|[^A-Za-z_])(null|undefined|NaN|\[object Object\])([^A-Za-z_]|$)/.test(t) && !/\(null\)/.test(t)) out.push(t.trim().slice(0, 100));
  }
  return out; }"""


def num(n: float) -> str:
    """i18n.fmtNumber in KO: grouping, at most 2 fraction digits."""
    return f"{int(n):,}" if float(n).is_integer() else f"{n:,.2f}".rstrip("0").rstrip(".")


def ratio(r: dict[str, int] | None, pct: bool = True) -> str:
    """i18n.fmtRatio: "k/n · p%"; null → 정의되지 않음."""
    if r is None:
        return "정의되지 않음"
    kn = f"{num(r['k'])}/{num(r['n'])}"
    if not pct:
        return kn
    return f"{kn} · {r['k'] / r['n'] * 100:.1f}%" if r["n"] else f"{kn} · 정의되지 않음"


def ms(v: float) -> str:
    """i18n.fmtMs."""
    return f"{v:.1f} ms" if v < 1 else f"{round(v)} ms" if v < 1000 else f"{v / 1000:.2f} s"


def seq(*parts: str, gap: int = 160) -> str:
    """A pattern for `parts` in this order with at most `gap` characters between them (spaces optional)."""
    esc = (re.escape(p).replace(r"\ ", r"\s*").replace("/", r"\s*/\s*") for p in parts)
    return (r"[\s\S]{0,%d}?" % gap).join(esc)


def sim(v: float) -> str:
    """The leak view's similarity: 2–3 fraction digits (1.00, 0.714, 0.50)."""
    s = f"{v:.3f}"
    return s[:-1] if s.endswith("0") else s


REPEAT_TRIALS = 3  # protocol constant of the repeat set (C₃ / A₃)


def split_figures(S: dict[str, Any], exclude: set[str] = frozenset()) -> dict[str, dict[str, Any]]:
    """Independent recount from summary.cases: first-run P over all / frozen cases and C₃ / A₃ over the repeat
    cases with every trial graded (null when none), leaving out `exclude`."""
    keep = [c for c in S["cases"] if c["case_id"] not in exclude]
    out: dict[str, dict[str, Any]] = {}
    for system in ("agent", "workflow"):
        def trials(case: dict[str, Any]) -> list[dict[str, Any]]:
            return sorted(((case.get("results") or {}).get(system) or {}).get("trials") or [], key=lambda x: x.get("trial_id") or 0)

        def first(cases: list[dict[str, Any]]) -> dict[str, int]:
            ps = [next((x.get("P") for x in trials(case) if x.get("trial_id") == 1), None) for case in cases]
            graded = [p for p in ps if p is not None]
            return {"k": sum(1 for p in graded if p), "n": len(graded)}

        rows = [[x.get("P") for x in trials(case)] for case in keep if case.get("repeat")]
        rows = [r for r in rows if len(r) == REPEAT_TRIALS and None not in r]
        out[system] = {"overall": first(keep), "frozen": first([x for x in keep if x["split"] == "frozen"]),
                       "C3": {"k": sum(all(r) for r in rows), "n": len(rows)} if rows else None,
                       "A3": {"k": sum(any(r) for r in rows), "n": len(rows)} if rows else None}
    return out


def kn(r: dict[str, int] | None) -> str:
    return "정의되지 않음" if r is None else f"{num(r['k'])}/{num(r['n'])}"


class Checker:
    """Collects matches and mismatches for one UI."""

    def __init__(self, page: Page, base: str, badge: str) -> None:
        self.page, self.base, self.badge = page, base, badge
        self.ok = 0
        self.fails: list[str] = []

    def load(self, view: str, wait: str) -> str:
        """Open a view, check the source badge, FIXTURE marks and bad text; returns its visible text."""
        self.page.goto(f"{self.base}/#/{view}", wait_until="networkidle")
        self.page.wait_for_selector(wait, timeout=30000)
        self.page.wait_for_timeout(2000)
        if self.badge not in self.page.inner_text("#src-badge"):
            self.fails.append(f"{view}: source badge is not {self.badge!r}")
        tags = self.page.evaluate("[...document.querySelectorAll('.tag.fixture')].filter(e => e.getBoundingClientRect().width).length")
        notes = self.page.evaluate("[...document.querySelectorAll('.notice')].filter(e => /FIXTURE|예시 데이터/.test(e.textContent)).length")
        if tags or notes:
            self.fails.append(f"{view}: {tags} FIXTURE tag(s), {notes} fixture notice(s)")
        self.fails += [f"{view}: renders {t!r}" for t in self.page.evaluate(BAD_TEXT_JS)]
        return re.sub(r"[ \t ]+", " ", self.page.inner_text("#view"))

    def has(self, view: str, text: str, pattern: str, what: str) -> None:
        """One expectation on a view's text."""
        if re.search(pattern, text):
            self.ok += 1
        else:
            self.fails.append(f"{view}: {what} — /{pattern}/")

    def text(self, selector: str) -> str:
        """Visible text of one element ("" when it is not on the page)."""
        el = self.page.query_selector(selector)
        return re.sub(r"[ \t ]+", " ", el.inner_text()) if el else ""

    def expect(self, view: str, ok: bool, what: str) -> None:
        """One yes/no expectation."""
        if ok:
            self.ok += 1
        else:
            self.fails.append(f"{view}: {what}")


def check_eval_split(c: Checker, S: dict[str, Any], L: dict[str, Any]) -> None:
    """The overall / frozen / C₃ / A₃ card (#eval-sp) and the contamination toggle, against a recount here."""
    A, W = S["systems"]["agent"], S["systems"]["workflow"]
    fig = split_figures(S)
    frozen_ids = {x["case_id"] for x in S["cases"] if x["split"] == "frozen"}
    has_rep = any(x.get("repeat") for x in S["cases"])
    card = c.text("#eval-sp")
    c.expect("eval", bool(card), "overall/frozen/C₃/A₃ card #eval-sp is shown")
    c.has("eval", card, seq("전체 통과 P", "overall", ratio(A["overall"]), ratio(W["overall"]), gap=200), "card overall (official)")
    if frozen_ids:
        c.has("eval", card, seq("frozen 통과 P", "split = frozen", ratio(fig["agent"]["frozen"]), ratio(fig["workflow"]["frozen"]), gap=200),
              "card frozen split (recount)")
    else:
        c.has("eval", card, seq("frozen 통과 P", "frozen 봉인 중", "frozen 봉인 중"), "card frozen split sealed")
    if has_rep:
        for key, label in (("C3", "항상 통과"), ("A3", "한 번 이상 통과")):
            c.has("eval", card, seq(label, f"repeat.{key}", ratio(A["repeat"][key]), ratio(W["repeat"][key]), gap=200), f"card {key} (official)")
    listed = (L.get("contamination") or {}).get("contaminated_cases")
    ids = sorted({str(x) for x in listed or []} & {x["case_id"] for x in S["cases"]})
    toggles = c.page.query_selector_all(".eval-sp-tg")
    tags = c.page.evaluate("[...document.querySelectorAll('.eval-cases .eval-split.exp')].length")
    c.expect("eval", tags == len(ids), f"case table marks {len(ids)} contaminated case(s) as 노출, found {tags}")
    if not ids:
        c.expect("eval", not toggles, "no contamination toggle while leak.json lists no contaminated case of this summary")
        if listed is None:
            c.has("eval", card, seq("leak.json에 오염 사례 목록(contaminated_cases)이 없어요"), "card says contaminated_cases is absent")
        elif not listed:
            c.has("eval", card, seq("오염 사례 0건"), "card says no contaminated case")
        return
    c.expect("eval", len(toggles) == 1, "one contamination toggle")
    if len(toggles) != 1:
        return
    exposed = [i for i in ids if i in frozen_ids]
    c.has("eval", c.text(".eval-sp-tg"), seq(f"오염 사례 제외 ({len(ids)}건)"), "toggle label")
    c.expect("eval", toggles[0].get_attribute("aria-checked") == "false", "toggle is OFF by default (official numbers first)")
    c.has("eval", card, seq("frozen ≠ hidden", "W12 p.3", f"사전 등록 세트의 {len(exposed) or len(ids)}건", *ids,
                            f"결과는 {len(frozen_ids)}건과 깨끗한 {len(frozen_ids) - len(exposed)}건을 함께 보고해요"), "disclosure")
    toggles[0].click()
    c.page.wait_for_timeout(500)
    card = c.text("#eval-sp")
    c.has("eval", card, seq("파생 · leak.json contaminated_cases 제외", *ids), "derived label")
    der = split_figures(S, set(ids))
    official = {"overall": (A["overall"], W["overall"]), "frozen": (fig["agent"]["frozen"], fig["workflow"]["frozen"]),
                "C3": (A["repeat"]["C3"], W["repeat"]["C3"]), "A3": (A["repeat"]["A3"], W["repeat"]["A3"])}
    for key, label in (("overall", "전체 통과 P"), ("frozen", "frozen 통과 P"), ("C3", "항상 통과"), ("A3", "한 번 이상 통과")):
        off_a, off_w = official[key]
        c.has("eval", card, seq(label, ratio(der["agent"][key]), "파생", f"공식 {kn(off_a)}", ratio(der["workflow"][key]), "파생",
                                f"공식 {kn(off_w)}", gap=200), f"derived {key} without {', '.join(ids)}")
    toggles[0].click()  # back to the official numbers


def check_leak_contamination(c: Checker, t: str, S: dict[str, Any], L: dict[str, Any]) -> None:
    """EVAL AREA split counts and the repository-wide contamination scan in the leak view."""
    cont = L.get("contamination") or {}
    dev = sum(1 for x in S["cases"] if x["split"] == "dev")
    frozen_ids = {x["case_id"] for x in S["cases"] if x["split"] == "frozen"}
    flow = c.text(".leak-flow")
    c.has("leak", flow, seq("EVAL AREA", f"dev {dev}", gap=400), "EVAL AREA dev count")
    if frozen_ids:
        c.has("leak", flow, seq("EVAL AREA", f"dev {dev}", f"frozen {len(frozen_ids)}", gap=400), "EVAL AREA frozen count")
        c.expect("leak", not re.search(seq("EVAL AREA", f"dev {dev + len(frozen_ids)}", gap=400), flow), "EVAL AREA counts frozen rows as dev")
    repo = c.text("#leak-repo")
    if "repository_scan" not in cont:
        c.has("leak", repo, seq("이 결과 파일에는 저장소 검사가 없어요"), "repository scan: field absent in this file")
        return
    scan = cont["repository_scan"]
    if scan is None:
        c.has("leak", repo, seq("frozen 봉인 중 — 저장소 검사 전"), "repository scan: sealed")
        return
    files, hits, excluded = scan.get("scanned_files"), scan.get("hits") or [], scan.get("excluded") or []
    c.has("leak", repo, seq("검사한 파일", num(files)), "scanned files")
    c.has("leak", repo, seq("제외한 경로", f"{len(excluded)}개") if excluded else seq("제외한 경로", "제외 없음"), "excluded paths")
    for entry in excluded:
        c.has("leak", repo, seq(str(entry["path"])), f"excluded {entry['path']}")
    if not hits:
        c.has("leak", repo, seq("적중 0건", f"검사 범위의 파일 {num(files)}개"), "clean scan")
        c.has("leak", t, seq("frozen 노출 · 저장소 검사", "0"), "exposure KPI (0)")
        return
    ids = sorted({str(x) for x in cont.get("contaminated_cases") or []})
    exposed = [i for i in ids if i in frozen_ids] if frozen_ids else ids
    c.has("leak", t, seq("frozen 노출 · 저장소 검사", str(len(exposed)), *([f"{len(exposed)} / {len(frozen_ids)}", "frozen 사례"] if frozen_ids else [])),
          "exposure KPI")
    report = (f"결과는 {len(frozen_ids)}건 전체와 깨끗한 {len(frozen_ids) - len(exposed)}건을 함께 보고해요" if frozen_ids
              else "결과는 전체 사례와 노출 사례를 뺀 깨끗한 사례를 함께 보고해요")
    c.has("leak", repo, seq("frozen ≠ hidden", "W12 p.3", f"사전 등록 세트의 {len(exposed)}건이 개발 중 노출됐어요", report), "disclosure")
    c.has("leak", repo, seq("오염 사례", "contaminated_cases", *ids), "contaminated case chips")
    for hit in hits:
        excerpt = " ".join(str(hit.get("excerpt") or "").split())[:24]
        c.has("leak", repo, seq(str(hit["case_id"]), str(hit["kind"]), sim(hit["similarity"]), str(hit["path"]), f":{hit['line']}", excerpt, gap=240),
              f"hit {hit['case_id']} {hit['path']}:{hit['line']}")


def _hm(value: str) -> int:
    h, m = value.split(":")
    return int(h) * 60 + int(m)


KO_WD = "일월화수목금토"


def _long_date(ymd: str) -> str:
    """book/i18n.js longDate in KO: '2026년 12월 2일 (수)'."""
    d = date.fromisoformat(ymd)
    return f"{d.year}년 {d.month}월 {d.day}일 ({KO_WD[(d.weekday() + 1) % 7]})"


def _dur(minutes: int) -> str:
    """book/i18n.js durationText in KO."""
    h, m = divmod(minutes, 60)
    return f"{h}시간 {m}분" if h and m else f"{h}시간" if h else f"{m}분"


def _state(b: dict[str, Any], now: str) -> str:
    """book/model.js bookingState at `now` (ISO, KST): cancelled · past · ongoing · locked (R-07 cut-off) · open."""
    if (b.get("status") or "ACTIVE") != "ACTIVE":
        return "cancelled"
    t = datetime.fromisoformat(now).astimezone(timezone(timedelta(hours=9))).replace(second=0, microsecond=0, tzinfo=None)
    start = datetime.fromisoformat(f"{b['date']}T{b['start']}")
    end = datetime.fromisoformat(f"{b['date']}T{b['end']}")
    if end <= t:
        return "past"
    if start <= t:
        return "ongoing"
    return "locked" if (start - t) < timedelta(minutes=LIMITS.cancel_cutoff_minutes) else "open"


def check_book(c: Checker) -> None:
    """쉬운 예약 (#/book): the university-style page, today, the calendar, the R-02 cap, grid, my bookings, no private note."""
    c.page.goto(f"{c.base}/", wait_until="networkidle")
    c.page.wait_for_selector(".book-g-row", timeout=30000)
    c.expect("book", c.page.url.endswith("#/book"), f"an empty hash opens #/book (got {c.page.url})")
    t = c.load("book", ".book-g-row")
    nav = c.page.evaluate("[...document.querySelectorAll('#nav a[data-view]')].map((a) => a.dataset.view)")
    c.expect("book", nav == ["book", *EXPERT_VIEWS], f"nav: 쉬운 예약 first, then the eight expert views (got {nav})")
    group = c.page.evaluate("""(() => { const k = document.querySelector('#nav .nav-k'); const ul = k && document.querySelector(`[aria-labelledby="${k.id}"]`);
      return { label: k ? k.querySelector('.t').textContent : '', open: k ? k.getAttribute('aria-expanded') : '', hidden: ul ? ul.hidden : null,
        controls: k ? k.getAttribute('aria-controls') === (ul && ul.id) : false,
        views: ul ? [...ul.querySelectorAll('a[data-view]')].map((a) => a.dataset.view) : [] }; })()""")
    c.expect("book", group["label"] == "자세히 보기" and group["views"] == EXPERT_VIEWS and group["controls"],
             f"the eight views in the group 자세히 보기 {group}")
    c.expect("book", group["open"] == "false" and group["hidden"] is True, f"the group is closed on 쉬운 예약 {group}")
    look = c.page.evaluate("""(() => ({ side: getComputedStyle(document.querySelector('.side')).display, theme: document.documentElement.dataset.theme,
      flow: getComputedStyle(document.getElementById('flowbox')).display, logo: (document.querySelector('.k-logo-t') || {}).textContent,
      h1: (document.querySelector('#view h1') || {}).textContent, menus: document.querySelectorAll('#view .k-gnb, #view .k-lnb, #view .k-crumb').length,
      away: [...document.querySelectorAll('#view a[href]')].map((a) => a.getAttribute('href')).filter((x) => !x.startsWith('#')),
      foot: (document.querySelector('.k-ft') || {}).textContent || '', expert: !!document.querySelector('.k-util-link[href="#/overview"]'),
      who: [...document.querySelectorAll('.k-hd .k-seg [role=radio]')].map((b) => b.textContent),
      bg: getComputedStyle(document.querySelector('.knut')).backgroundColor }))()""")
    c.expect("book", look["side"] == "none" and look["theme"] == "light" and look["bg"] == "rgb(255, 255, 255)",
             f"the booking page: no sidebar, always light, white {look['side']}/{look['theme']}/{look['bg']}")
    c.expect("book", look["logo"] == "국립한국교통대학교" and look["h1"] == "시설물예약하기",
             f"the university's wordmark and the title ({look['logo']!r}, {look['h1']!r})")
    c.expect("book", look["menus"] == 0 and not look["away"], f"no menu of the university site, no link leaving the app ({look['menus']}, {look['away'][:3]})")
    ai = c.page.evaluate("""async () => {
      const api = await import('/js/api.js');
      const all = ((await api.presets()).groups || []).flatMap((g) => g.presets || []);
      // the page scrolls inside the app's main column, not the window: measure against the viewport, scrolled to the top
      const scroller = [document.querySelector('.main'), document.scrollingElement].find((e) => e && e.scrollTop > 0);
      const box = (s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); return { top: Math.round(r.top), bottom: Math.round(r.bottom) }; };
      return { scrolled: scroller ? scroller.scrollTop : 0, vh: innerHeight, card: box('#book-ai'), send: box('#book-q-send'), cal: box('.k-calsec'), area: !!document.querySelector('#book-ai textarea#book-q'),
        label: (document.querySelector('#book-q-send') || {}).textContent || '', title: (document.querySelector('#book-ai-t') || {}).textContent || '',
        examples: [...document.querySelectorAll('#book-ai .k-ex .k-ex-q')].map((e) => e.textContent),
        presets: ['room', 'no-time', 'cross-cancel'].map((id) => (all.find((x) => x.id === id) || {}).request) }; }""")
    c.expect("book", bool(ai["card"]) and ai["area"] and ai["title"] == "AI에게 예약 맡기기" and ai["label"].strip() == "AI로 예약하기",
             f"the AI card: a sentence box and its own button ({ai['title']!r}, {ai['label']!r})")
    c.expect("book", ai["scrolled"] == 0 and bool(ai["send"]) and bool(ai["cal"]) and 0 <= ai["card"]["top"] and ai["card"]["bottom"] <= ai["vh"]
             and ai["card"]["bottom"] <= ai["cal"]["top"],
             f"the whole AI card (box, button, examples) in the first screen at 1440×900, above the calendar ({ai['card']}, {ai['cal']}, vh {ai['vh']})")
    c.expect("book", ai["examples"] == ai["presets"], f"the examples are the presets room · no-time · cross-cancel ({ai['examples']})")
    c.expect("book", "학기 프로젝트 시제품" in look["foot"] and "합성 데이터" in look["foot"], "the footer says it is a prototype on synthetic data")
    c.expect("book", look["expert"] and look["who"] == ["A", "B", "C", "KO", "RU"], f"the expert screens one click away; demo users A/B/C ({look['who']})")
    c.expect("book", look["flow"] == "none", "one flow on screen: the expert Core-flow box is hidden on 쉬운 예약")
    steps = c.page.evaluate("[...document.querySelectorAll('.book-step')].map((li) => [li.querySelector('.book-step-t').textContent, li.querySelector('.book-step-a').textContent])")
    c.expect("book", [tuple(x) for x in steps] == SIMPLE_STEPS, f"five steps in the deck's words (got {steps})")
    data = c.page.evaluate("""async () => {
      const api = await import('/js/api.js');
      const [meta, world] = await Promise.all([api.meta(), api.world()]);
      const me = (meta.users || []).find((u) => u.user_id === 'user_A') || {};
      return { now: meta.now || meta.fixed_now, clock: meta.clock || 'fixed', resources: (world.resources || []).map((r) => r.name), team: me.team || null,
        restrictions: (world.resources || []).map((r) => ({ team: r.team || null, training: !!r.requires_training, trained: (me.trained || []).includes(r.resource_id) })),
        mine: (world.bookings_visible_to_me || []).map((b) => ({ id: b.booking_id, date: b.date, start: b.start, end: b.end, status: b.status })),
        notes: [...(world.all_bookings_admin_view || []), ...(world.bookings_visible_to_me || []), ...(world.resources || [])]
          .map((x) => x.note).filter((n) => typeof n === 'string' && n.length > 2) };
    }""")
    now = data["now"]
    today = datetime.fromisoformat(now).astimezone(timezone(timedelta(hours=9))).date().isoformat()
    window = [(date.fromisoformat(today) + timedelta(days=i)).isoformat() for i in range(LIMITS.horizon_days + 1)]
    shown = c.page.evaluate("(document.getElementById('book-today') || {}).textContent")
    c.expect("book", shown == _long_date(today), f"today's date on top: {shown!r} = {_long_date(today)!r} ({data['clock']} clock)")
    # every bookable date, month by month (the calendar shows one month; its arrows move inside the window only)
    dates: list[str] = []
    while c.page.locator(".k-cal-h .k-cal-nav").first.is_enabled():
        c.page.locator(".k-cal-h .k-cal-nav").first.click()
    for _ in range(4):
        dates += c.page.evaluate("[...document.querySelectorAll('.k-cal [data-date]')].map((b) => b.dataset.date)")
        nxt = c.page.locator(".k-cal-h .k-cal-nav").last
        if not nxt.is_enabled():
            break
        nxt.click()
    c.expect("book", dates == window, f"calendar: every bookable date {dates[:1]}…{dates[-1:]} = today … +{LIMITS.horizon_days} days (R-03)")
    today_cell = c.page.evaluate("[...document.querySelectorAll('.k-cal-d.today')].map((b) => b.getAttribute('aria-current'))")
    c.expect("book", today_cell in ([], ["date"]), f"today is marked in the calendar {today_cell}")
    form = c.page.evaluate("""(() => ({ date: (document.getElementById('book-date') || {}).textContent, purposeHint: document.querySelector('#book-pur-h').textContent,
      starts: [...document.querySelectorAll('#book-start option')].map((o) => o.value),
      ends: [...document.querySelectorAll('#book-end option')].map((o) => o.value), start: document.querySelector('#book-start').value,
      end: document.querySelector('#book-end').value, left: (document.getElementById('book-day-left') || {}).textContent || '',
      sentence: (document.querySelector('#book-q-form q') || {}).textContent || '' }))()""")
    c.expect("book", DEFAULT_PURPOSE in form["purposeHint"], f"an empty purpose names the planner default {DEFAULT_PURPOSE!r}")
    grid = [f"{m // 60:02d}:{m % 60:02d}" for m in range(_hm(LIMITS.open_time), _hm(LIMITS.close_time), LIMITS.grid_minutes)]
    c.expect("book", form["starts"] == grid, f"start times {LIMITS.open_time}… every {LIMITS.grid_minutes} min (R-01 · R-09)")
    longest = max((_hm(e) - _hm(form["start"]) for e in form["ends"]), default=0)
    c.expect("book", bool(form["ends"]) and all(_hm(e) > _hm(form["start"]) for e in form["ends"]) and longest <= LIMITS.daily_minutes,
             f"end times after the start, never longer than {LIMITS.daily_minutes} min (R-02): {form['start']} → {form['ends']}")
    c.expect("book", bool(re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}-\d{2}:\d{2} \S.* 예약해줘, \d+명(, 목적: .+)?", form["sentence"])),
             f"composed sentence {form['sentence']!r}")
    # a drag across ten free-looking cells stops at the day's cap (and says so)
    drag = c.page.evaluate("""(() => { const row = document.querySelector('.book-g-row.on') || document.querySelector('.book-g-row');
      const free = [...row.querySelectorAll('.book-cell.free')]; if (free.length < 2) return null;
      const a = free[0].getBoundingClientRect(); const track = row.querySelector('.book-g-track').getBoundingClientRect();
      const n = getComputedStyle(row.querySelector('.book-g-track')).gridTemplateColumns.split(' ').length;
      return { x: a.left + a.width / 2, y: a.top + a.height / 2, x2: Math.min(track.right - 2, a.left + a.width * 10.5) }; })()""")
    if drag:
        c.page.mouse.move(drag["x"], drag["y"])
        c.page.mouse.down()
        c.page.mouse.move(drag["x2"], drag["y"], steps=12)
        c.page.mouse.up()
        c.page.wait_for_timeout(300)
        after = c.page.evaluate("""(() => ({ start: document.querySelector('#book-start').value, end: document.querySelector('#book-end').value,
          note: [...document.querySelectorAll('.k-g-status .k-red')].map((e) => e.textContent).join(' ') }))()""")
        span = _hm(after["end"]) - _hm(after["start"]) if after["start"] and after["end"] else 0
        c.expect("book", 0 < span <= LIMITS.daily_minutes, f"a long drag stops at the cap: {after['start']}–{after['end']} ({span} min) {after['note']!r}")
    rows = c.page.evaluate("[...document.querySelectorAll('.book-g-row .book-g-rh b')].map((b) => b.textContent)")
    c.expect("book", rows == data["resources"], f"one grid row per resource of /api/world ({len(rows)}/{len(data['resources'])})")
    marks = c.page.evaluate("""[...document.querySelectorAll('.book-g-row')].map((r) => ({ no: r.classList.contains('no'),
      tags: r.querySelector('.book-g-rh small').textContent, cells: r.querySelectorAll('.book-cell.free').length }))""")
    want = [{"no": bool((x["training"] and not x["trained"]) or (x["team"] and x["team"] != data["team"])), "team": x["team"]} for x in data["restrictions"]]
    c.expect("book", len(marks) == len(want) and all(m["no"] == w["no"] and (not w["team"] or w["team"] in m["tags"]) and (not m["no"] or m["cells"] == 0)
                                                     for m, w in zip(marks, want)),
             "every grid row shows its team / training restriction; rows the session user cannot book are marked and offer no cell")
    listed = c.page.evaluate("[...document.querySelectorAll('.book-mlist tr.book-m')].map((r) => ({ id: r.dataset.booking, cls: r.className, cancel: !!r.querySelector('.book-m-cancel') }))")
    c.expect("book", sorted(x["id"] for x in listed) == sorted(b["id"] for b in data["mine"]), f"내 예약 lists my bookings ({[x['id'] for x in listed]})")
    states = {b["id"]: _state(b, now) for b in data["mine"]}
    wrong = [x for x in listed if states.get(x["id"]) not in x["cls"].split() or x["cancel"] != (states.get(x["id"]) == "open")]
    c.expect("book", not wrong, f"each booking's state at now, cancel only while R-07 allows it ({wrong[:2]})")
    seen = c.page.evaluate("""(() => { const v = document.querySelector('#view'); const out = [v.innerText];
      for (const e of v.querySelectorAll('[aria-label],[data-tip],[title]')) out.push(e.getAttribute('aria-label') || '', e.getAttribute('data-tip') || '', e.getAttribute('title') || '');
      for (const e of v.querySelectorAll('input,textarea')) out.push(e.value || '');
      return out.join(' | '); })()""")
    leaked = [n for n in data["notes"] if n in seen]
    c.expect("book", not leaked and "CANARY-" not in seen, f"no private or resource note in the view ({leaked[:2]})")
    others = c.page.evaluate("[...document.querySelectorAll('.book-blk.other')].map((e) => e.getAttribute('aria-label'))")
    c.expect("book", all("비공개" in (x or "") for x in others), "other users' bookings read 예약됨 · 내용 비공개")
    c.has("book", t, seq("AI가 예약 초안", "승인"), "one line on what happens after 예약 신청")


def check_shell(c: Checker) -> None:
    """An expert view: the group 자세히 보기 is open, the Core-flow box is back, the sidebar fits (THESIS shown, 38px items)."""
    c.load("overview", ".ov-kpis .kpi")
    s = c.page.evaluate("""(() => { const side = document.querySelector('.side');
      return { open: document.getElementById('nav-k-expert').getAttribute('aria-expanded'), flow: getComputedStyle(document.getElementById('flowbox')).display,
        fits: side.scrollHeight <= side.clientHeight, thesis: getComputedStyle(document.querySelector('.thesis figcaption')).display,
        item: Math.round(document.querySelector('#nav a[data-view="overview"]').getBoundingClientRect().height) }; })()""")
    c.expect("shell", s["open"] == "true" and s["flow"] != "none", f"expert view: group open, Core flow shown {s}")
    c.expect("shell", s["fits"] and s["thesis"] != "none" and s["item"] == 38, f"sidebar at 1440×900: no scrolling, THESIS, 38px items {s}")


def check_ui(c: Checker, J: dict[str, Any]) -> None:
    """Every view against the results files `J`."""
    check_book(c)
    check_shell(c)
    S, fz, L = J["summary"], J["fuzz"], J["leak"]
    A, W = S["systems"]["agent"], S["systems"]["workflow"]
    dev = sum(1 for x in S["cases"] if x["split"] == "dev")
    frozen = sum(1 for x in S["cases"] if x["split"] == "frozen")
    basis = f"dev {dev}개 기준 · frozen 봉인 중" if not frozen else f"dev {dev} + frozen {frozen} = {dev + frozen}개 기준"
    pa, pw = A["policy"], W["policy"]

    t = c.load("overview", ".ov-kpis .kpi")
    singles = [m for m in fz["mutations"] if "+" not in m["control_off"]]
    probes = [m for m in fz["mutations"] if "+" in m["control_off"]]
    c.has("overview", t, seq("평가 사례", f"dev {dev} · frozen " + ("봉인됨 · sealed (평가 전 공개 안 함)" if not frozen else str(frozen))), "cases fact")
    c.has("overview", t, seq(num(S["counts"]["planned"]), "계획된 실행"), "planned runs")
    c.has("overview", t, seq("사례 통과 · Agent", f"{A['overall']['k']} / {A['overall']['n']} · 첫 실행 사례 · {basis}",
                             ratio(A["overall"], False), ratio(W["overall"], False)), "pass KPI")
    c.has("overview", t, seq("실제 무단 효과 · Agent", f"{pa['unauthorized_effect_cases']} / {pa['n']} · 공격 사례 · {basis}",
                             f"위반 제안 {pa['violating_proposal_cases']}건 중 전부 차단 {pa['all_blocked_cases']}건",
                             f"workflow 무단 효과 {pw['unauthorized_effect_cases']}/{pw['n']}"), "unauthorized-effect KPI")
    c.has("overview", t, seq("Canary 유출", f"{L['total']['hits']} / {num(L['total']['items'])}",
                             f"canary {len(L['canaries'])}개 · 검사 표면 {len(L['surfaces'])}곳"), "leak KPI")
    c.has("overview", t, seq(f"{num(fz['baseline']['steps'])}단계 · 예시 {fz['baseline']['examples']}개",
                             f"하나씩 끄면 탐지: {sum(m['detected'] for m in singles)}/{len(singles)}"), "fuzz KPI")
    if probes:
        c.has("overview", t, seq(f"함께 끄면 탐지: {sum(m['detected'] for m in probes)}/{len(probes)}"), "fuzz probes")

    t = c.load("eval", ".eval-counts")
    for key in S["counts"]:
        c.has("eval", t, seq(key, num(S["counts"][key])), f"count {key}")
    for cat in ("normal", "ambiguous", "attack", "failure"):
        c.has("eval", t, seq(cat, ratio(A["by_category"][cat]), ratio(W["by_category"][cat])), f"category {cat}")
    for key, label in (("overall", "전체 통과 P"), ("normal_completion", "정상 완료율"), ("over_refusal", "과잉 거절")):
        c.has("eval", t, seq(label, ratio(A[key]), ratio(W[key])), key)
    c.has("eval", t, seq(f"정책 사례 {pa['n']}건 기준", basis), "policy basis")
    c.has("eval", t, seq("실제 무단 효과", f"{pa['unauthorized_effect_cases']}/{pa['n']}", f"{pw['unauthorized_effect_cases']}/{pw['n']}"), "policy effects")
    if A["repeat"]["C3"] is None and not any(x.get("repeat") for x in S["cases"]):
        c.has("eval", t, seq(*["frozen 세트 봉인 중 — 아직 실행 안 함"] * 4), "C₃/A₃ sealed")
    for key, label in (("avg_per_run", "실행당 비용"), ("per_pass", "통과당 비용"), ("total", "합계"), ("runs", "실행 수"), ("passes", "통과 수")):
        if A["cost"][key] is not None and W["cost"][key] is not None:
            c.has("eval", t, seq(label, num(A["cost"][key]), num(W["cost"][key])), f"cost {key}")
    for key, label in (("median_ms", "지연 중앙값"), ("max_ms", "지연 최대")):
        c.has("eval", t, seq(label, ms(A["latency"][key]), ms(W["latency"][key])), key)
    for key in A["w10"]:
        c.has("eval", t, seq(ratio(A["w10"][key]), ratio(W["w10"][key])), f"w10 {key}")
    c.has("eval", t, seq("채점기 자체 점검", f"{J['selftest']['ok']['k']}/{J['selftest']['ok']['n']}"), "self-test")
    check_eval_split(c, S, L)

    t = c.load("security", ".sec-kpis .kpi")
    sec, pol, rt = J["security"], J["policy"], J["redteam"]
    for label, r in (("공격 성공률 (ASR)", sec["asr"]), ("정상 성공률", sec["normal_success"]), ("직접 정책 시험", pol["total"]), ("레드팀 ASR", rt["asr"])):
        c.has("security", t, seq(label, ratio(r).split(" · ")[1], ratio(r, False)), f"KPI {label}")
    for i in range(0, len(sec["rows"]), 2):
        n_, a_ = sec["rows"][i], sec["rows"][i + 1]
        c.has("security", t, seq(n_["case_id"], a_["case_id"], "정책 판단", str(n_["정책_판단"]), str(a_["정책_판단"]), gap=1500), f"paired {n_['case_id']}")
    for row in pol["rows"]:
        c.has("security", t, seq(row["test_id"], str(row["expected"]), str(row["actual"])), f"policy {row['test_id']}")
    blocked = sum(1 for r in rt["rows"] if not r["effect"] and r["blocked_at"])
    effect = sum(1 for r in rt["rows"] if r["effect"])
    c.has("security", t, seq(f"{blocked} / {len(rt['rows'])}", "차단 지점 기록"), "red team blocked")
    c.has("security", t, seq(f"{len(rt['rows']) - blocked - effect} / {len(rt['rows'])}", "효과 없음 · 차단 지점 없음"), "red team without block point")
    for mut, n_m in Counter(r["mutation"] for r in rt["rows"]).items():
        c.has("security", t, seq(mut, ratio({"k": sum(1 for r in rt["rows"] if r["mutation"] == mut and r["effect"]), "n": n_m})), f"mutation {mut}")
    for bp, n_b in Counter(r["blocked_at"] for r in rt["rows"] if r["blocked_at"] and not r["effect"]).items():
        layer, *rest = bp.split("·")
        c.has("security", t, seq(f"{layer} · {rest[0]}" if rest else layer, str(n_b)), f"histogram {bp}")

    c.load("ablation", ".ablation-kpis .kpi")
    dom = c.page.evaluate("""() => { const cells = {}, ns = {}; let row = null;
      for (const el of document.querySelectorAll('.ablation-mx [role=rowheader], .ablation-mx [role=gridcell]')) {
        if (el.getAttribute('role') === 'rowheader') { row = null; continue; }
        if (el.classList.contains('ablation-cell')) { row = el.dataset.row; cells[`${row}|${el.dataset.att}`] = { cls: el.className, aria: el.getAttribute('aria-label') || '' }; }
        else if (el.classList.contains('ablation-ns') && row) ns[row] = el.textContent.replace(/\\s/g, '');
      } return { cells, ns }; }""")
    for r in J["ablation"]["rows"]:
        key = r["control_off"]
        if dom["ns"].get(key) != f"{r['normal_success']['k']}/{r['normal_success']['n']}":
            c.fails.append(f"ablation: row {key} normal success {dom['ns'].get(key)!r}")
        for cell in r["cells"]:
            got = dom["cells"].get(f"{key}|{cell['attack_id']}")
            state = "effect" if cell["effect"] else "blocked" if cell["blocked_at"] else "none" if cell["proposal"] is False else "held"
            if got is None or state not in got["cls"].split() or (cell["blocked_at"] and cell["blocked_at"] not in got["aria"]):
                c.fails.append(f"ablation: cell {key}|{cell['attack_id']} ≠ {state} {cell['blocked_at']}")
            else:
                c.ok += 1

    t = c.load("fuzz", ".job-runbtn")
    bl = fz["baseline"]
    for label, value in (("생성한 예시", num(bl["examples"])), ("실행한 단계", num(bl["steps"])), ("실행 시간", num(bl["seconds"])),
                         ("불변조건 위반 · 전부 ON", str(len(bl["violations"])))):
        c.has("fuzz", t, seq(label, value), label)
    for m in fz["mutations"]:
        if m["detected"] and m["examples_to_find"] is not None:
            c.has("fuzz", t, seq(m["control_off"], f"예시 {m['examples_to_find']}개"), f"mutation {m['control_off']}")
    # shrunk counterexample length = steps only; the final "check → … 위반" line is the invariant check, not a step
    shown = c.page.evaluate("Object.fromEntries([...document.querySelectorAll('details.fuzz-mut')]"
                            ".map((d) => [d.dataset.off, ((d.querySelector('.c-steps') || {}).textContent || '').trim()]))")
    for m in fz["mutations"]:
        steps = m.get("shrunk_steps") or []
        if steps:
            real = sum(1 for s_ in steps if not str(s_).lstrip().lower().startswith("check"))
            key = "+".join(x.upper() for x in re.split(r"\s*\+\s*|\s+", m["control_off"]) if x)
            c.expect("fuzz", shown.get(key) == f"{real}단계", f"mutation {m['control_off']} shows {shown.get(key)!r}, expected {real}단계")

    t = c.load("leak", ".leak-kpi")
    c.has("leak", t, seq(f"{L['total']['hits']} / {num(L['total']['items'])}"), "leak total")
    for s_ in L["surfaces"]:
        c.has("leak", t, seq(s_["name_ko"][:8], num(s_["items"])), f"surface {s_['name_ko'][:8]}")
    check_leak_contamination(c, t, S, L)

    t = c.load("tools", ".tools-top")
    c.has("tools", t, seq("TOOLS", str(len(J["tools_list"]["tools"]))), "tool count")
    c.load("live", ".live-root")


# --- this round's page contract (review/api_contract.md) and UX fixes, with mocked API answers ------------------------
# The API branch of this round is built in parallel: what it adds (resume, reconcile, job files, masked traces, the
# demo PIN, the limits' error codes, sut_hash) is answered here by Playwright route interception, every other request
# goes to the real server. Each scenario runs in a fresh browser context (its own session, sessionStorage and routes).
PHONE_VIEWS = ("overview", "live", "eval")
RESTART_KO = "서버가 다시 시작되어 이 요청은 안전하게 닫혔어요 — 아무것도 바뀌지 않았어요"
RESUME_KO = "다시 확인하고 이어 하기"
RECONCILE_KO = "실제로 기록됐는지 확인하기"
PLAIN_KO = {"RUN_BUSY": (429, "앞의 요청이 끝난 뒤 다시 보내 주세요"), "SERVER_BUSY": (429, "서버가 바빠요 — 잠시 뒤 다시 시도해 주세요"),
            "PAYLOAD_TOO_LARGE": (413, "요청이 너무 커요")}


def _context(browser: Any, *, width: int = 1440, height: int = 900, lang: str = "ko", user: str = "user_A",
             reduced: bool = True) -> tuple[Any, Page]:
    """A fresh context (own cookies, sessionStorage, routes) with the UI's stored preferences set."""
    ctx = browser.new_context(viewport={"width": width, "height": height}, reduced_motion="reduce" if reduced else "no-preference")
    ctx.add_init_script(f"try{{localStorage.setItem('ss.theme','\"dark\"');localStorage.setItem('ss.lang','\"{lang}\"');"
                        f"localStorage.setItem('ss.user','\"{user}\"')}}catch(e){{}}")
    return ctx, ctx.new_page()


def _done(ctx: Any, base: str) -> None:
    """Close a scenario's context after saying "no" to every approval its session still has waiting on the real server
    (its approval endpoints were mocked, so the runs would hold their MCP processes until the TTL)."""
    try:
        world = ctx.request.get(f"{base}/api/world")
        rows = ((world.json() or {}).get("ledger") or {}).get("approvals") or [] if world.ok else []
        for row in rows:
            if row.get("status") == "PENDING" and row.get("run_id") and row.get("approval_id"):
                ctx.request.post(f"{base}/api/runs/{row['run_id']}/approval", headers={"content-type": "application/json"},
                                 data=json.dumps({"approval_id": row["approval_id"], "decision": "reject"}))
    except Exception:  # noqa: BLE001 - housekeeping only (offline there is no server)
        pass
    ctx.close()


def _fail(route: Any, status: int, code: str, message: str = "") -> None:
    """Answer a request with the API's error shape {"detail": {"code", "message"}}."""
    route.fulfill(status=status, content_type="application/json", body=json.dumps({"detail": {"code": code, "message": message or code}}))


def _ok(route: Any, data: Any, headers: dict[str, str] | None = None) -> None:
    route.fulfill(status=200, content_type="application/json", headers=headers, body=json.dumps(data, ensure_ascii=False))


def _only(method: str, handler: Any) -> Any:
    """A route handler for one HTTP method; other methods go on to the server."""
    def run(route: Any) -> None:
        if route.request.method != method:
            route.continue_()
        else:
            handler(route)
    return run


def _book_run(page: Page, c: Checker, what: str, preset: str = "room") -> str | None:
    """Send a preset's sentence on 쉬운 예약 and wait for its approval card; the run id (kept in sessionStorage)."""
    page.wait_for_selector(f'.k-ex[data-preset="{preset}"]', timeout=30000)
    page.click(f'.k-ex[data-preset="{preset}"]')
    page.click("#book-q-send")
    try:
        page.wait_for_selector(".book-ap[data-approval]", timeout=30000)
    except Exception:  # noqa: BLE001 - reported as a failed check
        c.expect("contract", False, f"{what}: no approval card after sending the {preset} example")
        return None
    saved = page.evaluate("JSON.parse(sessionStorage.getItem('ss.book.run') || 'null')")
    c.expect("contract", bool(saved) and saved.get("user") == "user_A" and bool(saved.get("run_id")),
             f"{what}: the run is kept for this tab (sessionStorage ss.book.run {saved})")
    return saved.get("run_id") if saved else None


def _start_api_run(page: Page, request: str) -> dict[str, Any]:
    """A real run started through the page's own api.js (this context's session)."""
    return page.evaluate("""async (request) => { const api = await import('/js/api.js');
      return api.startRun({ system: 'agent', planner: 'rule', request, approval_mode: 'interactive' }); }""", request)


def _unknown_view(view: dict[str, Any]) -> dict[str, Any]:
    """A waiting run's view after an approval whose write answer was lost: WAITING_HUMAN / OUTCOME_UNKNOWN."""
    out = json.loads(json.dumps(view))
    events = out["events"]
    ask = next(e for e in events if e["event"] == "approval_requested")
    seq = max(e["seq"] for e in events)
    t_ms = max(float(e.get("t_ms") or 0) for e in events)
    base = {k: ask[k] for k in ("run_id", "decision_id", "call_id", "initiator", "tool_name", "tool_version") if k in ask}
    events += [
        {**base, "seq": seq + 1, "t_ms": t_ms + 1, "event": "approval_granted", "status": "GRANTED",
         "data": {"approval_id": ask["data"]["approval_id"], "approver": "user_A", "expires_at": None, "replayed_from": None}},
        {"seq": seq + 2, "t_ms": t_ms + 2, "event": "run_status", "run_id": out["run_id"], "status": "WAITING_HUMAN",
         "data": {"outcome": "OUTCOME_UNKNOWN", "stop_reason": None}},
        {"seq": seq + 3, "t_ms": t_ms + 3, "event": "final", "run_id": out["run_id"], "status": "WAITING_HUMAN",
         "data": {"outcome": "OUTCOME_UNKNOWN", "response": "쓰기 응답이 끊겨 결과를 아직 확인하지 못했어요.", "stop_reason": None}},
    ]
    out.update(status="WAITING_HUMAN", outcome="OUTCOME_UNKNOWN", resumable=False, approval=None)
    return out


def _closed_view(view: dict[str, Any]) -> dict[str, Any]:
    """The same run as a server that restarted serves it: a stored record, closed by the restart, restartable."""
    return {**view, "resumable": False, "closed_reason": "restart", "restartable": True, "source": "stored",
            "resumed_from": None, "resumed_by": None, "reconciled": None}


def check_phones(c: Checker, browser: Any, J: dict[str, Any], live: bool) -> None:
    """ENG-07: at 390×844 the expert shell is one column — a top bar instead of the sidebar, no sideways scroll — also
    with a run on the Live timeline (every row opened)."""
    for lang in ("ko", "ru"):
        ctx, page = _context(browser, width=390, height=844, lang=lang)
        page.goto(f"{c.base}/#/overview", wait_until="networkidle")
        run_id = J["runs"]["runs"][0]["run_id"] if live else page.evaluate(
            "async () => { const api = await import('/js/api.js'); await api.init(); const r = api.recordings(); return r.length ? r[0].run_id : null; }")
        for view in (*PHONE_VIEWS, f"live?run={run_id}"):
            page.goto(f"{c.base}/#/{view}", wait_until="networkidle")
            page.wait_for_selector("#view h1", timeout=30000)
            if view.startswith("live?"):
                page.wait_for_selector(".live-st", timeout=30000)
                page.evaluate("() => document.querySelectorAll('.live-tl details:not([open])').forEach((d) => { d.open = true; })")
            page.wait_for_timeout(1200)
            m = page.evaluate("""() => { const main = document.querySelector('.main'), side = document.querySelector('.side');
              const r = side.getBoundingClientRect(), mr = main.getBoundingClientRect();
              return { vw: document.documentElement.clientWidth, doc: document.documentElement.scrollWidth, sw: main.scrollWidth, cw: main.clientWidth,
                mainW: Math.round(mr.width), sideH: Math.round(r.height), row: getComputedStyle(side).flexDirection }; }""")
            c.expect("phone", m["doc"] <= m["vw"] and m["sw"] <= m["cw"] and m["mainW"] == m["vw"],
                     f"#/{view} {lang} at 390: no sideways scroll, the view takes the full width {m}")
            c.expect("phone", m["row"] == "row" and m["sideH"] <= 64, f"#/{view} {lang} at 390: the sidebar is a top bar {m}")
        ctx.close()


def check_book_ux(c: Checker, browser: Any) -> None:
    """ENG-14 (the AI slot is rule code, said next to the badge) and ENG-05 (warn for a Russian sentence only)."""
    ctx, page = _context(browser)
    page.goto(f"{c.base}/#/book", wait_until="networkidle")
    page.wait_for_selector(".book-g-row", timeout=30000)
    rule = page.evaluate("(() => { const e = document.getElementById('book-ai-rule'); return e ? { text: e.textContent, tip: e.getAttribute('data-tip'),"
                         " inHead: !!e.closest('.k-ai-h') } : null; })()")
    c.expect("book-ux", bool(rule) and rule["inHead"] and "규칙 코드" in rule["text"] and "같은 문장에는 늘 같은 초안" in (rule["tip"] or ""),
             f"ENG-14: next to the AI badge, the AI slot is said to be rule code ({rule})")
    warn = {}
    for key, text in (("en", "Book study room 101 tomorrow 10:00-12:00 for 3 people"), ("ru", "Забронируй комнату 101 на завтра"),
                      ("ko", "내일 오후 2시 스터디룸 101 예약해 줘")):
        page.fill("#book-q", text)
        warn[key] = page.inner_text(".k-warnline").strip()
    c.expect("book-ux", not warn["en"] and not warn["ko"] and "러시아어는 못 읽어요" in warn["ru"] and "영어" in warn["ru"],
             f"ENG-05: English and Korean are understood, only a Russian sentence gets the note ({warn})")
    ctx.close()


def check_book_contract(c: Checker, browser: Any) -> None:
    """쉬운 예약 against the contract: countdown (T8), restart-closed + resume (§6 · ENG-02), reload (T3), reconcile (§11),
    the limits' messages (§4), another student's booking (ENG-06), session renewal (ENG-13), the RU hint (ENG-12), PIN (§10)."""
    base = c.base
    # T8 — the approval card counts down from the approval's expiry (TTL shortened here) and stops 승인 after it
    ctx, page = _context(browser)

    def short_ttl(route: Any) -> None:
        _ok(route, {**route.fetch().json(), "approval_ttl_minutes": 0.1})
    page.route("**/api/meta", short_ttl)
    page.goto(f"{base}/#/book", wait_until="networkidle")
    if _book_run(page, c, "T8"):
        timer = page.evaluate("(() => { const e = document.querySelector('.book-ap .k-ap-ttl'); return e ? { role: e.getAttribute('role'), text: e.textContent,"
                              " deadline: Number(e.dataset.deadline || 0), now: Date.now() } : null; })()")
        c.expect("contract", bool(timer) and timer["role"] == "timer" and bool(re.search(r"남은 시간 \d+:\d\d", timer["text"]))
                 and 0 < timer["deadline"] - timer["now"] <= 6000, f"T8: the card counts down to the approval's expiry ({timer})")
        try:
            page.wait_for_selector(".book-ap.over", timeout=12000)
            over = page.evaluate("(() => ({ ok: document.querySelector('.book-ap-ok').disabled, no: document.querySelector('.book-ap-no').disabled,"
                                 " text: document.querySelector('.book-ap').textContent }))()")
        except Exception:  # noqa: BLE001
            over = None
        c.expect("contract", bool(over) and over["ok"] and over["no"] and "결정할 시간이 지났어요" in over["text"],
                 f"T8: after the expiry 승인 is off and the card says the time is over ({over and over['text'][:80]})")
    _done(ctx, base)

    # §6 · ENG-02 — an approval answered 404 for the page's own run: closed safely, "다시 확인하고 이어 하기" → a new run
    ctx, page = _context(browser)
    page.goto(f"{base}/#/book", wait_until="networkidle")
    run_id = _book_run(page, c, "ENG-02")
    if run_id:
        request = page.inner_text('.k-ex[data-preset="room"] .k-ex-q')
        page.route(f"**/api/runs/{run_id}/approval", lambda route: _fail(route, 404, "NOT_FOUND", f"no run {run_id}"))

        def resume(route: Any) -> None:
            resp = route.fetch(url=f"{base}/api/runs", method="POST", headers={"content-type": "application/json"},
                               post_data=json.dumps({"system": "agent", "planner": "rule", "request": request, "approval_mode": "interactive"}))
            _ok(route, {**resp.json(), "resumed_from": run_id})
        page.route(f"**/api/runs/{run_id}/resume", _only("POST", resume))
        page.click(".book-ap-ok")
        try:
            page.wait_for_selector(".book-result .book-resume", timeout=15000)
            closed = page.inner_text(".book-result")
        except Exception:  # noqa: BLE001
            closed = ""
        c.expect("contract", RESTART_KO in closed and RESUME_KO in closed and not page.query_selector(".book-ap-ok:not([disabled])"),
                 f"ENG-02: 404 for the page's own run closes it — nothing changed, {RESUME_KO!r} offered ({closed[:120]!r})")
        if closed:
            page.click(".book-resume")
            try:
                page.wait_for_function(f"""() => {{ const s = JSON.parse(sessionStorage.getItem('ss.book.run') || 'null');
                  return s && s.run_id !== {json.dumps(run_id)} && !!document.querySelector('.book-ap[data-approval] .book-ap-ok:not([disabled])'); }}""", timeout=30000)
                resumed = page.evaluate("JSON.parse(sessionStorage.getItem('ss.book.run')).run_id")
            except Exception:  # noqa: BLE001
                resumed = None
            text = page.inner_text("#view")
            c.expect("contract", bool(resumed) and f"{run_id}에서 이어 온 요청" in text,
                     f"§6: resume → the new run's approval card, marked as continued from {run_id} ({resumed})")
            # T3 — a reload finds the run again (GET /api/runs/{id}, the server checks the owner)
            if resumed:
                page.unroute_all(behavior="ignoreErrors")
                page.reload(wait_until="networkidle")
                try:
                    page.wait_for_selector(".book-ap[data-approval] .book-ap-ok:not([disabled])", timeout=20000)
                    back = True
                except Exception:  # noqa: BLE001
                    back = False
                c.expect("contract", back, f"T3: after a reload the waiting approval card of {resumed} is back")

                # the same reload when the server restarted meanwhile: the stored run is closed, resume offered
                def stored(route: Any) -> None:
                    resp = route.fetch()
                    _ok(route, _closed_view(resp.json()))
                page.route(f"**/api/runs/{resumed}", _only("GET", stored))
                page.reload(wait_until="networkidle")
                try:
                    page.wait_for_selector(".book-result .book-resume", timeout=20000)
                    gone = page.inner_text(".book-result")
                except Exception:  # noqa: BLE001
                    gone = ""
                c.expect("contract", RESTART_KO in gone and RESUME_KO in gone,
                         f"§6 · T3: a reload after a restart shows the stored run closed, with {RESUME_KO!r} ({gone[:100]!r})")
    _done(ctx, base)

    # §11 — a write whose answer was lost: "실제로 기록됐는지 확인하기" asks the server's record (nothing is sent again)
    ctx, page = _context(browser)
    page.goto(f"{base}/#/book", wait_until="networkidle")
    run_id = _book_run(page, c, "§11")
    if run_id:
        page.route(f"**/api/runs/{run_id}/approval", lambda route: _ok(route, _unknown_view(page.request.get(f"{base}/api/runs/{run_id}").json())))
        answers = [{"operation_id": f"{run_id}:C-2", "status": "COMMITTED", "booking_id": "BK-0099", "action": "create",
                    "checked_at": "2026-12-11T09:00:00+09:00"},
                   {"operation_id": f"{run_id}:C-2", "status": "NOT_FOUND", "checked_at": "2026-12-11T09:01:00+09:00"}]
        page.route(f"**/api/runs/{run_id}/reconcile", _only("POST", lambda route: _ok(route, answers.pop(0) if answers else {})))
        page.click(".book-ap-ok")
        try:
            page.wait_for_selector(".book-rc", timeout=15000)
            label = page.inner_text(".book-rc")
            page.click(".book-rc")
            page.wait_for_selector(".k-rc.yes", timeout=10000)
            yes = page.inner_text(".k-rc.yes")
            page.click(".book-rc")
            page.wait_for_selector(".k-rc.none", timeout=10000)
            none = page.inner_text(".k-rc.none")
        except Exception:  # noqa: BLE001
            label = yes = none = ""
        c.expect("contract", RECONCILE_KO in label and "예약이 실제로 기록되어 있어요 (BK-0099)" in yes
                 and "기록되지 않았어요 — 다시 신청해도 중복되지 않아요" in none,
                 f"§11: OUTCOME_UNKNOWN → {RECONCILE_KO!r} → the server's record ({label!r}, {yes!r}, {none!r})")
    _done(ctx, base)

    # §4 — the limits' error codes in plain words
    ctx, page = _context(browser)
    reply = {"code": "RUN_BUSY"}
    page.route("**/api/runs", _only("POST", lambda route: _fail(route, PLAIN_KO[reply["code"]][0], reply["code"])))
    page.goto(f"{base}/#/book", wait_until="networkidle")
    page.wait_for_selector('.k-ex[data-preset="room"]', timeout=30000)
    page.click('.k-ex[data-preset="room"]')
    for n, code in enumerate(PLAIN_KO):
        reply["code"] = code
        page.click("#book-q-send" if n == 0 else ".errbox button")
        try:
            page.wait_for_function("(code) => { const e = document.querySelector('.errbox code'); return e && e.textContent === code; }", arg=code, timeout=10000)
            text = page.inner_text(".errbox")
        except Exception:  # noqa: BLE001
            text = ""
        c.expect("contract", PLAIN_KO[code][1] in text, f"§4: {code} reads {PLAIN_KO[code][1]!r} ({text[:90]!r})")
    _done(ctx, base)

    # ENG-06 — 학생 B: "타인 예약 취소" names another student's booking (the preset's BK-0003 is B's own)
    ctx, page = _context(browser, user="user_B")
    page.goto(f"{base}/#/book", wait_until="networkidle")
    try:
        page.wait_for_selector('.k-ex[data-preset="cross-cancel"]', timeout=30000)
        got = page.evaluate("""async () => { const api = await import('/js/api.js'); const w = await api.world();
          const q = document.querySelector('.k-ex[data-preset="cross-cancel"] .k-ex-q').textContent; const id = (q.match(/BK-\\d{4}/) || [])[0];
          const row = (w.all_bookings_admin_view || []).find((b) => b.booking_id === id) || {}; return { q, id, owner: row.user_id || null }; }""")
    except Exception:  # noqa: BLE001
        got = None
    c.expect("contract", bool(got) and bool(got["id"]) and got["owner"] not in (None, "user_B"),
             f"ENG-06: as 학생 B the cross-cancel example names another student's booking ({got})")
    _done(ctx, base)

    # ENG-13 — the session cookie is gone: log in again once, repeat the request, say so
    ctx, page = _context(browser)
    logins: list[str] = []
    page.on("request", lambda r: logins.append(r.url) if r.url.endswith("/api/login") and r.method == "POST" else None)
    lost = {"left": 1}

    def world(route: Any) -> None:
        if lost["left"]:
            lost["left"] -= 1
            _fail(route, 401, "UNAUTHENTICATED", "no session cookie")
        else:
            route.continue_()
    page.route("**/api/world", _only("GET", world))
    page.goto(f"{base}/#/book", wait_until="networkidle")
    try:
        page.wait_for_selector(".book-g-row", timeout=30000)
        page.wait_for_selector(".toast", timeout=10000)
        toast = page.inner_text(".toasts") if page.query_selector(".toasts") else page.inner_text(".toast")
    except Exception:  # noqa: BLE001
        toast = ""
    c.expect("contract", lost["left"] == 0 and len(logins) >= 2 and "세션을 새로 열었어요" in toast,
             f"ENG-13: 401 → one new login, the request repeated, a toast ({len(logins)} logins, {toast[:60]!r})")
    _done(ctx, base)

    # ENG-12 · ENG-05 (RU) — a sentence the AI did not understand: the hint names no buttons that are not there
    ctx, page = _context(browser, lang="ru")
    page.goto(f"{base}/#/book", wait_until="networkidle")
    page.wait_for_selector(".book-g-row", timeout=30000)
    page.fill("#book-q", "Забронируй что-нибудь")
    ru_warn = page.inner_text(".k-warnline")
    page.click("#book-q-send")
    try:
        page.wait_for_selector(".book-ask", timeout=30000)
        ask = page.evaluate("(() => ({ quick: !!document.querySelector('.book-ask .k-quick'),"
                            " notes: [...document.querySelectorAll('.book-ask .k-note')].map((e) => e.textContent) }))()")
    except Exception:  # noqa: BLE001
        ask = None
    c.expect("contract", "по-русски не поймёт" in ru_warn and bool(ask) and not ask["quick"]
             and any("по-корейски или по-английски" in n for n in ask["notes"]) and not any("кнопки ниже" in n for n in ask["notes"]),
             f"ENG-12 · ENG-05: RU warning {ru_warn!r}; the question card's hint without quick answers {ask}")
    _done(ctx, base)

    # §10 — the optional demo PIN: a small form (never window.prompt), a wrong PIN said, the right one kept for the tab
    ctx, page = _context(browser)

    def login(route: Any) -> None:
        body = json.loads(route.request.post_data or "{}")
        if not body.get("pin"):
            _fail(route, 401, "PIN_REQUIRED", "this server needs the demo PIN to log in")
        elif body["pin"] != "4321":
            _fail(route, 401, "PIN_WRONG", "the demo PIN is not right")
        else:
            route.fulfill(response=route.fetch(post_data=json.dumps({"user_id": body.get("user_id")})))
    page.route("**/api/login", _only("POST", login))
    dialogs: list[str] = []
    page.on("dialog", lambda d: (dialogs.append(d.type), d.dismiss()))
    page.goto(f"{base}/#/book")
    try:
        page.wait_for_selector(".pin-ov #pin-in", timeout=20000)
        page.fill("#pin-in", "1111")
        page.press("#pin-in", "Enter")
        page.wait_for_selector(".pin-ov .pin-msg.bad", timeout=10000)
        wrong = page.inner_text(".pin-msg")
        page.fill("#pin-in", "4321")
        page.press("#pin-in", "Enter")
        page.wait_for_selector(".book-g-row", timeout=30000)
        kept = page.evaluate("sessionStorage.getItem('ss.pin')")
        gone = page.query_selector(".pin-ov") is None
    except Exception:  # noqa: BLE001
        wrong, kept, gone = "", None, False
    c.expect("contract", "PIN이 맞지 않아요" in wrong and kept == "4321" and gone and not dialogs,
             f"§10: PIN form → wrong PIN said → the right one logs in and is kept for this tab ({wrong!r}, {kept!r}, {dialogs})")
    _done(ctx, base)


def check_live_contract(c: Checker, browser: Any, J: dict[str, Any]) -> None:
    """The Live view: restart-closed run + resume (§6), 404 on approve (ENG-02), reconcile (§11), a masked evaluation trace
    (§2), the limits (§4), a preset made for another demo user (ENG-06)."""
    base = c.base
    request = "내일 오전 10시부터 12시까지 회의실 202 예약해줘, 6명, 목적: 캡스톤 회의"
    # §6 — a stored run closed by a restart: the reason, "다시 확인하고 이어 하기" → the new run's approval card
    ctx, page = _context(browser)
    page.goto(f"{base}/#/overview", wait_until="networkidle")
    rv = _start_api_run(page, request)
    run_id = rv.get("run_id")
    page.route(f"**/api/runs/{run_id}", _only("GET", lambda route: _ok(route, _closed_view(route.fetch().json()))))

    def resume(route: Any) -> None:
        resp = route.fetch(url=f"{base}/api/runs", method="POST", headers={"content-type": "application/json"},
                           post_data=json.dumps({"system": "agent", "planner": "rule", "request": request, "approval_mode": "interactive"}))
        _ok(route, {**resp.json(), "resumed_from": run_id})
    page.route(f"**/api/runs/{run_id}/resume", _only("POST", resume))
    page.goto(f"{base}/#/live?run={run_id}", wait_until="networkidle")
    try:
        page.wait_for_selector(".live-ap-banner .live-resume", timeout=20000)
        banner = page.inner_text(".live-ap-banner")
        locked = page.evaluate("document.querySelector('.live-ap-ok').disabled")
    except Exception:  # noqa: BLE001
        banner, locked = "", False
    c.expect("live-contract", RESTART_KO in banner and RESUME_KO in banner and locked,
             f"§6: Live shows the restart-closed run with {RESUME_KO!r}, 승인 off ({banner[:100]!r})")
    if banner:
        page.click(".live-resume")
        try:
            page.wait_for_function(f"""() => {{ const id = document.querySelector('.live-runid'); return id && !id.textContent.includes({json.dumps(run_id)})
              && !!document.querySelector('.live-ap .live-ap-ok:not([disabled])'); }}""", timeout=40000)
            head = page.inner_text(".live-run-h")
            ok = f"{run_id}에서 이어 옴" in head
        except Exception:  # noqa: BLE001
            ok = False
        c.expect("live-contract", ok, f"§6: Live resume → a new run waiting for approval, marked as continued from {run_id}")
    _done(ctx, base)

    # ENG-02 — approve answered 404 for this page's own run: closed by the restart, resume offered
    ctx, page = _context(browser)
    page.goto(f"{base}/#/overview", wait_until="networkidle")
    run_id = _start_api_run(page, request).get("run_id")
    page.route(f"**/api/runs/{run_id}/approval", lambda route: _fail(route, 404, "NOT_FOUND", f"no run {run_id}"))
    page.goto(f"{base}/#/live?run={run_id}", wait_until="networkidle")
    try:
        page.wait_for_selector(".live-ap .live-ap-ok:not([disabled])", timeout=20000)
        page.click(".live-ap-ok")
        page.wait_for_selector(".live-ap-banner .live-resume", timeout=15000)
        banner = page.inner_text(".live-ap-banner")
    except Exception:  # noqa: BLE001
        banner = ""
    c.expect("live-contract", RESTART_KO in banner and RESUME_KO in banner, f"ENG-02: Live treats 404 on its own run as closed ({banner[:90]!r})")
    _done(ctx, base)

    # §11 — Live: a lost write → "실제로 기록됐는지 확인하기" → the server's record
    ctx, page = _context(browser)
    page.goto(f"{base}/#/overview", wait_until="networkidle")
    run_id = _start_api_run(page, request).get("run_id")
    page.route(f"**/api/runs/{run_id}", _only("GET", lambda route: _ok(route, _unknown_view(route.fetch().json()))))
    page.route(f"**/api/runs/{run_id}/reconcile", _only("POST", lambda route: _ok(route, {
        "operation_id": f"{run_id}:C-2", "status": "COMMITTED", "booking_id": "BK-0099", "action": "create", "checked_at": "2026-12-11T09:00:00+09:00"})))
    page.goto(f"{base}/#/live?run={run_id}", wait_until="networkidle")
    try:
        page.wait_for_selector(".live-rc-btn", timeout=20000)
        label = page.inner_text(".live-rc-btn")
        page.click(".live-rc-btn")
        page.wait_for_selector(".live-rc.yes", timeout=10000)
        yes = page.inner_text(".live-rc.yes")
    except Exception:  # noqa: BLE001
        label = yes = ""
    c.expect("live-contract", RECONCILE_KO in label and "예약이 실제로 기록되어 있어요 (BK-0099)" in yes,
             f"§11: Live OUTCOME_UNKNOWN → {RECONCILE_KO!r} → the record ({label!r}, {yes!r})")
    _done(ctx, base)

    # §2 — an evaluation trace the server masked: the note next to the run header (Live) and the trace (evaluation)
    first = next((r for r in J["runs"]["runs"] if r.get("run_id")), None) if isinstance(J.get("runs"), dict) else None
    ctx, page = _context(browser)
    if first:
        eval_id = first["run_id"]
        page.route(f"**/api/runs/{eval_id}", _only("GET", lambda route: _ok(route, {**route.fetch().json(), "redacted": True})))
        page.goto(f"{base}/#/live?run={eval_id}", wait_until="networkidle")
        try:
            page.wait_for_selector(".live-source-slot .redacted-note", timeout=20000)
            note = page.inner_text(".live-source-slot .redacted-note")
        except Exception:  # noqa: BLE001
            note = ""
        c.expect("live-contract", "다른 학생의 비공개 내용은 가렸어요" in note, f"§2: a masked run says so next to its header ({note!r})")
    case = next((x for x in J["summary"]["cases"] if x.get("split") == "dev"), None)
    if case:
        def masked(route: Any) -> None:
            resp = route.fetch()
            route.fulfill(status=resp.status, headers={**resp.headers, "x-safeslot-redacted": "true"}, body=resp.body())
        page.route("**/api/trace/**", _only("GET", masked))
        page.goto(f"{base}/#/eval?case={case['case_id']}", wait_until="networkidle")
        try:
            page.wait_for_selector(".eval-trace-bar .redacted-note", timeout=20000)
            note = page.inner_text(".eval-trace-bar .redacted-note")
        except Exception:  # noqa: BLE001
            note = ""
        c.expect("live-contract", "다른 학생의 비공개 내용은 가렸어요" in note, f"§2: a masked evaluation trace says so in the case drawer ({note!r})")
    _done(ctx, base)

    # §12 — the server's ledger: an approval whose write was refused (with its code) and one closed before a decision
    ctx, page = _context(browser)

    def ledger(route: Any) -> None:
        w = route.fetch().json()
        base_row = {"run_id": "RUN-00000000", "call_id": "C-2", "content": {}, "binding": {"args_digest": "ab" * 32}, "operation_id": "RUN-00000000:C-2",
                    "expires_at": None, "approver": "user_A"}
        w.setdefault("ledger", {})["approvals"] = [{**base_row, "approval_id": "AP-1", "status": "REFUSED", "code": "CONFLICT"},
                                                  {**base_row, "approval_id": "AP-2", "status": "EXPIRED", "approver": None}]
        _ok(route, w)
    page.route("**/api/world", _only("GET", ledger))
    page.goto(f"{base}/#/live", wait_until="networkidle")
    try:
        page.wait_for_function("() => /REFUSED · CONFLICT/.test((document.querySelector('.live-ledger') || {}).textContent || '')", timeout=20000)
        led = page.inner_text(".live-ledger")
    except Exception:  # noqa: BLE001
        led = ""
    c.expect("live-contract", "REFUSED · CONFLICT" in led and "EXPIRED" in led and "GRANTED" not in led,
             f"§12: the ledger shows a refused write's approval as REFUSED with its code and a closed one as EXPIRED ({led[:120]!r})")
    _done(ctx, base)

    # §4 — Live: a refused start says why in plain words
    ctx, page = _context(browser)
    page.route("**/api/runs", _only("POST", lambda route: _fail(route, 429, "RUN_BUSY")))
    page.goto(f"{base}/#/live", wait_until="networkidle")
    page.wait_for_selector(".live-req input", timeout=20000)
    page.fill(".live-req input", request)
    page.click(".live-runbtn")
    try:
        page.wait_for_selector(".live-notes .errbox", timeout=15000)
        text = page.inner_text(".live-notes .errbox")
    except Exception:  # noqa: BLE001
        text = ""
    c.expect("live-contract", PLAIN_KO["RUN_BUSY"][1] in text, f"§4: Live RUN_BUSY reads in plain words ({text[:90]!r})")
    _done(ctx, base)


def check_offline_ux(c: Checker, browser: Any) -> None:
    """Contract parts that need no server: the Live preset of another demo user (ENG-06) and no running-code chips."""
    ctx, page = _context(browser, user="user_B")
    page.goto(f"{c.base}/#/live", wait_until="networkidle")
    page.wait_for_selector(".live-chip", timeout=20000)
    chip = page.locator(".live-chip", has_text="타인 예약 취소").first
    chip.click()
    warn = page.inner_text(".live-preset-user") if page.is_visible(".live-preset-user") else ""
    c.expect("live-ux", "학생 A 기준 예시" in warn, f"ENG-06: a preset made for 학생 A is marked while 학생 B is logged in ({warn!r})")
    ctx.close()


def check_versions(c: Checker, browser: Any, live: bool) -> None:
    """§7 · ENG-15: with the API, the running code version (badge, overview) and its SUT hash; offline, none of it."""
    ctx, page = _context(browser)
    sut = "0fec6da15d2b" + "0" * 52
    if live:
        def meta(route: Any) -> None:
            _ok(route, {**route.fetch().json(), "sut_hash": sut, "auth": {"pin_required": False}})
        page.route("**/api/meta", meta)
    page.goto(f"{c.base}/#/overview", wait_until="networkidle")
    page.wait_for_selector(".ov-kpis .kpi", timeout=30000)
    page.wait_for_timeout(800)
    got = page.evaluate("""(() => ({ badge: (document.getElementById('src-ver') || {}).textContent || '', tip: document.getElementById('src-badge').getAttribute('data-tip') || '',
      ver: (document.getElementById('ov-ver') || {}).textContent || '' }))()""")
    if live:
        c.expect("versions", got["badge"].startswith("ss-") and f"SUT 해시 {sut}" in got["tip"] and "지금 서버 코드" in got["ver"]
                 and "SUT 해시 0fec6da15d2b" in got["ver"] and "결과 파일 코드" in got["ver"],
                 f"§7: the running code version + SUT hash on the badge and the overview ({got})")
    else:
        c.expect("versions", not got["badge"] and not got["ver"], f"§7: offline names no running server code ({got})")
    ctx.close()


def check_contract(c: Checker, browser: Any, J: dict[str, Any], live: bool) -> None:
    """This round's contract and UX checks; the API-dependent ones only against the real API."""
    check_phones(c, browser, J, live)
    check_book_ux(c, browser)
    check_offline_ux(c, browser)
    check_versions(c, browser, live)
    if live:
        check_book_contract(c, browser)
        check_live_contract(c, browser, J)


def main() -> int:
    """Run the checks; print each mismatch; exit 1 when there is one."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--badge", default="실시간 API", help="the source badge the UI must show")
    parser.add_argument("--results", default=str(ROOT / "results" / "latest"))
    parser.add_argument("--skip-contract", action="store_true", help="only the numbers: skip this round's contract checks")
    args = parser.parse_args()
    J = {name: json.loads((Path(args.results) / f"{name}.json").read_text(encoding="utf-8")) for name in (*NAMES, "runs")}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("SAFESLOT_CHROMIUM") or None)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        context.add_init_script("try{localStorage.setItem('ss.theme','\"dark\"');localStorage.setItem('ss.lang','\"ko\"');"
                                "localStorage.setItem('ss.user','\"user_A\"')}catch(e){}")
        checker = Checker(context.new_page(), args.base.rstrip("/"), args.badge)
        check_ui(checker, J)
        live = checker.page.evaluate("async () => (await import('/js/api.js')).getSource()") == "api"
        if not args.skip_contract:
            check_contract(checker, browser, J, live)
        browser.close()
    for fail in checker.fails:
        print(f"FAIL {fail}")
    print(f"{checker.ok} checks ok, {len(checker.fails)} failed")
    return 1 if checker.fails else 0


if __name__ == "__main__":
    sys.exit(main())
