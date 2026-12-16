---
title: Lead Mail Sorter
emoji: 📬
colorFrom: indigo
colorTo: blue
sdk: gradio
sdk_version: 5.23.1
app_file: app.py
pinned: false
---

# Lead Mail Sorter

Web application for sorting email leads by webmail provider using headless Chromium (Playwright) and FastAPI.

## Included Sorters

- **SmarterMail** (`smartermail`): Checks `https://mail.<domain>` for SmarterMail Angular SPA & login fingerprints.
- **cPanel Webmail** (`cpanel`): Checks `https://<domain>:2096/` for cPanel magic revision markers.
- **Roundcube Webmail** (`roundcube`): Checks `https://webmail.<domain>` for Roundcube title, CSS, and Elastic skin markers.

## Running Locally

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Then open `http://127.0.0.1:8000` in your browser.
