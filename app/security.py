from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

PLATFORMS = {
    "TikTok": {"tiktok.com"},
    "Instagram": {"instagram.com", "instagr.am"},
    "Threads": {"threads.net"},
    "X / Twitter": {"x.com", "twitter.com"},
}

def detect_platform(url: str) -> str | None:
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return None

    for platform, domains in PLATFORMS.items():
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return platform
    return None

def validate_social_url(url: str) -> tuple[bool, str | None, str | None]:
    """Allow only HTTPS links on explicitly supported social-media domains."""
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except (ValueError, TypeError):
        return False, None, None

    if parsed.scheme.lower() != "https":
        return False, None, None
    if not host or parsed.username or parsed.password:
        return False, None, None
    if port not in (None, 443):
        return False, None, None

    try:
        ipaddress.ip_address(host)
        return False, None, None
    except ValueError:
        pass

    platform = detect_platform(url)
    if not platform:
        return False, None, None
    if not parsed.path or parsed.path == "/":
        return False, None, None

    return True, platform, host
