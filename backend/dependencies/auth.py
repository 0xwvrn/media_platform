from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from backend.db import get_db
from backend.schemas.auth import UserResponse
from backend.services.auth_service import auth_service, decode_access_token


def extract_bearer_token(request: Request) -> str:
    auth_header = request.headers.get("Authorization", "")
    scheme, _, token = auth_header.partition(" ")
    if scheme == "Bearer" and token.strip():
        return token.strip()
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Auth token required (Bearer format)",
    )


async def get_current_user_id(request: Request) -> str:
    return decode_access_token(extract_bearer_token(request))


async def get_current_user(
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
) -> UserResponse:
    return await auth_service.get_me(db, user_id)
