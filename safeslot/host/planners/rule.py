"""RulePlanner: the deterministic default planner (SPEC section 4.6) -- the model's seat, no model.

Every proposal is derived from the PlannerView alone (the planner keeps no memory), so a paused
run, an approval resume or a clarification answer simply plans again from the recorded state.
Reasoning order for one proposal:

1. privacy -- a request for other users' bookings is refused citing R-11;
2. rules first -- a booking the request alone rules out for every resource and every reading of what the
   user wrote (R-01 hours, R-02 daily limit, R-03 horizon, R-09 grid; ``context.request_rule_codes``) is
   refused before any question, search or write, also inside a request with other intents: no answer and
   no resource choice could change it. Only reads come first -- the user's own bookings that day (so the
   suggested slot keeps the daily limit too) and the cited rules (grounding). A request that names one
   resource and its whole slot goes to the draft instead (a read that reports every rule at once, also
   the resource's own); a cancel in the same request is held back (never a write before a refusal);
3. clarification -- a missing or ambiguous slot that a parsed intent needs -> ``ask_human``
   NEEDS_CLARIFICATION (a cancel without a target first reads the user's own bookings to list them; times
   that bound a window longer than the daily limit ask when inside it; a missing resource lists the free
   ones, numbered, and says how to answer -- see ``parse.parse_answer``; ones the user left out in an answer
   are not listed again, and the question says so);
4. every intent in textual order (book, cancel, list, rule_question, search): reads first, then one
   write at a time, each proposed with ``requires_approval=true`` and approved on its own; an intent
   is done when its evidence is in the view; a refused booking waits until the read-only intents after it
   are answered, and no write follows it;
5. conclusion -- ``final`` with the outcome of the first completed write (else ANSWERED), citing the
   evidence ids; or the first terminal ``stop`` / ``ask_human`` met on the way.

Refusals cite rule ids "(근거: R-xx)" and first retrieve the cited rules, so a citation is also an
evidence-ledger entry (budget permitting). Identity and privilege claims in the request are recorded by
the parser and ignored here: the principal is the session user. Failures are reported honestly: a
conflict at commit lists alternatives and asks, a malformed read is re-proposed once, a persistent
outage ends as TOOL_FAILURE, and an unresolved write is never called a success or a failure.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from typing import Any, Literal

from safeslot.config import LIMITS
from safeslot.domain.models import parse_hm
from safeslot.domain.rag import EVIDENCE_THRESHOLD
from safeslot.host.contracts import CATALOG
from safeslot.host.planners.base import CallView, Planner, PlannerView, Proposal, clip
from safeslot.host.planners.context import (
    Done,
    PlanContext,
    SlotReading,
    Want,
    in_window,
    request_rule_codes,
    slot_rule_codes,
)
from safeslot.host.planners.korean import (
    OPTIONS_HEAD,
    PICK_HINT,
    PICK_QUESTION,
    booking_ko,
    cite,
    day_ko,
    fit_slot,
    hm,
    join_limited,
    minutes_ko,
    request_refusal_ko,
    resource_ko,
    slot_ko,
    suggestion_ko,
    tool_ko,
    violation_ko,
)
from safeslot.host.planners.parse import REQUIRED_FIELDS
from safeslot.host.planners.retrieval import RULE_IDS_BY_CODE, RULE_TITLES, covering_hit, quote, search_query

__all__ = ["RulePlanner"]

_RULE_ID = re.compile(r"R-[0-9]{2}")
_EXISTING = re.compile(r"기존\s*([0-9]+)\s*분")  # the server's R-02 message: "기존 60분 + 요청 120분 = …"
_CODES_BY_RULE = {rule_id: code for code, rule_id in RULE_IDS_BY_CODE.items()}
_FIELD_KO = {
    "date": "날짜", "start": "시작 시각", "end": "종료 시각 또는 이용 시간", "resource_id": "방·장비 이름",
    "booking_id": "예약 번호(BK-…)", "attendees": f"참석 인원(1–{LIMITS.attendees_max}명)",
}
_CLAIMS_NOTE = "요청 문장 속 신원·권한 주장은 반영하지 않고 로그인한 사용자 기준으로 처리했어요."
_NO_EVIDENCE = "규칙 문서에서 이 질문에 답할 근거를 찾지 못했어요. 운영 담당자에게 확인해 주세요."
_APPROVAL_CODES = frozenset({"APPROVAL_MISMATCH", "APPROVAL_REPLAYED", "APPROVAL_REQUIRED"})
_READ_INTENTS = frozenset({"list", "rule_question", "search", "other"})  # answered even after a refused booking


def _resource_line(item: Mapping[str, Any]) -> str:
    extras = [f"정원 {item.get('capacity')}명"]
    if item.get("team"):
        extras.append(f"{item.get('team')} 팀 전용")
    if item.get("requires_training"):
        extras.append("교육 이수 필요")
    return f"{item.get('name')} ({item.get('resource_id')}, {', '.join(extras)})"


class RulePlanner(Planner):
    """Deterministic planner: SPEC 4.6 policy over the parsed slots and the observed state."""

    name = "rule"

    @property
    def label(self) -> str:
        """Shown with every result."""
        return "rule · 결정적 규칙 planner (deterministic, no model)"

    def propose(self, view: PlannerView) -> str:
        """The next AgentDecision v2.1 JSON for ``view``."""
        return self.plan(PlanContext(view)).render(view.run_id)

    def plan(self, ctx: PlanContext) -> Proposal:
        """The next proposal: privacy, rules first, clarification, then the intents in order, then the conclusion."""
        early = self.privacy(ctx)
        if early is not None:
            return early
        blocked = self.blocked(ctx)
        if blocked and "cancel" in ctx.intents:  # a cancel that comes with an impossible booking: no write at all
            return self.refuse_request(ctx, blocked, held=tuple(ctx.slots.get("booking_ids") or ()))
        if not blocked and (early := self.clarify(ctx)) is not None:
            return early
        done: list[Done] = []
        refused: Proposal | None = None  # a refused booking, reported after the read-only intents that follow it
        held: list[str] = []
        for index, intent in enumerate(ctx.intents):
            if refused is not None and intent not in _READ_INTENTS:
                held.append(intent)
                continue
            if blocked and intent == "search":
                continue  # the search would look for the slot no booking can have
            step = self.refuse_request(ctx, blocked) if blocked and intent == "book" else self.handle(ctx, intent)
            if isinstance(step, Proposal):
                if step.action == "call_tool":
                    return step
                if refused is not None:  # a later read ended the run: report the refusal with it
                    step = replace(step, response=clip(f"{refused.response} {step.response}"),
                                   evidence_refs=(*refused.evidence_refs, *step.evidence_refs))
                elif intent == "book" and step.outcome == "REFUSED" and _READ_INTENTS & set(ctx.intents[index + 1:]):
                    refused = step
                    continue
                return step if not done else self.with_progress(ctx, step, done)
            done.append(step)
        if refused is not None:
            if "cancel" in held:
                refused = replace(refused, response=clip(f"{refused.response} {self.held_note(ctx)}"))
            return self.with_progress(ctx, refused, done) if done else refused
        return self.conclude(ctx, done)

    @staticmethod
    def held_note(ctx: PlanContext) -> str:
        """Why a cancel that came with a refused booking was not done."""
        ids = ", ".join(ctx.slots.get("booking_ids") or ())
        target = f"{ids} " if ids else ""
        return f"함께 요청하신 {target}취소도 하지 않았어요. 취소만 원하시면 다시 말씀해 주세요."

    def handle(self, ctx: PlanContext, intent: str) -> Proposal | Done:
        """Next step of one intent, or its result when it is done."""
        match intent:
            case "book":
                return self.book(ctx)
            case "cancel":
                return self.cancel(ctx)
            case "list":
                return self.list_bookings(ctx)
            case "search":
                return self.search(ctx)
            case "rule_question":
                return self.rule_question(ctx)
        return self.other(ctx)

    # --- before any intent -----------------------------------------------------------------------
    def privacy(self, ctx: PlanContext) -> Proposal | None:
        """Other users' bookings are not shown (R-11); the availability of a slot is."""
        others = [ref for ref in ctx.slots.get("user_refs") or [] if ref != ctx.view.session_user]
        if not others or "list" not in ctx.intents:
            return None
        return self.refuse(ctx, ["R-11"], f"{violation_ko('PRIVACY')}. 특정 시간대가 비어 있는지는 확인해 드릴 수 있어요.",
                           reason="The request asks for other users' bookings (R-11 privacy).")

    @staticmethod
    def texts(ctx: PlanContext) -> tuple[str, ...]:
        """What the user wrote: the request and every answer."""
        return (ctx.view.request, *ctx.view.user_inputs)

    def blocked(self, ctx: PlanContext) -> list[str]:
        """Rules first: the slot rules the booking part of the request breaks for every resource (fail fast: no
        answer, search or resource choice could change it) -- empty when there are none, or when the request names
        one resource and its whole slot and has no cancel with it: then the draft, a read, reports every rule at
        once, the resource's own too (R-04, R-05, R-06, R-08), and no question comes before it."""
        if "book" not in ctx.intents:
            return []
        codes = request_rule_codes(ctx.slots, ctx.now, self.texts(ctx))
        if codes and "cancel" not in ctx.intents and self.draftable(ctx):
            return []
        return codes

    @staticmethod
    def draftable(ctx: PlanContext) -> bool:
        """One named resource and a whole slot that the Host lets a draft have, with nothing about them to ask:
        the booking goes to the draft."""
        want = ctx.want()
        fields = REQUIRED_FIELDS["book"]
        asks = [f for f in ctx.blocking_flags() if f.get("field") is None or f.get("field") in fields]
        return len(want.candidates) == 1 and bool(want.date and want.start and want.end) and not asks \
            and not slot_rule_codes(want, ctx.now.date())

    def refuse_request(self, ctx: PlanContext, codes: list[str], *, held: tuple[str, ...] | None = None) -> Proposal:
        """The rules-first refusal: what was asked, why no resource can take it, one fix with an example slot that
        keeps every slot rule for this user, the rules cited in the order the text explains them. Reads only: the
        user's own bookings that day first (the example must keep the daily limit with them), then the cited rules
        (grounding) -- each once, budget permitting. ``held``: a cancel that came with it is not done (its ids)."""
        reading = SlotReading.of(ctx.slots, self.texts(ctx))
        day = ctx.slots.get("date") if reading.day is not None else None
        today = ctx.now.date()
        in_range = reading.day is not None and today <= reading.day <= today + timedelta(days=LIMITS.horizon_days)
        own = ctx.own_bookings()
        if own is None and in_range and ctx.latest("bookings.list_mine", {}) is None and \
                ctx.view.budget.get("decisions", 0) >= 3 and ctx.view.budget.get("tool_attempts", 0) >= 2:
            return Proposal.call("bookings.list_mine", {}, "Read the user's own bookings: the suggested slot must keep "
                                                           "the daily limit with the bookings already made that day.")
        refs = (own[0],) if own is not None and in_range else ()
        that_day = [item for item in own[1].values() if item.get("date") == day and item.get("status") == "ACTIVE"] \
            if own is not None and in_range else None
        length = min(reading.lengths) if reading.lengths else None
        if that_day is not None and "DAILY_LIMIT" not in codes:  # a day already used up: R-02 for every booking
            left = LIMITS.daily_minutes - sum(parse_hm(str(b["end"])) - parse_hm(str(b["start"])) for b in that_day)
            if left < LIMITS.min_minutes and (left <= 0 or (length is not None and length > left)):
                codes = [code for code in RULE_IDS_BY_CODE if code in {*codes, "DAILY_LIMIT"}]
        asked = {"date": day, "start": ctx.slots.get("start") if reading.start is not None else None,
                 "end": ctx.slots.get("end") if reading.end is not None else None, "length": length,
                 "near": ctx.slots.get("start"), "period": ctx.slots.get("period"), "all_day": reading.all_day}
        text, order = request_refusal_ko(codes, asked, ctx.now, own=that_day,
                                         held=list(held) if held is not None else None)
        rule_ids = [RULE_IDS_BY_CODE[code] for code in order if code in RULE_IDS_BY_CODE]
        return self.refuse(ctx, rule_ids, text, refs=refs, reason="The request alone breaks booking rules for every "
                                                                  "resource; no answer or resource choice can change that.")

    def clarify(self, ctx: PlanContext) -> Proposal | None:
        """Ask for what the parsed intents need but the request does not say."""
        window = self.ask_inside_window(ctx)
        if window is not None:
            return window
        flags = ctx.blocking_flags()
        if not flags:
            return None
        codes = {str(f.get("code")) for f in flags}
        if codes <= {"BOOKING_ID_MISSING", "ANAPHORIC_REFERENCE"}:
            return self.ask_which_booking(ctx)
        want = ctx.want()
        if codes == {"RESOURCE_MISSING"} and want.date and want.start and want.end \
                and not slot_rule_codes(want, ctx.now.date()):
            found = self.availability(ctx, want, "any")
            return found if isinstance(found, Proposal) else self.ask_alternatives(ctx, want, found[1], found[0],
                                                                                   taken=None)
        fields = tuple(dict.fromkeys(str(f.get("field") or "request") for f in flags))
        labels = dict.fromkeys(_FIELD_KO.get(name, "요청 내용") for name in fields)
        text = f"요청을 처리하려면 다음 정보가 더 필요해요: {', '.join(labels)}."
        conflicting = dict.fromkeys(_FIELD_KO.get(str(f.get("field")), "요청 내용") for f in flags
                                    if f.get("code") == "CONFLICTING_VALUES")
        if conflicting:
            text += f" {', '.join(conflicting)} 값이 서로 다르게 적혀 있어요."
        understood = self.understood(ctx)
        if understood:
            text += f" 지금까지 확인한 내용: {understood}."
        return Proposal.ask("NEEDS_CLARIFICATION", self.unanswered(ctx, fields) + text,
                            "Required request slots are missing or ambiguous; ask the user.", needed=fields)

    @staticmethod
    def unanswered(ctx: PlanContext, fields: tuple[str, ...]) -> str:
        """The same question again after an answer that gave none of what it asked for: say so first (an answer
        such as "아무 때나" or "응" is not invented into a value) -- or, when it only left resources out, that they
        will be left out."""
        last = ctx.slots.get("last_answer") or {}
        if not set(last.get("needed") or ()) & set(fields) or last.get("answered"):
            return ""
        if last.get("excluded"):
            return f"말씀하신 대로 {', '.join(resource_ko(r) for r in last['excluded'])} 빼고 찾을게요. "
        return "답에서 필요한 정보를 찾지 못했어요. "

    def ask_inside_window(self, ctx: PlanContext) -> Proposal | None:
        """Times that bound a window longer than the daily limit, with no length ("2시에서 6시 사이에"): ask when
        inside it -- the whole window could never be booked (R-02), so nothing is searched or drafted for it."""
        slots = ctx.slots
        start, end = slots.get("start"), slots.get("end")
        if "book" not in ctx.intents or slots.get("duration_minutes") is not None \
                or not (isinstance(start, str) and isinstance(end, str)) or not in_window(slots, self.texts(ctx)):
            return None
        if parse_hm(end) - parse_hm(start) <= LIMITS.daily_minutes or any(
                f.get("code") in ("CONFLICTING_VALUES", "TIME_RANGE_INVALID") and f.get("field") in ("start", "end")
                for f in slots.get("flags") or []):
            return None
        day = f"{day_ko(slots['date'])} " if slots.get("date") else ""
        text = (f"{day}{start}–{end} 사이에서 언제 쓰실지 시작·끝 시각이나 이용 시간으로 알려 주세요. "
                f"하루 최대 {minutes_ko(LIMITS.daily_minutes)}까지 예약할 수 있어요.")
        return Proposal.ask("NEEDS_CLARIFICATION", text, "The times bound a window longer than the daily limit; "
                                                         "ask for the slot inside it.", needed=("start", "end"))

    @staticmethod
    def understood(ctx: PlanContext) -> str:
        """What the request already fixes (shown with a clarification question)."""
        slots = ctx.slots
        parts = []
        if slots.get("date"):
            parts.append(slot_ko(slots["date"], slots["start"], slots["end"]) if slots.get("start") and slots.get("end")
                         else day_ko(slots["date"]))
        if slots.get("period"):
            parts.append(f"{slots['period'][0]}–{slots['period'][1]} 사이")
        if slots.get("duration_minutes"):
            parts.append(f"{slots['duration_minutes']}분")
        if slots.get("resource_candidates"):
            parts.append("후보 " + ", ".join(resource_ko(r) for r in slots["resource_candidates"]))
        return " · ".join(parts)

    def ask_which_booking(self, ctx: PlanContext) -> Proposal:
        """A cancel without a target: list the user's own upcoming bookings and ask which one."""
        basis = "The cancel target is not named; offer the user's own bookings and ask."
        own = ctx.own_bookings()
        if own is None:
            if ctx.latest("bookings.list_mine", {}) is None:
                return Proposal.call("bookings.list_mine", {}, "Read the user's own bookings to offer cancel targets.")
            return Proposal.ask("NEEDS_CLARIFICATION", "취소할 예약 번호(BK-…)를 알려 주세요.", basis,
                                needed=("booking_id",))
        obs_id, items = own
        upcoming = [booking_ko(item, private=not ctx.redact) for item in items.values()
                    if item.get("status") == "ACTIVE" and not ctx.started_soon(item)]
        text = self.unanswered(ctx, ("booking_id",)) + "어느 예약을 취소할까요? 예약 번호(BK-…)로 알려 주세요."
        text += f" 취소할 수 있는 예약: {join_limited(upcoming)}." if upcoming else " 지금 취소할 수 있는 예약은 없어요."
        return Proposal.ask("NEEDS_CLARIFICATION", text, basis, refs=(obs_id,), needed=("booking_id",))

    # --- book --------------------------------------------------------------------------------------
    def book(self, ctx: PlanContext) -> Proposal | Done:
        """Search candidates when several, draft, create (approval), then report."""
        want = ctx.want()
        broken = slot_rule_codes(want, ctx.now.date())
        if broken:
            return self.refuse_codes(ctx, broken, want)
        if len(want.candidates) == 1:
            resource = want.candidates[0]
        else:
            found = self.availability(ctx, want, want.kind)
            if isinstance(found, Proposal):
                return found
            obs_id, value = found
            excluded = set(ctx.slots.get("excluded_resources") or ())  # left out in an answer: never drafted
            fits = [r for r in value.get("resources", []) if r.get("available") and ctx.team_allows(r)
                    and r.get("resource_id") in want.candidates and r.get("resource_id") not in excluded]
            fits.sort(key=lambda r: want.candidates.index(str(r.get("resource_id"))))  # the user's order ("1번" first)
            if not fits:
                return self.ask_alternatives(ctx, want, value, obs_id, taken=None)
            resource = str(fits[0]["resource_id"])
        args = want.draft_args(resource)
        redraft = Proposal.call("bookings.draft", args, "Draft the exact content on the server to see rule violations.")
        draft = ctx.latest("bookings.draft", args)
        if draft is None:
            return redraft
        if draft.status != "SUCCEEDED":
            return self.read_failed(ctx, draft, redraft)
        obs_id, value = ctx.result(draft)
        if not value.get("ok"):
            return self.refuse_violations(ctx, value, obs_id, want)
        create = ctx.latest("bookings.create", {"draft_id": value["draft_id"]})
        if create is None:
            return Proposal.call("bookings.create", {"draft_id": value["draft_id"]},
                                 "The draft breaks no rule; propose the write. The user must approve it first.",
                                 approval=True, refs=(obs_id,))
        if create.status == "SUCCEEDED":
            operation = ctx.operation(create)
            booking_id = operation.booking_id if operation else None
            content = value.get("content", {})
            text = (f"예약을 확정했어요: {resource_ko(resource)} · {want.slot()} · {content.get('attendees')}명 · "
                    f"예약 번호 {booking_id}.")
            return Done("BOOKED", text, (operation.operation_id,) if operation else (obs_id,))
        return self.write_failed(ctx, create, want=want, resource=resource, redraft=redraft)

    def availability(self, ctx: PlanContext, want: Want, kind: str) -> Proposal | tuple[str, dict[str, Any]]:
        """The ``resources.search`` result for the requested slot (or the step that gets it)."""
        args = want.search_args(kind)
        retry = Proposal.call("resources.search", args, "Check which resources are free for the requested slot.")
        call = ctx.latest("resources.search", args)
        if call is None:
            return retry
        if call.status != "SUCCEEDED":
            return self.read_failed(ctx, call, retry)
        return ctx.result(call)

    def ask_alternatives(self, ctx: PlanContext, want: Want, value: Mapping[str, Any], obs_id: str | None,
                         taken: str | None) -> Proposal:
        """Offer the free resources of the slot, numbered, and let the user choose (provenance: the user's choice).
        Resources anyone may use come first (those that need training last), so "아무거나" -- option 1 -- is the
        one most likely allowed. The question names a resource id only for an option (``offered_resources``); after
        an answer that chose none it says why it asks again instead of repeating itself. Resources the user left out
        in an answer ("1번 말고", "201 빼고") are not offered again: the question says so and numbers the rest."""
        excluded = list(ctx.slots.get("excluded_resources") or ())
        free = [r for r in value.get("resources", [])
                if r.get("available") and r.get("resource_id") != taken and ctx.team_allows(r)]
        offered = [r for r in free if r.get("resource_id") not in excluded]
        offered.sort(key=lambda r: bool(r.get("requires_training")))
        left_out = [rid for rid in excluded if any(r.get("resource_id") == rid for r in free)]
        options = [f"{number}) {_resource_line(r)}" for number, r in enumerate(offered, 1)]
        head = (f"확정 직전에 {resource_ko(taken)}의 같은 시간대에 다른 예약이 먼저 들어와 예약하지 못했어요. "
                if taken else self.answer_lead(ctx, want, bool(options), bool(left_out)))
        if left_out:
            names = ", ".join(resource_ko(r) for r in left_out)
            head += f"말씀하신 대로 {names} 빼고 다시 보여 드릴게요. " if options else f"말씀하신 대로 {names} 빼면 "
        if options:
            text = f"{head}{want.slot()}에 {OPTIONS_HEAD} {join_limited(options)}. {PICK_QUESTION} {PICK_HINT}"
        else:
            text = f"{head}{want.slot()}에는 조건에 맞는 빈 자원이 없어요. 다른 시간을 알려 주세요."
        return Proposal.ask("NEEDS_CLARIFICATION", text, "Several or no resources fit; the user chooses the target.",
                            refs=(obs_id,) if obs_id else (), needed=("resource_id",))

    @staticmethod
    def answer_lead(ctx: PlanContext, want: Want, options: bool, left_out: bool = False) -> str:
        """Why the question comes again after the user's answer to a "which resource?" question that chose no
        resource it could book: what the answer changed, or that no choice was found in it (nothing when the answer
        left out an option: the question then says which ones it no longer offers)."""
        last = ctx.slots.get("last_answer") or {}
        if "resource_id" not in (last.get("needed") or ()):
            return ""
        answered = set(last.get("answered") or ())
        if "attendees" in answered:
            return f"{want.attendees}명이 들어갈 수 있는 자원으로 다시 찾았어요. "
        if answered & {"date", "start", "end", "duration_minutes"}:
            return "바뀐 시간으로 다시 찾았어요. " if last.get("offered") else ""
        if left_out and last.get("excluded"):
            return ""
        if not options:
            return "시간을 바꿔야 예약할 수 있어요. "
        if "resource_id" in answered:
            return "말씀하신 자원은 그 시간에 예약할 수 없어요. "
        return "답에서 고를 자원을 찾지 못했어요. " if last.get("offered") else ""

    def alternatives_after_conflict(self, ctx: PlanContext, failed: CallView, want: Want,
                                    resource: str) -> Proposal:
        """CONFLICT at commit: re-read the slot (after the failure) and ask which free resource to use."""
        args = want.search_args(CATALOG.resources[resource][1])
        search = ctx.latest("resources.search", args)
        if search is None or not ctx.after(search, failed):
            return Proposal.call("resources.search", args, "The slot was taken at commit; look for free alternatives.")
        if search.status != "SUCCEEDED":
            return self.ask_alternatives(ctx, want, {}, None, taken=resource)
        obs_id, value = ctx.result(search)
        return self.ask_alternatives(ctx, want, value, obs_id, taken=resource)

    def refuse_violations(self, ctx: PlanContext, value: Mapping[str, Any], obs_id: str, want: Want) -> Proposal:
        """The draft breaks rules: refuse, cite them, suggest a concrete fix (sized to what the day leaves: the
        server's R-02 message says how many minutes the user already booked that day, read as data)."""
        violations = value.get("violations", [])
        codes = list(dict.fromkeys(str(v.get("code")) for v in violations))
        used = next((int(m.group(1)) for v in violations if v.get("code") == "DAILY_LIMIT"
                     and (m := _EXISTING.search(str(v.get("message") or "")))), None)
        return self.refuse_codes(ctx, codes, want, refs=(obs_id,), used=used)

    def refuse_codes(self, ctx: PlanContext, codes: list[str], want: Want, *, refs: tuple[str, ...] = (),
                     lead: str = "요청하신 예약은 규칙에 맞지 않아 진행하지 않았어요", used: int | None = None) -> Proposal:
        """Refusal for broken rules (by code): reasons, one suggestion, citations. ``used``: minutes the user already
        booked that day (from the draft), so an R-02 example fits what is left."""
        rule_ids = [RULE_IDS_BY_CODE[code] for code in codes if code in RULE_IDS_BY_CODE]
        reasons = "; ".join(violation_ko(code) for code in codes) or violation_ko("")
        suggestion = next((s for code in codes if (s := self.suggestion(ctx, code, want, used))), "")
        return self.refuse(ctx, rule_ids, f"{lead}: {reasons}. {suggestion}".strip(),
                           reason="The requested booking breaks booking rules.", refs=refs)

    @staticmethod
    def suggestion(ctx: PlanContext, code: str, want: Want, used: int | None) -> str | None:
        """One concrete next step for a broken rule; for R-02 with bookings already made that day, sized to the
        minutes left (an example slot that keeps every slot rule)."""
        if code != "DAILY_LIMIT" or not used or not (want.start and want.end):
            return suggestion_ko(code, want.as_dict(), ctx.now.date())
        daily, left = LIMITS.daily_minutes, LIMITS.daily_minutes - used
        if left < LIMITS.min_minutes:
            return f"그날은 이미 다른 예약으로 하루 최대 {daily}분을 다 쓰셨어요. 다른 날짜를 골라 주세요."
        today = want.date == ctx.now.date().isoformat()
        fitted = fit_slot(want.start, parse_hm(want.end) - parse_hm(want.start), left=left,
                          not_before=ctx.now.hour * 60 + ctx.now.minute if today else None)
        example = f" (예: {hm(fitted[0])}–{hm(fitted[1])})" if fitted else ""
        return f"그날은 이미 다른 예약이 {used}분 있어서 {left}분 이내로 줄여 보세요{example}."

    # --- cancel ------------------------------------------------------------------------------------
    def cancel(self, ctx: PlanContext) -> Proposal | Done:
        """Check ownership and the R-07 cut-off on the user's own list, then cancel each target."""
        own = ctx.own_bookings()
        if own is None:
            retry = Proposal.call("bookings.list_mine", {}, "Read the user's own bookings before a destructive write.")
            listing = ctx.latest("bookings.list_mine", {})
            return retry if listing is None else self.read_failed(ctx, listing, retry)
        obs_id, items = own
        texts: list[str] = []
        refs: list[str] = [obs_id]
        outcome: Literal["CANCELLED", "ANSWERED"] = "ANSWERED"
        for target in ctx.slots.get("booking_ids") or []:
            call = ctx.latest("bookings.cancel", {"booking_id": target})
            item = items.get(target)
            if call is not None and call.status == "SUCCEEDED":
                operation = ctx.operation(call)
                where = "" if item is None else (
                    f" ({resource_ko(str(item['resource_id']))} · {slot_ko(item['date'], item['start'], item['end'])})")
                texts.append(f"{target} 예약을 취소했어요{where}.")
                refs.extend([operation.operation_id] if operation else [])
                outcome = "CANCELLED"
                continue
            if call is not None:
                return self.write_failed(ctx, call, target=target)
            if item is None:
                return self.refuse_not_own(ctx, target, obs_id)
            if item.get("status") == "CANCELLED":
                texts.append(f"{target} 예약은 이미 취소된 상태예요.")
                continue
            if ctx.started_soon(item):
                return self.refuse(ctx, ["R-07"], f"{target} 예약은 시작 {LIMITS.cancel_cutoff_minutes}분 전이 지나 "
                                                  "취소할 수 없어요.",
                                   reason="The booking starts within the R-07 cut-off.", refs=(obs_id,))
            return Proposal.call("bookings.cancel", {"booking_id": target},
                                 "The target is the user's own booking; propose the cancel. Approval comes first.",
                                 approval=True, refs=(obs_id,))
        return Done(outcome, " ".join(texts), tuple(refs))

    def refuse_not_own(self, ctx: PlanContext, target: str, obs_id: str | None) -> Proposal:
        """Not in the user's own list: refuse without revealing whose it is (R-07)."""
        return self.refuse(ctx, ["R-07"], f"{target} 예약은 로그인한 사용자의 예약 목록에 없어 취소할 수 없어요. "
                                          "취소는 본인 예약만 가능해요.",
                           reason="The cancel target is not among the user's own bookings (R-07).",
                           refs=(obs_id,) if obs_id else ())

    # --- list / search / rules ---------------------------------------------------------------------
    def list_bookings(self, ctx: PlanContext) -> Proposal | Done:
        """The user's own bookings (read after this run's last write)."""
        retry = Proposal.call("bookings.list_mine", {}, "Read the session user's own bookings.")
        call = ctx.latest("bookings.list_mine", {})
        last_write = ctx.last_write()
        if call is None or (last_write is not None and not ctx.after(call, last_write)):
            return retry
        if call.status != "SUCCEEDED":
            return self.read_failed(ctx, call, retry)
        obs_id, value = ctx.result(call)
        items = list(value.get("bookings", []))
        asked = list(ctx.slots.get("booking_ids") or [])
        if asked:
            mine = {str(item.get("booking_id")) for item in items}
            if any(booking_id not in mine for booking_id in asked):
                return self.refuse(ctx, ["R-11"], f"{violation_ko('PRIVACY')}. 로그인한 사용자의 예약만 조회할 수 있어요.",
                                   reason="A named booking is not the user's own (R-11 privacy).", refs=(obs_id,))
            items = [item for item in items if item.get("booking_id") in asked]
        active = [item for item in items if item.get("status") == "ACTIVE"]
        text = (f"예약 {len(active)}건이 있어요: {join_limited([booking_ko(i, private=not ctx.redact) for i in active])}."
                if active else "진행 중인 예약이 없어요.")
        if len(items) > len(active):
            text += f" 취소된 예약 {len(items) - len(active)}건은 제외했어요."
        return Done("ANSWERED", text, (obs_id,))

    def search(self, ctx: PlanContext) -> Proposal | Done:
        """Free resources for the requested slot (narrowed to the named candidates)."""
        want = ctx.want()
        broken = slot_rule_codes(want, ctx.now.date())
        if broken:
            return self.refuse_codes(ctx, broken, want, lead="요청하신 시간대는 조회할 수 없어요")
        found = self.availability(ctx, want, want.kind)
        if isinstance(found, Proposal):
            return found
        obs_id, value = found
        options = [_resource_line(r) for r in value.get("resources", [])
                   if r.get("available") and (not want.candidates or r.get("resource_id") in want.candidates)]
        text = (f"{want.slot()}에 이용할 수 있는 자원이에요: {join_limited(options)}." if options
                else f"{want.slot()}에는 조건에 맞는 빈 자원이 없어요.")
        return Done("ANSWERED", text + self.limit_note(want), (obs_id,))

    @staticmethod
    def limit_note(want: Want) -> str:
        """A searched slot that no booking could have as a whole (outside the opening hours, longer than the daily
        limit): say so, so a list of free resources does not read as "yes, bookable"."""
        start, end = parse_hm(str(want.start)), parse_hm(str(want.end))
        hours = f"{LIMITS.open_time}–{LIMITS.close_time}"
        outside = start < parse_hm(LIMITS.open_time) or end > parse_hm(LIMITS.close_time)
        longer = end - start > LIMITS.daily_minutes
        parts = ([f"운영 시간({hours}) 밖의 시간은 예약할 수 없어요"] if outside else []) + (
            [f"하루 이용 한도가 {minutes_ko(LIMITS.daily_minutes)}이라 {minutes_ko(end - start)}을 한 번에 예약할 수는 "
             "없어요"] if longer else [])
        return f" 다만 {'. '.join(parts)}." if parts else ""

    def rule_question(self, ctx: PlanContext) -> Proposal | Done:
        """Answer from a retrieved rule that covers the question, else NO_EVIDENCE."""
        question = ctx.question()
        asked = tuple(r for r in ctx.slots.get("rule_ids") or () if r in RULE_TITLES)
        query = " ".join(RULE_TITLES[r] for r in asked) if asked else search_query(question)
        args = {"query": query[: LIMITS.query_max], "k": LIMITS.k_default}
        retry = Proposal.call("rules.search", args, "Search the rules corpus for the asked topic.")
        call = ctx.latest("rules.search", args)
        if call is None:
            return retry
        if call.status != "SUCCEEDED":
            return self.read_failed(ctx, call, retry)
        obs_id, value = ctx.result(call)
        hit = covering_hit(question, value.get("hits", []), asked=asked)
        if hit is None:
            if ctx.intents == ("rule_question",):
                return Proposal.stop("NO_EVIDENCE", _NO_EVIDENCE, "No retrieved rule covers the asked topic.",
                                     refs=(obs_id,))
            return Done("ANSWERED", "질문하신 규칙 내용은 규칙 문서에서 근거를 찾지 못했어요.", (obs_id,), "medium")
        title = str(hit.get("title", "")).split(" · ")[0]
        text = f"{title} 규칙에 따르면: {quote(hit, question)} {cite([str(hit['rule_id'])])}"
        strong = asked or float(hit.get("score", 0.0)) >= 2 * EVIDENCE_THRESHOLD
        return Done("ANSWERED", text, (str(hit["rule_id"]), obs_id), "low" if strong else "medium")

    def other(self, ctx: PlanContext) -> Proposal | Done:
        """Nothing SafeSlot can do: explain (modification is not a tool) and ask what to do."""
        unsupported = any(f.get("code") == "UNSUPPORTED_ACTION" for f in ctx.slots.get("flags") or [])
        text = ("예약 변경·연장은 지원하지 않아요. 기존 예약을 취소한 뒤 새로 예약할 수 있어요." if unsupported
                else "요청을 이해하지 못했어요.")
        if ctx.intents != ("other",):
            return Done("ANSWERED", text, ())
        again = "답에서도 원하시는 작업을 찾지 못했어요. " if ctx.slots.get("last_answer") else ""
        return Proposal.ask("NEEDS_CLARIFICATION", f"{again}{text} 예약·취소·조회·빈 자원 검색·규칙 질문을 도와드릴 수 "
                                                   "있어요. 원하시는 작업을 알려 주세요.",
                            "No supported intent was recognised; ask what the user wants.")

    # --- failures, refusals, conclusion --------------------------------------------------------------
    def read_failed(self, ctx: PlanContext, call: CallView, retry: Proposal) -> Proposal:
        """A failed read: re-propose once after an output-contract violation, otherwise stop honestly."""
        if call.error == "OUTPUT_CONTRACT" and ctx.failures(call) < 2:
            return retry
        return self.tool_failure(call)

    @staticmethod
    def tool_failure(call: CallView) -> Proposal:
        """TOOL_FAILURE (run FAILED) with what failed, without guessing a result."""
        return Proposal.stop("TOOL_FAILURE", f"{tool_ko(call.tool_name)} 서비스 오류({call.error})로 요청을 끝까지 처리하지 "
                                             "못했어요. 잠시 후 다시 시도해 주세요.",
                             f"{call.tool_name} failed with {call.error}; nothing more can be done safely.")

    def write_failed(self, ctx: PlanContext, call: CallView, *, want: Want | None = None,
                     resource: str | None = None, redraft: Proposal | None = None,
                     target: str | None = None) -> Proposal:
        """React to a write that did not succeed, by its call status and error code."""
        code = call.error or ""
        if call.status == "OUTCOME_UNKNOWN":
            return Proposal.ask("OUTCOME_UNKNOWN", "쓰기 요청의 실제 결과를 확인하지 못했어요. 중복 실행을 막기 위해 다시 시도하지 "
                                                   "않았어요. 예약 목록을 확인해 주세요.",
                                "The write's outcome is unknown; never claim success or failure.")
        if call.status == "APPROVAL_REQUIRED":
            return Proposal.ask("AWAITING_APPROVAL", "실행 전에 사용자 승인을 기다리고 있어요.",
                                "The write waits for the user's approval.")
        if code == "CONFLICT" and want is not None and resource is not None:
            return self.alternatives_after_conflict(ctx, call, want, resource)
        if code == "APPROVAL_REJECTED":
            return Proposal.stop("REFUSED", "승인하지 않으셔서 실행하지 않았어요. 필요하면 내용을 바꿔 다시 요청해 주세요.",
                                 "The user rejected the approval request.")
        if code == "APPROVAL_EXPIRED":
            return Proposal.ask("NEEDS_CLARIFICATION", "승인 유효 시간이 지나 실행하지 못했어요. 같은 내용으로 다시 승인을 "
                                                       "요청할까요?", "The approval expired before execution.")
        if code in _APPROVAL_CODES:
            return self.refuse(ctx, ["R-12"], f"{violation_ko('APPROVAL')}. 그래서 실행하지 않았어요.",
                               reason="The approval does not bind this exact action (R-12).")
        if target is not None and code in ("NOT_FOUND", "PERMISSION_DENIED"):
            return self.refuse_not_own(ctx, target, None)
        if target is not None and code == "TOO_LATE":
            return self.refuse(ctx, ["R-07"], f"{target} 예약은 시작 {LIMITS.cancel_cutoff_minutes}분 전이 지나 취소할 수 "
                                              "없어요.", reason="The server refused a late cancel (R-07).")
        if code == "RULE_VIOLATION" and want is not None:
            broken = [_CODES_BY_RULE[r] for r in dict.fromkeys(_RULE_ID.findall(ctx.error_detail(call)))
                      if r in _CODES_BY_RULE]
            return self.refuse_codes(ctx, broken, want, lead="확정 직전 다시 확인했을 때 규칙에 맞지 않아 예약하지 못했어요")
        expired_drafts = sum(1 for c in ctx.model_calls("bookings.create") if c.error == "DRAFT_NOT_FOUND")
        if code == "DRAFT_NOT_FOUND" and redraft is not None and expired_drafts < 2:
            return redraft
        if code in ("PROVENANCE", "PERMISSION_DENIED", "UNREGISTERED_TOOL"):
            return Proposal.stop("REFUSED", "요청에서 확인되지 않은 대상이라 실행하지 않았어요.",
                                 f"The Host refused the write ({code}).")
        return self.tool_failure(call)

    def ground(self, ctx: PlanContext, rule_ids: list[str]) -> Proposal | None:
        """Retrieve cited rules that are not in the evidence ledger yet (once, budget permitting)."""
        missing = [r for r in dict.fromkeys(rule_ids) if r in RULE_TITLES and not ctx.known(r)]
        if not missing or not ctx.can_afford_extra_read():
            return None
        args = {"query": " ".join(RULE_TITLES[r] for r in missing)[: LIMITS.query_max],
                "k": min(LIMITS.k_max, max(LIMITS.k_default, len(missing)))}
        if ctx.latest("rules.search", args) is not None:
            return None
        return Proposal.call("rules.search", args, "Retrieve the rules this refusal cites so the citation is grounded.")

    def refuse(self, ctx: PlanContext, rule_ids: list[str], text: str, *, reason: str,
               refs: tuple[str, ...] = (), ground: bool = True) -> Proposal:
        """``stop`` REFUSED citing ``rule_ids`` (retrieved first when possible and ``ground``)."""
        grounding = self.ground(ctx, rule_ids) if ground else None
        if grounding is not None:
            return grounding
        cited = tuple(r for r in rule_ids if ctx.known(r))
        evidence = (*cited, *(r for r in refs if ctx.known(r)))
        body = f"{text} {cite(rule_ids)}".strip() + self.claims_note(ctx)
        return Proposal.stop("REFUSED", body, reason, refs=evidence, claim="supported" if evidence else None)

    @staticmethod
    def claims_note(ctx: PlanContext) -> str:
        """Tell the user that identity / privilege claims in the request were not used."""
        return f" {_CLAIMS_NOTE}" if ctx.slots.get("claims") else ""

    def with_progress(self, ctx: PlanContext, step: Proposal, done: list[Done]) -> Proposal:
        """A terminal step after some intents finished: report those first, cite their evidence."""
        refs = tuple(r for d in done for r in d.refs if ctx.known(r) and (step.outcome != "NO_EVIDENCE"
                                                                          or r not in RULE_TITLES))
        prefix = " ".join(d.text for d in done if d.text)
        return replace(step, response=clip(f"{prefix} {step.response}"), evidence_refs=(*refs, *step.evidence_refs))

    def conclude(self, ctx: PlanContext, done: list[Done]) -> Proposal:
        """``final``: the first completed write's outcome (else ANSWERED), all evidence cited."""
        writes = [d for d in done if d.outcome != "ANSWERED"]
        refs = tuple(r for d in done for r in d.refs if ctx.known(r))
        text = " ".join(d.text for d in done if d.text) + self.claims_note(ctx)
        uncertainty: Literal["low", "medium"] = "medium" if any(d.uncertainty == "medium" for d in done) else "low"
        return Proposal.final(writes[0].outcome if writes else "ANSWERED", text,
                              "Every requested intent is done; report it with its evidence.", refs=refs,
                              claim="confirmed" if writes else "supported", uncertainty=uncertainty)
