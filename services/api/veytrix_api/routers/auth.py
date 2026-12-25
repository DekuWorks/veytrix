"""Sign in, sign out, and session status. Local mode has no login."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from veytrix_api import auth
from veytrix_api.credentials import MAX_PASSWORD_LENGTH
from veytrix_api.db import get_db
from veytrix_api.middleware import client_key
from veytrix_api.settings import Settings

router = APIRouter(prefix="/auth", tags=["auth"])
NOT_USED = "Sign-in is only used in hosted mode."
UNAVAILABLE = "Sign-in is unavailable because the database is down."


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    code: SecretStr = Field(min_length=6, max_length=6)


class SessionStatus(BaseModel):
    auth: Literal["not_configured", "owner_session"]
    signed_in: bool
    expires_at: datetime | None = None


def _hosted(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    if not settings.hosted:
        raise HTTPException(status_code=409, detail=NOT_USED)
    return settings


@router.post("/login", response_model=SessionStatus)
def login(
    body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)
) -> SessionStatus:
    settings = _hosted(request)
    try:
        token = auth.sign_in(
            db,
            settings,
            password=body.password.get_secret_value(),
            code=body.code.get_secret_value(),
            client=client_key(
                request.scope,
                trusted_proxy=settings.trusted_proxy if settings.hosted else "",
            ),
        )
        expires_at = auth.session_expiry(db, settings, token)
    except auth.LoginThrottled:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Wait 15 minutes, then try again.",
            headers={"Retry-After": str(int(auth.ATTEMPT_WINDOW.total_seconds()))},
        ) from None
    except auth.LoginRefused:
        raise HTTPException(
            status_code=401, detail="That password and code were not accepted."
        ) from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from None
    response.set_cookie(
        auth.COOKIE_NAME,
        token,
        max_age=int(auth.ABSOLUTE_LIFETIME.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="strict",
    )
    return SessionStatus(auth="owner_session", signed_in=True, expires_at=expires_at)


@router.post("/logout", response_model=SessionStatus)
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> SessionStatus:
    _hosted(request)
    try:
        auth.sign_out(db, auth.session_token(request.scope))
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from None
    response.delete_cookie(
        auth.COOKIE_NAME, path="/", secure=True, httponly=True, samesite="strict"
    )
    return SessionStatus(auth="owner_session", signed_in=False)


@router.get("/session", response_model=SessionStatus)
def session_status(request: Request, db: Session = Depends(get_db)) -> SessionStatus:
    """In hosted mode the middleware has already refused a signed-out caller."""

    settings: Settings = request.app.state.settings
    if not settings.hosted:
        return SessionStatus(auth="not_configured", signed_in=False)
    expires_at = auth.session_expiry(db, settings, auth.session_token(request.scope))
    return SessionStatus(
        auth="owner_session", signed_in=expires_at is not None, expires_at=expires_at
    )
