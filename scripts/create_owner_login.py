"""Create the hosted owner login on your own Mac.

Run it in the Mac's Terminal app, in a new window:

    .venv/bin/python scripts/create_owner_login.py

It shows one secret on the screen: a QR code that holds the authenticator key.
The QR code is erased, along with this window's scrollback, as soon as your code
is confirmed or the script stops. No secret is saved to a file. The clipboard
carries the values you paste, and is emptied at the end.
"""

from __future__ import annotations

import getpass
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "api"))

from veytrix_api.credentials import (  # noqa: E402
    MIN_PASSWORD_LENGTH,
    CredentialError,
    hash_password,
    matching_step,
    new_totp_secret,
    otpauth_uri,
    parse_totp_secret,
)

# The alternate screen keeps the QR code out of the normal scrollback.
ENTER_PRIVATE_SCREEN = "\033[?1049h"
CLEAR = "\033[H\033[2J"
CLEAR_SCROLLBACK = "\033[3J"
LEAVE_PRIVATE_SCREEN = "\033[?1049l"
# Fixed black on white, so the code scans in a light or a dark Terminal theme.
BLACK, WHITE = 16, 231
QUIET_ZONE = 2
LINES_BELOW_QR = 3


def qr_matrix(address: str) -> list[list[bool]]:
    """Dark modules are True. The quiet zone is included."""

    import qrcode

    code = qrcode.QRCode(
        error_correction=qrcode.constants.ERROR_CORRECT_L, border=QUIET_ZONE, box_size=1
    )
    code.add_data(address, optimize=0)
    code.make(fit=True)
    return [[bool(cell) for cell in row] for row in code.get_matrix()]


def render(matrix: Sequence[Sequence[bool]]) -> list[str]:
    """Two rows of modules fit in one line of text, using an upper half block."""

    lines = []
    for top in range(0, len(matrix), 2):
        upper = matrix[top]
        lower = matrix[top + 1] if top + 1 < len(matrix) else [False] * len(upper)
        cells = "".join(
            f"\033[38;5;{BLACK if a else WHITE};48;5;{BLACK if b else WHITE}m\u2580"
            for a, b in zip(upper, lower, strict=True)
        )
        lines.append(f"{cells}\033[0m")
    return lines


def why_no_qr(
    env: Mapping[str, str], size: os.terminal_size, width: int, height: int
) -> str | None:
    """Say why the QR code should stay off this screen, or None when it is fine."""

    if env.get("TERM_PROGRAM") == "vscode":
        return "An editor's built-in terminal can keep a copy of what it shows."
    if env.get("TMUX") or env.get("STY"):
        return "tmux and screen keep their own copy of what they show."
    if env.get("SCRIPT"):
        return "This terminal session is being recorded."
    if size.columns < width or size.lines < height:
        return f"This window is too small. It needs {width} columns and {height} lines."
    return None


def _stop(_signum: int, _frame: object) -> None:
    raise SystemExit("Stopped.")


@contextmanager
def private_screen() -> Iterator[None]:
    """Erase the screen and scrollback on the way out, however the script stops."""

    watched = [signal.SIGTERM, signal.SIGHUP]
    previous = {number: signal.signal(number, _stop) for number in watched}
    # Pausing with Ctrl-Z would leave the QR code on show.
    previous[signal.SIGTSTP] = signal.signal(signal.SIGTSTP, signal.SIG_IGN)
    try:
        sys.stdout.write(ENTER_PRIVATE_SCREEN + CLEAR)
        sys.stdout.flush()
        yield
    finally:
        sys.stdout.write(CLEAR + CLEAR_SCROLLBACK + LEAVE_PRIVATE_SCREEN + CLEAR_SCROLLBACK)
        sys.stdout.flush()
        for number, handler in previous.items():
            signal.signal(number, handler)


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


def code_matches(secret: str) -> bool:
    code = getpass.getpass("Type the 6-digit code the app shows now (hidden): ")
    return matching_step(parse_totp_secret(secret), code.replace(" ", ""), time.time()) is not None


def set_up_with_qr(secret: str, lines: Sequence[str]) -> None:
    note = "Scan this with your phone's camera or authenticator app, then add Veytrix."
    with private_screen():
        while True:
            sys.stdout.write(CLEAR + "\n".join([*lines, note]) + "\n")
            sys.stdout.flush()
            if code_matches(secret):
                return
            note = "That code did not match. Check the app, then type the next code."


def set_up_by_hand(secret: str) -> None:
    print("The setup key is on your clipboard. In your authenticator app, add an account by")
    print("setup key, name it Veytrix, and paste. Choose time based if it asks.\n")
    while not code_matches(secret):
        print("That code did not match. Check the key was pasted whole, then try the next code.")


def set_up_authenticator(secret: str) -> None:
    copy(secret)
    try:
        lines = render(qr_matrix(otpauth_uri(secret)))
    except ImportError:
        reason = "The QR library is missing. Run: .venv/bin/pip install -e '.[dev]'"
    else:
        width = lines[0].count("\u2580")
        reason = why_no_qr(
            os.environ, shutil.get_terminal_size((0, 0)), width, len(lines) + LINES_BELOW_QR
        )
        if reason is None:
            print("Step 2 of 4. The next screen shows a QR code. It holds your authenticator key,")
            print("so make sure nobody can see or record this screen. If you cannot scan it, the")
            print("same key is on your clipboard to paste into the app instead.\n")
            input("Press Enter to show it. ")
            set_up_with_qr(secret, lines)
            print("The authenticator works. The QR code and this window's history were erased.\n")
            return
    print(f"Step 2 of 4. No QR code this time. {reason}")
    print("To get one, press Ctrl-C and run this in a new window of the Mac's Terminal app.\n")
    set_up_by_hand(secret)
    print("The authenticator works.\n")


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
        set_up_authenticator(secret)

        copy(password_hash)
        print("Step 3 of 4. The password hash is on your clipboard.")
        input(
            "In Railway, api service, paste it as VEYTRIX_OWNER_PASSWORD_HASH. Then press Enter. "
        )

        copy(secret)
        print("\nStep 4 of 4. The authenticator key is on your clipboard.")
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
