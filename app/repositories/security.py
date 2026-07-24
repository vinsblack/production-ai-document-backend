import uuid
from datetime import UTC, datetime

from sqlalchemy import Select, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import normalize_email
from app.models.security import ApiKey, AuditEvent, RefreshToken, User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self.session.get(User, user_id)

    async def by_email(self, email: str) -> User | None:
        return await self.session.scalar(
            select(User).where(User.email == normalize_email(email))
        )


class RefreshTokenRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def by_digest(self, digest: str) -> RefreshToken | None:
        return await self.session.scalar(
            select(RefreshToken).where(RefreshToken.token_digest == digest)
        )

    async def consume_if_active(
        self,
        token_id: uuid.UUID,
        *,
        consumed_at: datetime,
    ) -> bool:
        result = await self.session.execute(
            update(RefreshToken)
            .where(
                RefreshToken.id == token_id,
                RefreshToken.revoked_at.is_(None),
                RefreshToken.expires_at > consumed_at,
            )
            .values(revoked_at=consumed_at)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount == 1


class ApiKeyRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, key_id: uuid.UUID) -> ApiKey | None:
        return await self.session.get(ApiKey, key_id)

    async def by_prefix(self, prefix: str) -> ApiKey | None:
        return await self.session.scalar(select(ApiKey).where(ApiKey.prefix == prefix))

    async def list(self, offset: int, limit: int) -> list[ApiKey]:
        query: Select[tuple[ApiKey]] = (
            select(ApiKey).order_by(ApiKey.created_at.desc()).offset(offset).limit(limit)
        )
        return list((await self.session.scalars(query)).all())


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(
        self, *, action: str | None = None, limit: int = 100
    ) -> list[AuditEvent]:
        query: Select[tuple[AuditEvent]] = select(AuditEvent).order_by(
            AuditEvent.created_at.desc()
        )
        if action is not None:
            query = query.where(AuditEvent.action == action)
        return list((await self.session.scalars(query.limit(limit))).all())


def as_utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
