from fastapi.testclient import TestClient

from app.engine import parse_emails, resolve_sorters_for_mode
from app.main import app
from app.sorters.cpanel import detect_cpanel
from app.sorters.roundcube import detect_roundcube
from app.sorters.smartermail import detect_smartermail


def test_parse_emails_csv_and_dedupe():
    raw = "email,name\nalice@example.com,Alice\nbob@test.org,Bob\nALICE@example.com,Alice\nnot-an-email,X\n"
    parsed = parse_emails(raw, is_csv=True, dedupe=True)
    assert parsed == ["alice@example.com", "bob@test.org"]


def test_parse_emails_txt_no_dedupe():
    raw = "a@one.com\nb@two.com\na@one.com\n"
    parsed = parse_emails(raw, is_csv=False, dedupe=False)
    assert parsed == ["a@one.com", "b@two.com", "a@one.com"]


def test_smartermail_detection():
    assert detect_smartermail("<html>Welcome to SmarterMail</html>", "", 200) is True
    assert detect_smartermail("<script src='/interface/output/login.js'></script>", "", 302) is True
    assert detect_smartermail("<html>Welcome to SmarterMail</html>", "", 404) is False
    assert (
        detect_smartermail(
            "md-theme-style md-autocomplete angularLangList login-v- This field is required. Forgot your password?",
            "SmarterMail Login",
            200,
        )
        is True
    )
    assert detect_smartermail("<html><body>Hello world</body></html>", "Home", 200) is False


def test_cpanel_detection():
    assert detect_cpanel("<script>var x = 'cPanel_magic_revision';</script>", "", 200) is True
    assert detect_cpanel("<script>var x = 'Cpanel_magic_revison';</script>", "", 200) is True
    assert detect_cpanel("cPanel_magic_revision", "", 302) is False
    assert detect_cpanel("<html>Login</html>", "", 200) is False


def test_roundcube_detection():
    assert detect_roundcube("<html></html>", "Roundcube Webmail :: Welcome", 200) is True
    assert detect_roundcube('<link href="jquery-ui.min.css?s=123">', "", 200) is True
    assert detect_roundcube('<img src="skins/elastic/images/logo.svg">', "", 200) is True
    assert detect_roundcube('<img src="Roundcube_Logo.png">', "", 200) is True
    assert detect_roundcube("Roundcube Webmail", "Roundcube Webmail", 500) is False
    assert detect_roundcube("<html>Generic</html>", "Webmail", 200) is False


def test_api_routes():
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "Lead Mail Sorter" in home.text

    sorters = client.get("/api/sorters")
    assert sorters.status_code == 200
    ids = {s["id"] for s in sorters.json()["sorters"]}
    assert ids == {"smartermail", "cpanel", "roundcube"}

    bad_job = client.post("/api/jobs", data={"sorter_ids": "unknown", "leads_text": "a@b.com"})
    assert bad_job.status_code == 400

    empty_job = client.post("/api/jobs", data={"sorter_ids": "cpanel", "leads_text": "not-an-email"})
    assert empty_job.status_code == 400

    health = client.get("/health", headers={"Origin": "https://mailsift.vercel.app"})
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert health.headers.get("access-control-allow-origin") == "*"

    scan_freemail = client.post(
        "/scan",
        json={"emails": ["user@gmail.com", "test@yahoo.com"], "mode": "both"},
    )
    assert scan_freemail.status_code == 200
    assert scan_freemail.json()["results"] == [
        {
            "email": "user@gmail.com",
            "hasWebmail": False,
            "webmailUrl": None,
            "hasMail": False,
            "mailUrl": None,
            "provider": None,
            "sorterId": None,
        },
        {
            "email": "test@yahoo.com",
            "hasWebmail": False,
            "webmailUrl": None,
            "hasMail": False,
            "mailUrl": None,
            "provider": None,
            "sorterId": None,
        },
    ]


def test_resolve_sorters_for_mode():
    assert [s.id for s in resolve_sorters_for_mode("smartermail")] == ["smartermail"]
    assert [s.id for s in resolve_sorters_for_mode("cpanel")] == ["cpanel"]
    assert [s.id for s in resolve_sorters_for_mode("roundcube")] == ["roundcube"]
    assert [s.id for s in resolve_sorters_for_mode("both")] == ["smartermail", "cpanel", "roundcube"]

