"""Loopback-only, silent chat UI. Run: .venv/bin/python -m app.web_ui."""

import html
import secrets
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from pydantic import BaseModel, Field, StrictBool
from typing import Literal
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound
from starlette.middleware.trustedhost import TrustedHostMiddleware

from utils import memory
from utils.ipc import send_session_command
from utils.logging_config import setup_service_logging


ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
TOKEN = secrets.token_urlsafe(32)
CHAT_LOCK = threading.Lock()
FORMATTER = HtmlFormatter(nowrap=True, style="github-dark")


def _code_block(tokens, index, _options, _env) -> str:
    token = tokens[index]
    language = token.info.strip().split(maxsplit=1)[0] if token.info.strip() else "text"
    try:
        code = highlight(token.content, get_lexer_by_name(language), FORMATTER)
    except ClassNotFound:
        code = html.escape(token.content)
    return (f'<div class="code-block"><div class="code-toolbar"><span>{html.escape(language)}</span>'
            '<button type="button" class="copy-code">Copy code</button></div>'
            f'<pre><code>{code}</code></pre></div>\n')


MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")
MARKDOWN.renderer.rules["fence"] = _code_block


@asynccontextmanager
async def lifespan(_app):
    memory.init_db()
    yield


app = FastAPI(title="Maximus Local Chat", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
templates = Jinja2Templates(directory=ROOT / "ui" / "templates")


@app.middleware("http")
async def local_requests(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        # Same-origin browser requests carry a token delivered only with the local page.
        if not secrets.compare_digest(request.headers.get("X-Maximus-Token", ""), TOKEN):
            return Response("Refresh the Maximus page to reconnect.", status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return Response("Cross-origin requests are disabled.", status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; media-src 'none'; object-src 'none'; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'self'"
    )
    return response


class SessionInput(BaseModel):
    title: str = Field(default="New chat", max_length=120)


class ContextMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=memory.MAX_PRIVATE_CONTEXT_CHARS)


class ChatInput(BaseModel):
    command: str = Field(min_length=1, max_length=16000)
    incognito: StrictBool = Field(default=False, description="Strict amnesia: no saved history or personal memory; RAM chat only.")
    history: list[ContextMessage] | None = Field(default=None, max_length=6)


def _require_session(session_id: str) -> dict:
    session = memory.get_session(session_id)
    if session is None:
        raise HTTPException(404, "Chat session does not exist.")
    return session


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request=request, name="chat.html", context={"token": TOKEN})


@app.get("/health")
def health():
    """Identify the local UI without reading chat memory or invoking the daemon."""
    return {"service": "maximus-web", "transport": "unix"}


@app.get("/assets/highlight.css")
def highlight_css():
    return Response(FORMATTER.get_style_defs(".code-block"), media_type="text/css")


app.mount("/assets", StaticFiles(directory=ROOT / "ui" / "static"), name="assets")


@app.get("/api/sessions")
def sessions():
    return memory.get_all_sessions()


@app.post("/api/sessions", status_code=201)
def new_session(payload: SessionInput):
    return memory.get_session(memory.create_session(payload.title))


@app.get("/api/sessions/{session_id}/messages")
def messages(session_id: str):
    _require_session(session_id)
    return [{**row, "rendered_content": MARKDOWN.render(row["content"])}
            for row in memory.get_session_messages(session_id)]


@app.delete("/api/sessions/{session_id}", status_code=204)
def remove_session(session_id: str):
    with CHAT_LOCK:
        if not memory.delete_session(session_id):
            raise HTTPException(404, "Chat session does not exist.")
    return Response(status_code=204)


@app.post("/api/sessions/{session_id}/messages")
def chat(session_id: str, payload: ChatInput):
    command = payload.command.strip()
    if not command:
        raise HTTPException(422, "Enter a message first.")
    with CHAT_LOCK:
        if payload.incognito:
            if not memory.is_incognito_session(session_id):
                raise HTTPException(422, "Start a separate Incognito chat first.")
            history = [message.model_dump() for message in (payload.history or [])]
            try:
                memory.private_context(history, command)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
        else:
            if payload.history is not None:
                raise HTTPException(422, "Temporary history cannot be saved in an ordinary chat.")
            _require_session(session_id)
        try:
            reply = (send_session_command(command, session_id, incognito=True, history=history)
                     if payload.incognito else send_session_command(command, session_id))
        except (OSError, RuntimeError, ValueError) as error:
            # Do not retry automatically: the daemon may already have executed a tool.
            raise HTTPException(503, str(error)) from error
    return {"session_id": session_id, "response": reply, "rendered_content": MARKDOWN.render(reply),
            "incognito": payload.incognito}


if __name__ == "__main__":
    import uvicorn
    setup_service_logging("web")
    uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False, log_config=None)
