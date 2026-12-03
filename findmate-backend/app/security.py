from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, status
from jose import JWTError, jwt
from passlib.context import CryptContext
from passlib.exc import UnknownHashError

from app.config import settings

# Password hashing context: bcrypt_sha256 is preferred for new passwords while
# retaining legacy bcrypt verification support without truncation issues.
pwd_context = CryptContext(
    schemes=["bcrypt_sha256", "bcrypt"],
    default="bcrypt_sha256",
    deprecated=["bcrypt"],
)

RESERVED_JWT_CLAIMS = frozenset({"sub", "iat", "exp", "nbf", "iss", "aud", "jti"})


def hash_password(plain_password: str) -> str:
    """Hash a plain-text password using the preferred bcrypt_sha256 scheme."""
    return pwd_context.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain-text password against a stored hash, returning False on invalid hashes."""
    if not plain_password or not hashed_password:
        return False
    try:
        return pwd_context.verify(plain_password, hashed_password)
    except (UnknownHashError, ValueError, TypeError):
        return False


def create_access_token(
    subject: int | str,
    expires_delta: timedelta | None = None,
    additional_claims: dict[str, Any] | None = None,
) -> str:
    """Create a signed JWT access token with the user ID stored in the `sub` claim."""
    now = datetime.now(timezone.utc)
    expire = now + (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )

    payload: dict[str, Any] = {
        "sub": str(subject),
        "iat": now,
        "exp": expire,
    }
    if additional_claims:
        for key, value in additional_claims.items():
            if key not in RESERVED_JWT_CLAIMS:
                payload[key] = value

    return jwt.encode(
        payload,
        settings.SECRET_KEY.get_secret_value(),
        algorithm=settings.ALGORITHM,
    )


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT access token, raising HTTP 401 on any failure."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate authentication credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    if not token:
        raise credentials_exception

    try:
        payload = jwt.decode(
            token,
            settings.SECRET_KEY.get_secret_value(),
            algorithms=[settings.ALGORITHM],
        )
        subject = payload.get("sub")
        if subject is None or not str(subject).strip():
            raise credentials_exception
        return payload
    except JWTError as exc:
        raise credentials_exception from exc


def extract_user_id_from_token(token: str) -> int:
    """Decode a JWT access token and return the integer user ID from `sub`."""
    payload = decode_access_token(token)
    try:
        user_id = int(payload["sub"])
        if user_id <= 0:
            raise ValueError("Invalid subject ID")
        return user_id
    except (KeyError, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate authentication credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc