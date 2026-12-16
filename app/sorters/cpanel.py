from .base import SorterDefinition


def build_cpanel_urls(domain: str) -> list[str]:
    return [f"https://{domain}:2096/"]


def detect_cpanel(content: str, title: str, status: int) -> bool:
    """Detect cPanel Webmail login page on port 2096."""
    if status != 200:
        return False

    return "cPanel_magic_revision" in content or "Cpanel_magic_revison" in content


CPANEL_SORTER = SorterDefinition(
    id="cpanel",
    name="cPanel Webmail",
    description="Detects cPanel Webmail portals on <domain>:2096 using cPanel magic revision markers.",
    url_pattern="https://<domain>:2096/",
    build_urls=build_cpanel_urls,
    detect=detect_cpanel,
    default_timeout_ms=10000,
    render_wait_ms=0,
    allow_redirects_status=False,
    badge_color="#f97316",
    tags=["port 2096", "cPanel"],
)
