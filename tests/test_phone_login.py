"""Twilio adapter contracts; every HTTP exchange uses an in-memory transport."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx2
import pytest
from pydantic import SecretStr

from veytrix_api import phone_login

ACCOUNT = "AC" + "a" * 32
SERVICE = "VA" + "b" * 32
VERIFICATION = "VE" + "c" * 32
OWNER_PHONE = "+15005550006"
SETTINGS = SimpleNamespace(
    hosted=True,
    twilio_account_sid=ACCOUNT,
    twilio_auth_token=SecretStr("test-provider-token"),
    twilio_verify_service_sid=SERVICE,
    owner_phone_e164=SecretStr(OWNER_PHONE),
)
RESPONSE = {
    "sid": VERIFICATION,
    "account_sid": ACCOUNT,
    "service_sid": SERVICE,
    "to": OWNER_PHONE,
    "channel": "sms",
    "status": "pending",
    "valid": False,
}


def settings(**overrides):
    return SimpleNamespace(**(vars(SETTINGS) | overrides))


def intercept(monkeypatch, handler):
    real_client = httpx2.AsyncClient
    calls = []

    def factory(**kwargs):
        calls.append(kwargs)
        return real_client(**kwargs, transport=httpx2.MockTransport(handler))

    monkeypatch.setattr(phone_login.httpx2, "AsyncClient", factory)
    return calls


def check(code="123456", sid=VERIFICATION):
    return asyncio.run(phone_login.check_owner_code(SETTINGS, verification_sid=sid, code=code))


@pytest.mark.parametrize(
    "overrides",
    [
        {"hosted": False},
        {"twilio_account_sid": ""},
        {"twilio_account_sid": "AC/path/injection"},
        {"twilio_auth_token": SecretStr("")},
        {"twilio_auth_token": SecretStr("secret\r\nheader")},
        {"twilio_verify_service_sid": "VA/path/injection"},
        {"owner_phone_e164": SecretStr("500-555-0006")},
        {"owner_phone_e164": SecretStr("+0123456789")},
    ],
)
def test_incomplete_or_invalid_config_never_contacts_provider(monkeypatch, overrides):
    def forbidden(**kwargs):
        pytest.fail("incomplete configuration must not create an HTTP client")

    monkeypatch.setattr(phone_login.httpx2, "AsyncClient", forbidden)
    value = settings(**overrides)
    assert not phone_login.configured(value)
    with pytest.raises(phone_login.PhoneLoginUnavailable):
        asyncio.run(phone_login.send_owner_code(value))


def test_start_uses_only_saved_owner_and_bounded_nonredirecting_client(monkeypatch):
    received = []

    def handle(request):
        received.append(request)
        return httpx2.Response(201, json=RESPONSE)

    calls = intercept(monkeypatch, handle)
    assert phone_login.configured(SETTINGS)
    assert asyncio.run(phone_login.send_owner_code(SETTINGS)) == VERIFICATION
    assert len(received) == len(calls) == 1
    request = received[0]
    assert str(request.url) == f"{phone_login.BASE_URL}/{SERVICE}/Verifications"
    assert parse_qs(request.content.decode()) == {"To": [OWNER_PHONE], "Channel": ["sms"]}
    assert calls[0]["follow_redirects"] is False
    assert calls[0]["timeout"].connect == 3
    assert calls[0]["timeout"].read == 8
    assert "Code" not in request.content.decode()


def test_check_uses_stored_sid_and_only_approved_status(monkeypatch):
    statuses = iter(["pending", "approved"])

    def handle(request):
        assert str(request.url) == f"{phone_login.BASE_URL}/{SERVICE}/VerificationCheck"
        assert parse_qs(request.content.decode()) == {
            "VerificationSid": [VERIFICATION],
            "Code": ["123456"],
        }
        return httpx2.Response(200, json=RESPONSE | {"status": next(statuses), "valid": True})

    intercept(monkeypatch, handle)
    assert not check()
    assert check()


@pytest.mark.parametrize(
    "changes",
    [
        {"sid": "VE" + "d" * 32},
        {"service_sid": "VA" + "d" * 32},
        {"account_sid": "AC" + "d" * 32},
        {"to": "+15005550007"},
        {"channel": "call"},
        {"status": "unknown"},
    ],
)
def test_approved_proof_for_any_other_identity_is_refused(monkeypatch, changes):
    intercept(
        monkeypatch,
        lambda request: httpx2.Response(200, json=RESPONSE | {"status": "approved"} | changes),
    )
    with pytest.raises(phone_login.PhoneLoginUnavailable):
        check()


@pytest.mark.parametrize(
    "status", ["canceled", "max_attempts_reached", "deleted", "failed", "expired"]
)
def test_final_unsuccessful_status_is_not_identity_proof(monkeypatch, status):
    intercept(monkeypatch, lambda request: httpx2.Response(200, json=RESPONSE | {"status": status}))
    assert not check()


@pytest.mark.parametrize("status", [302, 400, 401, 403, 500, 503])
def test_provider_failure_or_redirect_does_not_retry_or_leak_response(monkeypatch, status):
    requests = []

    def handle(request):
        requests.append(request)
        return httpx2.Response(
            status,
            headers={"Location": "https://example.test/should-never-be-contacted"},
            json={"detail": "sensitive provider detail", "to": OWNER_PHONE, "code": "123456"},
        )

    intercept(monkeypatch, handle)
    with pytest.raises(phone_login.PhoneLoginUnavailable) as error:
        asyncio.run(phone_login.send_owner_code(SETTINGS))
    assert len(requests) == 1
    assert str(error.value) == "Phone sign-in is temporarily unavailable."


def test_rate_limit_and_removed_verification_are_distinct(monkeypatch):
    replies = iter([httpx2.Response(429), httpx2.Response(404)])
    intercept(monkeypatch, lambda request: next(replies))
    with pytest.raises(phone_login.PhoneLoginThrottled):
        check()
    assert not check()


@pytest.mark.parametrize("body", [None, [], {}, {"status": "approved"}, RESPONSE | {"status": []}])
def test_missing_or_nonobject_response_is_never_proof(monkeypatch, body):
    intercept(monkeypatch, lambda request: httpx2.Response(200, json=body))
    with pytest.raises(phone_login.PhoneLoginUnavailable):
        check()


def test_transport_timeout_does_not_retry_or_leak_exception(monkeypatch):
    requests = []

    def handle(request):
        requests.append(request)
        raise httpx2.ReadTimeout("private provider content", request=request)

    intercept(monkeypatch, handle)
    with pytest.raises(phone_login.PhoneLoginUnavailable) as error:
        asyncio.run(phone_login.send_owner_code(SETTINGS))
    assert len(requests) == 1
    assert "private" not in str(error.value)


def test_total_deadline_stops_a_hanging_exchange(monkeypatch):
    async def hanging(request):
        await asyncio.sleep(1)
        pytest.fail("the total timeout should cancel this task")

    monkeypatch.setattr(phone_login, "TOTAL_TIMEOUT_SECONDS", 0.01)
    intercept(monkeypatch, hanging)
    with pytest.raises(phone_login.PhoneLoginUnavailable):
        check()


@pytest.mark.parametrize(
    "code,sid", [("bad", VERIFICATION), ("１２３４５６", VERIFICATION), ("123456", "bad")]
)
def test_invalid_check_input_is_refused_without_network(monkeypatch, code, sid):
    def forbidden(**kwargs):
        pytest.fail("invalid input must not create an HTTP client")

    monkeypatch.setattr(phone_login.httpx2, "AsyncClient", forbidden)
    assert not check(code, sid)


def test_private_configuration_has_no_printable_values():
    credentials = phone_login._credentials(SETTINGS)
    assert credentials is not None
    for value in [OWNER_PHONE, "test-provider-token", ACCOUNT]:
        assert value not in repr(credentials)
