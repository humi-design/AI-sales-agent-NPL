import ipaddress
import socket
from urllib.parse import urlparse

ALLOWED_PORTS = {80, 443}
BLOCKED_HOSTS = {
    "localhost", "localhost.localdomain", "ip6-localhost", "metadata",
    "metadata.google.internal", "instance-data", "metadata.azure.com",
    "169.254.169.254", "100.100.100.200", "fd00:ec2::254",
}
BLOCKED_SUFFIXES = (
    ".localhost", ".local", ".internal", ".home.arpa", ".lan",
    ".corp", ".intranet", ".private", ".test", ".invalid",
)


def _public_ip(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    return bool(address.is_global and not address.is_private and not address.is_loopback
                and not address.is_link_local and not address.is_multicast
                and not address.is_reserved and not address.is_unspecified)


def resolve_public(host: str, port: int) -> tuple[bool, str]:
    try:
        results = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False, "hostname could not be resolved"
    if not results:
        return False, "hostname did not resolve"
    for result in results:
        address = result[4][0]
        if not _public_ip(address):
            return False, "destination resolves to a private or reserved address"
    return True, ""


def check_public_url(url: str) -> tuple[bool, str]:
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return False, "invalid URL"
    if parsed.scheme not in ("http", "https"):
        return False, "only HTTP and HTTPS URLs are allowed"
    if parsed.username or parsed.password:
        return False, "URLs with embedded credentials are not allowed"
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "URL has no hostname"
    if host in BLOCKED_HOSTS or host.endswith(BLOCKED_SUFFIXES):
        return False, "destination is a local or internal hostname"
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        return False, "invalid port"
    if port not in ALLOWED_PORTS:
        return False, "only ports 80 and 443 are allowed"
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        return (True, "") if _public_ip(str(literal)) else (False, "destination is not a public IP address")
    return resolve_public(host, port)


def safe_http_url(url: str) -> str:
    try:
        parsed = urlparse((url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return ""
        if parsed.username or parsed.password:
            return ""
        host = parsed.hostname.strip().lower().rstrip(".")
        if host in BLOCKED_HOSTS or host.endswith(BLOCKED_SUFFIXES):
            return ""
        try:
            if not _public_ip(str(ipaddress.ip_address(host))):
                return ""
        except ValueError:
            pass
        port = parsed.port
    except ValueError:
        return ""
    if port not in (None, 80, 443):
        return ""
    return parsed._replace(fragment="").geturl()[:1000]
