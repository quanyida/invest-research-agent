"""HTTPS transport for allowlisted document URLs resolved and pinned per request."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
import ipaddress
import socket
import ssl
import threading
import time
from queue import Empty, Queue
from urllib.parse import urlsplit

import certifi


IPV6_TRANSITION_NETWORKS = tuple(map(ipaddress.IPv6Network, (
    "2002::/16",         # 6to4
    "2001::/32",         # Teredo
    "64:ff9b::/96",      # NAT64 well-known prefix
    "64:ff9b:1::/48",    # NAT64 local-use prefix
)))


class UnsafeAddress(OSError):
    """Resolver output or actual connected peer is outside the approved set."""


def _public_address(host):
    """Reject less common non-public classes in addition to private addresses."""
    address = ipaddress.ip_address(host)
    if address.version == 6 and any(address in network for network in IPV6_TRANSITION_NETWORKS):
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_global and not (
        address.is_multicast or address.is_reserved or address.is_link_local
        or address.is_loopback or address.is_unspecified
    ) and (mapped is None or _public_address(str(mapped)))


# getaddrinfo cannot be cancelled portably. Bound abandoned lookups and never
# join an OS resolver that is still blocked during interpreter shutdown.
_DNS_SLOTS = threading.BoundedSemaphore(4)


def _dns_time_left(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Document DNS resolution timed out")
    return remaining


def _resolve(host, deadline):
    _dns_time_left(deadline)
    slots = _DNS_SLOTS
    if not slots.acquire(blocking=False):
        raise TimeoutError("Document DNS resolver is busy")
    result = Queue(maxsize=1)

    def lookup():
        try:
            answers = socket.getaddrinfo(host, 443, family=socket.AF_UNSPEC, type=socket.SOCK_STREAM)
            result.put_nowait((answers, None))
        except Exception as exc:
            result.put_nowait((None, exc))
        finally:
            slots.release()

    try:
        threading.Thread(target=lookup, name="document-dns", daemon=True).start()
    except BaseException:
        slots.release()
        raise

    try:
        answers, error = result.get(timeout=_dns_time_left(deadline))
    except Empty:
        raise TimeoutError("Document DNS resolution timed out") from None
    _dns_time_left(deadline)
    if error is not None:
        raise error
    approved = []
    for family, kind, protocol, _, addr in answers:
        if (family not in (socket.AF_INET, socket.AF_INET6) or addr[1] != 443
                or (family == socket.AF_INET6 and addr[3] != 0) or not _public_address(addr[0])):
            raise UnsafeAddress("Non-public or invalid DNS answer")
        if (family, kind, protocol, addr) not in approved:
            approved.append((family, kind, protocol, addr))
    if not approved:
        raise UnsafeAddress("No public DNS answer")
    return approved


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, approved, deadline):
        super().__init__(host, port=443, timeout=15, context=ssl.create_default_context(cafile=certifi.where()))
        self._approved = approved
        self._deadline = deadline

    def _time_left(self):
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Document HTTPS connection timed out")
        return min(15, remaining)

    def connect(self):
        last_error = None
        for family, kind, protocol, addr in self._approved:
            timeout = self._time_left()
            with_socket = None
            try:
                # Numeric sockaddr from the approved answer, not a second DNS lookup.
                with_socket = socket.socket(family, kind, protocol)
                with_socket.settimeout(timeout)
                with_socket.connect(addr)
                peer = with_socket.getpeername()
                if ipaddress.ip_address(peer[0]) != ipaddress.ip_address(addr[0]) or peer[1] != addr[1]:
                    raise UnsafeAddress("Connection peer does not match the approved address")
                with_socket.settimeout(self._time_left())
                self.sock = self._context.wrap_socket(with_socket, server_hostname=self.host)
                return
            except UnsafeAddress:
                raise
            except OSError as exc:
                last_error = exc
            finally:
                if self.sock is None and with_socket is not None:
                    with_socket.close()
        raise OSError("No approved address could be connected") from last_error


@contextmanager
def open_pinned_https(url, deadline):
    """Send one direct request on a new, verified TLS connection. No proxy or redirects."""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443):
        raise UnsafeAddress("Invalid HTTPS origin")
    connection = _PinnedHTTPSConnection(parsed.hostname, _resolve(parsed.hostname, deadline), deadline)
    try:
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        connection.request("GET", path, headers={
            "Accept-Encoding": "identity",
            "User-Agent": "investment-data-platform/1",
            "Connection": "close",
        })
        with connection.getresponse() as response:
            yield response
    finally:
        connection.close()