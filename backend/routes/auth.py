from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from backend.db import get_db
from backend.dependencies.auth import get_current_user
from backend.schemas.auth import SignInRequest, SignUpRequest, UserResponse
from backend.services.auth_service import AuthError, auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/signup", status_code=status.HTTP_201_CREATED)
async def sign_up(payload: SignUpRequest, db: AsyncSession = Depends(get_db)):
    try:
        result = await auth_service.sign_up(db, payload)
        return {"status": "success", "data": result.model_dump(mode="json")}
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.post("/signin", status_code=status.HTTP_200_OK)
async def sign_in(payload: SignInRequest, db: AsyncSession = Depends(get_db)):
    try:
        result = await auth_service.sign_in(db, payload)
        return {"status": "success", "data": result.model_dump(mode="json")}
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc


@router.get("/me", status_code=status.HTTP_200_OK)
async def get_me(current_user: UserResponse = Depends(get_current_user)):
    return {"status": "success", "data": current_user.model_dump(mode="json")}
