"""Authenticated one-file handoff over a local HTTP server and UDP discovery."""

from __future__ import annotations

import hashlib
import hmac
import http.server
import json
import mimetypes
import os
import secrets
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

DISCOVERY_PORT = 54321
DISCOVERY_INTERVAL = 2.0
MAX_DISCOVERY_PACKET = 4096


@dataclass(frozen=True)
class Peer:
    device_id: str
    name: str
    os_name: str
    host: str
    port: int
    staged: bool
    last_seen: float


def _derive_key(pin: str) -> bytes:
    if len(pin) < 6:
        raise ValueError("Pairing PIN must contain at least 6 characters")
    return hashlib.pbkdf2_hmac(
        "sha256", pin.encode("utf-8"), b"airtele-pair-v1", 180_000, dklen=32
    )


def _json_response(handler: http.server.BaseHTTPRequestHandler, status: int, data: Any) -> None:
    payload = json.dumps(data).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(payload)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(payload)


class AirTeleServer:
    def __init__(
        self,
        pin: str,
        name: str | None = None,
        port: int = 0,
        discovery_port: int = DISCOVERY_PORT,
    ) -> None:
        self.pin = pin
        self._key = _derive_key(pin)
        self.name = name or socket.gethostname()
        self.device_id = secrets.token_hex(8)
        self.discovery_port = discovery_port
        self._staged: Path | None = None
        self._lock = threading.RLock()
        self._challenges: dict[str, float] = {}
        self._sessions: dict[str, float] = {}
        self._stop = threading.Event()

        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            server_version = "AirTele/0.1"

            def log_message(self, _format: str, *_args: object) -> None:
                return

            def do_GET(self) -> None:
                if self.path == "/challenge":
                    nonce = secrets.token_urlsafe(24)
                    with outer._lock:
                        outer._challenges = {
                            key: expiry for key, expiry in outer._challenges.items()
                            if expiry >= time.monotonic()
                        }
                        outer._challenges[nonce] = time.monotonic() + 60
                    _json_response(self, 200, {"nonce": nonce})
                    return
                _json_response(self, 404, {"error": "not found"})

            def do_POST(self) -> None:
                if self.path == "/pair":
                    try:
                        body = self._body_json()
                        nonce = str(body["nonce"])
                        proof = str(body["proof"])
                    except (ValueError, KeyError, TypeError):
                        _json_response(self, 400, {"error": "invalid pairing request"})
                        return
                    with outer._lock:
                        expires = outer._challenges.pop(nonce, None)
                    expected = hmac.new(outer._key, nonce.encode(), hashlib.sha256).hexdigest()
                    if expires is None or expires < time.monotonic() or not hmac.compare_digest(
                        expected, proof
                    ):
                        _json_response(self, 401, {"error": "pairing rejected"})
                        return
                    token = secrets.token_urlsafe(32)
                    with outer._lock:
                        now = time.monotonic()
                        outer._sessions = {
                            key: expiry for key, expiry in outer._sessions.items()
                            if expiry >= now
                        }
                        outer._sessions[token] = now + 600
                    _json_response(self, 200, {"token": token})
                    return
                if self.path == "/drop":
                    token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                    with outer._lock:
                        expiry = outer._sessions.pop(token, 0)
                        authenticated = expiry >= time.monotonic()
                        staged = outer._staged
                    if not authenticated:
                        _json_response(self, 401, {"error": "authentication required"})
                        return
                    if staged is None or not staged.is_file():
                        _json_response(self, 404, {"error": "nothing is staged"})
                        return
                    filename = quote(staged.name, safe="")
                    self.send_response(200)
                    content_type = mimetypes.guess_type(staged.name)[0] or "application/octet-stream"
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{filename}")
                    self.send_header("Content-Length", str(staged.stat().st_size))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    with staged.open("rb") as stream:
                        while chunk := stream.read(1024 * 1024):
                            self.wfile.write(chunk)
                    return
                _json_response(self, 404, {"error": "not found"})

            def _body_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 1 or length > 16_384:
                    raise ValueError("invalid request size")
                value = json.loads(self.rfile.read(length))
                if not isinstance(value, dict):
                    raise ValueError("invalid JSON object")
                return value

        self.httpd = http.server.ThreadingHTTPServer(("0.0.0.0", port), Handler)
        self.httpd.daemon_threads = True
        self.port = int(self.httpd.server_address[1])
        self._http_thread: threading.Thread | None = None
        self._discovery_thread: threading.Thread | None = None

    @property
    def staged_path(self) -> Path | None:
        with self._lock:
            return self._staged

    def stage(self, path: str | Path) -> None:
        candidate = Path(path).expanduser().resolve(strict=True)
        if not candidate.is_file():
            raise ValueError("Only regular files can be staged")
        with self._lock:
            self._staged = candidate

    def clear_stage(self) -> None:
        with self._lock:
            self._staged = None

    def start(self) -> None:
        if self._http_thread and self._http_thread.is_alive():
            return
        self._stop.clear()
        self._http_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._discovery_thread = threading.Thread(target=self._broadcast_loop, daemon=True)
        self._http_thread.start()
        self._discovery_thread.start()

    def close(self) -> None:
        self._stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()
        for thread in (self._http_thread, self._discovery_thread):
            if thread and thread is not threading.current_thread():
                thread.join(timeout=2)

    def _broadcast_loop(self) -> None:
        message = {
            "protocol": 1,
            "device_id": self.device_id,
            "name": self.name[:128],
            "os": os.name,
            "port": self.port,
        }
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            while not self._stop.is_set():
                message["staged"] = self.staged_path is not None
                message["state"] = "STAGED_READY" if message["staged"] else "ONLINE"
                payload = json.dumps(message, separators=(",", ":")).encode("utf-8")
                try:
                    sock.sendto(payload, ("255.255.255.255", self.discovery_port))
                except OSError:
                    pass
                self._stop.wait(DISCOVERY_INTERVAL)


