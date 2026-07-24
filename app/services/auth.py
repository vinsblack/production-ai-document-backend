import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from pydantic import EmailStr, TypeAdapter
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    IssuedToken,
    TokenValidationError,
    create_token,
    decode_token,
    hash_password_async,
    normalize_email,
    refresh_token_digest,
    verify_password_async,
)
from app.models.security import RefreshToken, User, UserRole
from app.repositories.security import RefreshTokenRepository, UserRepository, as_utc


class InvalidCredentialsError(Exception):
    pass


class UserAlreadyExistsError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class IssuedTokenPair:
    access: IssuedToken
    refresh: IssuedToken


class AuthenticationService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.users = UserRepository(session)
        self.refresh_tokens = RefreshTokenRepository(session)

    async def authenticate(self, email: str, password: str) -> User:
        user = await self.users.by_email(email)
        encoded_hash = user.password_hash if user is not None else DUMMY_PASSWORD_HASH
        password_valid = await verify_password_async(password, encoded_hash)
        if user is None or not password_valid or not user.is_active:
            raise InvalidCredentialsError()
        return user

    async def issue_tokens(self, user: User) -> IssuedTokenPair:
        pair = self._new_pair(user)
        self.session.add(
            RefreshToken(
                user_id=user.id,
                jti=pair.refresh.jti,
                token_digest=refresh_token_digest(pair.refresh.value),
                expires_at=pair.refresh.expires_at,
            )
        )
        await self.session.commit()
        return pair

    async def rotate_refresh_token(self, raw_token: str) -> tuple[User, IssuedTokenPair]:
        try:
            claims = decode_token(raw_token, "refresh", self.settings)
        except TokenValidationError as exc:
            raise InvalidCredentialsError() from exc
        persisted = await self.refresh_tokens.by_digest(refresh_token_digest(raw_token))
        now = datetime.now(UTC)
        if (
            persisted is None
            or persisted.jti != claims.jti
            or persisted.user_id != claims.sub
            or persisted.revoked_at is not None
            or as_utc(persisted.expires_at) <= now
        ):
            raise InvalidCredentialsError()
        user = await self.users.get(claims.sub)
        if user is None or not user.is_active:
            raise InvalidCredentialsError()

        pair = self._new_pair(user)
        consumed = await self.refresh_tokens.consume_if_active(
            persisted.id,
            consumed_at=now,
        )
        if not consumed:
            await self.session.rollback()
            raise InvalidCredentialsError()
        self.session.add(
            RefreshToken(
                user_id=user.id,
                jti=pair.refresh.jti,
                token_digest=refresh_token_digest(pair.refresh.value),
                expires_at=pair.refresh.expires_at,
            )
        )
        try:
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise
        return user, pair

    async def create_user(
        self,
        email: str,
        password: str,
        role: UserRole,
        *,
        is_active: bool = True,
    ) -> User:
        if len(password) < 12:
            raise ValueError("Password must contain at least 12 characters.")
        validated_email = TypeAdapter(EmailStr).validate_python(email)
        user = User(
            id=uuid.uuid4(),
            email=normalize_email(str(validated_email)),
            password_hash=await hash_password_async(password),
            is_active=is_active,
            role=role,
        )
        self.session.add(user)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise UserAlreadyExistsError() from exc
        return user

    def _new_pair(self, user: User) -> IssuedTokenPair:
        now = datetime.now(UTC)
        return IssuedTokenPair(
            access=create_token(user, "access", self.settings, now=now),
            refresh=create_token(user, "refresh", self.settings, now=now),
        )
