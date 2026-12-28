"""Opening web addresses without letting a document reach into the local network.

A record names files, and a host may redirect. Neither may send battwin to an address on
this machine or on a private network, unless the address that the caller named is there too.
"""

from __future__ import annotations

import http.client
import ipaddress
import socket
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit


def open_address(request: urllib.request.Request, timeout: float, origin: str) -> Any:
    """``urlopen`` for a request that follows from ``origin``, the address the caller named."""
    handlers: list[urllib.request.BaseHandler] = [_Redirects()]
    if not _is_local(origin):
        handlers += [_PublicHTTP(), _PublicHTTPS()]
    return urllib.request.build_opener(*handlers).open(request, timeout=timeout)


def _is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_global


def _is_local(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False
    return any(not _is_public(str(entry[4][0])) for entry in found)


def _refuse(host: str) -> ValueError:
    return ValueError(
        f"{host} is an address on this machine or a private network, and a record or a "
        "redirect from a public address may not lead there"
    )


def _connect_public(
    address: tuple[str, int], timeout: Any = None, source_address: Any = None
) -> socket.socket:
    """``socket.create_connection`` to the public addresses of a host.

    The address that was checked is the one connected to, so a second answer of the name
    server cannot change it.
    """
    host, port = address
    found = [str(entry[4][0]) for entry in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    if not all(_is_public(ip) for ip in found):
        raise _refuse(host)
    failure: OSError = OSError(f"{host} has no address")
    for ip in found:
        try:
            return socket.create_connection((ip, port), timeout, source_address)
        except OSError as exc:
            failure = exc
    raise failure


def _guarded(
    connection: Callable[..., http.client.HTTPConnection], request: urllib.request.Request
) -> Callable[..., http.client.HTTPConnection]:
    """``connection`` that connects to public addresses only.

    A request that goes through a proxy connects to the proxy, which is often on the private
    network and resolves the name itself. There only the name can be checked.
    """
    tunnel = getattr(request, "_tunnel_host", None)
    if tunnel or request.has_proxy():
        host = urlsplit(request.full_url).hostname or ""
        try:
            public = _is_public(host)
        except ValueError:  # a name
            public = host != "localhost" and not host.endswith(".localhost")
        if not public:
            raise _refuse(host)
        return connection

    def build(*args: Any, **kwargs: Any) -> http.client.HTTPConnection:
        built = connection(*args, **kwargs)
        built._create_connection = _connect_public  # type: ignore[attr-defined]
        return built

    return build


class _PublicHTTP(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        return self.do_open(_guarded(http.client.HTTPConnection, req), req)  # type: ignore[arg-type]


class _PublicHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> Any:
        context = getattr(self, "_context", None)
        return self.do_open(
            _guarded(http.client.HTTPSConnection, req),  # type: ignore[arg-type]
            req,
            context=context,
        )


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        if urlsplit(newurl).scheme not in ("http", "https"):  # urllib would also follow ftp
            raise ValueError(f"{req.full_url} redirects to {newurl}, which is not a web address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)