def discover_peers(
    timeout: float = 0.25, port: int = DISCOVERY_PORT, listen_for: float = 1.5
) -> list[Peer]:
    """Listen briefly for LAN announcements and return the most recent per peer."""
    peers: dict[str, Peer] = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("", port))
        except OSError:
            return []
        sock.settimeout(timeout)
        deadline = time.monotonic() + listen_for
        while time.monotonic() < deadline:
            try:
                packet, address = sock.recvfrom(MAX_DISCOVERY_PACKET)
                data = json.loads(packet.decode("utf-8"))
                if data.get("protocol") != 1 or not isinstance(data.get("port"), int):
                    continue
                peer = Peer(
                    device_id=str(data["device_id"]),
                    name=str(data.get("name", "Unknown"))[:128],
                    os_name=str(data.get("os", "unknown"))[:32],
                    host=address[0],
                    port=data["port"],
                    staged=bool(data.get("staged", False)),
                    last_seen=time.time(),
                )
                peers[peer.device_id] = peer
            except (TimeoutError, socket.timeout):
                continue
            except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue
    return sorted(peers.values(), key=lambda peer: peer.name.casefold())


def request_drop(
    peer: Peer,
    pin: str,
    destination: str | Path,
    timeout: float = 20,
) -> Path:
    """Pair with a staged peer and atomically save its authenticated response."""
    key = _derive_key(pin)
    base = f"http://{peer.host}:{peer.port}"
    with urllib.request.urlopen(f"{base}/challenge", timeout=timeout) as response:
        nonce = json.load(response)["nonce"]
    proof = hmac.new(key, nonce.encode(), hashlib.sha256).hexdigest()
    payload = json.dumps({"nonce": nonce, "proof": proof}).encode()
    pair_request = urllib.request.Request(
        f"{base}/pair", data=payload, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(pair_request, timeout=timeout) as response:
            token = json.load(response)["token"]
    except urllib.error.HTTPError as error:
        if error.code == 401:
            raise PermissionError("The pairing PIN was rejected") from error
        raise
    drop_request = urllib.request.Request(
        f"{base}/drop",
        data=b"",
        headers={"Authorization": f"Bearer {token}"},
        method="POST",
    )
    target = Path(destination).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    temp_name: str | None = None
    try:
        with urllib.request.urlopen(drop_request, timeout=timeout) as response:
            disposition = response.headers.get("Content-Disposition", "")
            filename = "AirTele-transfer"
            marker = "filename*=UTF-8''"
            if marker in disposition:
                filename = unquote(disposition.split(marker, 1)[1])
            filename = Path(filename.replace("\\", "/")).name.replace("\x00", "") or "AirTele-transfer"
            file_descriptor, temp_name = tempfile.mkstemp(prefix=".airtele-", dir=target)
            with os.fdopen(file_descriptor, "wb") as stream:
                while chunk := response.read(1024 * 1024):
                    stream.write(chunk)
            output = target / filename
            if output.exists():
                stem, suffix = output.stem, output.suffix
                index = 1
                while output.exists():
                    output = target / f"{stem} ({index}){suffix}"
                    index += 1
            os.replace(temp_name, output)
            return output
    except BaseException:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
        raise
