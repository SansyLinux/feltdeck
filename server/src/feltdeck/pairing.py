"""One-time pairing codes and QR display."""

from __future__ import annotations

import secrets
import socket
import sys
import time

import psutil
import qrcode

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
CODE_TTL_SECONDS = 10 * 60


def local_ipv4_addresses() -> list[str]:
    """Return non-loopback IPv4 addresses, in interface order."""
    addresses: list[str] = []
    for interface_addresses in psutil.net_if_addrs().values():
        for address in interface_addresses:
            if address.family != socket.AF_INET:
                continue
            if address.address.startswith("127."):
                continue
            if address.address not in addresses:
                addresses.append(address.address)
    return addresses


class PairingManager:
    def __init__(self, ttl_seconds: float = CODE_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds
        self.code = ""
        self.expires_at = 0.0

    def generate(self) -> str:
        self.code = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))
        self.expires_at = time.monotonic() + self.ttl_seconds
        return self.code

    def consume(self, code: str) -> bool:
        """Check and burn the current code."""
        if not self.code or time.monotonic() > self.expires_at:
            return False
        if not code or not secrets.compare_digest(code.upper(), self.code):
            return False
        self.code = ""
        self.expires_at = 0.0
        return True

    def payload(self, port: int) -> str:
        hosts = local_ipv4_addresses()
        host_part = ",".join(hosts) if hosts else "127.0.0.1"
        return f"feltdeck://pair?hosts={host_part}&port={port}&code={self.code}"

    def print_qr_and_code(self, port: int, scheme: str = "ws") -> None:
        payload = self.payload(port)
        print(f"Feltdeck pairing code: {self.code}", flush=True)
        print(f"Pair payload: {payload}", flush=True)
        hosts = local_ipv4_addresses() or ["127.0.0.1"]
        print(f"WebSocket: {scheme}://{hosts[0]}:{port}", flush=True)
        qr = qrcode.QRCode(border=1)
        qr.add_data(payload)
        qr.make(fit=True)
        qr.print_ascii(out=sys.stdout, invert=True)
        sys.stdout.flush()

    def print_fresh_code(self) -> None:
        print(f"Feltdeck pairing code: {self.code}", flush=True)
