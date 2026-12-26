"""Minimal headless listener / peer utility."""

from __future__ import annotations

import argparse
import json
import secrets
import signal
import threading
from pathlib import Path

from .network_sync import AirTeleServer, discover_peers, request_drop


def main() -> None:
    parser = argparse.ArgumentParser(prog="airtele")
    commands = parser.add_subparsers(dest="command", required=True)
    listen = commands.add_parser("listen", help="announce and serve a staged file")
    listen.add_argument("file", type=Path)
    listen.add_argument("--pin", help="pairing PIN (6+ characters)")
    peers_command = commands.add_parser("peers", help="discover AirTele peers")
    peers_command.add_argument("--listen-for", type=float, default=2.0)
    drop = commands.add_parser("drop", help="receive a file from a peer")
    drop.add_argument("host")
    drop.add_argument("port", type=int)
    drop.add_argument("--name", default="peer")
    drop.add_argument("--pin", required=True)
    drop.add_argument("--destination", type=Path, default=Path.home() / "Downloads" / "AirTele")
    args = parser.parse_args()

    if args.command == "peers":
        print(json.dumps([peer.__dict__ for peer in discover_peers(listen_for=args.listen_for)], indent=2))
        return
    if args.command == "drop":
        from .network_sync import Peer

        peer = Peer("manual", args.name, "unknown", args.host, args.port, True, 0)
        print(request_drop(peer, args.pin, args.destination))
        return

    config_path = Path.home() / ".config" / "airtele" / "config.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    pin = args.pin
    if not pin:
        if config_path.exists():
            pin = json.loads(config_path.read_text(encoding="utf-8")).get("pin")
        else:
            pin = secrets.token_urlsafe(12)
            config_path.write_text(json.dumps({"pin": pin}), encoding="utf-8")
            config_path.chmod(0o600)
            print(f"Generated pairing PIN: {pin}")
    server = AirTeleServer(pin)
    server.stage(args.file)
    server.start()
    stopped = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    print(f"Serving {args.file} on port {server.port}. Press Ctrl+C to stop.")
    try:
        stopped.wait()
    finally:
        server.close()
