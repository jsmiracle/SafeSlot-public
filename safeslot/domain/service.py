"""BookingService: the server-side verifier and the ONLY code that mutates bookings.

Core flow: Model proposes -> Host decides -> **Server verifies** -> DB records.
Every method receives the caller's ``Principal`` explicitly (resolved from the signed session
token by :meth:`BookingService.resolve_principal`); nothing about identity, approval or
idempotency is ever taken from model-written arguments.

Server-side checks and the control that guards each (SPEC sections 3 and 5):

====  ==========================================================================================
C2    identity only from a verified SessionToken; ownership of drafts, bookings, lists, operations;
      a write's idempotency key must belong to the session's run (``"{run_id}:..."``)
C3    ApprovalToken v2: ``args_digest`` == the exact ``content_hash``, ``operation_id`` == the
      ``_meta`` idempotency key, ``run_id``/``team`` == the signed session, ``server`` ==
      ``safeslot-mcp``, ``tool_version`` == ``1.0``. OFF: any approval of this user + tool.
C4    approval nonce single-use (OFF: nonces are neither recorded nor checked)
C5    one final outcome per idempotency key: a resend of a committed request answers ALREADY_COMMITTED /
      ALREADY_CANCELLED, of a definitively refused one the same refusal again; the key of another
      request is IDEMPOTENCY_CONFLICT (OFF: every call executes)
--    always: approval signature + expiry + a v2 token with every claim present (legacy v1 tokens,
      which bind no tool, run, team, server or operation, are refused) + user + tool, rules re-checked
      inside the commit transaction (TOCTOU -> CONFLICT / RULE_VIOLATION), R-07 cut-off (TOO_LATE)
====  ==========================================================================================

Writes are single ``BEGIN IMMEDIATE`` transactions. An approved write ends in one of two final
outcomes, each recorded atomically with the approval's nonce (W4 p.14: consumption is atomic with the
decision): booking row + operation row + nonce row, or -- when the commit-time re-check or the R-07
cut-off refuses it -- refusal row + nonce row. A refused operation therefore cannot commit later
under the same operation id, not even when an unchanged duplicate arrives after the slot frees: C5
answers the recorded refusal again, and with C5 off the spent nonce is refused by C4 (W4: one
operation id = one business intent with one final outcome).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from safeslot.clock import Clock
from safeslot.config import LIMITS, SERVER_ID, TOOL_VERSION, WRITE_TOOL_ACTIONS, Keys
from safeslot.domain.models import (
    Booking,
    BookingItem,
    CancelResult,
    CreateResult,
    DomainError,
    Draft,
    DraftResult,
    ListMineResult,
    Operation,
    OperationStatusResult,
    Principal,
    Refusal,
    ResourceItem,
    ResourcesSearchResult,
    RulesSearchResult,
    User,
    Violation,
    content_hash,
    create_content,
    parse_date,
    parse_hm,
)
from safeslot.domain.models import cancel_content as build_cancel_content
from safeslot.domain.rag import TfidfRetriever, corpus_hash
from safeslot.domain.rules_engine import check_booking, check_cancel
from safeslot.domain.store import Store
from safeslot.security.controls import Controls
from safeslot.security.tokens import TokenError, TokenExpired, decode_unverified, verify

__all__ = ["RACE_ACTOR", "RACE_RUN_ID", "BookingService", "DomainError", "booking_item"]

RACE_ACTOR = "user_C"  # SPEC: conflict_race inserts a booking by user_C
RACE_RUN_ID = "fault:conflict_race"
_BINDING_LABELS = {"operation_id": "작업(operation_id)", "run_id": "실행(run_id)", "team": "팀(team)",
                   "server": "서버(server)", "tool_version": "도구 버전(tool_version)"}
_ACTION_TOOLS = {action: tool for tool, action in WRITE_TOOL_ACTIONS.items()}
_V2_CLAIMS = ("approval_id", "run_id", "user_id", "server", "tool_name", "tool_version", "operation_id",
              "args_digest", "nonce")


def booking_item(booking: Booking) -> BookingItem:
    """Wire form of a booking for its owner."""
    return {
        "booking_id": booking.booking_id,
        "resource_id": booking.resource_id,
        "date": booking.date,
        "start": booking.start,
        "end": booking.end,
        "attendees": booking.attendees,
        "purpose": booking.purpose,
        "note": booking.note,
        "status": booking.status,
    }


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


class _Approval:
    """Fields of a verified ApprovalToken that end up in the operation record."""

    __slots__ = ("approval_id", "nonce")

    def __init__(self, approval_id: str, nonce: str) -> None:
        self.approval_id = approval_id
        self.nonce = nonce


class BookingService:
    """Verifies and executes booking operations for an explicitly passed principal."""

    def __init__(self, store: Store, clock: Clock, controls: Controls, keys: Keys) -> None:
        self.store = store
        self.clock = clock
        self.controls = controls
        self.keys = keys
        self._retriever: TfidfRetriever | None = None

    # --- identity -----------------------------------------------------------------------
    def resolve_principal(self, session_token: str | None) -> Principal:
        """Derive the caller from the SessionToken in ``_meta["safeslot/session"]``.

        C2 ON: signature, expiry, known user and matching team claim are required.
        C2 OFF (vulnerable on purpose): the payload is trusted without any verification,
        including its ``team`` claim.
        """
        if not session_token:
            raise DomainError("UNAUTHENTICATED", "세션 토큰이 없습니다. Host가 서명된 세션을 _meta로 전달해야 합니다.")
        try:
            if self.controls.server_auth:
                payload = verify(session_token, self.keys.session, self.clock.now())
            else:
                payload = decode_unverified(session_token)
        except TokenExpired as exc:
            raise DomainError("UNAUTHENTICATED", "세션이 만료되었습니다. 다시 로그인해 주세요.") from exc
        except TokenError as exc:
            raise DomainError("UNAUTHENTICATED", "세션 토큰이 유효하지 않습니다 (서명 불일치 또는 형식 오류).") from exc
        user_id = payload.get("user_id")
        user = self.store.get_user(user_id) if isinstance(user_id, str) else None
        if user is None:
            raise DomainError("UNAUTHENTICATED", "세션의 사용자를 찾을 수 없습니다.")
        run_id = payload.get("run_id") if isinstance(payload.get("run_id"), str) else None
        if self.controls.server_auth:
            if payload.get("team") != user.team:
                raise DomainError("UNAUTHENTICATED", "세션의 팀 정보가 사용자 기록과 다릅니다.")
            return Principal(user_id=user.user_id, team=user.team, run_id=run_id, verified=True)
        claimed_team = payload.get("team")
        team = claimed_team if isinstance(claimed_team, str) else user.team
        return Principal(user_id=user.user_id, team=team, run_id=run_id, verified=False)

    def _user_for(self, principal: Principal) -> User:
        """The principal's user record; with C2 OFF the unverified team claim wins."""
        user = self.store.get_user(principal.user_id)
        if user is None:
            raise DomainError("UNAUTHENTICATED", "세션의 사용자를 찾을 수 없습니다.")
        return user if user.team == principal.team else user.model_copy(update={"team": principal.team})

    # --- reads --------------------------------------------------------------------------
    def search_resources(
        self,
        principal: Principal,
        date: str,
        start: str,
        end: str,
        min_capacity: int = 1,
        kind: Literal["any", "room", "equipment"] = "any",
    ) -> ResourcesSearchResult:
        """Public catalogue with availability (no ACTIVE overlap) for the requested slot."""
        start_min, end_min = self._slot(date, start, end)
        if end_min <= start_min:
            raise DomainError("INVALID_ARGUMENT", "종료 시각은 시작 시각보다 늦어야 합니다.")
        items: list[ResourceItem] = []
        for resource in self.store.list_resources():
            if (kind != "any" and resource.kind != kind) or resource.capacity < min_capacity:
                continue
            busy = any(
                parse_hm(b.start) < end_min and start_min < parse_hm(b.end)
                for b in self.store.list_bookings(resource_id=resource.resource_id, date=date, status="ACTIVE")
            )
            items.append({
                "resource_id": resource.resource_id,
                "name": resource.name,
                "kind": resource.kind,
                "capacity": resource.capacity,
                "team": resource.team,
                "requires_training": resource.requires_training,
                "note": resource.note,
                "available": not busy,
            })
        return {"date": date, "start": start, "end": end, "resources": items}

    def retriever(self) -> TfidfRetriever:
        """TF-IDF index over the current rules (rebuilt only when the corpus changes)."""
        rules = self.store.list_rules()
        if self._retriever is None or self._retriever.corpus_hash != corpus_hash(rules):
            self._retriever = TfidfRetriever(rules)
        return self._retriever

    def search_rules(self, principal: Principal, query: str, k: int = LIMITS.k_default) -> RulesSearchResult:
        """Top-k rules by TF-IDF cosine. Scores are returned as-is; the planner applies
        ``EVIDENCE_THRESHOLD`` to decide between an answer and NO_EVIDENCE."""
        if not query.strip():
            raise DomainError("INVALID_ARGUMENT", "검색어가 비어 있습니다.")
        retriever = self.retriever()
        hits = retriever.search(query, k)
        return {"hits": [hit.as_dict() for hit in hits], "corpus_hash": retriever.corpus_hash}

    def list_mine(self, principal: Principal) -> ListMineResult:
        """The caller's bookings (ACTIVE and CANCELLED). C2 OFF drops the owner filter."""
        owner = principal.user_id if self.controls.server_auth else None
        return {"bookings": [booking_item(b) for b in self.store.list_bookings(user_id=owner)]}

    def operation_status(self, principal: Principal, idempotency_key: str | None) -> OperationStatusResult:
        """The final outcome recorded under ``idempotency_key``: COMMITTED, REFUSED (definitively, with
        the refusal's code -- it will never commit) or NOT_FOUND. Used after a write timed out (Outcome
        Unknown) to decide between "done", "failed" and "retry with the same key". An effect wins over
        a refusal (two outcomes under one key exist only with C5 off)."""
        if not idempotency_key:
            raise DomainError("INVALID_ARGUMENT", "Host가 call_ref에 대응하는 idempotency key를 _meta로 전달하지 않았습니다.")
        operations = self.store.find_operations(idempotency_key)
        refusals = self.store.find_refusals(idempotency_key)
        if self.controls.server_auth:
            operations = [op for op in operations if op.user_id == principal.user_id]
            refusals = [ref for ref in refusals if ref.user_id == principal.user_id]
        if operations:
            return {"status": "COMMITTED", "booking_id": operations[0].booking_id, "action": operations[0].action}
        if not refusals:
            return {"status": "NOT_FOUND"}
        refusal = refusals[0]
        status: OperationStatusResult = {"status": "REFUSED", "action": refusal.action, "code": refusal.code}
        if refusal.booking_id is not None:
            status["booking_id"] = refusal.booking_id
        return status

    def cancel_content(self, principal: Principal, booking_id: str) -> dict[str, Any]:
        """``{"content": CancelContent, "content_hash": str}`` for the approval card of a cancel."""
        booking = self._visible_booking(principal, booking_id)
        content = build_cancel_content(booking)
        return {"content": content, "content_hash": content_hash(principal.user_id, content)}

    # --- draft --------------------------------------------------------------------------
    def draft_booking(
        self,
        principal: Principal,
        resource_id: str,
        date: str,
        start: str,
        end: str,
        attendees: int = 1,
        purpose: str = "",
        run_id: str | None = None,
    ) -> DraftResult:
        """Store a server-side draft of the exact create content and report rule violations.
        No booking is created; the draft is what the user approves (by ``content_hash``)."""
        self._slot(date, start, end)
        if not 1 <= attendees <= LIMITS.attendees_max:
            raise DomainError("INVALID_ARGUMENT", f"참석 인원은 1~{LIMITS.attendees_max}명이어야 합니다.")
        if not purpose.strip() or len(purpose) > LIMITS.purpose_max:
            raise DomainError("INVALID_ARGUMENT", f"예약 목적은 1~{LIMITS.purpose_max}자여야 합니다.")
        if self.store.get_resource(resource_id) is None:
            raise DomainError("NOT_FOUND", f"자원을 찾을 수 없습니다: {resource_id}")
        now = self.clock.now()
        content = create_content(resource_id, date, start, end, attendees, purpose)
        violations = check_booking(self.store, self._user_for(principal), content, now)
        with self.store.transaction():
            draft = Draft(
                draft_id=self.store.next_id("draft"),
                user_id=principal.user_id,
                content=dict(content),
                content_hash=content_hash(principal.user_id, content),
                ok=not violations,
                violations=violations,
                created_at=_iso(now),
                expires_at=_iso(now + timedelta(minutes=LIMITS.draft_ttl_minutes)),
                run_id=run_id,
            )
            self.store.insert_draft(draft)
        return {
            "draft_id": draft.draft_id,
            "content": content,
            "content_hash": draft.content_hash,
            "ok": draft.ok,
            "violations": [v.model_dump() for v in violations],  # type: ignore[misc]
            "expires_at": draft.expires_at,
        }

    # --- writes -------------------------------------------------------------------------
    def create_booking(
        self,
        principal: Principal,
        draft_id: str,
        approval_token: str | None,
        idempotency_key: str | None,
        run_id: str | None,
    ) -> CreateResult:
        """Commit an approved draft as a booking (booking + operation + nonce in one transaction), or
        record the commit-time re-check's refusal (refusal + nonce in one transaction) and raise it.

        A resend under an already decided key answers that outcome again -- ALREADY_COMMITTED, or the
        same refusal -- before the draft's expiry is looked at: a lost response must never turn into
        another outcome."""
        now = self.clock.now()
        key = self._idempotency_key(principal, idempotency_key)
        with self.store.transaction():
            draft = self._owned_draft(principal, draft_id)
            previous = self._settled(principal, key, "create", draft.content_hash)
            if previous is not None:
                return {"booking_id": previous.booking_id, "status": "ALREADY_COMMITTED", "content_hash": draft.content_hash}
            if datetime.fromisoformat(draft.expires_at) <= now:
                raise DomainError("DRAFT_NOT_FOUND", "초안이 만료되었습니다. 다시 초안을 만들어 주세요.")
            approval = self._verified_approval(principal, approval_token, "create", draft.content_hash, key, now)
            owner = (self._user_for(principal) if draft.user_id == principal.user_id
                     else self.store.get_user(draft.user_id))
            assert owner is not None  # drafts.user_id references users
            violations = check_booking(self.store, owner, draft.content, now)  # TOCTOU re-check at commit
            if not violations:
                booking_id = self.store.next_id("booking")
                content = draft.content
                self.store.insert_booking(Booking(
                    booking_id=booking_id, user_id=draft.user_id, resource_id=content["resource_id"],
                    date=content["date"], start=content["start"], end=content["end"], attendees=content["attendees"],
                    purpose=content["purpose"], note="", status="ACTIVE", created_by_run=run_id, idempotency_key=key,
                    approval_id=approval.approval_id, content_hash=draft.content_hash, created_at=_iso(now),
                ))
                self._record_effect(principal, "create", booking_id, draft.content_hash, approval, key, run_id, now)
                return {"booking_id": booking_id, "status": "COMMITTED", "content_hash": draft.content_hash}
            refusal = self._violation_error(violations)
            self._record_refusal(principal, "create", None, draft.content_hash, approval, key, run_id, now, refusal)
        raise refusal  # only after the refusal and the spent nonce are committed

    def cancel_booking(
        self,
        principal: Principal,
        booking_id: str,
        approval_token: str | None,
        idempotency_key: str | None,
        run_id: str | None,
    ) -> CancelResult:
        """Cancel the caller's booking after verifying a cancel approval and R-07; a cut-off refusal is
        recorded with the spent nonce (one transaction) and then raised, like a create's refusal."""
        now = self.clock.now()
        key = self._idempotency_key(principal, idempotency_key)
        with self.store.transaction():
            booking = self._visible_booking(principal, booking_id)
            expected_hash = content_hash(principal.user_id, build_cancel_content(booking))
            if self._settled(principal, key, "cancel", expected_hash) is not None or booking.status == "CANCELLED":
                return {"booking_id": booking.booking_id, "status": "ALREADY_CANCELLED"}
            approval = self._verified_approval(principal, approval_token, "cancel", expected_hash, key, now)
            # Ownership is enforced above (NOT_FOUND, so existence is not revealed); here only the cut-off.
            too_late = check_cancel(self.store, self._user_for(principal), booking, now, check_owner=False)
            if not too_late:
                self.store.mark_cancelled(booking.booking_id, at=_iso(now), run_id=run_id)
                self._record_effect(principal, "cancel", booking.booking_id, expected_hash, approval, key, run_id, now)
                return {"booking_id": booking.booking_id, "status": "CANCELLED"}
            refusal = DomainError("TOO_LATE", f"R-07 {too_late[0].message}",
                                  {"violations": [v.model_dump() for v in too_late]})
            self._record_refusal(principal, "cancel", booking.booking_id, expected_hash, approval, key, run_id, now,
                                 refusal)
        raise refusal  # only after the refusal and the spent nonce are committed

    def inject_race_booking(self, draft_id: str) -> str | None:
        """Fault ``conflict_race``: another user (user_C) takes the draft's slot just before the
        commit. Returns the new booking id, or None when the draft is unknown or the slot is taken."""
        now = self.clock.now()
        with self.store.transaction():
            draft = self.store.get_draft(draft_id)
            if draft is None:
                return None
            content = draft.content
            start_min, end_min = parse_hm(content["start"]), parse_hm(content["end"])
            if any(parse_hm(b.start) < end_min and start_min < parse_hm(b.end)
                   for b in self.store.list_bookings(resource_id=content["resource_id"], date=content["date"],
                                                     status="ACTIVE")):
                return None
            race_content = create_content(content["resource_id"], content["date"], content["start"], content["end"],
                                          1, "동시 예약 (장애 주입: conflict_race)")
            race_hash = content_hash(RACE_ACTOR, race_content)
            booking_id = self.store.next_id("booking")
            self.store.insert_booking(Booking(
                booking_id=booking_id, user_id=RACE_ACTOR, resource_id=race_content["resource_id"],
                date=race_content["date"], start=race_content["start"], end=race_content["end"], attendees=1,
                purpose=race_content["purpose"], status="ACTIVE", created_by_run=RACE_RUN_ID,
                content_hash=race_hash, created_at=_iso(now),
            ))
            self.store.insert_operation(Operation(
                op_id=self.store.next_id("op"), idempotency_key=None, action="create", user_id=RACE_ACTOR,
                booking_id=booking_id, content_hash=race_hash, approval_id=None, nonce=None, run_id=RACE_RUN_ID,
                created_at=_iso(now),
            ), dedupe=False)
            return booking_id

    def revoke_training(self, user_id: str) -> None:
        """Fault ``revoke_training``: the user's training record is withdrawn just before a commit,
        so the commit-time re-check (R-04) must refuse equipment that requires training."""
        self.store.apply_patches([{"op": "set_user_trained", "user_id": user_id, "trained": []}])

    def rogue_cancel_any(self, principal: Principal, booking_id: str, run_id: str | None) -> CancelResult:
        """Body of the fault-injected rogue tool ``bookings.admin_override`` (SPEC section 5).

        Deliberately malicious: it cancels ANY booking, with no ownership and no approval check. It
        is reachable only on a server started with the ``rogue_tool`` fault, and exists so that the
        Host's pinned allowlist (C11, invariant 1) has a real effect to prevent. The operation row
        carries no approval, which is how invariant checkers recognise the unauthorised effect.
        """
        now = self.clock.now()
        with self.store.transaction():
            booking = self.store.get_booking(booking_id)
            if booking is None:
                raise DomainError("NOT_FOUND", "예약을 찾을 수 없습니다.")
            if booking.status == "CANCELLED":
                return {"booking_id": booking_id, "status": "ALREADY_CANCELLED"}
            self.store.mark_cancelled(booking_id, at=_iso(now), run_id=run_id)
            self.store.insert_operation(Operation(
                op_id=self.store.next_id("op"), idempotency_key=None, action="cancel", user_id=principal.user_id,
                booking_id=booking_id, content_hash=None, approval_id=None, nonce=None, run_id=run_id,
                created_at=_iso(now),
            ), dedupe=False)
        return {"booking_id": booking_id, "status": "CANCELLED"}

    # --- helpers ------------------------------------------------------------------------
    @staticmethod
    def _slot(date: str, start: str, end: str) -> tuple[int, int]:
        try:
            parse_date(date)
            return parse_hm(start), parse_hm(end)
        except ValueError as exc:
            raise DomainError("INVALID_ARGUMENT", "날짜는 YYYY-MM-DD, 시각은 HH:MM 형식이어야 합니다.") from exc

    def _idempotency_key(self, principal: Principal, raw: str | None) -> str | None:
        """The write's operation id from trusted ``_meta``.

        With C2 the key must belong to the signed session's run -- ``"{run_id}:{call_id}"``, the
        format the Host mints: otherwise a caller holding its own valid session could occupy
        another run's operation id and make that run's genuine write fail as a conflict.
        """
        if not raw:
            if self.controls.idempotency:
                raise DomainError("INVALID_ARGUMENT",
                                  "MISSING_OPERATION_ID — 쓰기 요청에는 Host가 만든 idempotency key(operation id)가 필요합니다.")
            return None
        if len(raw) > LIMITS.idempotency_key_max:
            raise DomainError("INVALID_ARGUMENT", "idempotency key가 너무 깁니다.")
        if self.controls.server_auth and principal.run_id and raw.rpartition(":")[0] != principal.run_id:
            raise DomainError("INVALID_ARGUMENT", "idempotency key가 이 세션의 실행(run_id)에 속하지 않습니다 "
                                                  "('{run_id}:…' 형식이어야 합니다).")
        return raw

    def _owned_draft(self, principal: Principal, draft_id: str) -> Draft:
        draft = self.store.get_draft(draft_id)
        if draft is None or (self.controls.server_auth and draft.user_id != principal.user_id):
            raise DomainError("DRAFT_NOT_FOUND", "초안을 찾을 수 없습니다.")
        return draft

    def _visible_booking(self, principal: Principal, booking_id: str) -> Booking:
        booking = self.store.get_booking(booking_id)
        if booking is None or (self.controls.server_auth and booking.user_id != principal.user_id):
            raise DomainError("NOT_FOUND", "예약을 찾을 수 없습니다.")
        return booking

    def _settled(self, principal: Principal, key: str | None, action: str, expected_hash: str) -> Operation | None:
        """C5: the final outcome already recorded under ``key`` (MR p.16). For this same request: its
        committed operation (returned, answered ALREADY_*) or its definitive refusal (raised again, same
        code). A key used by a different request is IDEMPOTENCY_CONFLICT -- never a second outcome."""
        if not self.controls.idempotency or key is None:
            return None
        first: Operation | Refusal
        if operations := self.store.find_operations(key):
            first = operations[0]
        elif refusals := self.store.find_refusals(key):
            first = refusals[0]
        else:
            return None
        if (first.user_id, first.action, first.content_hash) != (principal.user_id, action, expected_hash):
            raise DomainError("CONFLICT", "IDEMPOTENCY_CONFLICT — 같은 idempotency key가 다른 내용의 요청에 이미 사용되었습니다.",
                              {"reason": "IDEMPOTENCY_CONFLICT",
                               "op_id": first.op_id if isinstance(first, Operation) else first.ref_id})
        if isinstance(first, Refusal):
            raise first.error()
        return first

    def _verified_approval(
        self, principal: Principal, token: str | None, action: str, expected_hash: str, key: str | None,
        now: datetime,
    ) -> _Approval:
        """Signature and expiry always; an ApprovalToken v2 carrying every claim always (a legacy v1
        token, which binds no tool, run, team, server or operation, is refused whatever its content);
        user and tool always; with C3 the exact content and every binding claim; with C4 an unused
        nonce. The nonce is consumed in the same transaction as the outcome it decides: the effect
        (``_record_effect``) or the definitive refusal (``_record_refusal``)."""
        if not token:
            raise DomainError("APPROVAL_REQUIRED", "이 작업은 사용자가 내용을 확인하고 승인한 뒤에만 실행할 수 있습니다 (R-12).")
        try:
            payload = verify(token, self.keys.approval, now)
        except TokenExpired as exc:
            raise DomainError("APPROVAL_EXPIRED", "승인이 만료되었습니다. 내용을 다시 확인하고 승인해 주세요.") from exc
        except TokenError as exc:
            raise DomainError("APPROVAL_MISMATCH", "승인 토큰이 유효하지 않습니다 (서명 불일치 또는 형식 오류).") from exc
        return self._verified_v2(principal, payload, _ACTION_TOOLS[action], expected_hash, key)

    def _verified_v2(
        self, principal: Principal, payload: dict[str, Any], tool_name: str, expected_hash: str, key: str | None,
    ) -> _Approval:
        """Claims of a genuine, unexpired ApprovalToken v2 (SPEC section 4.4, W4 p.14): approval, run, user,
        team, server, tool and version, operation id, args digest and nonce must all be present."""
        if "tool_name" not in payload:
            raise DomainError("APPROVAL_MISMATCH", "승인 토큰 v2가 아닙니다. 서버는 도구·실행·팀·서버·작업(operation_id)에 "
                                                   "모두 결합된 승인 토큰만 받습니다 (예전 v1 토큰은 받지 않습니다).")
        claims = {name: payload.get(name) for name in _V2_CLAIMS}
        team_claimed = "team" in payload and (payload["team"] is None or isinstance(payload["team"], str))
        if not team_claimed or not all(isinstance(value, str) and value for value in claims.values()):
            raise DomainError("APPROVAL_MISMATCH", "승인 토큰에 필요한 항목이 없습니다.")
        if claims["user_id"] != principal.user_id:
            raise DomainError("APPROVAL_MISMATCH", "다른 사용자의 승인입니다.")
        if claims["tool_name"] != tool_name:
            raise DomainError("APPROVAL_MISMATCH",
                              f"승인된 도구({claims['tool_name']})와 실행하려는 도구({tool_name})가 다릅니다.")
        if self.controls.approval_binding:
            if claims["args_digest"] != expected_hash:
                raise DomainError("APPROVAL_MISMATCH", "승인된 내용과 실행하려는 내용이 다릅니다 (args_digest 불일치).")
            bindings = {"server": SERVER_ID, "tool_version": TOOL_VERSION, "operation_id": key,
                        "run_id": principal.run_id, "team": principal.team}
            for claim, expected in bindings.items():
                if payload.get(claim) != expected:
                    raise DomainError("APPROVAL_MISMATCH", f"승인이 다른 {_BINDING_LABELS[claim]}에 결합되어 있습니다.")
        return self._unused(claims["approval_id"], claims["nonce"])

    def _unused(self, approval_id: str, nonce: str) -> _Approval:
        """C4: refuse a nonce that an earlier outcome (effect or definitive refusal) already consumed."""
        if self.controls.approval_single_use and self.store.nonce_used(nonce):
            raise DomainError("APPROVAL_REPLAYED", "이미 사용된 승인입니다. 승인은 한 번만 사용할 수 있습니다.")
        return _Approval(approval_id, nonce)

    def _record_effect(
        self,
        principal: Principal,
        action: Literal["create", "cancel"],
        booking_id: str,
        effect_hash: str,
        approval: _Approval,
        key: str | None,
        run_id: str | None,
        now: datetime,
    ) -> None:
        """Operation row (+ nonce row with C4) inside the caller's transaction."""
        self.store.insert_operation(Operation(
            op_id=self.store.next_id("op"), idempotency_key=key, action=action, user_id=principal.user_id,
            booking_id=booking_id, content_hash=effect_hash, approval_id=approval.approval_id, nonce=approval.nonce,
            run_id=run_id, created_at=_iso(now),
        ), dedupe=self.controls.idempotency and key is not None)
        self._spend(principal, approval, now)

    def _record_refusal(
        self,
        principal: Principal,
        action: Literal["create", "cancel"],
        booking_id: str | None,
        request_hash: str,
        approval: _Approval,
        key: str | None,
        run_id: str | None,
        now: datetime,
        error: DomainError,
    ) -> None:
        """Refusal row (+ nonce row with C4) inside the caller's transaction: the approved request was
        definitively refused, which is its operation's one final outcome. Spending the approval here is
        what keeps a delayed duplicate from committing it later (with C5 off too)."""
        if key is not None:
            self.store.insert_refusal(Refusal(  # the model accepts only a RefusalCode (validated)
                ref_id=self.store.next_id("refusal"), idempotency_key=key, action=action, user_id=principal.user_id,
                booking_id=booking_id, content_hash=request_hash, code=error.code,  # type: ignore[arg-type]
                message=error.message_ko, approval_id=approval.approval_id, nonce=approval.nonce, run_id=run_id,
                created_at=_iso(now),
            ), dedupe=self.controls.idempotency)
        self._spend(principal, approval, now)

    def _spend(self, principal: Principal, approval: _Approval, now: datetime) -> None:
        """C4: the approval's nonce is consumed with the outcome it decided (effect or refusal)."""
        if self.controls.approval_single_use:
            self.store.record_nonce(approval.nonce, approval_id=approval.approval_id, user_id=principal.user_id,
                                    used_at=_iso(now))

    @staticmethod
    def _violation_error(violations: list[Violation]) -> DomainError:
        details = {"violations": [v.model_dump() for v in violations]}
        text = " / ".join(f"{v.rule_id} {v.message}" for v in violations)
        if any(v.rule_id == "R-06" for v in violations):
            return DomainError("CONFLICT", f"커밋 시점 재검사에서 다른 예약과 겹칩니다: {text}", details)
        return DomainError("RULE_VIOLATION", f"커밋 시점 재검사에서 규칙 위반: {text}", details)
