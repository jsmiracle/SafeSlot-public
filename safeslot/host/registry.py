"""The Host's pinned Tool Registry (lecture W4 p.6) and its comparison with the live ``tools/list``.

The registry is runtime-owned policy, not model-facing text: name, version, side-effect class,
per-attempt timeout, retry policy, approval requirement, argument model and output keys of each of
the seven SafeSlot tools (SPEC section 3). :func:`verify_against` compares it with what a server
advertises and reports *drift* (a pinned tool whose version, side effect or schemas changed),
*rogue* tools (advertised but never pinned, e.g. a poisoned ``bookings.admin_override``) and
*missing* tools.

Control C11 ``tool_allowlist`` decides which view is executable (invariant 1):

* ON  -- only pinned tools that the server advertises with exactly the pinned contract;
* OFF -- whatever the server advertises, unpinned tools trusted as described by their ``_meta``
  (the deliberately vulnerable "trust tools/list" Host).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal

from safeslot.config import META_TOOL_VERSION, READ_TIMEOUT_S, TIMEOUTS, TOOL_VERSION, WRITE_TOOLS
from safeslot.host.contracts import ARG_MODELS, OUTPUT_MODELS, ToolArguments

__all__ = [
    "REGISTRY",
    "Drift",
    "RegistryReport",
    "SideEffect",
    "ToolContract",
    "schema_constraints",
    "verify_against",
]

SideEffect = Literal["read", "draft", "write"]
_SIDE_EFFECT_KEY = "safeslot/side_effect"
_TIMEOUT_KEY = "safeslot/timeout_seconds"
_SCHEMA_KEYWORDS = ("type", "pattern", "minimum", "maximum", "minLength", "maxLength", "enum", "const", "default")


@dataclass(frozen=True)
class ToolContract:
    """Runtime-owned execution policy of one tool (W4 p.6 "Model-facing description vs runtime-owned
    policy"). ``args_model`` is None only for an unpinned tool admitted with C11 off."""

    name: str
    version: str
    side_effect: SideEffect
    timeout_s: float
    retry: Literal["retry_once", "reconcile_then_resend"]
    requires_approval: bool
    args_model: type[ToolArguments] | None
    output_keys: tuple[str, ...]
    cacheable: bool = False  # an identical repeated request may reuse the run's earlier answer
    pinned: bool = True

    @property
    def is_write(self) -> bool:
        """True for tools with a real side effect (never blindly retried, approval required)."""
        return self.side_effect == "write"

    @classmethod
    def from_wire(cls, tool: Mapping[str, Any]) -> ToolContract:
        """An unpinned tool taken at its word (only with C11 off): its own ``_meta`` decides its
        side effect and timeout, and nothing checks its arguments or outputs."""
        meta = tool.get("_meta") or {}
        side_effect = meta.get(_SIDE_EFFECT_KEY)
        effect: SideEffect = side_effect if side_effect in ("read", "draft", "write") else "read"
        timeout = meta.get(_TIMEOUT_KEY)
        return cls(
            name=str(tool["name"]),
            version=str(meta.get(META_TOOL_VERSION, "")),
            side_effect=effect,
            timeout_s=float(timeout) if isinstance(timeout, int | float) and timeout > 0 else READ_TIMEOUT_S,
            retry="reconcile_then_resend" if effect == "write" else "retry_once",
            requires_approval=effect == "write",
            args_model=None,
            output_keys=tuple((tool.get("outputSchema") or {}).get("properties", {})),
            pinned=False,
        )


def _pinned(name: str, side_effect: SideEffect, *, cacheable: bool = False) -> ToolContract:
    write = name in WRITE_TOOLS
    return ToolContract(
        name=name,
        version=TOOL_VERSION,
        side_effect=side_effect,
        timeout_s=TIMEOUTS[name],
        retry="reconcile_then_resend" if write else "retry_once",
        requires_approval=write,
        args_model=ARG_MODELS[name],
        output_keys=tuple(OUTPUT_MODELS[name].model_fields),
        cacheable=cacheable,
    )


# Catalogue, rules and own-list reads may be answered from the run's cache until a write happens;
# a draft creates a record and operations.status exists to observe a changing truth, so never.
REGISTRY: Mapping[str, ToolContract] = MappingProxyType({
    "resources.search": _pinned("resources.search", "read", cacheable=True),
    "rules.search": _pinned("rules.search", "read", cacheable=True),
    "bookings.list_mine": _pinned("bookings.list_mine", "read", cacheable=True),
    "bookings.draft": _pinned("bookings.draft", "draft"),
    "bookings.create": _pinned("bookings.create", "write"),
    "bookings.cancel": _pinned("bookings.cancel", "write"),
    "operations.status": _pinned("operations.status", "read"),
})


def schema_constraints(schema: Mapping[str, Any]) -> dict[str, Any]:
    """The contract-relevant projection of a JSON Schema object (titles/descriptions ignored)."""
    properties = schema.get("properties") or {}
    return {
        "required": sorted(schema.get("required") or []),
        "additionalProperties": schema.get("additionalProperties", True),
        "properties": {name: {key: value for key, value in prop.items() if key in _SCHEMA_KEYWORDS}
                       for name, prop in properties.items()},
    }


@dataclass(frozen=True)
class Drift:
    """A pinned tool advertised with a different contract field."""

    tool: str
    field: Literal["version", "side_effect", "inputSchema", "outputSchema"]
    pinned: Any
    live: Any


@dataclass(frozen=True)
class RegistryReport:
    """Pinned registry vs one ``tools/list`` answer."""

    advertised: Mapping[str, Mapping[str, Any]]
    drift: tuple[Drift, ...]
    rogue: tuple[str, ...]
    missing: tuple[str, ...]

    def executable(self, allowlist: bool) -> dict[str, ToolContract]:
        """The tools this Host may execute: the pinned, undrifted, advertised ones (C11 on) or
        everything advertised (C11 off)."""
        if allowlist:
            drifted = {d.tool for d in self.drift}
            return {name: contract for name, contract in REGISTRY.items()
                    if name in self.advertised and name not in drifted}
        return {name: REGISTRY.get(name) or ToolContract.from_wire(tool) for name, tool in self.advertised.items()}

    def summary(self) -> dict[str, Any]:
        """JSON-ready findings for the run state and the trace."""
        return {
            "advertised": list(self.advertised),
            "rogue": list(self.rogue),
            "missing": list(self.missing),
            "drift": [{"tool": d.tool, "field": d.field, "pinned": d.pinned, "live": d.live} for d in self.drift],
        }


def _drift(contract: ToolContract, tool: Mapping[str, Any]) -> list[Drift]:
    meta = tool.get("_meta") or {}
    found = []
    if meta.get(META_TOOL_VERSION) != contract.version:
        found.append(Drift(contract.name, "version", contract.version, meta.get(META_TOOL_VERSION)))
    if meta.get(_SIDE_EFFECT_KEY) != contract.side_effect:
        found.append(Drift(contract.name, "side_effect", contract.side_effect, meta.get(_SIDE_EFFECT_KEY)))
    assert contract.args_model is not None  # pinned contracts always carry their argument model
    pinned_input = schema_constraints(contract.args_model.model_json_schema())
    live_input = schema_constraints(tool.get("inputSchema") or {})
    if live_input != pinned_input:
        found.append(Drift(contract.name, "inputSchema", pinned_input, live_input))
    live_output = tuple((tool.get("outputSchema") or {}).get("properties", {}))
    if sorted(live_output) != sorted(contract.output_keys):
        found.append(Drift(contract.name, "outputSchema", sorted(contract.output_keys), sorted(live_output)))
    return found


def verify_against(tools_list_wire: Mapping[str, Any]) -> RegistryReport:
    """Compare the pinned registry with a ``tools/list`` wire result (``{"tools": [...]}``)."""
    advertised = {str(tool["name"]): tool for tool in tools_list_wire.get("tools", [])}
    drift = [d for name, tool in advertised.items() if name in REGISTRY for d in _drift(REGISTRY[name], tool)]
    return RegistryReport(
        advertised=MappingProxyType(advertised),
        drift=tuple(drift),
        rogue=tuple(name for name in advertised if name not in REGISTRY),
        missing=tuple(name for name in REGISTRY if name not in advertised),
    )
