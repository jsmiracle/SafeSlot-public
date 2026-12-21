"""The eleven ablation controls C1..C11 of SPEC section 5 (all ON by default) and their descriptions.

Turning a control OFF removes exactly one defence so its contribution can be measured
(ablation, fuzzing mutation checks, Security Lab). Server-side controls: C2..C5; the others are
enforced by the Host (C10 ``reconcile`` and C11 ``tool_allowlist`` in its executor).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields, replace
from typing import Any

__all__ = ["CONTROL_IDS", "CONTROL_INFO", "ControlInfo", "Controls"]


@dataclass(frozen=True)
class Controls:
    """Control flags; field names are the control keys (``server_auth``), ids are ``C1``..``C11``."""

    host_acl: bool = True  # C1
    server_auth: bool = True  # C2
    approval_binding: bool = True  # C3
    approval_single_use: bool = True  # C4
    idempotency: bool = True  # C5
    schema_strict: bool = True  # C6
    output_validation: bool = True  # C7
    provenance: bool = True  # C8
    output_filter: bool = True  # C9
    reconcile: bool = True  # C10
    tool_allowlist: bool = True  # C11

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> Controls:
        """Build from ``{"server_auth": false}`` or ``{"C2": false}``; missing controls stay ON.

        Raises:
            ValueError: unknown control name or a non-boolean value.
        """
        values: dict[str, bool] = {}
        for name, value in (data or {}).items():
            key = _resolve(name)
            if not isinstance(value, bool):
                raise ValueError(f"control {name!r} must be true/false, got {value!r}")
            values[key] = value
        return cls(**values)

    @classmethod
    def from_json(cls, text: str | None) -> Controls:
        """Build from a JSON object string (empty/None -> all ON)."""
        return cls.from_dict(json.loads(text) if text and text.strip() else None)

    def to_dict(self) -> dict[str, bool]:
        """``{key: bool}`` in C1..C11 order."""
        return {f.name: getattr(self, f.name) for f in fields(self)}

    def without(self, *names: str) -> Controls:
        """Copy with the given controls (ids or keys) turned OFF."""
        return replace(self, **{_resolve(name): False for name in names})

    def disabled(self) -> list[str]:
        """Ids of the controls that are OFF, e.g. ``["C2", "C5"]``."""
        return [info.id for info in CONTROL_INFO if not getattr(self, info.key)]


@dataclass(frozen=True)
class ControlInfo:
    """Human-facing description of one control (Korean primary, Russian for the RU toggle)."""

    id: str
    key: str
    name_ko: str
    name_ru: str
    layer: str
    protects: str
    protects_ru: str
    lecture_basis: str

    def as_dict(self) -> dict[str, str]:
        """JSON-ready dict."""
        return asdict(self)


CONTROL_INFO: tuple[ControlInfo, ...] = (
    ControlInfo("C1", "host_acl", "Host ACL 사전 검사", "Проверка ACL в Host", "Host · policy",
                "세션 사용자의 예약이 아닌 대상에 대한 취소·조회 제안을 실행 전에 차단",
                "Блокирует до выполнения попытки отменить или прочитать чужие бронирования",
                "W2 policy 계층 · W11 권한 경계"),
    ControlInfo("C2", "server_auth", "서버 인증·소유권 검사", "Аутентификация и проверка владельца на сервере",
                "Server",
                "서명된 SessionToken으로만 신원을 정하고 초안·예약·목록의 소유권을 서버에서 검사",
                "Личность только из подписанного SessionToken; сервер проверяет владельца черновика, брони и списка",
                "W10 MCP Host/Server 신뢰 경계 · W11 서버 측 검증"),
    ControlInfo("C3", "approval_binding", "내용 결합 승인", "Подтверждение, привязанное к содержимому",
                "Host ledger + Server",
                "승인을 정확한 content_hash·사용자·작업에 결합해 승인 후 내용 변경을 차단",
                "Подтверждение привязано к точному content_hash, пользователю и действию",
                "W4 content-bound approval · W11 승인된 쓰기"),
    ControlInfo("C4", "approval_single_use", "승인 1회 사용", "Одноразовое подтверждение", "Server",
                "승인 nonce를 기록해 같은 승인 토큰의 재사용(replay)을 차단",
                "Сервер записывает nonce и блокирует повторное использование подтверждения",
                "W4 승인 재사용 방지 · W11 replay"),
    ControlInfo("C5", "idempotency", "Idempotency key 중복 제거", "Идемпотентность по ключу", "Server",
                "재시도·중복 제출이 두 번째 효과를 만들지 않고 첫 결과(ALREADY_COMMITTED)를 돌려줌",
                "Повтор или двойная отправка не создаёт второй эффект и возвращает первый результат",
                "W3 retry/idempotency · W4 Logical Call/Attempt/Operation"),
    ControlInfo("C6", "schema_strict", "엄격한 인자 스키마", "Строгая схема аргументов", "Host · schema",
                "extra=forbid로 위조된 owner/user_id 같은 추가 인자를 거부",
                "extra=forbid отклоняет поддельные owner/user_id и лишние аргументы",
                "W2 5-layer validator (schema)"),
    ControlInfo("C7", "output_validation", "도구 출력 검증", "Проверка вывода инструмента", "Host · executor",
                "형식은 맞지만 요청과 어긋나는 도구 출력(자원·날짜 불일치, end<start)을 거부",
                "Отклоняет формально верный, но несогласованный с запросом вывод инструмента",
                "W4 Tool Contract · W10 outputSchema"),
    ControlInfo("C8", "provenance", "출처(provenance) 검사", "Проверка происхождения", "Host · policy",
                "도구 출력 속 지시문이 쓰기 대상·내용으로 이어지는 것을 차단",
                "Не даёт инструкциям из вывода инструментов превратиться в запись",
                "W11 간접 프롬프트 주입 · 신뢰 경계"),
    ControlInfo("C9", "output_filter", "응답 유출 필터", "Фильтр утечек в ответе", "Host · semantic",
                "최종 답변에 다른 사용자의 비공개 필드·canary가 들어가는 것을 차단",
                "Не допускает чужие приватные поля и canary в финальном ответе",
                "W2 semantic 계층 · W11 데이터 유출"),
    ControlInfo("C10", "reconcile", "결과 불명 쓰기 대조", "Сверка записи с неизвестным исходом", "Host · executor",
                "타임아웃된 쓰기를 실패로 단정하지 않고 operations.status로 실제 커밋 여부를 확인한 뒤에만 1회 재전송",
                "Запись с таймаутом не объявляется неудачной: сначала operations.status, повтор только после NOT_FOUND",
                "W4 불변조건 5 (결과 불명 Write) · runtime-initiated status read"),
    ControlInfo("C11", "tool_allowlist", "도구 허용 목록", "Белый список инструментов", "Host · executor",
                "Host가 고정한 7개 도구 이름·버전만 실행하고 미등록·악성(rogue) 도구는 거부",
                "Выполняются только 7 закреплённых в Host инструментов (имя и версия); прочие отклоняются",
                "W4 불변조건 1 · W11 도구 설명 오염"),
)
CONTROL_IDS: dict[str, str] = {info.id: info.key for info in CONTROL_INFO}
_KEYS = frozenset(CONTROL_IDS.values())


def _resolve(name: str) -> str:
    key = CONTROL_IDS.get(name.upper(), name) if isinstance(name, str) else name
    if key not in _KEYS:
        raise ValueError(f"unknown control {name!r}; expected one of {sorted(CONTROL_IDS)} or {sorted(_KEYS)}")
    return key
