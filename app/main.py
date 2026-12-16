import asyncio
import json
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.engine import job_manager, parse_emails, scan_emails_batch
from app.sorters import SORTERS, list_sorters

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Lead Mail Sorter", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ScanRequest(BaseModel):
    emails: list[str]
    mode: str = "both"
    sorters: list[str] | None = None
    concurrency: int = 12


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


@app.post("/scan")
async def api_scan(payload: ScanRequest) -> dict:
    if not payload.emails:
        return {"results": []}
    if payload.sorters:
        invalid = [s for s in payload.sorters if s not in SORTERS]
        if invalid:
            raise HTTPException(status_code=400, detail=f"Unknown sorter(s): {', '.join(invalid)}")
    results = await scan_emails_batch(
        emails=payload.emails,
        mode=payload.mode,
        sorters=payload.sorters,
        concurrency=payload.concurrency,
    )
    return {"results": results}


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    index_path = STATIC_DIR / "index.html"
    return HTMLResponse(index_path.read_text(encoding="utf-8"))


@app.get("/api/sorters")
async def api_list_sorters() -> dict:
    return {"sorters": list_sorters()}


@app.post("/api/jobs")
async def api_create_job(
    sorter_ids: Annotated[str, Form(...)],
    leads_text: Annotated[str, Form()] = "",
    concurrency: Annotated[int, Form()] = 5,
    timeout_ms: Annotated[int | None, Form()] = None,
    dedupe: Annotated[bool, Form()] = True,
    file: UploadFile | None = File(default=None),
) -> dict:
    selected_sorters = [s.strip() for s in sorter_ids.split(",") if s.strip()]
    if not selected_sorters:
        raise HTTPException(status_code=400, detail="Select at least one sorter.")
    invalid = [s for s in selected_sorters if s not in SORTERS]
    if invalid:
        raise HTTPException(status_code=400, detail=f"Unknown sorter(s): {', '.join(invalid)}")

    emails: list[str] = []
    if file is not None and file.filename:
        raw_bytes = await file.read()
        text = raw_bytes.decode("utf-8", errors="ignore")
        is_csv = file.filename.lower().endswith(".csv")
        emails.extend(parse_emails(text, is_csv=is_csv, dedupe=dedupe))

    if leads_text.strip():
        emails.extend(parse_emails(leads_text, is_csv=False, dedupe=dedupe))

    if dedupe:
        emails = list(dict.fromkeys(emails))

    if not emails:
        raise HTTPException(
            status_code=400,
            detail="No valid email addresses found in the uploaded file or pasted text.",
        )

    job = job_manager.create_job(
        emails=emails,
        sorter_ids=selected_sorters,
        concurrency=concurrency,
        timeout_ms=timeout_ms if timeout_ms and timeout_ms > 0 else None,
    )
    job_manager.start_job(job)
    return {"job": job.summary()}


@app.get("/api/jobs/{job_id}")
async def api_get_job(job_id: str) -> dict:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job": job.summary(),
        "results": [r.to_dict() for r in job.results],
    }


@app.post("/api/jobs/{job_id}/cancel")
async def api_cancel_job(job_id: str) -> dict:
    if not job_manager.cancel_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    return {"ok": True}


@app.get("/api/jobs/{job_id}/events")
async def api_job_events(job_id: str) -> StreamingResponse:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    queue: asyncio.Queue = asyncio.Queue()
    job.subscribers.append(queue)

    async def event_stream():
        try:
            yield f"event: status\ndata: {json.dumps(job.summary())}\n\n"
            for existing in list(job.results):
                payload = {"lead": existing.to_dict(), "summary": job.summary()}
                yield f"event: result\ndata: {json.dumps(payload)}\n\n"

            if job.status in {"completed", "cancelled", "failed"}:
                yield f"event: done\ndata: {json.dumps(job.summary())}\n\n"
                return

            while True:
                msg = await queue.get()
                yield f"event: {msg['event']}\ndata: {json.dumps(msg['data'])}\n\n"
                if msg["event"] == "done":
                    break
        finally:
            if queue in job.subscribers:
                job.subscribers.remove(queue)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get("/api/jobs/{job_id}/download/{kind}")
async def api_download_results(job_id: str, kind: str) -> FileResponse:
    job = job_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    filename_map = {
        "matched": "result.csv",
        "matched_with_url": "resultwithurl.csv",
        "unmatched": "nonwebmail.csv",
    }
    if kind in filename_map:
        target = job.job_dir / filename_map[kind]
        download_name = filename_map[kind]
    elif kind in job.sorter_ids:
        target = job.job_dir / f"{kind}.csv"
        download_name = f"{kind}_leads.csv"
    else:
        raise HTTPException(status_code=400, detail="Invalid download kind")

    if not target.exists():
        raise HTTPException(status_code=404, detail="Export file not ready yet")

    return FileResponse(path=target, media_type="text/csv", filename=download_name)
