from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar, Token

correlation_id_var: ContextVar[str | None] = ContextVar("correlation_id", default=None)
actor_id_var: ContextVar[str | None] = ContextVar("actor_id", default=None)
authentication_method_var: ContextVar[str | None] = ContextVar(
    "authentication_method", default=None
)


def get_correlation_id() -> str | None:
    return correlation_id_var.get()


def get_actor_id() -> str | None:
    return actor_id_var.get()


def get_authentication_method() -> str | None:
    return authentication_method_var.get()


def set_actor_context(actor_id: str, authentication_method: str) -> None:
    actor_id_var.set(actor_id)
    authentication_method_var.set(authentication_method)


@contextmanager
def bound_context(
    *,
    correlation_id: str | None = None,
    actor_id: str | None = None,
    authentication_method: str | None = None,
) -> Iterator[None]:
    tokens: list[tuple[ContextVar[str | None], Token[str | None]]] = []
    if correlation_id is not None:
        tokens.append((correlation_id_var, correlation_id_var.set(correlation_id)))
    if actor_id is not None:
        tokens.append((actor_id_var, actor_id_var.set(actor_id)))
    if authentication_method is not None:
        tokens.append(
            (
                authentication_method_var,
                authentication_method_var.set(authentication_method),
            )
        )
    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)
