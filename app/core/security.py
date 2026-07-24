import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import anyio
import jwt
from pwdlib import PasswordHash
from pydantic import BaseModel, ValidationError

from app.core.config import Settings
from app.models.security import User, UserRole

password_hash = PasswordHash.recommended()
DUMMY_PASSWORD_HASH = password_hash.hash("constant-time-password-verification")


class TokenValidationError(Exception):
    pass


class TokenClaims(BaseModel):
    sub: uuid.UUID
    role: UserRole
    type: Literal["access", "refresh"]
    jti: uuid.UUID
    iat: datetime
    exp: datetime
    iss: str
    aud: str


@dataclass(frozen=True, slots=True)
class IssuedToken:
    value: str
    jti: uuid.UUID
    expires_at: datetime


def normalize_email(value: str) -> str:
    return value.strip().casefold()


def hash_password(value: str) -> str:
    return password_hash.hash(value)


def verify_password(value: str, encoded_hash: str) -> bool:
    try:
        return password_hash.verify(value, encoded_hash)
    except Exception:
        return False


async def hash_password_async(value: str) -> str:
    return await anyio.to_thread.run_sync(hash_password, value)


async def verify_password_async(value: str, encoded_hash: str) -> bool:
    return await anyio.to_thread.run_sync(verify_password, value, encoded_hash)


def create_token(
    user: User,
    token_type: Literal["access", "refresh"],
    settings: Settings,
    *,
    now: datetime | None = None,
) -> IssuedToken:
    issued_at = now or datetime.now(UTC)
    lifetime = (
        timedelta(minutes=settings.access_token_expire_minutes)
        if token_type == "access"
        else timedelta(days=settings.refresh_token_expire_days)
    )
    expires_at = issued_at + lifetime
    jti = uuid.uuid4()
    claims = {
        "sub": str(user.id),
        "role": user.role.value,
        "type": token_type,
        "jti": str(jti),
        "iat": issued_at,
        "exp": expires_at,
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
    }
    value = jwt.encode(
        claims,
        settings.jwt_secret.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )
    return IssuedToken(value=value, jti=jti, expires_at=expires_at)


def decode_token(
    value: str,
    expected_type: Literal["access", "refresh"],
    settings: Settings,
) -> TokenClaims:
    try:
        payload = jwt.decode(
            value,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={
                "require": ["sub", "role", "type", "jti", "iat", "exp", "iss", "aud"]
            },
        )
        claims = TokenClaims.model_validate(payload)
    except (jwt.InvalidTokenError, ValidationError, ValueError, TypeError) as exc:
        raise TokenValidationError() from exc
    if claims.type != expected_type:
        raise TokenValidationError()
    return claims


def refresh_token_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_api_key(settings: Settings) -> tuple[str, str, str]:
    prefix = secrets.token_hex(6)
    raw_key = f"pdoc_{prefix}_{secrets.token_urlsafe(32)}"
    return raw_key, prefix, api_key_digest(raw_key, settings)


def api_key_digest(value: str, settings: Settings) -> str:
    return hmac.new(
        settings.api_key_pepper.get_secret_value().encode("utf-8"),
        value.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def api_key_prefix(value: str) -> str | None:
    parts = value.split("_", 2)
    if len(parts) != 3 or parts[0] != "pdoc" or len(parts[1]) != 12 or not parts[2]:
        return None
    return parts[1]
