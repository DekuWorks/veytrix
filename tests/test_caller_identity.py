"""Lockout and the rate limit trust X-Real-IP only from the known web proxy."""

from __future__ import annotations

import hashlib
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, select
from sqlalchemy.orm import Session

from comms_helpers import scratch_database
from hosted_helpers import ORIGIN, WEB_PROXY, hosted_settings
from veytrix_api.main import create_app
from veytrix_api.middleware import client_key
from veytrix_api.models import LoginAttemptRow, OwnerSessionRow
from veytrix_api.settings import BootRefused

ROOT = Path(__file__).resolve().parents[1]
NGINX_TEMPLATE = ROOT / "infra" / "docker" / "nginx.conf.template"
LOGIN = "/api/v1/auth/login"
WRITE = {"Origin": ORIGIN}
FORGED = "198.51.100.77"
PEER = "203.0.113.40"
CALLER_A = "203.0.113.10"
CALLER_B = "198.51.100.20"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def test_direct_connection_ignores_a_forged_real_ip() -> None:
    scope = {
        "client": (PEER, 50000),
        "headers": [(b"x-real-ip", FORGED.encode("ascii"))],
    }
    assert client_key(scope, trusted_proxy=WEB_PROXY) == PEER
    assert client_key(scope, trusted_proxy=WEB_PROXY) != FORGED


def test_trusted_proxy_uses_the_forwarded_caller() -> None:
    first = {
        "client": (WEB_PROXY, 50000),
        "headers": [(b"x-real-ip", CALLER_A.encode("ascii"))],
    }
    second = {
        "client": (WEB_PROXY, 50000),
        "headers": [(b"x-real-ip", CALLER_B.encode("ascii"))],
    }
    assert client_key(first, trusted_proxy=WEB_PROXY) == CALLER_A
    assert client_key(second, trusted_proxy=WEB_PROXY) == CALLER_B
    assert client_key(first, trusted_proxy=WEB_PROXY) != client_key(second, trusted_proxy=WEB_PROXY)


def test_hosted_boot_needs_the_trusted_proxy() -> None:
    with pytest.raises(BootRefused, match="VEYTRIX_TRUSTED_PROXY"):
        create_app(hosted_settings(trusted_proxy=""))


def test_nginx_forwards_the_incoming_real_ip() -> None:
    text = NGINX_TEMPLATE.read_text(encoding="utf-8")
    assert "map $http_x_real_ip $caller_ip" in text
    assert "default $http_x_real_ip;" in text
    assert '""      $remote_addr;' in text
    assert "proxy_set_header X-Real-IP $caller_ip;" in text
    assert "proxy_set_header X-Forwarded-For $caller_ip;" in text
    assert "proxy_set_header X-Real-IP $remote_addr;" not in text


@pytest.fixture(scope="module")
def database_url() -> str:
    return scratch_database("veytrix_caller_test")


@pytest.fixture()
def app(database_url: str) -> Iterator:
    application = create_app(hosted_settings())
    application.state.engine.dispose()
    application.state.engine = create_engine(database_url)
    with Session(application.state.engine) as db:
        db.execute(delete(LoginAttemptRow))
        db.execute(delete(OwnerSessionRow))
        db.commit()
    yield application
    application.state.engine.dispose()


def test_direct_forged_real_ip_does_not_change_the_recorded_login_caller(app) -> None:
    with TestClient(app, base_url=ORIGIN, client=(PEER, 50000)) as client:
        response = client.post(
            LOGIN,
            json={"password": "wrong password here", "code": "000000"},
            headers={**WRITE, "X-Real-IP": FORGED},
        )
    assert response.status_code == 401
    with Session(app.state.engine) as db:
        recorded = db.scalars(select(LoginAttemptRow.client_hash)).one()
    assert recorded == _hash(PEER)
    assert recorded != _hash(FORGED)


def test_proxy_forwarded_caller_is_recorded_and_distinct(app) -> None:
    with TestClient(app, base_url=ORIGIN, client=(WEB_PROXY, 50000)) as proxy:
        first = proxy.post(
            LOGIN,
            json={"password": "wrong password here", "code": "000000"},
            headers={**WRITE, "X-Real-IP": CALLER_A},
        )
        second = proxy.post(
            LOGIN,
            json={"password": "wrong password here", "code": "000000"},
            headers={**WRITE, "X-Real-IP": CALLER_B},
        )
    assert first.status_code == second.status_code == 401
    with Session(app.state.engine) as db:
        recorded = set(db.scalars(select(LoginAttemptRow.client_hash)))
    assert recorded == {_hash(CALLER_A), _hash(CALLER_B)}
    assert _hash(WEB_PROXY) not in recorded
    assert _hash(FORGED) not in recorded


