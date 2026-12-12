"""Server-side request forgery guard for integration hosts a workspace admin can type in (REST base URL, SMTP host).

Blocks loopback, private, link-local (cloud metadata at 169.254.169.254), carrier-grade NAT, multicast and reserved
addresses, checking every address the name resolves to. Self-hosted setups that really do talk to a private order
system can opt in with ALLOW_PRIVATE_INTEGRATION_HOSTS=true.
"""

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from app.core.config import get_settings


class BlockedHost(ValueError):
    pass


def _resolve(host: str) -> list[str]:  # patched in tests
    return sorted({info[4][0] for info in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)})


def _blocked(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or addr in ipaddress.ip_network("100.64.0.0/10")
    )


async def assert_public_host(host_or_url: str) -> None:
    """Raise BlockedHost unless every address of the host is public (or private hosts are explicitly allowed)."""
    host = urlsplit(host_or_url).hostname if "://" in host_or_url else host_or_url.strip().strip("[]")
    if not host:
        raise BlockedHost("Enter a host name")
    if get_settings().allow_private_integration_hosts:
        return
    if host.lower() in ("localhost", "localhost.localdomain") or host.lower().endswith(".localhost"):
        raise BlockedHost("Local addresses aren't allowed for integrations")
    try:
        ips = [host] if _is_ip(host) else await asyncio.to_thread(_resolve, host)
    except OSError:
        raise BlockedHost(f"Couldn't resolve {host}") from None
    bad = [ip for ip in ips if _blocked(ip)]
    if bad or not ips:
        raise BlockedHost(f"{host} points to a private or internal address, which integrations can't use")


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False
