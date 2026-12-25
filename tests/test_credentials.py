import pytest

from veytrix_api.credentials import (
    CredentialError,
    hash_password,
    matching_step,
    new_totp_secret,
    parse_password_hash,
    parse_totp_secret,
    totp_code,
    verify_password,
)

RFC_SECRET = b"12345678901234567890"


@pytest.mark.parametrize(
    ("moment", "code"),
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
    ],
)
def test_totp_matches_the_rfc_6238_vectors(moment: int, code: str) -> None:
    assert totp_code(RFC_SECRET, moment // 30) == code
    assert matching_step(RFC_SECRET, code, moment) == moment // 30


def test_totp_accepts_one_step_either_side_and_nothing_else() -> None:
    now = 1_800_000_000
    step = now // 30
    for offset, accepted in ((-2, False), (-1, True), (0, True), (1, True), (2, False)):
        found = matching_step(RFC_SECRET, totp_code(RFC_SECRET, step + offset), now)
        assert (found == step + offset) is accepted
    for bad in ("", "12345", "1234567", "abcdef", "١٢٣٤٥٦"):
        assert matching_step(RFC_SECRET, bad, now) is None


def test_password_round_trip_and_salt() -> None:
    first, second = hash_password("a long enough phrase"), hash_password("a long enough phrase")

    assert first != second
    assert "a long enough phrase" not in first
    assert verify_password("a long enough phrase", parse_password_hash(first))
    assert not verify_password("a long enough phrasE", parse_password_hash(first))
    assert not verify_password("x" * 300, parse_password_hash(first))
    with pytest.raises(CredentialError):
        hash_password("short")


def test_malformed_or_weak_stored_values_are_refused() -> None:
    scheme, n, r, p, salt, key = hash_password("a long enough phrase").split(":")
    for stored in (
        "",
        "plain text",
        f"md5:{n}:{r}:{p}:{salt}:{key}",
        f"{scheme}:1024:{r}:{p}:{salt}:{key}",
        f"{scheme}:{n}:1:{p}:{salt}:{key}",
        f"{scheme}:{int(n) + 1}:{r}:{p}:{salt}:{key}",
        f"{scheme}:{n}:{r}:{p}:{salt[:6]}:{key}",
        f"{scheme}:{n}:{r}:{p}:{salt}:{key[:10]}",
        f"{scheme}:{n}:{r}:{p}:{salt}:not*base64",
    ):
        with pytest.raises(CredentialError):
            parse_password_hash(stored)
    for stored in ("", "JBSWY3DPEHPK3PXP", "not base32!"):
        with pytest.raises(CredentialError):
            parse_totp_secret(stored)
    assert len(parse_totp_secret(new_totp_secret())) == 20
