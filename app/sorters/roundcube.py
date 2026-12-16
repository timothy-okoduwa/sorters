from .base import SorterDefinition


def build_roundcube_urls(domain: str) -> list[str]:
    return [f"https://webmail.{domain}"]


def detect_roundcube(content: str, title: str, status: int) -> bool:
    """Detect Roundcube Webmail login page on webmail.<domain>."""
    if status != 200:
        return False

    if "Roundcube Webmail" in title:
        return True

    if "jquery-ui.min.css?s" in content:
        return True

    lowered = content.lower()
    if "roundcube_logo.png" in lowered or "skins/elastic/images" in lowered:
        return True

    return False


ROUNDCUBE_SORTER = SorterDefinition(
    id="roundcube",
    name="Roundcube Webmail",
    description="Detects Roundcube Webmail portals on webmail.<domain> via title, CSS, and Elastic skin markers.",
    url_pattern="https://webmail.<domain>",
    build_urls=build_roundcube_urls,
    detect=detect_roundcube,
    default_timeout_ms=25000,
    render_wait_ms=0,
    allow_redirects_status=False,
    badge_color="#10b981",
    tags=["webmail.<domain>", "Roundcube"],
)
