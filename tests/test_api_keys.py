from sqlalchemy import select

from app.models.security import ApiKey, AuditEvent, UserRole
from app.services.auth import AuthenticationService

PASSWORD = "Strong-test-password-123!"


async def admin_token(anonymous_client, session_factory, settings) -> str:
    async with session_factory() as session:
        await AuthenticationService(session, settings).create_user(
            "admin@example.com",
            PASSWORD,
            UserRole.ADMIN,
        )
    response = await anonymous_client.post(
        "/api/v1/auth/token",
        data={"username": "admin@example.com", "password": PASSWORD},
    )
    assert response.status_code == 200
    return response.json()["access_token"]


async def create_key(
    anonymous_client,
    token: str,
    *,
    role: str = "service",
):
    return await anonymous_client.post(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {token}"},
        json={"name": "integration", "role": role},
    )


async def test_api_key_is_returned_once_and_authenticates(
    anonymous_client,
    session_factory,
    settings,
    caplog,
) -> None:
    token = await admin_token(anonymous_client, session_factory, settings)
    created_response = await create_key(anonymous_client, token)
    assert created_response.status_code == 201
    created = created_response.json()
    raw_key = created["api_key"]
    assert raw_key.startswith(f"pdoc_{created['prefix']}_")

    caplog.set_level("INFO")
    protected = await anonymous_client.get(
        "/api/v1/documents",
        headers={"X-API-Key": raw_key},
    )
    assert protected.status_code == 200
    assert raw_key not in caplog.text

    listed = await anonymous_client.get(
        "/api/v1/api-keys",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert listed.status_code == 200
    listed_key = listed.json()["items"][0]
    assert "api_key" not in listed_key
    assert raw_key not in listed.text
    assert listed_key["last_used_at"] is not None

    async with session_factory() as session:
        persisted = await session.scalar(select(ApiKey))
        assert persisted
        assert persisted.key_digest != raw_key
        assert raw_key not in persisted.key_digest


async def test_invalid_revoked_and_missing_api_keys_are_rejected(
    anonymous_client,
    session_factory,
    settings,
) -> None:
    token = await admin_token(anonymous_client, session_factory, settings)
    created = (await create_key(anonymous_client, token)).json()

    missing = await anonymous_client.get("/api/v1/documents")
    invalid = await anonymous_client.get(
        "/api/v1/documents",
        headers={"X-API-Key": "pdoc_000000000000_invalid"},
    )
    assert missing.status_code == 401
    assert invalid.status_code == 401

    revoked = await anonymous_client.post(
        f"/api/v1/api-keys/{created['id']}/revoke",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert revoked.status_code == 200
    assert revoked.json()["is_active"] is False
    rejected = await anonymous_client.get(
        "/api/v1/documents",
        headers={"X-API-Key": created["api_key"]},
    )
    assert rejected.status_code == 401


async def test_api_key_role_is_enforced_and_actions_are_audited(
    anonymous_client,
    session_factory,
    settings,
) -> None:
    token = await admin_token(anonymous_client, session_factory, settings)
    created = (await create_key(anonymous_client, token, role="service")).json()
    forbidden = await anonymous_client.get(
        "/api/v1/api-keys",
        headers={"X-API-Key": created["api_key"]},
    )
    assert forbidden.status_code == 403

    async with session_factory() as session:
        actions = list(
            (
                await session.scalars(
                    select(AuditEvent.action).where(
                        AuditEvent.action.in_({"auth.login", "api_key.create"})
                    )
                )
            ).all()
        )
    assert "auth.login" in actions
    assert "api_key.create" in actions
