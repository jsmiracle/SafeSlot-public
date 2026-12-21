"""Strict JSON request bodies: the API's syntax check at the HTTP edge (W2 syntax layer).

FastAPI reads a JSON body with :func:`json.loads`, which also accepts ``NaN`` / ``Infinity``, numbers
that overflow to an infinite float, unpaired UTF-16 surrogates (``"\\ud800"``) and nesting as deep as
the parser's recursion allows. None of that is RFC 8259 JSON of valid Unicode text, and each one used
to end in a 500 -- the response encoder cannot write a non-finite float or a lone surrogate, and the
validation-error encoder recursed through a deeply nested input.

:class:`StrictJSONRoute` (the app router's ``route_class``) makes every API route read its body with
:func:`strict_json`, so such a body is a JSON decode error -- answered like any other malformed body
(422 ``INVALID_ARGUMENT``) -- before validation or a handler ever sees it.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response
from fastapi.routing import APIRoute

__all__ = ["MAX_DEPTH", "StrictJSONRequest", "StrictJSONRoute", "strict_json"]

MAX_DEPTH = 32  # nested objects/arrays; every API body is at most four levels deep


def _no_constant(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON value")


def _check_text(value: str, doc: str) -> None:
    if not value.isascii():
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise json.JSONDecodeError("unpaired surrogate in a string", doc, 0) from exc


def _check_values(value: Any, doc: str) -> None:
    """Reject non-finite numbers, unpaired surrogates (in keys too) and nesting deeper than MAX_DEPTH;
    iterative, so no input depth can exhaust the interpreter stack."""
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        item, depth = stack.pop()
        if isinstance(item, str):
            _check_text(item, doc)
        elif isinstance(item, float) and not math.isfinite(item):
            raise json.JSONDecodeError("number out of range of a finite float", doc, 0)
        elif isinstance(item, dict | list):
            if depth > MAX_DEPTH:
                raise json.JSONDecodeError(f"nested deeper than {MAX_DEPTH} levels", doc, 0)
            children = item.items() if isinstance(item, dict) else enumerate(item)
            for key, child in children:
                if isinstance(key, str):
                    _check_text(key, doc)
                stack.append((child, depth + 1))


def strict_json(raw: bytes) -> Any:
    """Parse a request body as strict JSON.

    Raises:
        json.JSONDecodeError: the body is not UTF-8 JSON, uses ``NaN``/``Infinity`` or a number beyond a
            finite float, holds an unpaired surrogate, or nests deeper than :data:`MAX_DEPTH`.
    """
    try:
        doc = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise json.JSONDecodeError("body is not UTF-8 text", raw.decode("utf-8", "replace"), exc.start) from exc
    try:
        value = json.loads(doc, parse_constant=_no_constant)
    except json.JSONDecodeError:
        raise
    except (ValueError, RecursionError) as exc:  # NaN/Infinity, over-long integers, absurd nesting
        raise json.JSONDecodeError(f"not strict JSON ({exc})", doc, 0) from exc
    _check_values(value, doc)
    return value


class StrictJSONRequest(Request):
    """A request whose JSON body is parsed by :func:`strict_json`."""

    async def json(self) -> Any:
        """The body as strict JSON (cached like Starlette's ``Request.json``)."""
        if not hasattr(self, "_json"):
            self._json = strict_json(await self.body())
        return self._json


class StrictJSONRoute(APIRoute):
    """An API route that hands its endpoint a :class:`StrictJSONRequest`."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        """FastAPI's handler, called with the strict request."""
        handler = super().get_route_handler()

        async def strict_handler(request: Request) -> Response:
            return await handler(StrictJSONRequest(request.scope, request.receive))

        return strict_handler
