"""Interactive shell inside a container over a WebSocket.

Protocol:
  client -> server, JSON text frames:
    {"type": "auth", "token": "..."}          must be the first frame, within 5 s
                                              (close code 4429 if the client is rate-limited,
                                              4403 if the page's origin is not allowed)
    {"type": "input", "data": "ls\\r"}
    {"type": "resize", "cols": 120, "rows": 40}
  server -> client: text frames with raw terminal output.

The token goes in the first frame, not the URL, so it never lands in access logs.
"""

import asyncio
import codecs
import json
import logging
from concurrent.futures import ThreadPoolExecutor

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool

from app.auth import note_failure, origin_allowed, token_matches
from app.config import get_settings
from app.runtime.base import Conflict, NotFound

router = APIRouter()
logger = logging.getLogger(__name__)

AUTH_TIMEOUT = 5.0


@router.websocket("/ws/terminal/{task_id}")
async def terminal(ws: WebSocket, task_id: str):
    await ws.accept()
    settings = get_settings()
    if not origin_allowed(ws.headers.get("origin"), ws.headers.get("host"), settings.ALLOWED_ORIGINS):
        await ws.close(code=4403, reason="origin not allowed")
        return
    audit = ws.app.state.audit
    ip = ws.client.host if ws.client else None
    limiter = ws.app.state.auth_limiter
    if limiter.retry_after(ip or "unknown"):
        await ws.close(code=4429, reason="too many failed attempts")
        return
    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), AUTH_TIMEOUT))
    except WebSocketDisconnect:
        return
    except (asyncio.TimeoutError, ValueError):
        await ws.close(code=4401, reason="auth required")
        return
    if not isinstance(first, dict) or first.get("type") != "auth":
        await ws.close(code=4401, reason="auth required")
        return
    # Checked again: sockets opened before the limit tripped must not each get a guess.
    if limiter.retry_after(ip or "unknown"):
        await ws.close(code=4429, reason="too many failed attempts")
        return
    if not token_matches(first.get("token"), settings):
        audit.record("terminal.open", task_id, "denied", ip)
        note_failure(ws.app, ip or "unknown", f"terminal:{task_id}")
        await ws.close(code=4401, reason="invalid token")
        return

    runtime = ws.app.state.runtime
    try:
        shell = await run_in_threadpool(runtime.open_shell, task_id)
    except (NotFound, Conflict) as exc:
        audit.record("terminal.open", task_id, "denied" if isinstance(exc, Conflict) else "error", ip)
        await ws.send_text(f"\r\n\x1b[31m{exc}\x1b[0m\r\n")
        await ws.close(code=4404 if isinstance(exc, NotFound) else 4409, reason=str(exc)[:120])
        return

    audit.record("terminal.open", task_id, "ok", ip)
    loop = asyncio.get_running_loop()
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

    # Each reader blocks until its shell prints something. On the shared pool a
    # handful of idle terminals would use up every thread and freeze all of them.
    reader = ThreadPoolExecutor(max_workers=1, thread_name_prefix="shell-reader")

    async def pump_output():
        while True:
            chunk = await loop.run_in_executor(reader, shell.read)
            if not chunk:
                break
            text = decoder.decode(chunk)
            if text:
                await ws.send_text(text)

    async def pump_input():
        while True:
            msg = json.loads(await ws.receive_text())
            if msg.get("type") == "input":
                await loop.run_in_executor(None, shell.write, str(msg.get("data", "")).encode())
            elif msg.get("type") == "resize":
                cols, rows = int(msg.get("cols", 80)), int(msg.get("rows", 24))
                if 0 < cols <= 1000 and 0 < rows <= 1000:
                    await loop.run_in_executor(None, shell.resize, cols, rows)

    out_task = asyncio.create_task(pump_output())
    in_task = asyncio.create_task(pump_input())
    try:
        done, _ = await asyncio.wait({out_task, in_task}, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t.exception() and not isinstance(t.exception(), (WebSocketDisconnect, ValueError)):
                logger.warning("terminal session ended with %r", t.exception())
    finally:
        in_task.cancel()
        audit.record("terminal.close", task_id, "ok", ip)
        out_task.cancel()
        # Not awaited: this must run even if the session itself is being cancelled.
        loop.run_in_executor(None, shell.close)
        reader.shutdown(wait=False)
        try:
            await ws.close(code=1000, reason="shell exited")
        except (RuntimeError, WebSocketDisconnect):
            pass  # the browser already left
