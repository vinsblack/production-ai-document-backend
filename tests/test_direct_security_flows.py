import uuid

import pytest
from fastapi import Request
from fastapi.security import OAuth2PasswordRequestForm

from app.api.routes import api_keys as api_key_routes
from app.api.routes import auth as auth_routes
from app.core.exceptions import (
    ApiKeyNotFoundDomainError,
    AuthenticationRequiredError,
)
from app.core.principal import Principal
from app.models.security import UserRole
from app.schemas.api_key import ApiKeyCreate
from app.schemas.auth import RefreshTokenRequest
from app.services.api_keys import ApiKeyService, InvalidApiKeyError
from app.services.auth import AuthenticationService

PASSWORD = "Strong-direct-password-123!"


def request() -> Request:
    return Request(
        {
            "type": "http",
            "state": {"correlation_id": "direct-security-test"},
            "client": ("127.0.0.1", 12345),
            "headers": [],
        }
    )


async def test_auth_routes_and_services_directly_cover_success_and_failure(
    session_factory,
    settings,
    test_metrics,
) -> None:
    async with session_factory() as session:
        user = await AuthenticationService(session, settings).create_user(
            "direct-auth@example.com",
            PASSWORD,
            UserRole.ADMIN,
        )
        form = OAuth2PasswordRequestForm(
            username=user.email,
            password=PASSWORD,
        )
        tokens = await auth_routes.login(
            request(),
            form,
            session,
            settings,
            test_metrics,
            None,
        )
        principal = Principal(
            actor_type="user",
            actor_id=str(user.id),
            user_id=user.id,
            role=user.role,
            authentication_method="jwt",
        )
        current = await auth_routes.current_user(principal, session)
        assert current.id == user.id

        rotated = await auth_routes.refresh_access_token(
            RefreshTokenRequest(refresh_token=tokens.refresh_token),
            request(),
            session,
            settings,
            test_metrics,
            None,
        )
        assert rotated.refresh_token != tokens.refresh_token

        with pytest.raises(AuthenticationRequiredError):
            await auth_routes.login(
                request(),
                OAuth2PasswordRequestForm(
                    username=user.email,
                    password="incorrect-password",
                ),
                session,
                settings,
                test_metrics,
                None,
            )
        with pytest.raises(AuthenticationRequiredError):
            await auth_routes.refresh_access_token(
                RefreshTokenRequest(refresh_token=tokens.refresh_token),
                request(),
                session,
                settings,
                test_metrics,
                None,
            )

        user.is_active = False
        await session.commit()
        with pytest.raises(AuthenticationRequiredError):
            await auth_routes.current_user(principal, session)


async def test_api_key_routes_and_services_directly_cover_lifecycle(
    session_factory,
    settings,
    test_metrics,
) -> None:
    async with session_factory() as session:
        user = await AuthenticationService(session, settings).create_user(
            "direct-keys@example.com",
            PASSWORD,
            UserRole.ADMIN,
        )
        principal = Principal(
            actor_type="user",
            actor_id=str(user.id),
            user_id=user.id,
            role=user.role,
            authentication_method="jwt",
        )
        created = await api_key_routes.create_api_key(
            ApiKeyCreate(name="direct integration", role=UserRole.SERVICE),
            request(),
            principal,
            session,
            settings,
            test_metrics,
        )
        authenticated = await ApiKeyService(session, settings).authenticate(
            created.api_key
        )
        assert authenticated.id == created.id

        listed = await api_key_routes.list_api_keys(principal, session)
        assert [item.id for item in listed.items] == [created.id]
        assert "api_key" not in listed.items[0].model_dump()

        revoked = await api_key_routes.revoke_api_key(
            created.id,
            request(),
            principal,
            session,
            settings,
            test_metrics,
        )
        assert revoked.is_active is False
        with pytest.raises(InvalidApiKeyError):
            await ApiKeyService(session, settings).authenticate(created.api_key)
        with pytest.raises(InvalidApiKeyError):
            await ApiKeyService(session, settings).authenticate("malformed")

        with pytest.raises(ApiKeyNotFoundDomainError):
            await api_key_routes.create_api_key(
                ApiKeyCreate(
                    name="missing owner",
                    role=UserRole.SERVICE,
                    owner_user_id=uuid.uuid4(),
                ),
                request(),
                principal,
                session,
                settings,
                test_metrics,
            )
        with pytest.raises(ApiKeyNotFoundDomainError):
            await api_key_routes.revoke_api_key(
                uuid.uuid4(),
                request(),
                principal,
                session,
                settings,
                test_metrics,
            )
