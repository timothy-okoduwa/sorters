import asyncio
import csv
import io
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from playwright.async_api import Browser, TimeoutError as PlaywrightTimeoutError, async_playwright

from app.sorters import get_sorter
from app.sorters.base import SorterDefinition

logger = logging.getLogger(__name__)

EMAIL_REGEX = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
JOBS_DIR = Path(__file__).resolve().parent.parent / "jobs"


def parse_emails(raw_text: str, is_csv: bool = False, dedupe: bool = True) -> list[str]:
    """Extract valid email addresses from CSV or plain text."""
    candidates: list[str] = []
    if is_csv:
        reader = csv.reader(io.StringIO(raw_text))
        for row in reader:
            for cell in row:
                for token in re.split(r"[\s,;]+", cell.strip()):
                    if token:
                        candidates.append(token)
    else:
        for line in raw_text.splitlines():
            for token in re.split(r"[\s,;]+", line.strip()):
                if token:
                    candidates.append(token)

    results: list[str] = []
    seen: set[str] = set()
    for item in candidates:
        cleaned = item.strip().strip('"').strip("'").lower()
        if not EMAIL_REGEX.match(cleaned):
            continue
        if dedupe:
            if cleaned in seen:
                continue
            seen.add(cleaned)
        results.append(cleaned)
    return results


@dataclass
class LeadResult:
    email: str
    domain: str
    matched: bool
    sorter_id: str | None = None
    sorter_name: str | None = None
    url: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "email": self.email,
            "domain": self.domain,
            "matched": self.matched,
            "sorter_id": self.sorter_id,
            "sorter_name": self.sorter_name,
            "url": self.url,
            "error": self.error,
        }


@dataclass
class SortJob:
    id: str
    emails: list[str]
    sorter_ids: list[str]
    concurrency: int = 5
    timeout_ms: int | None = None
    stop_on_first_match: bool = True
    status: str = "queued"  # queued | running | completed | cancelled | failed
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None
    processed_count: int = 0
    matched_count: int = 0
    unmatched_count: int = 0
    unique_domains: int = 0
    checked_domains: int = 0
    per_sorter_counts: dict[str, int] = field(default_factory=dict)
    results: list[LeadResult] = field(default_factory=list)
    error_message: str | None = None
    cancel_requested: bool = False
    subscribers: list[asyncio.Queue] = field(default_factory=list)
    job_dir: Path = field(default_factory=lambda: JOBS_DIR)

    def __post_init__(self) -> None:
        self.per_sorter_counts = {sid: 0 for sid in self.sorter_ids}
        self.job_dir = JOBS_DIR / self.id
        self.job_dir.mkdir(parents=True, exist_ok=True)

    def summary(self) -> dict[str, Any]:
        total = len(self.emails)
        elapsed = None
        if self.started_at is not None:
            end = self.finished_at if self.finished_at is not None else time.time()
            elapsed = round(max(0.0, end - self.started_at), 2)
        return {
            "id": self.id,
            "status": self.status,
            "total": total,
            "processed": self.processed_count,
            "matched": self.matched_count,
            "unmatched": self.unmatched_count,
            "unique_domains": self.unique_domains,
            "checked_domains": self.checked_domains,
            "sorter_ids": self.sorter_ids,
            "concurrency": self.concurrency,
            "per_sorter_counts": self.per_sorter_counts,
            "elapsed_seconds": elapsed,
            "error_message": self.error_message,
        }

    def emit(self, event: str, payload: dict[str, Any]) -> None:
        message = {"event": event, "data": payload}
        for queue in list(self.subscribers):
            queue.put_nowait(message)


