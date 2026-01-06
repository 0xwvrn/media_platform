import asyncio
from datetime import datetime, timezone
import bcrypt
import jwt
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from backend.config import settings
from backend.models.user import User
from backend.schemas.auth import AuthPayload, SignInRequest, SignUpRequest, UserResponse

BCRYPT_ROUNDS = 12


class AuthError(Exception):
    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _hash_password_sync(password: str) -> str:
    raw = password.encode("utf-8")
    if len(raw) > 72:
        raise ValueError("Password cannot exceed 72 bytes")
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode("utf-8")


def _verify_password_sync(password: str, password_hash: str) -> bool:
    raw = password.encode("utf-8")
    if len(raw) > 72:
        return False
    return bcrypt.checkpw(raw, password_hash.encode("utf-8"))


def create_access_token(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "iat": now,
        "exp": now + settings.jwt_expiration_delta,
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm="HS256")


def decode_access_token(token: str) -> str:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        user_id = payload.get("sub")
        if not isinstance(user_id, str) or not user_id:
            raise AuthError("Invalid token payload", status_code=401)
        return user_id
    except jwt.PyJWTError as exc:
        raise AuthError("Invalid or expired token", status_code=401) from exc


class AuthService:
    async def sign_up(self, db: AsyncSession, data: SignUpRequest) -> AuthPayload:
        stmt = select(User).where(
            or_(User.email == data.email, User.username == data.username)
        )
        existing = (await db.execute(stmt)).scalar_one_or_none()
        if existing is not None:
            field = "email" if existing.email == data.email else "username"
            raise AuthError(f"{field} is already in use", status_code=409)

        try:
            password_hash = await asyncio.to_thread(_hash_password_sync, data.password)
        except ValueError as exc:
            raise AuthError(str(exc), status_code=400) from exc

        user = User(
            email=data.email,
            username=data.username,
            password_hash=password_hash,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)

        token = create_access_token(user.id)
        return AuthPayload(user=UserResponse.model_validate(user), token=token)

    async def sign_in(self, db: AsyncSession, data: SignInRequest) -> AuthPayload:
        stmt = select(User).where(User.email == data.email)
        user = (await db.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise AuthError("Invalid email or password", status_code=401)

        valid = await asyncio.to_thread(
            _verify_password_sync, data.password, user.password_hash
        )
        if not valid:
            raise AuthError("Invalid email or password", status_code=401)

        token = create_access_token(user.id)
        return AuthPayload(user=UserResponse.model_validate(user), token=token)

    async def get_me(self, db: AsyncSession, user_id: str) -> UserResponse:
        stmt = select(User).where(User.id == user_id)
        user = (await db.execute(stmt)).scalar_one_or_none()
        if user is None:
            raise AuthError("User not found", status_code=404)
        return UserResponse.model_validate(user)


auth_service = AuthService()
