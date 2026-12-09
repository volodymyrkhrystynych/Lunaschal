import ipaddress
import os
import subprocess
import time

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
    return os.environ.get('LUNASCHAL_LOCAL_BYPASS', '1').lower() not in ('0', 'false', 'no')


def _is_own_address(addr: str | None) -> bool:
    if not addr:
        return False
    addr = addr.strip()
    if addr in _SELF_TAILSCALE_IPS:
        return True
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    mapped = getattr(ip, 'ipv4_mapped', None)
    return (mapped or ip).is_loopback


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
    """
    if not local_bypass_enabled() or not _is_own_address(request.remote_addr):
        return False
    if any(h in request.headers for h in _OPAQUE_FORWARDING_HEADERS):
        return False
    forwarded_for = request.headers.get('X-Forwarded-For')
    if forwarded_for is None:
        return True
    return _is_own_address(forwarded_for.split(',')[-1])


def make_token() -> str:
    now = int(time.time())
    return jwt.encode({'iat': now, 'exp': now + _TOKEN_TTL}, JWT_SECRET, algorithm='HS256')


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=['HS256'])
    except jwt.InvalidTokenError:
        return None
