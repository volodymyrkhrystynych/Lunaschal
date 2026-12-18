import ipaddress
import os
import subprocess
import time
from urllib.parse import urlsplit

import jwt

NETWORK_MODE: bool = os.environ.get('NETWORK_MODE', '').lower() in ('1', 'true', 'yes')
JWT_SECRET: str = os.environ.get('JWT_SECRET', 'lunaschal-dev-secret-set-JWT_SECRET-in-production')
COOKIE_NAME = 'lunaschal_token'
_TOKEN_TTL = 30 * 86400  # 30 days


def _self_tailscale_ips() -> set[str]:
    """This machine's own Tailscale IPs, so the desktop app (which now loads
    over the Tailscale HTTPS hostname instead of localhost, since the cert is
    bound to that hostname) can still bypass the network-mode login."""
    try:
        result = subprocess.run(['tailscale', 'ip'], capture_output=True, text=True, timeout=2)
        if result.returncode == 0:
            return {line.strip() for line in result.stdout.splitlines() if line.strip()}
    except (OSError, subprocess.SubprocessError):
        pass
    return set()


# Only shell out to `tailscale` when it could actually matter (network mode);
# harmless if the binary is missing or the daemon isn't running.
_SELF_TAILSCALE_IPS: set[str] = _self_tailscale_ips() if NETWORK_MODE else set()


# Headers a proxy uses to name the client it relayed, other than
# X-Forwarded-For. We cannot read them safely, so their presence means "not
# local" rather than a guess.
_OPAQUE_FORWARDING_HEADERS = ('Forwarded', 'X-Real-IP')


def local_bypass_enabled() -> bool:
    """Whether a request from this machine may skip the network-mode login.

    On by default, so the desktop window and the browser extension keep
    working. Set ``LUNASCHAL_LOCAL_BYPASS=0`` once a gateway in front of Luna
    makes "from this machine" meaningless, and every device logs in.
    """
    return os.environ.get('LUNASCHAL_LOCAL_BYPASS', '1').strip().lower() not in (
        '0', 'false', 'no', 'off')


def _parse_ip(addr: str | None):
    """`addr` as an IP, or None. A dual-stack listener (Vite's) names an IPv4
    client `::ffff:100.x.y.z`, so a mapped address is unwrapped first."""
    try:
        ip = ipaddress.ip_address((addr or '').strip())
    except ValueError:
        return None
    return getattr(ip, 'ipv4_mapped', None) or ip


def _is_own_address(addr: str | None) -> bool:
    ip = _parse_ip(addr)
    return ip is not None and (ip.is_loopback or str(ip) in _SELF_TAILSCALE_IPS)


def _names_this_machine(host: str | None, client: str | None) -> bool:
    """Whether the Host header is a name this machine goes by.

    Only ever narrows: the client writes Host, so it can never make a request
    local. What it catches is a page in this machine's own browser that points
    its domain at 127.0.0.1 (DNS rebinding): the peer is loopback, but the
    browser still sends the page's own name.

    A Tailscale name counts only for a client on our Tailscale IP, which is
    how this machine reaches itself by that name. On a loopback client it means
    a relay that named nobody, carrying some other device.
    """
    try:
        name = (urlsplit(f'//{host or ""}').hostname or '').rstrip('.')
    except ValueError:
        return False
    if name == 'localhost' or _is_own_address(name):
        return True
    ip = _parse_ip(client)
    if not name or ip is None or ip.is_loopback or _parse_ip(name) is not None:
        return False
    # `kozak` and `kozak.<tailnet>.ts.net`: neither can be a stranger's domain.
    configured = (os.environ.get('TAILSCALE_HOSTNAME') or '').strip().rstrip('.').lower()
    return name == configured or name.endswith('.ts.net') or '.' not in name


def is_localhost(request) -> bool:
    """Whether the request really came from this machine.

    Decided by the socket peer (``remote_addr``), never by the Host header,
    which the client writes: ``Host: localhost`` from anywhere used to skip
    the login. Nothing here may sit behind werkzeug's ProxyFix, which would
    make ``remote_addr`` client-controlled too.

    A request relayed by a proxy on this machine (the Vite dev server, a
    local Caddy) has a loopback peer whatever its origin, so the client that
    proxy names must be this machine as well. That is the *last*
    X-Forwarded-For entry: the one the nearest proxy appended or set, where
    anything to its left came from the client and proves nothing.

    The Host header can still refuse: see `_names_this_machine`.
    """
    if not local_bypass_enabled() or not _is_own_address(request.remote_addr):
        return False
    if any(h in request.headers for h in _OPAQUE_FORWARDING_HEADERS):
        return False
    forwarded_for = request.headers.get('X-Forwarded-For')
    client = request.remote_addr if forwarded_for is None else forwarded_for.split(',')[-1]
    return _is_own_address(client) and _names_this_machine(request.headers.get('Host'), client)


def make_token() -> str:
    now = int(time.time())
    return jwt.encode({'iat': now, 'exp': now + _TOKEN_TTL}, JWT_SECRET, algorithm='HS256')


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=['HS256'])
    except jwt.InvalidTokenError:
        return None