async def probe_domain_with_sorter(
    domain: str,
    sorter: SorterDefinition,
    browser: Browser,
    timeout_ms: int,
) -> tuple[str | None, str | None]:
    """Probe a single domain against a single sorter definition."""
    urls = sorter.build_urls(domain)
    context_kwargs: dict[str, Any] = {
        "ignore_https_errors": True,
        "viewport": {"width": 1920, "height": 1080},
    }
    if sorter.user_agent:
        context_kwargs["user_agent"] = sorter.user_agent

    context = None
    try:
        context = await browser.new_context(**context_kwargs)
        for url in urls:
            page = None
            try:
                page = await context.new_page()
                page.set_default_timeout(timeout_ms)
                response = await page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                if not response:
                    continue
                if sorter.allow_redirects_status:
                    if response.status >= 400:
                        continue
                elif response.status != 200:
                    continue

                if sorter.render_wait_ms > 0:
                    # Poll briefly so fast SPAs return early while slow ones get full render time
                    deadline = time.monotonic() + (sorter.render_wait_ms / 1000.0)
                    while True:
                        content = await page.content()
                        try:
                            title = await page.title()
                        except Exception:
                            title = ""
                        if sorter.detect(content, title, response.status):
                            return url, None
                        if time.monotonic() >= deadline:
                            break
                        await page.wait_for_timeout(500)
                else:
                    content = await page.content()
                    try:
                        title = await page.title()
                    except Exception:
                        title = ""

                    if sorter.detect(content, title, response.status):
                        return url, None
            except PlaywrightTimeoutError:
                logger.info("Timeout checking %s (%s)", url, sorter.id)
                continue
            except Exception as exc:
                logger.info("Error checking %s (%s): %s", url, sorter.id, exc)
            finally:
                if page:
                    try:
                        await page.close()
                    except Exception:
                        pass
    except Exception as exc:
        return None, str(exc)
    finally:
        if context:
            try:
                await context.close()
            except Exception:
                pass

    return None, None


