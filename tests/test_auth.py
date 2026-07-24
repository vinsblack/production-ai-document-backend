from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.security import create_token, decode_token
from app.models.security import AuditEvent, RefreshToken, User, UserRole
from app.services.auth import AuthenticationService

PASSWORD = "Strong-test-password-123!"


async def create_user(
    session_factory,
    settings,
    *,
    email: str = "admin@example.com",
    role: UserRole = UserRole.ADMIN,
    active: bool = True,
) -> User:
    async with session_factory() as session:
        return await AuthenticationService(session, settings).create_user(
            email,
            PASSWORD,
            role,
            is_active=active,
        )


async def login(anonymous_client, email: str = "admin@example.com"):
    return await anonymous_client.post(
        "/api/v1/auth/token",
        data={"username": email, "password": PASSWORD},
    )


async def test_login_refresh_rotation_and_current_user(
    anonymous_client,
    session_factory,
    settings,
) -> None:
    user = await create_user(session_factory, settings)
    response = await login(anonymous_client)
    assert response.status_code == 200
    tokens = response.json()
    access_claims = decode_token(tokens["access_token"], "access", settings)
    refresh_claims = decode_token(tokens["refresh_token"], "refresh", settings)
    assert access_claims.sub == user.id
    assert access_claims.role is UserRole.ADMIN
    assert refresh_claims.sub == user.id
    assert tokens["access_token"] != tokens["refresh_token"]
    assert user.password_hash.startswith("$argon2")
    async with session_factory() as session:
        persisted_refresh = await session.scalar(select(RefreshToken))
        assert persisted_refresh
        assert persisted_refresh.token_digest != tokens["refresh_token"]
        assert tokens["refresh_token"] not in persisted_refresh.token_digest

    me = await anonymous_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == "admin@example.com"
    assert "password_hash" not in me.json()

    rotated = await anonymous_client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert rotated.status_code == 200
    assert rotated.json()["refresh_token"] != tokens["refresh_token"]
    replay = await anonymous_client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert replay.status_code == 401


async def test_invalid_login_is_generic_and_audited(
    anonymous_client,
    session_factory,
    settings,
    caplog,
) -> None:
    await create_user(session_factory, settings)
    caplog.set_level("INFO")
    response = await anonymous_client.post(
        "/api/v1/auth/token",
        data={"username": "admin@example.com", "password": "wrong-password"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Invalid email or password."
    assert "wrong-password" not in caplog.text
    async with session_factory() as session:
        event = await session.scalar(
            select(AuditEvent).where(AuditEvent.action == "auth.login")
        )
        assert event and event.result == "failure"
        assert event.actor_id is None


async def test_token_type_expiration_and_disabled_subject_are_validated(
    anonymous_client,
    session_factory,
    settings,
) -> None:
    user = await create_user(session_factory, settings)
    tokens = (await login(anonymous_client)).json()

    refresh_as_access = await anonymous_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['refresh_token']}"},
    )
    assert refresh_as_access.status_code == 401

    expired = create_token(
        user,
        "access",
        settings,
        now=datetime.now(UTC) - timedelta(days=1),
    )
    expired_response = await anonymous_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired.value}"},
    )
    assert expired_response.status_code == 401

    async with session_factory() as session:
        persisted = await session.get(User, user.id)
        assert persisted
        persisted.is_active = False
        await session.commit()
    disabled_response = await anonymous_client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert disabled_response.status_code == 401


async def test_missing_authentication_and_role_restriction(
    anonymous_client,
    session_factory,
    settings,
) -> None:
    missing = await anonymous_client.get("/api/v1/documents")
    assert missing.status_code == 401

    await create_user(
        session_factory,
        settings,
        email="operator@example.com",
        role=UserRole.OPERATOR,
    )
    operator_tokens = (await login(anonymous_client, "operator@example.com")).json()
    forbidden = await anonymous_client.get(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {operator_tokens['access_token']}"},
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["error"]["code"] == "AUTHORIZATION_DENIED"
