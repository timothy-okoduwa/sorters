from .base import SorterDefinition

SMARTERMAIL_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def build_smartermail_urls(domain: str) -> list[str]:
    return [
        f"https://mail.{domain}",
        f"https://webmail.{domain}",
        f"http://mail.{domain}",
        f"http://webmail.{domain}",
    ]


def detect_smartermail(content: str, title: str, status: int) -> bool:
    """Detect SmarterMail login page using tiered HTML and title signals."""
    if status >= 400:
        return False

    if "Welcome to SmarterMail" in content:
        return True

    strong_signals = [
        "SmarterMail Copyright",
        "SmarterTools Inc",
        "/interface/output/login",
        "/interface/output/all-",
        "/interface/output/fonts/roboto",
    ]
    strong = sum(1 for s in strong_signals if s in content)
    if strong >= 1:
        return True

    medium_signals = [
        "md-theme-style",
        "md-autocomplete",
        "md-button.md-primary",
        "angularLangList",
        "angularLangMap",
        "htmlCacheBustQs",
        "login-v-",
        "spinner-wrapper",
        "SmarterMail",
    ]
    medium = sum(1 for s in medium_signals if s in content)

    login_signals = [
        "This field is required.",
        "Forgot your password?",
    ]
    login_hits = sum(1 for s in login_signals if s in content)
    title_hit = "SmarterMail" in title or "SmarterTools" in title

    if medium >= 4 and login_hits >= 2 and title_hit:
        return True

    if medium >= 6:
        return True

    return False


SMARTERMAIL_SORTER = SorterDefinition(
    id="smartermail",
    name="SmarterMail",
    description="Detects SmarterMail webmail portals on mail.<domain> using Angular SPA and branding fingerprints.",
    url_pattern="https?://(mail|webmail).<domain>",
    build_urls=build_smartermail_urls,
    detect=detect_smartermail,
    default_timeout_ms=20000,
    render_wait_ms=4000,
    allow_redirects_status=True,
    user_agent=SMARTERMAIL_USER_AGENT,
    badge_color="#0ea5e9",
    tags=["mail.<domain>", "Angular SPA"],
)
