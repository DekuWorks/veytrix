"""Sign in, sign out, and session status. Local mode has no login."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from veytrix_api import auth, oidc, phone_auth, phone_login
from veytrix_api.credentials import MAX_PASSWORD_LENGTH
from veytrix_api.db import get_db
from veytrix_api.middleware import client_key
from veytrix_api.settings import Settings


class PrivateValidationRoute(APIRoute):
    """Union validation must never reflect password, SMS, or OAuth request inputs."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError:
                return JSONResponse({"detail": "Invalid sign-in request."}, status_code=422)

        return handle


router = APIRouter(prefix="/auth", tags=["auth"], route_class=PrivateValidationRoute)
NOT_USED = "Sign-in is only used in hosted mode."
UNAVAILABLE = "Sign-in is unavailable because the database is down."


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)
    code: SecretStr = Field(min_length=6, max_length=6)


class LoginOptionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["options"]


class SsoStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["sso_start"]
    provider: oidc.Provider


class SsoCallbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["sso_callback"]
    provider: oidc.Provider
    code: SecretStr = Field(min_length=1, max_length=4096)
    state: SecretStr = Field(min_length=20, max_length=128)


class SsoFinishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["sso_totp"]
    code: SecretStr = Field(min_length=6, max_length=6)


class SsoCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["sso_cancel"]


class PhoneStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["phone_start"]


class PhoneVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: Literal["phone_verify"]
    code: SecretStr = Field(min_length=6, max_length=6)


class SessionStatus(BaseModel):
    auth: Literal["not_configured", "owner_session"]
    signed_in: bool
    expires_at: datetime | None = None


class LoginOptions(BaseModel):
    providers: list[oidc.Provider]
    phone_available: bool = False


class SsoRedirect(BaseModel):
    authorization_url: str


class AuthenticatorRequired(BaseModel):
    requires_authenticator: Literal[True] = True


class PhoneCodeSent(BaseModel):
    requires_phone_code: Literal[True] = True


LoginBody = (
    LoginRequest
    | LoginOptionsRequest
    | SsoStartRequest
    | SsoCallbackRequest
    | SsoFinishRequest
    | SsoCancelRequest
    | PhoneStartRequest
    | PhoneVerifyRequest
)
LoginResult = SessionStatus | LoginOptions | SsoRedirect | AuthenticatorRequired | PhoneCodeSent


def _hosted(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    if not settings.hosted:
        raise HTTPException(status_code=409, detail=NOT_USED)
    return settings


def _sso_cookie(response: Response, cookie: str) -> None:
    response.set_cookie(
        oidc.COOKIE_NAME,
        cookie,
        max_age=int(oidc.LIFETIME.total_seconds()),
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def _clear_sso_cookie(response: Response) -> None:
    response.delete_cookie(oidc.COOKIE_NAME, path="/", secure=True, httponly=True, samesite="lax")


def _sso_error(status: int, detail: str) -> JSONResponse:
    response = JSONResponse({"detail": detail, "restart_sign_in": True}, status_code=status)
    _clear_sso_cookie(response)
    return response


@router.post("/login", response_model=LoginResult)
async def login(
    body: LoginBody, request: Request, response: Response, db: Session = Depends(get_db)
) -> LoginResult | Response:
    """One origin-checked public endpoint; OIDC callbacks arrive through the web app.

    A provider redirect never calls this API directly. The SPA clears its URL
    and submits the code/state here with the same Origin as every other write.
    """

    settings = _hosted(request)
    sso_cookie = auth.cookie_token(request.scope, oidc.COOKIE_NAME)
    if isinstance(body, LoginOptionsRequest):
        return LoginOptions(
            providers=oidc.available_providers(settings),
            phone_available=phone_login.configured(settings),
        )
    try:
        if isinstance(body, SsoCancelRequest):
            await run_in_threadpool(oidc.discard, db, sso_cookie)
            _clear_sso_cookie(response)
            return LoginOptions(
                providers=oidc.available_providers(settings),
                phone_available=phone_login.configured(settings),
            )
        if isinstance(body, PhoneStartRequest):
            cookie = await phone_auth.start(db, settings, sso_cookie)
            _sso_cookie(response, cookie)
            return PhoneCodeSent()
        if isinstance(body, PhoneVerifyRequest):
            cookie = await phone_auth.verify(
                db, settings, cookie=sso_cookie, code=body.code.get_secret_value()
            )
            _sso_cookie(response, cookie)
            return AuthenticatorRequired()
        if isinstance(body, SsoStartRequest):
            url, cookie = await oidc.start(db, settings, body.provider, sso_cookie)
            _sso_cookie(response, cookie)
            return SsoRedirect(authorization_url=url)
        if isinstance(body, SsoCallbackRequest):
            cookie = await oidc.callback(
                db,
                settings,
                body.provider,
                cookie=sso_cookie,
                code=body.code.get_secret_value(),
                state=body.state.get_secret_value(),
            )
            _sso_cookie(response, cookie)
            return AuthenticatorRequired()

        caller = client_key(
            request.scope,
            trusted_proxy=settings.trusted_proxy if settings.hosted else "",
        )
        if isinstance(body, SsoFinishRequest):
            token = await run_in_threadpool(
                auth.sign_in_sso,
                db,
                settings,
                sso_token=sso_cookie,
                code=body.code.get_secret_value(),
                client=caller,
            )
        else:
            token = await run_in_threadpool(
                auth.sign_in,
                db,
                settings,
                password=body.password.get_secret_value(),
                code=body.code.get_secret_value(),
                client=caller,
            )
        expires_at = await run_in_threadpool(auth.session_expiry, db, settings, token)
    except oidc.SsoUnavailable:
        return _sso_error(
            503, "This sign-in method is unavailable. Use your password or try later."
        )
    except phone_login.PhoneLoginUnavailable:
        return _sso_error(503, "Phone sign-in is unavailable. Use another sign-in method.")
    except phone_login.PhoneLoginThrottled:
        result = _sso_error(
            429, "The phone sign-in limit was reached. Wait before requesting another text."
        )
        result.headers["Retry-After"] = "60"
        return result
    except phone_auth.PhoneCodeRefused as exc:
        if exc.restart:
            return _sso_error(401, "That text message code was not accepted. Start again.")
        return JSONResponse(
            {"detail": "That text message code was not accepted. Try again."}, status_code=401
        )
    except (oidc.SsoRefused, auth.SsoProofRefused):
        return _sso_error(401, "That sign-in could not be completed. Start again.")
    except auth.LoginThrottled:
        raise HTTPException(
            status_code=429,
            detail="Too many failed attempts. Wait 15 minutes, then try again.",
            headers={"Retry-After": str(int(auth.ATTEMPT_WINDOW.total_seconds()))},
        ) from None
    except auth.LoginRefused:
        raise HTTPException(
            status_code=401,
            detail=(
                "That authenticator code was not accepted. Use a fresh code and try again."
                if isinstance(body, SsoFinishRequest)
                else "That password and code were not accepted."
            ),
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
    if sso_cookie:
        _clear_sso_cookie(response)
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
