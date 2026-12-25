"""The login script, run in a real pseudo-terminal with a fake clipboard. Throwaway values only."""

from __future__ import annotations

import contextlib
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time
import tomllib
from fcntl import ioctl
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import create_owner_login as script
from qr_decoder import decode, modules_on_screen
from veytrix_api.credentials import (
    CredentialError,
    new_totp_secret,
    otpauth_uri,
    parse_password_hash,
    parse_totp_secret,
    totp_code,
    verify_password,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "create_owner_login.py"
PASSWORD = "four throwaway words here"
# Makes the pseudo-terminal the controlling one, so hidden prompts and Ctrl-C work.
TAKE_TERMINAL = (
    "import fcntl, os, sys, termios; "
    "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
    "os.execv(sys.argv[1], sys.argv[1:])"
)
ERASED = script.CLEAR + script.CLEAR_SCROLLBACK + script.LEAVE_PRIVATE_SCREEN


def test_address_is_the_standard_form_named_veytrix() -> None:
    secret = new_totp_secret()
    parts = urlsplit(otpauth_uri(secret))

    assert (parts.scheme, parts.netloc, parts.path) == ("otpauth", "totp", "/Veytrix:owner")
    assert parse_qs(parts.query) == {"secret": [secret], "issuer": ["Veytrix"]}
    with pytest.raises(CredentialError):
        otpauth_uri("JBSWY3DPEHPK3PXP")


def test_drawn_qr_code_reads_back_as_the_address() -> None:
    for _ in range(20):
        address = otpauth_uri(new_totp_secret())
        lines = script.render(script.qr_matrix(address))

        assert decode(modules_on_screen("\n".join(lines))) == address
        assert len(lines) + script.LINES_BELOW_QR <= 24
        assert lines[0].count("\u2580") <= 80


def test_qr_code_stays_off_screens_that_keep_a_copy() -> None:
    size = os.terminal_size((80, 24))
    assert script.why_no_qr({"TERM_PROGRAM": "Apple_Terminal"}, size, 41, 24) is None
    for env in ({"TERM_PROGRAM": "vscode"}, {"TMUX": "x"}, {"STY": "x"}, {"SCRIPT": "x"}):
        assert script.why_no_qr(env, size, 41, 24)
    assert "too small" in str(script.why_no_qr({}, os.terminal_size((40, 24)), 41, 24))
    assert "too small" in str(script.why_no_qr({}, os.terminal_size((80, 23)), 41, 24))


def test_qr_library_is_a_developer_extra_only() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert not any("qrcode" in item for item in project["dependencies"])
    assert any(item.startswith("qrcode") for item in project["optional-dependencies"]["dev"])
    for path in (ROOT / "services").rglob("*.py"):
        assert "import qrcode" not in path.read_text(encoding="utf-8"), path.name


class Session:
    """Drives the script the way a person would."""

    def __init__(self, folder: Path, **env: str) -> None:
        self.clipboard = folder / "clipboard"
        fake = folder / "pbcopy"
        fake.write_text(f'#!/bin/sh\ncat > "{self.clipboard}"\n')
        fake.chmod(0o755)
        inherited = {
            key: value
            for key, value in os.environ.items()
            if key not in ("TERM_PROGRAM", "TMUX", "STY", "SCRIPT", "LINES", "COLUMNS")
        }
        values = {**inherited, "PATH": f"{folder}:{os.environ['PATH']}", **env}
        self.fd, terminal = pty.openpty()
        ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        # A new process, not a fork: forking a test run that has threads can deadlock.
        self.process = subprocess.Popen(
            [sys.executable, "-c", TAKE_TERMINAL, sys.executable, str(SCRIPT)],
            stdin=terminal,
            stdout=terminal,
            stderr=terminal,
            env=values,
            start_new_session=True,
        )
        os.close(terminal)
        self.raw = b""
        self.seen = 0

    @property
    def output(self) -> str:
        # Decode the whole stream, because one read can end in the middle of a character.
        return self.raw.decode("utf-8", "ignore")

    def until(self, text: str) -> str:
        """Wait for text and return what was printed since the last wait."""

        deadline = time.monotonic() + 20
        while text not in self.output[self.seen :]:
            assert time.monotonic() < deadline, self.output[self.seen :]
            if select.select([self.fd], [], [], 0.2)[0]:
                try:
                    self.raw += os.read(self.fd, 65536)
                except OSError:
                    break
        fresh = self.output[self.seen :]
        assert text in fresh, fresh
        self.seen = len(self.output)
        return fresh.replace("\r\n", "\n")

    def type(self, text: str) -> None:
        os.write(self.fd, f"{text}\n".encode())

    def choose_password(self) -> None:
        self.until("characters): ")
        self.type("short")
        self.until("characters): ")
        self.type(PASSWORD)
        self.until("again: ")
        self.type(PASSWORD)

    def interrupt(self) -> int:
        """Press Ctrl-C until it stops.

        Python can miss one that lands just before it starts waiting for a line.
        """

        return self.finish(press=b"\x03")

    def finish(self, press: bytes = b"") -> int:
        deadline = time.monotonic() + 20
        pressed = 0.0
        while time.monotonic() < deadline:
            if press and time.monotonic() - pressed > 1:
                os.write(self.fd, press)
                pressed = time.monotonic()
            if select.select([self.fd], [], [], 0.1)[0]:
                with contextlib.suppress(OSError):
                    self.raw += os.read(self.fd, 65536)
            if self.process.poll() is not None:
                with contextlib.suppress(OSError):
                    while select.select([self.fd], [], [], 0)[0]:
                        chunk = os.read(self.fd, 65536)
                        if not chunk:
                            break
                        self.raw += chunk
                os.close(self.fd)
                return self.process.returncode
        self.process.kill()
        raise AssertionError("The script did not stop.")


def current_code(secret: str) -> str:
    return totp_code(parse_totp_secret(secret), int(time.time()) // 30)


def show_qr(session: Session) -> str:
    """Reach the QR screen and return the secret read from it."""

    session.choose_password()
    session.until("Press Enter to show it. ")
    session.type("")
    screen = session.until("(hidden): ")
    assert screen.index(script.ENTER_PRIVATE_SCREEN) < screen.index("\u2580")
    address = decode(modules_on_screen(screen))
    return parse_qs(urlsplit(address).query)["secret"][0]


def test_whole_setup_with_a_scanned_qr_code(tmp_path: Path) -> None:
    session = Session(tmp_path, TERM_PROGRAM="Apple_Terminal")
    secret = show_qr(session)
    assert session.clipboard.read_text() == secret

    session.type("000000" if current_code(secret) != "000000" else "000001")
    assert "did not match" in session.until("(hidden): ")
    session.type(current_code(secret))
    after = session.until("Then press Enter. ")
    assert ERASED in after
    assert "\u2580" not in after[after.index(ERASED) :]
    stored = session.clipboard.read_text()
    assert verify_password(PASSWORD, parse_password_hash(stored))

    session.type("")
    session.until("Then press Enter. ")
    assert session.clipboard.read_text() == secret
    session.type("")
    assert session.finish() == 0
    assert session.clipboard.read_text() == ""
    for value in (PASSWORD, secret, stored):
        assert value not in session.output


@pytest.mark.parametrize("how", ["ctrl-c", "terminate", "close the window"])
def test_qr_code_is_erased_when_the_script_stops_early(tmp_path: Path, how: str) -> None:
    session = Session(tmp_path)
    secret = show_qr(session)
    if how == "ctrl-c":
        assert session.interrupt() != 0
    else:
        session.process.send_signal(signal.SIGTERM if how == "terminate" else signal.SIGHUP)
        assert session.finish() != 0
    rest = session.output[session.seen :]
    assert ERASED in rest and "\u2580" not in rest
    assert session.clipboard.read_text() == ""
    assert secret not in session.output and "Traceback" not in session.output


def test_ctrl_z_cannot_leave_the_qr_code_on_screen(tmp_path: Path) -> None:
    session = Session(tmp_path)
    secret = show_qr(session)
    session.process.send_signal(signal.SIGTSTP)
    session.type(current_code(secret))
    session.until("Step 3 of 4")
    assert session.interrupt() != 0


def test_editor_terminal_falls_back_to_the_clipboard(tmp_path: Path) -> None:
    session = Session(tmp_path, TERM_PROGRAM="vscode")
    session.choose_password()
    screen = session.until("(hidden): ")
    assert "No QR code this time" in screen and "\u2580" not in screen
    secret = session.clipboard.read_text()
    session.type(current_code(secret))
    session.until("Step 3 of 4")
    assert session.interrupt() != 0
    assert session.clipboard.read_text() == ""
    assert secret not in session.output
