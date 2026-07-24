from unittest.mock import AsyncMock

import pytest

from app import cli
from app.models.security import UserRole

PASSWORD = "Strong-cli-password-123!"


async def test_cli_creates_initial_user_and_handles_duplicate(
    monkeypatch,
    session_factory,
    settings,
    capsys,
) -> None:
    engine = AsyncMock()
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(
        cli,
        "create_engine_and_factory",
        lambda _: (engine, session_factory),
    )
    passwords = iter([PASSWORD, PASSWORD, PASSWORD, PASSWORD])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: next(passwords))

    await cli.create_user("bootstrap@example.com", UserRole.ADMIN)
    assert "Created admin user bootstrap@example.com" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="already exists"):
        await cli.create_user("bootstrap@example.com", UserRole.ADMIN)
    assert engine.dispose.await_count == 2


async def test_cli_rejects_password_confirmation_mismatch(monkeypatch) -> None:
    passwords = iter([PASSWORD, "different-password"])
    monkeypatch.setattr(cli.getpass, "getpass", lambda _: next(passwords))
    with pytest.raises(SystemExit, match="Passwords do not match"):
        await cli.create_user("bootstrap@example.com", UserRole.ADMIN)


def test_cli_main_dispatches_create_user(monkeypatch) -> None:
    observed = {}

    def run(coroutine):
        observed["coroutine"] = coroutine
        coroutine.close()

    monkeypatch.setattr(
        cli.argparse.ArgumentParser,
        "parse_args",
        lambda _: type(
            "Arguments",
            (),
            {
                "command": "create-user",
                "email": "bootstrap@example.com",
                "role": "operator",
            },
        )(),
    )
    monkeypatch.setattr(cli.asyncio, "run", run)
    cli.main()
    assert "coroutine" in observed
