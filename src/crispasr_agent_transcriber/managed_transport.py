"""Bind each managed HTTP connection to the child that owns its peer socket."""

from __future__ import annotations

import time
from contextlib import contextmanager
from ipaddress import IPv6Address, ip_address

import httpcore
import httpx
import psutil

from .errors import ServerError


def _endpoint(address):
    ip = ip_address(address[0].split("%", 1)[0])
    if isinstance(ip, IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip, address[1]


@contextmanager
def _http_errors():
    try:
        yield
    except (httpcore.TimeoutException, httpcore.NetworkError, httpcore.ProtocolError) as exc:
        error_type = getattr(httpx, type(exc).__name__, httpx.TransportError)
        raise error_type(str(exc)) from exc


class ChildNetworkBackend(httpcore.SyncBackend):
    def __init__(self, process):
        self.process = process

    def check_process(self):
        if self.process.poll() is not None:
            raise ServerError("Managed CrispASR process has exited.")

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        self.check_process()
        stream = super().connect_tcp(host, port, timeout, local_address, socket_options)
        try:
            sock = stream.get_extra_info("socket")
            client, peer = _endpoint(sock.getsockname()), _endpoint(sock.getpeername())
            if not client[0].is_loopback or not peer[0].is_loopback:
                raise ServerError("Managed CrispASR connections must stay on loopback.")
            deadline = time.monotonic() + min(0.5, timeout if timeout is not None else 0.5)
            while True:
                self.check_process()
                try:
                    connections = psutil.Process(self.process.pid).net_connections(kind="tcp")
                except (psutil.Error, OSError, RuntimeError, NotImplementedError) as exc:
                    raise ServerError(
                        "Cannot verify the managed server's socket ownership."
                    ) from exc
                owned = any(
                    connection.raddr
                    and connection.status == psutil.CONN_ESTABLISHED
                    and _endpoint(connection.laddr) == peer
                    and _endpoint(connection.raddr) == client
                    for connection in connections
                )
                if owned:
                    self.check_process()
                    return stream
                if time.monotonic() >= deadline:
                    raise ServerError(
                        "The connected server does not belong to the managed process."
                    )
                time.sleep(0.01)
        except BaseException:
            stream.close()
            raise


class _ResponseStream(httpx.SyncByteStream):
    def __init__(self, stream):
        self.stream = stream

    def __iter__(self):
        with _http_errors():
            yield from self.stream

    def close(self):
        with _http_errors():
            self.stream.close()


class ManagedTransport(httpx.BaseTransport):
    def __init__(self, process):
        self.backend = ChildNetworkBackend(process)
        self.pool = httpcore.ConnectionPool(network_backend=self.backend, max_connections=1)

    def handle_request(self, request):
        self.backend.check_process()
        if request.url.scheme != "http":
            raise ServerError("Managed transport requires a local HTTP endpoint.")
        with _http_errors():
            response = self.pool.handle_request(httpcore.Request(
                method=request.method,
                url=httpcore.URL(
                    scheme=request.url.raw_scheme, host=request.url.raw_host,
                    port=request.url.port, target=request.url.raw_path,
                ),
                headers=request.headers.raw, content=request.stream, extensions=request.extensions,
            ))
        return httpx.Response(
            response.status, headers=response.headers, stream=_ResponseStream(response.stream),
            extensions=response.extensions,
        )

    def close(self):
        self.pool.close()
