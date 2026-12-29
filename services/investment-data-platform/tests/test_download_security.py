import io
import socket
import ssl
import time

import pytest

from app import download


def answer(address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    endpoint = (address, 443, 0, 0) if family == socket.AF_INET6 else (address, 443)
    return family, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", endpoint


@pytest.mark.parametrize("addresses", [[], ["127.0.0.1"], ["8.8.8.8", "10.0.0.1"],
                                        ["::ffff:127.0.0.1"], ["224.0.0.1"]])
def test_resolver_rejects_empty_or_nonpublic_answers(monkeypatch, addresses):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: list(map(answer, addresses)))
    with pytest.raises(download.UnsafeAddress):
        download._resolve("approved.example")


class FakeSocket:
    def __init__(self, peer=None):
        self.peer = peer
        self.connected = None
        self.closed = False

    def settimeout(self, timeout):
        assert 0 < timeout <= 15

    def connect(self, address):
        self.connected = address

    def getpeername(self):
        return self.peer or self.connected

    def close(self):
        self.closed = True


def test_numeric_connection_keeps_original_tls_identity(monkeypatch):
    resolves = []
    def resolve(host, port, **_kwargs):
        resolves.append((host, port))
        return [answer("8.8.8.8")]
    monkeypatch.setattr(socket, "getaddrinfo", resolve)

    conn = download._PinnedHTTPSConnection(
        "approved.example", download._resolve("approved.example"), time.monotonic() + 10,
    )
    assert conn._context.verify_mode == ssl.CERT_REQUIRED
    assert conn._context.check_hostname
    raw = FakeSocket()
    monkeypatch.setattr(socket, "socket", lambda *_args: raw)
    names = []
    def wrap(stream, server_hostname):
        assert stream is raw
        names.append(server_hostname)
        return stream
    monkeypatch.setattr(conn._context, "wrap_socket", wrap)
    conn.connect()
    assert resolves == [("approved.example", 443)]
    assert raw.connected == ("8.8.8.8", 443)
    assert names == ["approved.example"]
    conn.close()
    assert raw.closed


def test_peer_mismatch_fails_before_tls(monkeypatch):
    conn = download._PinnedHTTPSConnection(
        "approved.example", [(a[0], a[1], a[2], a[4]) for a in [answer("8.8.8.8")]],
        time.monotonic() + 10,
    )
    raw = FakeSocket(peer=("1.1.1.1", 443))
    monkeypatch.setattr(socket, "socket", lambda *_args: raw)
    def unexpected(*_args, **_kwargs):
        pytest.fail("Unapproved connection entered TLS")
    monkeypatch.setattr(conn._context, "wrap_socket", unexpected)
    with pytest.raises(download.UnsafeAddress):
        conn.connect()
    assert raw.closed


def test_request_host_remains_origin_and_connection_is_closed(monkeypatch):
    monkeypatch.setattr(download, "_resolve", lambda _host: [])
    sent = []
    class FakeConnection(download._PinnedHTTPSConnection):
        def send(self, data):
            # Exercise stdlib HTTP request formatting without opening a socket.
            sent.append(data)
        def getresponse(self):
            return io.BytesIO(b"fixture")
        def close(self):
            sent.append(b"closed")

    monkeypatch.setattr(download, "_PinnedHTTPSConnection", FakeConnection)
    with download.open_pinned_https("https://approved.example/p?a=b", time.monotonic() + 3) as response:
        assert response.read() == b"fixture"
    assert b"GET /p?a=b HTTP/1.1\r\n" in sent[0]
    assert b"Host: approved.example\r\n" in sent[0]
    assert sent[-1] == b"closed"

@pytest.mark.parametrize("address", [
    "2002:808:808::1", "2001:0:4136:e378:8000:63bf:3fff:fdd2", "64:ff9b::808:808", "64:ff9b:1::808:808",
])
def test_transition_ranges_are_never_eligible(address):
    assert not download._public_address(address)


def test_native_global_v6_is_eligible():
    assert download._public_address("2606:4700:4700::1111")
