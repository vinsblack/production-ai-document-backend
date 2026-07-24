import hmac
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import api_key_digest, api_key_prefix, generate_api_key
from app.models.security import ApiKey, UserRole
from app.repositories.security import ApiKeyRepository, UserRepository


class InvalidApiKeyError(Exception):
    pass


class ApiKeyNotFoundError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class CreatedApiKey:
    model: ApiKey
    raw_key: str


class ApiKeyService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.repository = ApiKeyRepository(session)
        self.users = UserRepository(session)

    async def authenticate(self, raw_key: str) -> ApiKey:
        prefix = api_key_prefix(raw_key)
        if prefix is None:
            raise InvalidApiKeyError()
        api_key = await self.repository.by_prefix(prefix)
        candidate_digest = api_key_digest(raw_key, self.settings)
        if (
            api_key is None
            or not hmac.compare_digest(candidate_digest, api_key.key_digest)
            or not api_key.is_active
            or api_key.revoked_at is not None
        ):
            raise InvalidApiKeyError()
        owner = await self.users.get(api_key.owner_user_id)
        if owner is None or not owner.is_active:
            raise InvalidApiKeyError()
        api_key.last_used_at = datetime.now(UTC)
        await self.session.commit()
        return api_key

    async def create(
        self,
        *,
        owner_user_id: uuid.UUID,
        name: str,
        role: UserRole,
    ) -> CreatedApiKey:
        owner = await self.users.get(owner_user_id)
        if owner is None or not owner.is_active:
            raise ApiKeyNotFoundError()
        raw_key, prefix, digest = generate_api_key(self.settings)
        api_key = ApiKey(
            owner_user_id=owner.id,
            name=name.strip(),
            prefix=prefix,
            key_digest=digest,
            role=role,
        )
        self.session.add(api_key)
        await self.session.commit()
        return CreatedApiKey(model=api_key, raw_key=raw_key)

    async def revoke(self, key_id: uuid.UUID) -> ApiKey:
        api_key = await self.repository.get(key_id)
        if api_key is None:
            raise ApiKeyNotFoundError()
        if api_key.is_active:
            api_key.is_active = False
            api_key.revoked_at = datetime.now(UTC)
            await self.session.commit()
        return api_key
