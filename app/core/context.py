import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import cast

CORRELATION_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")

correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)
actor_id_var: ContextVar[str | None] = ContextVar("actor_id", default=None)
authentication_method_var: ContextVar[str | None] = ContextVar(
    "authentication_method", default=None
)


class _Unset:
    pass


_UNSET = _Unset()


def get_correlation_id() -> str | None:
    return correlation_id_var.get()


def get_actor_id() -> str | None:
    return actor_id_var.get()


def get_authentication_method() -> str | None:
    return authentication_method_var.get()


def set_actor_context(actor_id: str, authentication_method: str) -> None:
    actor_id_var.set(actor_id)
    authentication_method_var.set(authentication_method)


def resolve_correlation_id(
    correlation_id: str | None,
    legacy_request_id: str | None = None,
) -> str:
    for candidate in (correlation_id, legacy_request_id):
        if candidate is not None and CORRELATION_ID_PATTERN.fullmatch(candidate):
            return candidate
    return str(uuid.uuid4())


@contextmanager
def bound_context(
    *,
    correlation_id: str | _Unset | None = _UNSET,
    actor_id: str | _Unset | None = _UNSET,
    authentication_method: str | _Unset | None = _UNSET,
) -> Iterator[None]:
    tokens: list[tuple[ContextVar[str | None], Token[str | None]]] = []
    if correlation_id is not _UNSET:
        value = cast(str | None, correlation_id)
        tokens.append((correlation_id_var, correlation_id_var.set(value)))
    if actor_id is not _UNSET:
        value = cast(str | None, actor_id)
        tokens.append((actor_id_var, actor_id_var.set(value)))
    if authentication_method is not _UNSET:
        value = cast(str | None, authentication_method)
        tokens.append(
            (
                authentication_method_var,
                authentication_method_var.set(value),
            )
        )
    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)