class JobManager:
    """In-memory job manager with disk-backed CSV exports."""

    def __init__(self) -> None:
        self.jobs: dict[str, SortJob] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def create_job(
        self,
        emails: list[str],
        sorter_ids: list[str],
        concurrency: int = 5,
        timeout_ms: int | None = None,
        stop_on_first_match: bool = True,
    ) -> SortJob:
        job_id = uuid.uuid4().hex[:12]
        job = SortJob(
            id=job_id,
            emails=emails,
            sorter_ids=sorter_ids,
            concurrency=max(1, min(concurrency, 24)),
            timeout_ms=timeout_ms,
            stop_on_first_match=stop_on_first_match,
        )
        self.jobs[job_id] = job
        return job

    def start_job(self, job: SortJob) -> None:
        task = asyncio.create_task(self._run_job(job))
        self._tasks[job.id] = task

    def get_job(self, job_id: str) -> SortJob | None:
        return self.jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job:
            return False
        job.cancel_requested = True
        return True

    async def _run_job(self, job: SortJob) -> None:
        job.status = "running"
        job.started_at = time.time()

        # Group emails by domain so each unique domain is probed only once
        domain_to_emails: dict[str, list[str]] = {}
        for email in job.emails:
            domain = email.split("@")[-1].strip().lower()
            domain_to_emails.setdefault(domain, []).append(email)

        job.unique_domains = len(domain_to_emails)
        job.emit("status", job.summary())

        matched_csv_path = job.job_dir / "result.csv"
        matched_url_csv_path = job.job_dir / "resultwithurl.csv"
        unmatched_csv_path = job.job_dir / "nonwebmail.csv"
        per_sorter_paths = {sid: job.job_dir / f"{sid}.csv" for sid in job.sorter_ids}

        sorters = [get_sorter(sid) for sid in job.sorter_ids]
        semaphore = asyncio.Semaphore(job.concurrency)
        write_lock = asyncio.Lock()

        with (
            open(matched_csv_path, "w", newline="", encoding="utf-8") as f_matched,
            open(matched_url_csv_path, "w", newline="", encoding="utf-8") as f_matched_url,
            open(unmatched_csv_path, "w", newline="", encoding="utf-8") as f_unmatched,
        ):
            w_matched = csv.writer(f_matched)
            w_matched_url = csv.writer(f_matched_url)
            w_unmatched = csv.writer(f_unmatched)
            per_sorter_files = {
                sid: open(path, "w", newline="", encoding="utf-8")
                for sid, path in per_sorter_paths.items()
            }
            per_sorter_writers = {sid: csv.writer(fh) for sid, fh in per_sorter_files.items()}

            try:
                async with async_playwright() as pw:
                    launch_kwargs: dict[str, Any] = {
                        "headless": True,
                        "args": [
                            "--no-sandbox",
                            "--disable-dev-shm-usage",
                            "--disable-setuid-sandbox",
                        ],
                    }
                    exe_path = os.environ.get("CHROMIUM_EXECUTABLE_PATH")
                    if exe_path and os.path.exists(exe_path):
                        launch_kwargs["executable_path"] = exe_path
                    browser = await pw.chromium.launch(**launch_kwargs)
                    try:

                        async def process_domain(domain: str, domain_emails: list[str]) -> None:
                            if job.cancel_requested:
                                return

                            async with semaphore:
                                if job.cancel_requested:
                                    return

                                matched_sorter: SorterDefinition | None = None
                                matched_url: str | None = None

                                for sorter in sorters:
                                    if job.cancel_requested:
                                        return
                                    effective_timeout = job.timeout_ms or sorter.default_timeout_ms
                                    url_count = max(1, len(sorter.build_urls(domain)))
                                    hard_timeout_sec = (effective_timeout / 1000.0) * url_count + 15.0
                                    try:
                                        url, _ = await asyncio.wait_for(
                                            probe_domain_with_sorter(
                                                domain, sorter, browser, effective_timeout
                                            ),
                                            timeout=hard_timeout_sec,
                                        )
                                    except asyncio.TimeoutError:
                                        url = None

                                    if url:
                                        matched_sorter = sorter
                                        matched_url = url
                                        if job.stop_on_first_match:
                                            break

                            async with write_lock:
                                job.checked_domains += 1
                                for email in domain_emails:
                                    if matched_sorter and matched_url:
                                        result = LeadResult(
                                            email=email,
                                            domain=domain,
                                            matched=True,
                                            sorter_id=matched_sorter.id,
                                            sorter_name=matched_sorter.name,
                                            url=matched_url,
                                        )
                                        job.matched_count += 1
                                        job.per_sorter_counts[matched_sorter.id] += 1
                                        w_matched.writerow([email])
                                        w_matched_url.writerow(
                                            [email, matched_sorter.id, matched_sorter.name, matched_url]
                                        )
                                        per_sorter_writers[matched_sorter.id].writerow(
                                            [email, matched_url]
                                        )
                                    else:
                                        result = LeadResult(
                                            email=email,
                                            domain=domain,
                                            matched=False,
                                        )
                                        job.unmatched_count += 1
                                        w_unmatched.writerow([email])

                                    job.processed_count += 1
                                    job.results.append(result)
                                    job.emit("result", {"lead": result.to_dict(), "summary": job.summary()})

                                f_matched.flush()
                                f_matched_url.flush()
                                f_unmatched.flush()
                                for fh in per_sorter_files.values():
                                    fh.flush()

                        tasks = [
                            asyncio.create_task(process_domain(domain, domain_emails))
                            for domain, domain_emails in domain_to_emails.items()
                        ]
                        await asyncio.gather(*tasks)
                    finally:
                        await browser.close()

                job.status = "cancelled" if job.cancel_requested else "completed"
            except Exception as exc:
                logger.exception("Job %s failed", job.id)
                job.status = "failed"
                job.error_message = str(exc)
            finally:
                for fh in per_sorter_files.values():
                    fh.close()
                job.finished_at = time.time()
                job.emit("done", job.summary())


job_manager = JobManager()

FREE_MAIL_DOMAINS = {
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "icloud.com",
    "proton.me",
    "163.com",
    "126.com",
    "qq.com",
    "sohu.com",
    "sina.com",
    "live.cn",
    "live.com",
}


