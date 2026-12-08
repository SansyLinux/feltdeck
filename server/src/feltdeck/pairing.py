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


def _private_rank(address: str) -> int | None:
    """Rank RFC1918 addresses: 192.168 first, then 10, then 172.16-31."""
    if address.startswith("192.168."):
        return 0
    if address.startswith("10."):
        return 1
    parts = address.split(".")
    if len(parts) == 4 and parts[0] == "172" and parts[1].isdigit():
        if 16 <= int(parts[1]) <= 31:
            return 2
    return None


def preferred_ipv4(addresses: list[str]) -> str:
    """Pick the address most likely reachable from a phone on the LAN."""
    for rank in range(3):
        for address in addresses:
            if _private_rank(address) == rank:
                return address
    return addresses[0] if addresses else "127.0.0.1"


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

    def web_url(self, host: str, web_port: int, ws_port: int) -> str:
        return f"http://{host}:{web_port}/?code={self.code}&ws={ws_port}"

    def print_qr_and_code(
        self, port: int, scheme: str = "ws", web_port: int = 8766
    ) -> None:
        payload = self.payload(port)
        hosts = local_ipv4_addresses()
        primary = preferred_ipv4(hosts)
        web_url = self.web_url(primary, web_port, port)

        print(f"Feltdeck pairing code: {self.code}", flush=True)
        print(f"Pair payload: {payload}", flush=True)
        print(f"Web UI: {web_url}", flush=True)
        for host in hosts:
            if host != primary:
                print(f"Web UI: {self.web_url(host, web_port, port)}", flush=True)
        print(f"WebSocket: {scheme}://{primary}:{port}", flush=True)
        qr = qrcode.QRCode(border=1)
        qr.add_data(web_url)
        qr.make(fit=True)
        qr.print_ascii(out=sys.stdout, invert=True)
        sys.stdout.flush()

    def print_fresh_code(self) -> None:
        print(f"Feltdeck pairing code: {self.code}", flush=True)
