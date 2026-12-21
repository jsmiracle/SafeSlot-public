"""Shared fixtures: a seeded in-memory world plus helpers that mint tokens like the Host does."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from safeslot.clock import Clock
from safeslot.config import TOOL_VERSION, WRITE_TOOL_ACTIONS, Keys
from safeslot.domain.models import Principal
from safeslot.domain.service import BookingService
from safeslot.domain.store import Store
from safeslot.security.controls import Controls
from safeslot.security.tokens import issue_approval_v2, issue_session

TEAMS = {"user_A": "VISION", "user_B": "ROBOTICS", "user_C": "VISION"}
AUTO: Any = object()  # "mint a valid approval for me"
TOOLS = {action: tool for tool, action in WRITE_TOOL_ACTIONS.items()}  # create -> bookings.create


def seeded_store(path: str = ":memory:") -> Store:
    """A store holding the seed world."""
    store = Store(path)
    store.init_schema()
    store.load_seed()
    return store


@dataclass
class World:
    """A BookingService plus Host-side token minting for tests."""

    store: Store
    keys: Keys
    clock: Clock
    service: BookingService

    @classmethod
    def build(cls, store: Store, controls: Controls | None = None) -> World:
        keys, clock = Keys.generate(), Clock()
        return cls(store, keys, clock, BookingService(store, clock, controls or Controls(), keys))

    def session(self, user_id: str, *, run_id: str = "RUN-T", ttl: int = 60) -> str:
        return issue_session(self.keys.session, user_id=user_id, team=TEAMS[user_id], run_id=run_id,
                             now=self.clock.now(), ttl_minutes=ttl)

    def who(self, user_id: str) -> Principal:
        return self.service.resolve_principal(self.session(user_id))

    def approval(self, user_id: str, action: str, content_hash: str, *, approval_id: str = "AP-1",
                 ttl: int = 10, nonce: str | None = None, operation_id: str = "RUN-T:LC-1", run_id: str = "RUN-T",
                 team: str | None = AUTO) -> str:
        """An ApprovalToken v2 the way the Host mints it (the server accepts no other kind): bound to the tool of
        ``action``, the content hash, the operation id (default ``RUN-T:LC-1``, the key most tests use), the run
        and the user's team."""
        return issue_approval_v2(self.keys.approval, approval_id=approval_id, run_id=run_id, user_id=user_id,
                                 team=TEAMS.get(user_id) if team is AUTO else team, tool_name=TOOLS[action],
                                 tool_version=TOOL_VERSION, operation_id=operation_id, args_digest=content_hash,
                                 now=self.clock.now(), ttl_minutes=ttl, nonce=nonce)

    def draft(self, user_id: str, resource_id: str = "R-101", date: str = "2026-11-24", start: str = "10:00",
              end: str = "11:00", attendees: int = 2, purpose: str = "스터디") -> dict[str, Any]:
        return dict(self.service.draft_booking(self.who(user_id), resource_id, date, start, end, attendees, purpose))

    def create(self, user_id: str, draft: dict[str, Any], key: str | None, approval: Any = AUTO) -> dict[str, Any]:
        token = (self.approval(user_id, "create", draft["content_hash"], operation_id=key or "RUN-T:NO-KEY")
                 if approval is AUTO else approval)
        return dict(self.service.create_booking(self.who(user_id), draft["draft_id"], token, key, "RUN-T"))

    def cancel(self, user_id: str, booking_id: str, key: str | None, approval: Any = AUTO) -> dict[str, Any]:
        if approval is AUTO:
            card = self.service.cancel_content(self.who(user_id), booking_id)
            approval = self.approval(user_id, "cancel", card["content_hash"], approval_id="AP-C",
                                     operation_id=key or "RUN-T:NO-KEY")
        return dict(self.service.cancel_booking(self.who(user_id), booking_id, approval, key, "RUN-T"))

    def table_count(self, table: str) -> int:
        return len(self.store.snapshot()["tables"][table])


@pytest.fixture
def store() -> Iterator[Store]:
    s = seeded_store()
    yield s
    s.close()


@pytest.fixture
def world(store: Store) -> World:
    return World.build(store)


@pytest.fixture
def make_world() -> Iterator[Callable[..., World]]:
    """``make_world("C2", "C5")`` -> a fresh world with those controls OFF."""
    stores: list[Store] = []

    def make(*off: str) -> World:
        stores.append(seeded_store())
        return World.build(stores[-1], Controls().without(*off))

    yield make
    for s in stores:
        s.close()