def resolve_sorters_for_mode(mode: str, sorters: list[str] | None = None) -> list[SorterDefinition]:
    """Map MailSift scan modes or explicit sorter IDs to SorterDefinitions."""
    if sorters:
        return [get_sorter(sid) for sid in sorters]

    normalized = (mode or "both").strip().lower()
    mode_map = {
        "smartermail": ["smartermail"],
        "cpanel": ["cpanel"],
        "roundcube": ["roundcube"],
        "webmail": ["roundcube", "cpanel", "smartermail"],
        "mail": ["smartermail"],
        "both": ["smartermail", "cpanel", "roundcube"],
        "all": ["smartermail", "cpanel", "roundcube"],
    }
    sorter_ids = mode_map.get(normalized, ["smartermail", "cpanel", "roundcube"])
    return [get_sorter(sid) for sid in sorter_ids]


async def scan_emails_batch(
    emails: list[str],
    mode: str = "both",
    sorters: list[str] | None = None,
    concurrency: int = 12,
) -> list[dict[str, Any]]:
    """Run synchronous-response batch scan compatible with MailSift's /scan API."""
    active_sorters = resolve_sorters_for_mode(mode, sorters)
    domain_map: dict[str, list[str]] = {}

    for raw in emails:
        email = raw.strip()
        parts = email.split("@")
        if len(parts) != 2 or "." not in parts[1]:
            continue
        domain = parts[1].lower().strip()
        if domain in FREE_MAIL_DOMAINS:
            continue
        domain_map.setdefault(domain, []).append(email)

    domain_hits: dict[str, tuple[SorterDefinition | None, str | None]] = {}

    if domain_map:
        semaphore = asyncio.Semaphore(max(1, min(concurrency, 15)))
        async with async_playwright() as pw:
            launch_kwargs: dict[str, Any] = {
                "headless": True,
                "args": [
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-setuid-sandbox",
                ],
            }
            exe_path = os.environ.get("CHROMIUM_EXECUTABLE_PATH")
            if exe_path and os.path.exists(exe_path):
                launch_kwargs["executable_path"] = exe_path
            browser = await pw.chromium.launch(**launch_kwargs)
            try:

                async def check_one_domain(domain: str) -> None:
                    async with semaphore:
                        for sorter in active_sorters:
                            per_url_timeout = min(sorter.default_timeout_ms, 10000)
                            url_count = max(1, len(sorter.build_urls(domain)))
                            hard_timeout = (per_url_timeout / 1000.0) * url_count + 10.0
                            try:
                                url, _ = await asyncio.wait_for(
                                    probe_domain_with_sorter(
                                        domain, sorter, browser, per_url_timeout
                                    ),
                                    timeout=hard_timeout,
                                )
                            except asyncio.TimeoutError:
                                url = None

                            if url:
                                domain_hits[domain] = (sorter, url)
                                return
                        domain_hits[domain] = (None, None)

                await asyncio.gather(*(check_one_domain(d) for d in domain_map))
            finally:
                await browser.close()

    results: list[dict[str, Any]] = []
    for raw in emails:
        email = raw.strip()
        parts = email.split("@")
        if len(parts) != 2 or "." not in parts[1]:
            continue
        domain = parts[1].lower().strip()
        matched_sorter, matched_url = domain_hits.get(domain, (None, None))

        has_mail = False
        mail_url = None
        has_webmail = False
        webmail_url = None

        if matched_sorter and matched_url:
            if "://mail." in matched_url:
                has_mail = True
                mail_url = matched_url
            else:
                has_webmail = True
                webmail_url = matched_url

        results.append(
            {
                "email": email,
                "hasWebmail": has_webmail,
                "webmailUrl": webmail_url,
                "hasMail": has_mail,
                "mailUrl": mail_url,
                "provider": matched_sorter.name if matched_sorter else None,
                "sorterId": matched_sorter.id if matched_sorter else None,
            }
        )

    return results