def test_proxy_rate_limit_is_per_forwarded_caller(database_url: str) -> None:
    application = create_app(hosted_settings(rate_limit_per_minute=2))
    application.state.engine.dispose()
    application.state.engine = create_engine(database_url)
    with TestClient(application, base_url=ORIGIN, client=(WEB_PROXY, 50000)) as proxy:
        first = {"X-Real-IP": CALLER_A}
        assert [proxy.get("/api/v1/diagnostics", headers=first).status_code for _ in range(3)] == [
            401,
            401,
            429,
        ]
        other = proxy.get("/api/v1/diagnostics", headers={"X-Real-IP": CALLER_B})
        assert other.status_code == 401
    application.state.engine.dispose()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _HeaderRecorder(BaseHTTPRequestHandler):
    recorded: dict[str, str] = {}

    def do_GET(self) -> None:  # noqa: N802
        type(self).recorded = {
            "x-real-ip": self.headers.get("X-Real-IP", ""),
            "x-forwarded-for": self.headers.get("X-Forwarded-For", ""),
        }
        body = b"ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


def _render_nginx(template: str, *, port: int, upstream: str, resolvers: str) -> str:
    return (
        template.replace("${PORT}", str(port))
        .replace("${API_UPSTREAM}", upstream)
        .replace("${NGINX_LOCAL_RESOLVERS}", resolvers)
    )


@pytest.mark.skipif(shutil.which("nginx") is None, reason="nginx is not installed")
def test_nginx_forwards_an_incoming_real_ip_to_the_upstream(tmp_path: Path) -> None:
    nginx = shutil.which("nginx")
    assert nginx is not None
    upstream_port = _free_port()
    listen_port = _free_port()
    recorder = ThreadingHTTPServer(("127.0.0.1", upstream_port), _HeaderRecorder)
    thread = Thread(target=recorder.serve_forever, daemon=True)
    thread.start()

    html = tmp_path / "html"
    html.mkdir()
    (html / "index.html").write_text("ok\n", encoding="utf-8")
    rendered = _render_nginx(
        NGINX_TEMPLATE.read_text(encoding="utf-8"),
        port=listen_port,
        upstream=f"127.0.0.1:{upstream_port}",
        resolvers="127.0.0.1",
    ).replace("root /usr/share/nginx/html;", f"root {html};")
    config = tmp_path / "nginx.conf"
    config.write_text(
        "\n".join(
            [
                f"pid {tmp_path / 'nginx.pid'};",
                f"error_log {tmp_path / 'error.log'};",
                "events {}",
                "http {",
                f"access_log {tmp_path / 'access.log'};",
                f"client_body_temp_path {tmp_path / 'client'};",
                f"proxy_temp_path {tmp_path / 'proxy'};",
                f"fastcgi_temp_path {tmp_path / 'fastcgi'};",
                f"uwsgi_temp_path {tmp_path / 'uwsgi'};",
                f"scgi_temp_path {tmp_path / 'scgi'};",
                rendered,
                "}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [nginx, "-p", str(tmp_path), "-c", str(config), "-g", "daemon off;"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.time() + 5
        last_error = ""
        while time.time() < deadline:
            if process.poll() is not None:
                last_error = process.stderr.read() if process.stderr else "nginx exited"
                break
            try:
                with socket.create_connection(("127.0.0.1", listen_port), timeout=0.2):
                    last_error = ""
                    break
            except OSError as exc:
                last_error = str(exc)
                time.sleep(0.05)
        else:
            pytest.fail(f"nginx did not start: {last_error}")
        if process.poll() is not None:
            pytest.fail(f"nginx did not start: {last_error}")

        forwarded = (
            f"GET /api/v1/health HTTP/1.1\r\n"
            f"Host: 127.0.0.1\r\n"
            f"X-Real-IP: {CALLER_A}\r\n"
            f"X-Forwarded-For: {CALLER_A}\r\n"
            f"Connection: close\r\n"
            f"\r\n"
        )
        with socket.create_connection(("127.0.0.1", listen_port), timeout=2) as sock:
            sock.sendall(forwarded.encode("ascii"))
            sock.recv(4096)
        recorded = _HeaderRecorder.recorded
        assert recorded["x-real-ip"] == CALLER_A
        assert recorded["x-forwarded-for"] == CALLER_A
        assert recorded["x-real-ip"] not in {"127.0.0.1", "::1"}

        missing = "GET /api/v1/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
        with socket.create_connection(("127.0.0.1", listen_port), timeout=2) as sock:
            sock.sendall(missing.encode("ascii"))
            sock.recv(4096)
        fallback = _HeaderRecorder.recorded
        assert fallback["x-real-ip"] in {"127.0.0.1", "::1"}
        assert fallback["x-forwarded-for"] == fallback["x-real-ip"]
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        recorder.shutdown()
        recorder.server_close()
        thread.join(timeout=5)
