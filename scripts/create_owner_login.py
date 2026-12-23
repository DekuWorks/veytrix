"""Create the hosted owner login on your own Mac.

    .venv/bin/python scripts/create_owner_login.py

Nothing secret is printed or saved to a file. Each value goes to the clipboard,
one at a time, for you to paste. The clipboard is cleared at the end.
"""

from __future__ import annotations

import getpass
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

from veytrix_api.credentials import (  # noqa: E402
    MIN_PASSWORD_LENGTH,
    CredentialError,
    hash_password,
    matching_step,
    new_totp_secret,
    parse_totp_secret,
)


def copy(value: str) -> None:
    subprocess.run(["pbcopy"], input=value.encode("utf-8"), check=True)


def ask_password() -> str:
    while True:
        first = getpass.getpass(f"New password (at least {MIN_PASSWORD_LENGTH} characters): ")
        if len(first) < MIN_PASSWORD_LENGTH:
            print("That is too short. A sentence of four or more random words works well.")
        elif first != getpass.getpass("Type it again: "):
            print("Those did not match.")
        else:
            return first


def confirm_authenticator(secret: str) -> None:
    raw = parse_totp_secret(secret)
    while True:
        code = getpass.getpass("Type the 6-digit code the app shows now (hidden): ").strip()
        if matching_step(raw, code, time.time()) is not None:
            print("The authenticator works.\n")
            return
        print("That code did not match. Check the key was pasted whole, then try the next code.")


def main() -> int:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        print("Run this in your own terminal window.", file=sys.stderr)
        return 1
    if shutil.which("pbcopy") is None:
        print("This script needs a Mac, because it uses the clipboard.", file=sys.stderr)
        return 1

    print("Step 1 of 4. Choose the password. Save it in your password manager.\n")
    password = ask_password()
    print("Working.\n")
    password_hash = hash_password(password)
    del password
    secret = new_totp_secret()
    try:
        copy(secret)
        print("Step 2 of 4. The authenticator key is on your clipboard.")
        print("In your authenticator app, add an account by setup key, name it Veytrix, and paste.")
        print("Choose time based if it asks.\n")
        confirm_authenticator(secret)

        copy(password_hash)
        print("Step 3 of 4. The password hash is on your clipboard.")
        input(
            "In Railway, api service, paste it as VEYTRIX_OWNER_PASSWORD_HASH. Then press Enter. "
        )

        copy(secret)
        print("\nStep 4 of 4. The authenticator key is on your clipboard again.")
        input("In Railway, api service, paste it as VEYTRIX_OWNER_TOTP_SECRET. Then press Enter. ")
    finally:
        copy("")
    print("\nDone. The clipboard is empty. If you use a clipboard history app, clear it too.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except CredentialError as exc:
        raise SystemExit(str(exc)) from None
    except KeyboardInterrupt:
        raise SystemExit("\nStopped. Nothing was saved.") from None
