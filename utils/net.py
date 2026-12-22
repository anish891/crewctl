"""HTTP fetching for URLs chosen by an agent. Only public internet addresses are allowed."""

import ipaddress
import time
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

MAX_BYTES = 2_000_000
MAX_SECONDS = 20


class BlockedAddressError(ValueError):
    pass


def is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_global and not ip.is_multicast


class _PublicOnly:
    """
    Checks the address actually connected to, before any request data is sent.
    Checking the socket instead of a separate DNS lookup means a name that
    resolves differently the second time (DNS rebinding) cannot get through,
    and it applies to every redirect as well.
    """

    def _new_conn(self):
        sock = super()._new_conn()
        address = sock.getpeername()[0]
        if not is_public_ip(address):
            sock.close()
            raise BlockedAddressError("Blocked: the URL points to a non-public address")
        return sock


class _HTTPConnection(_PublicOnly, HTTPConnection):
    pass


class _HTTPSConnection(_PublicOnly, HTTPSConnection):
    pass


class _HTTPPool(HTTPConnectionPool):
    ConnectionCls = _HTTPConnection


class _HTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _HTTPSConnection


class _PublicOnlyAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _HTTPPool, "https": _HTTPSPool}


def fetch_public_text(url: str, headers: dict = None) -> str:
    """Downloads a public http(s) page, limited in size, time and redirects."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("Only http and https URLs are allowed")

    with requests.Session() as session:
        # A proxy would hide the real destination address from the check above
        session.trust_env = False
        session.max_redirects = 5
        session.mount("http://", _PublicOnlyAdapter())
        session.mount("https://", _PublicOnlyAdapter())
        deadline = time.monotonic() + MAX_SECONDS
        with session.get(url, headers=headers, timeout=10, stream=True) as response:
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(16384):
                body += chunk
                if len(body) >= MAX_BYTES or time.monotonic() > deadline:
                    break
            encoding = response.encoding or "utf-8"
    try:
        return bytes(body[:MAX_BYTES]).decode(encoding, errors="replace")
    except LookupError:
        return bytes(body[:MAX_BYTES]).decode("utf-8", errors="replace")
