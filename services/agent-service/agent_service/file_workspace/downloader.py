"""Bounded HTTPS downloads with validated destinations and no ambient credentials."""
from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import ssl
import time
import httpx

from urllib.parse import urljoin, urlsplit, urlunsplit

MAX_BYTES = 32 * 1024 * 1024
_REDIRECTS = {301, 302, 303, 307, 308}
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")


class WorkspaceError(ValueError):
    pass


def validate_url(value: str) -> str:
    try:
        if not value.isascii() or len(value) > 2048 or any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in value):
            raise ValueError
        parsed = urlsplit(value)
        host = parsed.hostname
        if (parsed.scheme != "https" or not host or not _HOST.fullmatch(host)
                or "." not in host or parsed.username is not None or parsed.password is not None
                or parsed.port not in (None, 443)
                or parsed.netloc.lower() not in {host, f"{host}:443"}):
            raise ValueError
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError
        return urlunsplit(("https", host, parsed.path or "/", parsed.query, ""))
    except ValueError:
        raise WorkspaceError("FILE_URL_DENIED") from None


def _addresses(host: str) -> list:
    result = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    for family, _, _, _, address in result:
        ip = ipaddress.ip_address(address[0])
        if (not ip.is_global or ip.is_multicast or ip.is_reserved
                or getattr(ip, "ipv4_mapped", None) is not None
                or getattr(ip, "sixtofour", None) is not None
                or getattr(ip, "teredo", None) is not None):
            raise WorkspaceError("FILE_DESTINATION_DENIED")
    if not result:
        raise WorkspaceError("FILE_DOWNLOAD_FAILED")
    return result


class _PinnedConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, address: tuple, family: int, timeout: float):
        super().__init__(host, port=443, timeout=timeout, context=ssl.create_default_context())
        self._address = address
        self._family = family

    def connect(self):
        sock = socket.socket(self._family, socket.SOCK_STREAM)
        try:
            sock.settimeout(self.timeout)
            sock.connect(self._address)
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def download(value: str, deadline: float, *, official_policy=None):
    url = validate_url(value)
    for _ in range(4):
        if official_policy is not None and official_policy(url) != url:
            raise WorkspaceError("FILE_DESTINATION_DENIED")
        parsed = urlsplit(url)
        try:
            family, _, _, _, address = _addresses(parsed.hostname)[0]
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            conn = _PinnedConnection(parsed.hostname, address, family, left)
            try:
                path = parsed.path + ("?" + parsed.query if parsed.query else "")
                conn.request("GET", path, headers={"Accept-Encoding": "identity", "Connection": "close",
                                                  "User-Agent": "InvestmentResearchAgent/FileWorkspace"})
                res = conn.getresponse()
                if res.status in _REDIRECTS:
                    target = res.getheader("Location")
                    if not target or official_policy is not None:
                        raise WorkspaceError("FILE_REDIRECT_DENIED")
                    url = validate_url(urljoin(url, target))
                    continue
                if res.status != 200:
                    raise WorkspaceError("FILE_DOWNLOAD_FAILED")
                if res.getheader("Content-Encoding", "identity").lower() != "identity":
                    raise WorkspaceError("FILE_ENCODING_UNSUPPORTED")
                length = res.getheader("Content-Length")
                if length is not None and (not length.isdecimal() or int(length) > MAX_BYTES):
                    raise WorkspaceError("FILE_TOO_LARGE")
                mime = res.getheader("Content-Type", "").partition(";")[0].strip().lower()
                buf = bytearray()
                while True:
                    if time.monotonic() >= deadline:
                        raise TimeoutError
                    part = res.read1(min(65536, MAX_BYTES + 1 - len(buf)))
                    if not part:
                        break
                    buf.extend(part)
                    if len(buf) > MAX_BYTES:
                        raise WorkspaceError("FILE_TOO_LARGE")
                if length is not None and int(length) != len(buf):
                    raise WorkspaceError("FILE_DOWNLOAD_FAILED")
                return bytes(buf), mime, url
            finally:
                conn.close()
        except (OSError, http.client.HTTPException) as exc:
            if isinstance(exc, TimeoutError):
                raise WorkspaceError("FILE_TIMEOUT") from None
            raise WorkspaceError("FILE_DOWNLOAD_FAILED") from None
    raise WorkspaceError("FILE_REDIRECT_DENIED")


async def fetch_official_pdf(url, timeout, max_bytes):
    async with httpx.AsyncClient(follow_redirects=False, trust_env=False, timeout=timeout) as client:
        async with client.stream("GET", url, headers={"Accept-Encoding": "identity"}) as response:
            response.raise_for_status()
            content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
            if content_type not in {"application/pdf", "application/octet-stream", "binary/octet-stream"}:
                raise WorkspaceError("NOT_A_PDF")
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise WorkspaceError("UNSUPPORTED_FILING_ENCODING")
            length = response.headers.get("content-length")
            if length is not None and int(length) > max_bytes:
                raise WorkspaceError("FILING_TOO_LARGE")
            data = bytearray()
            async for chunk in response.aiter_raw(chunk_size=65536):
                if len(data) + len(chunk) > max_bytes:
                    raise WorkspaceError("FILING_TOO_LARGE")
                data.extend(chunk)
    if not data.startswith(b"%PDF-"):
        raise WorkspaceError("NOT_A_PDF")
    return data
