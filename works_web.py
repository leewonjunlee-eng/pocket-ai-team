"""척척 API. Mounted by app.py, which enforces login, CSRF and the request size."""
import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

import lanes
import works

router = APIRouter()
HIDDEN = ("prompt",)


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": {"message": message}}, status_code=status)


async def _run(function, *args):
    try:
        return await asyncio.to_thread(function, *args)
    except lanes.LaneError as exc:
        return _error(str(exc))


async def _body(request: Request) -> dict:
    try:
        body = await request.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


def _view(job: dict) -> dict:
    return job | {"title": works.FLOWS[job["flow"]]["title"],
                  "channel_labels": {c: works.CHANNELS[c]["label"] for c in job["channels"]}}


@router.get("/api/works")
async def overview():
    jobs = await _run(works.recent)
    if isinstance(jobs, JSONResponse):
        return jobs
    flows = [{"id": k, **{a: b for a, b in f.items() if a not in HIDDEN},
              "channels": [{"id": c, "label": works.CHANNELS[c]["label"]} for c in f["channels"]]} for k, f in works.FLOWS.items()]
    return {"flows": flows, "jobs": [_view(j) for j in jobs]}


@router.post("/api/works")
async def create(request: Request):
    body = await _body(request)
    fields, channels = body.get("fields"), body.get("channels")
    out = await _run(works.create, str(body.get("flow")), fields if isinstance(fields, dict) else {},
                     channels if isinstance(channels, list) else [], body.get("photos"))
    return out if isinstance(out, JSONResponse) else JSONResponse({"id": out["id"]}, status_code=201)


@router.get("/api/works/{job_id}")
async def show(job_id: str):
    job = await _run(works.load, job_id)
    return job if isinstance(job, JSONResponse) else _view(job)


@router.get("/api/works/{job_id}/photos/{number}")
async def photo(job_id: str, number: int, channel: str = ""):
    path = await _run(works.picture, job_id, number, channel)
    if isinstance(path, JSONResponse):
        return path
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}) \
        if path.is_file() else _error("없는 사진입니다", 404)


@router.put("/api/works/{job_id}/photos/{number}")
async def add_photo(job_id: str, number: int, request: Request):
    data = b""
    async for chunk in request.stream():  # no length header is sent with chunked uploads
        data += chunk
        if len(data) > works.MAX_PHOTO_BYTES:
            return _error("사진이 너무 큽니다", 413)
    out = await _run(works.add_photo, job_id, number, data)
    return out if isinstance(out, JSONResponse) else {"ok": True}


@router.post("/api/works/{job_id}/{action}")
async def act(job_id: str, action: str, request: Request):
    simple = {"start": works.start, "finish": works.finish, "retry": works.retry, "stop": works.stop}
    if action == "answer":
        text = (await _body(request)).get("text")
        out = await _run(works.answer, job_id, text if isinstance(text, str) else "")
    elif action in simple:
        out = await _run(simple[action], job_id)
    else:
        return _error("없는 동작입니다", 404)
    return out if isinstance(out, JSONResponse) else {"ok": True}
