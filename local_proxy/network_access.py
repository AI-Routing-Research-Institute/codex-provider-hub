"""Private-network API access; administration always stays on loopback."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from starlette.responses import JSONResponse, PlainTextResponse

_LAN_NETWORKS = tuple(ipaddress.ip_network(value) for value in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7", "fe80::/10",
))


def _address(value):
    try:
        address = ipaddress.ip_address(value)
        return getattr(address, "ipv4_mapped", None) or address
    except ValueError:
        return None


def is_lan_address(value):
    address = _address(value)
    return address is not None and any(address in network for network in _LAN_NETWORKS)


def local_lan_addresses():
    try:
        entries = socket.getaddrinfo(socket.gethostname(), None, family=socket.AF_INET)
    except OSError:
        return ()
    return tuple(sorted({entry[4][0] for entry in entries if is_lan_address(entry[4][0])}))


def _source_from_headers(headers, store):
    credentials = []
    for kind in (b"authorization", b"x-api-key"):
        values = [value.decode("latin1") for key, value in headers if key.lower() == kind]
        if len(values) > 1:
            return None
        if values:
            value = values[0]
            if kind == b"authorization":
                scheme, _, value = value.partition(" ")
                if scheme.lower() != "bearer":
                    return None
            credentials.append(value)
    if not credentials or any(value != credentials[0] for value in credentials):
        return None
    return store.match(credentials[0])


class ProxyNetworkMiddleware:
    def __init__(self, app, *, allow_lan_access=False, client_source_store):
        if type(allow_lan_access) is not bool:
            raise ValueError("局域网访问设置必须是布尔值")
        self.app, self.allow_lan_access, self.store = app, allow_lan_access, client_source_store

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = scope.get("headers", ())
        hosts = [value.decode("latin1") for key, value in headers if key.lower() == b"host"]
        try:
            parsed = urlsplit("http://" + hosts[0]) if len(hosts) == 1 else None
            host = parsed.hostname if parsed and not (parsed.path or parsed.query or parsed.fragment or parsed.username) else None
            if parsed:
                _ = parsed.port
        except ValueError:
            host = None
        address = _address(host or "")
        valid_host = bool(host and (host in {"localhost", "testserver"} or (address and address.is_loopback)
                                  or (self.allow_lan_access and is_lan_address(host))))
        client = scope.get("client")
        peer = str(client[0]) if client else ""
        peer_address = _address(peer)
        # Missing/synthetic addresses only occur for embedded test transports.
        local = not client or peer == "testclient" or bool(peer_address and peer_address.is_loopback)
        path = scope.get("path", "")
        api = path.startswith("/v1/") or path in {"/responses", "/responses/compact", "/messages", "/messages/count_tokens", "/models", "/chat/completions"}
        error = None
        if not valid_host:
            error = PlainTextResponse("Invalid host header", status_code=400)
        elif not local and (not self.allow_lan_access or not is_lan_address(peer) or not api or scope["type"] != "http"):
            error = PlainTextResponse("Remote access is limited to enabled private-network APIs", status_code=403)
        else:
            source = _source_from_headers(headers, self.store) if api else None
            if not local and source is None:
                error = JSONResponse({"error": {"message": "局域网调用需要有效的调用来源 Key", "type": "authentication_error"}},
                                     status_code=401, headers={"WWW-Authenticate": "Bearer"})
            elif source:
                scope.setdefault("state", {})["client_source"] = source
        if error is not None:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            else:
                await error(scope, receive, send)
            return
        await self.app(scope, receive, send)
