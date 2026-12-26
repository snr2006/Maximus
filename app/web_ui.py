"""Loopback-only, silent chat UI. Run: .venv/bin/python -m app.web_ui."""

import html
import asyncio
import json
import secrets
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Path as PathParam, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markdown_it import MarkdownIt
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from typing import Literal
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound
from starlette.middleware.trustedhost import TrustedHostMiddleware

from utils import evaluation_reports, memory, pack_ledger
from utils.ipc import send_session_command
from utils.logging_config import setup_service_logging


ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
TOKEN = secrets.token_urlsafe(32)
CHAT_LOCK = threading.Lock()
FORMATTER = HtmlFormatter(nowrap=True, style="github-dark")
# No 'unsafe-eval': the desktop window therefore bridges through a WebKit message handler
# (app/desktop_bridge.py), because pywebview's JS api is generated with new Function.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; media-src 'none'; object-src 'none'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'"
)


@contextmanager
def chat_slot():
    # A short admission gate only; never serialize model or swarm execution.
    if not CHAT_LOCK.acquire(blocking=False):
        raise HTTPException(409, "Maximus is busy with another request. Please try again when it finishes.")
    CHAT_LOCK.release()
    yield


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


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, error: RequestValidationError):
    # Report where and why, never the rejected value: it may be non-finite (unserializable) or sensitive.
    return JSONResponse({"detail": [{"type": item.get("type"), "loc": list(item.get("loc", ())), "msg": item.get("msg")}
                                    for item in error.errors()[:20]]}, status_code=422)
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
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    return response


class SessionInput(BaseModel):
    title: str = Field(default="New chat", max_length=120)


class ContextMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=memory.MAX_PRIVATE_CONTEXT_CHARS)


# Kept in step with core.credibility.REGIMES (a test enforces it); the web process never imports core.
RegimeName = Literal['unknown', 'flat-calm', 'rising-calm', 'rising-volatile', 'falling-calm', 'falling-volatile',
                     'ranging-calm', 'ranging-volatile']


class ForecastInput(BaseModel):
    """The target a decision fixes up front; an explicit later outcome is scored against it, nothing else."""
    model_config = ConfigDict(extra='forbid')
    metric: str = Field(min_length=1, max_length=32)
    comparison: Literal['above', 'at_or_above', 'below', 'at_or_below']
    threshold: float = Field(allow_inf_nan=False)
    evaluate_at: str = Field(min_length=1, max_length=40)
    window_seconds: int = Field(default=3600, strict=True, ge=0, le=2592000)
    unit: str | None = Field(default=None, max_length=16)
    regime: RegimeName | None = None


class ChatInput(BaseModel):
    command: str = Field(min_length=1, max_length=16000)
    incognito: StrictBool = Field(default=False, description="Strict amnesia: no saved history or personal memory; RAM chat only.")
    history: list[ContextMessage] | None = Field(default=None, max_length=6)
    vote_held: StrictBool = False      # Incognito only: this private chat was given a pack result
    structured_data: dict | list | str | None = None
    source_path: str | None = Field(default=None, max_length=1024)
    provider: dict | None = None
    as_of: str | None = Field(default=None, max_length=40)
    execution_mode: Literal['inline', 'background'] = 'inline'
    background_prediction: StrictBool | None = None
    forecast: ForecastInput | None = None

    def prediction_mode(self):
        if self.background_prediction is None:
            return self.execution_mode
        mode = 'background' if self.background_prediction else 'inline'
        if 'execution_mode' in self.model_fields_set and mode != self.execution_mode:
            raise HTTPException(422, 'Conflicting prediction modes')
        return mode


class ConfirmationInput(BaseModel):
    confirmation_token: str = Field(min_length=16, max_length=128)


@app.post('/api/sessions/{session_id}/confirm')
def confirm_action(session_id: str, payload: ConfirmationInput):
    from utils.ipc import CHAT_RESPONSE_TIMEOUT, exchange
    if not 1 <= len(session_id) <= 128:
        raise HTTPException(422, 'Invalid session')
    with chat_slot():
        try:
            response = json.loads(exchange(json.dumps({'operation': 'confirm_action', 'session_id': session_id,
                                                       'confirmation_token': payload.confirmation_token}).encode() + b'\n',
                                         response_timeout=CHAT_RESPONSE_TIMEOUT))   # a confirmed install can take minutes
        except (OSError, RuntimeError, ValueError) as error:
            # Never retried: the daemon may already be running the confirmed action.
            raise HTTPException(503, str(error) or 'Maximus is unavailable.') from error
        if not isinstance(response, dict):
            raise HTTPException(503, 'Maximus returned an invalid confirmation reply.')
        return response


@app.get('/api/sessions/{session_id}/events')
async def action_events(session_id: str, request: Request, after: int = 0):
    if not 0 <= after < 2**63 or not 1 <= len(session_id) <= 128:
        raise HTTPException(422, 'Invalid event cursor or session')
    return _telemetry_stream(request, {'operation':'action_events','session_id':session_id,'after':after})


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
def remove_session(session_id: str, reset_results: bool = False):
    with chat_slot():
        try:
            if reset_results:
                pack_ledger.reset()
            removed = memory.delete_session(session_id)
        except (OSError, sqlite3.Error):
            if pack_ledger.damaged():
                raise HTTPException(409, "The chat was not deleted: the file of saved pack results is damaged.") from None
            raise HTTPException(500, "The chat was not deleted: its saved pack results could not be removed.") from None
        if not removed:
            raise HTTPException(404, "Chat session does not exist.")
    return Response(status_code=204)


class SessionChatInput(ChatInput):
    session_id: str = Field(min_length=1, max_length=128)


@app.post('/api/chat')
def unified_chat(payload: SessionChatInput):
    return chat(payload.session_id, payload)


@app.post("/api/sessions/{session_id}/messages")
def chat(session_id: str, payload: ChatInput):
    command = payload.command.strip()
    if not command:
        raise HTTPException(422, "Enter a message first.")
    if payload.forecast is not None:
        raise HTTPException(422, 'Forecast targets are submitted with background prediction jobs, not chat messages.')
    with chat_slot():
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
            data_options = {key: value for key in ('structured_data', 'source_path', 'provider', 'as_of')
                            if (value := getattr(payload, key)) is not None}
            if payload.incognito and payload.vote_held:
                data_options['vote_held'] = True
            mode = payload.prediction_mode()
            if mode != 'inline':
                data_options['execution_mode'] = mode
            reply = (send_session_command(command, session_id, incognito=True, history=history, **data_options)
                     if payload.incognito else send_session_command(command, session_id, **data_options))
        except (OSError, RuntimeError, ValueError) as error:
            # Do not retry automatically: the daemon may already have executed a tool.
            raise HTTPException(503, str(error)) from error
    return {"session_id": session_id, "response": reply, "rendered_content": MARKDOWN.render(reply),
            "incognito": payload.incognito}


def _job_exchange(payload, wait=None):
    from utils.ipc import exchange, FILE_REQUEST, MAX_FILE_REQUEST_BYTES, MAX_REQUEST_BYTES
    encoded = json.dumps(payload, allow_nan=False).encode() + b'\n'
    if len(encoded) >= (MAX_FILE_REQUEST_BYTES if encoded.startswith(FILE_REQUEST) else MAX_REQUEST_BYTES):
        raise HTTPException(422, 'Job payload exceeds the input budget')
    try:
        result = json.loads(exchange(encoded) if wait is None else exchange(encoded, response_timeout=wait))
    except (ValueError, RuntimeError, OSError) as error:
        raise HTTPException(503, 'Prediction service unavailable') from error
    if 'error' in result:
        raise HTTPException(result.get('status', 422), result['error'])
    return result


@app.post('/api/swarm/jobs', status_code=202)
def submit_swarm_job(payload: SessionChatInput):
    if payload.history:
        raise HTTPException(422, 'Background workers receive operational data only, not chat history')
    if payload.forecast is not None and (payload.incognito or memory.is_incognito_session(payload.session_id)):
        raise HTTPException(422, 'Forecast targets are not available in Incognito Mode')
    return _job_exchange(dict(payload.model_dump(exclude_none=True), operation='swarm_job_submit'))


@app.get('/api/swarm/jobs/{job_id}')
def swarm_job_status(job_id: str, session_id: str, incognito: bool = False):
    return _job_exchange(dict(operation='swarm_job_status', job_id=job_id, session_id=session_id, incognito=incognito))


@app.get('/api/swarm/jobs/{job_id}/result')
def swarm_job_result(job_id: str, session_id: str, incognito: bool = False):
    result = _job_exchange(dict(operation='swarm_job_result', job_id=job_id, session_id=session_id, incognito=incognito))
    if result.get('response'):
        result['rendered_content'] = MARKDOWN.render(result['response'])
    return result


@app.delete('/api/swarm/jobs/{job_id}')
def cancel_swarm_job(job_id: str, session_id: str, incognito: bool = False):
    return _job_exchange(dict(operation='swarm_job_cancel', job_id=job_id, session_id=session_id, incognito=incognito))


# -- Multi-pack counterfactual comparisons. The web process validates shape and privacy at the request boundary and
# relays everything else; the daemon owns validation, execution, ownership and export. No `core` import here.

JOB_ID = PathParam(pattern=r'^[0-9a-f]{32}$')


class StressSubmit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=128)
    incognito: StrictBool = False
    request: dict


class StressExport(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=128)
    incognito: StrictBool = False


def _stress_exchange(operation, session_id, incognito, **fields):
    if not 1 <= len(session_id) <= 128:
        raise HTTPException(422, 'Invalid session')
    private = incognito or memory.is_incognito_session(session_id)
    if private != incognito:
        raise HTTPException(422, 'Incognito mode does not match this session')
    if not private:
        _require_session(session_id)
    return _job_exchange(dict(operation=operation, session_id=session_id, incognito=incognito, **fields))


@app.post('/api/stress/comparisons', status_code=202)
def submit_stress_comparison(payload: StressSubmit):
    return _stress_exchange('stress_submit', payload.session_id, payload.incognito, request=payload.request)


@app.get('/api/stress/comparisons/{job_id}')
def stress_comparison_status(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    return _stress_exchange('stress_status', session_id, incognito, job_id=job_id)


@app.get('/api/stress/comparisons/{job_id}/result')
def stress_comparison_result(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    return _stress_exchange('stress_result', session_id, incognito, job_id=job_id)


@app.get('/api/stress/comparisons/{job_id}/cells/{pack}/{scenario}')
def stress_comparison_cell(session_id: str, pack: Literal['finance', 'defense', 'supply_chain'],
                           scenario: str = PathParam(pattern=r'^[a-z][a-z0-9_-]{0,31}$'), job_id: str = JOB_ID,
                           incognito: bool = False):
    return _stress_exchange('stress_cell', session_id, incognito, job_id=job_id, pack=pack, scenario=scenario)


@app.delete('/api/stress/comparisons/{job_id}')
def cancel_stress_comparison(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    return _stress_exchange('stress_cancel', session_id, incognito, job_id=job_id)


@app.post('/api/stress/comparisons/{job_id}/export')
def export_stress_comparison(payload: StressExport, job_id: str = JOB_ID):
    if payload.incognito or memory.is_incognito_session(payload.session_id):
        # Decided before any IPC call, directory or file is touched; Incognito results never leave memory.
        raise HTTPException(403, 'Incognito comparisons cannot be exported')
    return _stress_exchange('stress_export', payload.session_id, False, job_id=job_id)


# -- Lead persona simulations. Shape and privacy are checked at the request boundary; the daemon owns validation, the
# pack snapshot, execution, ownership and the replay ledger. No `core` import here.

class LeadRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    pack: Literal['finance', 'defense', 'supply_chain']
    lead_id: str = Field(min_length=1, max_length=64, pattern=r'^[a-z][a-z0-9_-]{0,63}$')
    brief: str = Field(min_length=1, max_length=2000)
    seed: int = Field(default=7, strict=True, ge=0, lt=2**63)


class LeadSubmit(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=128)
    incognito: StrictBool = False
    request: LeadRequest


def _lead_exchange(operation, session_id, incognito, **fields):
    if not 1 <= len(session_id) <= 128:
        raise HTTPException(422, 'Invalid session')
    private = incognito or memory.is_incognito_session(session_id)
    if private != incognito:
        raise HTTPException(422, 'Incognito mode does not match this session')
    if not private:
        _require_session(session_id)
    return _job_exchange(dict(operation=operation, session_id=session_id, incognito=incognito, **fields))


@app.get('/api/lead/personas')
def lead_personas(session_id: str, pack: Literal['finance', 'defense', 'supply_chain'], incognito: bool = False):
    return _lead_exchange('lead_personas', session_id, incognito, pack=pack)


@app.post('/api/lead/simulations', status_code=202)
def submit_lead_simulation(payload: LeadSubmit):
    return _lead_exchange('lead_submit', payload.session_id, payload.incognito, request=payload.request.model_dump())


@app.get('/api/lead/simulations/{job_id}')
def lead_simulation_status(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    return _lead_exchange('lead_status', session_id, incognito, job_id=job_id)


@app.get('/api/lead/simulations/{job_id}/result')
def lead_simulation_result(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    return _lead_exchange('lead_result', session_id, incognito, job_id=job_id)


@app.delete('/api/lead/simulations/{job_id}')
def cancel_lead_simulation(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    return _lead_exchange('lead_cancel', session_id, incognito, job_id=job_id)


@app.get('/api/lead/replays/{replay_id}')
def lead_simulation_replay(session_id: str, replay_id: str = PathParam(pattern=r'^[0-9a-f]{64}$'), incognito: bool = False):
    return _lead_exchange('lead_replay', session_id, incognito, replay_id=replay_id)


# -- Search-bar packs. The web process relays; the daemon owns the pack list. No `core` import here.

class PackText(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: str
    input_type: Literal['auto', 'text', 'csv', 'json'] = 'auto'
    pack: str = Field(min_length=1, max_length=64)
    question: str = ''


class PackFile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=255)
    data: str = Field(max_length=7_000_000)           # base64; the daemon checks the real size


class PackInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    pack: str = Field(min_length=1, max_length=64)
    text: str = Field(default='', max_length=70_000)
    file: PackFile | None = None
    choice: str = Field(default='', max_length=200)
    mode: Literal['', 'vote', 'what_if', 'plan'] = ''      # tapped on the card; empty: the daemon decides from the typed words


class PackFields(BaseModel):
    model_config = ConfigDict(extra='forbid')
    fields: dict
    tool: dict | None = None                               # what a What if or a plan adds to the fields; a vote has none


@app.get('/api/packs')
def pack_list():
    return _job_exchange({'operation': 'pack_list'})


@app.post('/api/packs/read')
def pack_read(payload: PackText):
    return _job_exchange(dict(payload.model_dump(), operation='pack_read'), wait=200)   # plain text waits for the local model


@app.post('/api/packs/input')
def pack_input(payload: PackInput):
    """What was typed in the search bar, and the attached file if there is one."""
    return _job_exchange({'operation': 'pack_file', **payload.model_dump()}, wait=200)


@app.post('/api/packs/preview')
def pack_preview(payload: PackFields):
    return _job_exchange({'operation': 'pack_preview', **payload.model_dump()})


class PackCorrection(PackFields):
    text: str = Field(min_length=1, max_length=1000)


@app.post('/api/packs/correct')
def pack_correct(payload: PackCorrection):
    """What was typed while "Is this right?" is open. It only says what would change; nothing is changed or started here."""
    return _job_exchange({'operation': 'pack_correct', **payload.model_dump()})


class PackSubmit(PackFields):
    session_id: str = Field(min_length=1, max_length=128)
    incognito: StrictBool = False
    text_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    pack_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')


@app.post('/api/packs/runs', status_code=202)
def submit_pack_run(payload: PackSubmit):
    return _lead_exchange('pack_submit', payload.session_id, payload.incognito, fields=payload.fields, tool=payload.tool,
                          text_sha256=payload.text_sha256, pack_sha256=payload.pack_sha256)


@app.get('/api/packs/runs/{job_id}')
def pack_run_status(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    return _lead_exchange('pack_status', session_id, incognito, job_id=job_id)


@app.get('/api/packs/runs/{job_id}/result')
def pack_run_result(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    body = _lead_exchange('pack_result', session_id, incognito, job_id=job_id)
    if body.get('result') and body['result'].get('chat'):
        body['rendered_chat'] = MARKDOWN.render(body['result']['chat'])
    return body


@app.delete('/api/packs/runs/{job_id}')
def cancel_pack_run(session_id: str, job_id: str = JOB_ID, incognito: bool = False):
    return _lead_exchange('pack_cancel', session_id, incognito, job_id=job_id)


@app.get('/api/packs/saved')
def saved_pack_runs(session_id: str, incognito: bool = False):
    return _lead_exchange('pack_saved', session_id, incognito)


@app.get('/api/packs/saved/{run_id}')
def replay_pack_run(session_id: str, run_id: str = PathParam(pattern=r'^[0-9a-f]{32}$'), incognito: bool = False):
    return _lead_exchange('pack_replay', session_id, incognito, run_id=run_id)


@app.delete('/api/packs/saved/{run_id}')
def delete_pack_run(session_id: str, run_id: str = PathParam(pattern=r'^[0-9a-f]{32}$'), incognito: bool = False):
    return _lead_exchange('pack_delete', session_id, incognito, run_id=run_id)


@app.get("/api/sessions/{session_id}/swarm")
async def swarm_events(session_id: str, request: Request):
    if not 1 <= len(session_id) <= 128:
        raise HTTPException(422, "Invalid session ID")
    return _telemetry_stream(request, {'operation': 'swarm_snapshot', 'session_id': session_id})


def _private_report_request(incognito, session_id):
    return incognito or bool(session_id and memory.is_incognito_session(session_id))


@app.get('/api/evaluation/reports')
def evaluation_report_list(incognito: bool = False, session_id: str | None = None):
    """Published held-out evaluation summaries; Incognito answers before any disk or cache access."""
    if _private_report_request(incognito, session_id):
        return []
    return evaluation_reports.list_reports()


@app.get('/api/evaluation/reports/{report_id:path}')
def evaluation_report_detail(report_id: str, incognito: bool = False, session_id: str | None = None):
    if _private_report_request(incognito, session_id):
        return []
    try:
        body = evaluation_reports.read_report(report_id)
    except evaluation_reports.ReportNotFound:
        raise HTTPException(404, 'Report not found.') from None
    return Response(body, media_type='application/json')


@app.get("/api/replay")
async def replay_events(request: Request):
    return _telemetry_stream(request, {'operation': 'replay_snapshot'})


class WatchRuleInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    kind: Literal['cross_up', 'cross_down', 'delta']
    value: float = Field(allow_inf_nan=False)


class WatchInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=128)
    path: str = Field(min_length=1, max_length=1024)
    metric: str = Field(min_length=1, max_length=32)
    pack: Literal['finance', 'defense', 'supply_chain']
    seed: int = Field(strict=True, ge=0, lt=2**63)
    rule: WatchRuleInput
    label: str | None = Field(default=None, max_length=64)
    approved: StrictBool
    horizon_seconds: int | None = Field(default=None, strict=True, ge=60, le=2592000)


class WatchUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')
    session_id: str = Field(min_length=1, max_length=128)
    state: Literal['active', 'disabled']


_WATCH_PRIVATE = 'Watches are unavailable in Incognito Mode.'


@app.post('/api/watches', status_code=201)
def create_watch(payload: WatchInput):
    # Incognito is refused before any session lookup, store access or feed read.
    if memory.is_incognito_session(payload.session_id):
        raise HTTPException(403, _WATCH_PRIVATE)
    _require_session(payload.session_id)
    watch = payload.model_dump(exclude={'session_id'}, exclude_none=False)
    if watch.get('horizon_seconds') is None:
        watch.pop('horizon_seconds', None)
    return _job_exchange(dict(operation='watch_create', session_id=payload.session_id, watch=watch))


@app.get('/api/watches')
def list_watches(session_id: str, incognito: bool = False):
    if not 1 <= len(session_id) <= 128:
        raise HTTPException(422, 'Invalid session')
    if incognito or memory.is_incognito_session(session_id):
        return {'private': True, 'watches': []}
    _require_session(session_id)
    return _job_exchange(dict(operation='watch_list', session_id=session_id))


@app.patch('/api/watches/{watch_id}')
def update_watch(watch_id: str, payload: WatchUpdate):
    if memory.is_incognito_session(payload.session_id):
        raise HTTPException(403, _WATCH_PRIVATE)
    _require_session(payload.session_id)
    return _job_exchange(dict(operation='watch_update', session_id=payload.session_id,
                              watch_id=watch_id, state=payload.state))


@app.delete('/api/watches/{watch_id}')
def remove_watch(watch_id: str, session_id: str):
    if not 1 <= len(session_id) <= 128:
        raise HTTPException(422, 'Invalid session')
    if memory.is_incognito_session(session_id):
        raise HTTPException(403, _WATCH_PRIVATE)
    _require_session(session_id)
    return _job_exchange(dict(operation='watch_remove', session_id=session_id, watch_id=watch_id))


@app.get('/api/sessions/{session_id}/watchlist')
async def watchlist_events(session_id: str, request: Request, after: int = 0, incognito: bool = False):
    if not 0 <= after < 2**63 or not 1 <= len(session_id) <= 128:
        raise HTTPException(422, 'Invalid event cursor or session')
    if incognito or memory.is_incognito_session(session_id):
        async def private():
            yield 'data: {"private":true,"watches":[],"events":[]}\n\n'
        return StreamingResponse(private(), media_type='text/event-stream')
    if await asyncio.to_thread(memory.get_session, session_id) is None:
        raise HTTPException(404, 'Chat session does not exist.')
    return _telemetry_stream(request, {'operation': 'watch_events', 'session_id': session_id, 'after': after})


# -- Credibility diagnostics: read-only, session-scoped. The web process never imports `core`; the daemon answers.

def _credibility_exchange(operation, session_id, incognito, **fields):
    if not 1 <= len(session_id) <= 128:
        raise HTTPException(422, 'Invalid session')
    if incognito or memory.is_incognito_session(session_id):
        # Decided before any session lookup, IPC call, store or cache access.
        return {'private': True, 'state': 'private', 'personas': [], 'regimes': []}
    _require_session(session_id)
    return _job_exchange(dict(operation=operation, session_id=session_id,
                              **{key: value for key, value in fields.items() if value is not None}))


@app.get('/api/credibility/personas')
def credibility_personas(session_id: str, pack: Literal['finance', 'defense', 'supply_chain'], incognito: bool = False,
                         cutoff: str | None = Query(default=None, max_length=40), regime: RegimeName | None = None,
                         sort: Literal['id', 'multiplier_desc', 'multiplier_asc', 'samples'] = 'id',
                         limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0, le=256)):
    return _credibility_exchange('credibility_personas', session_id, incognito, pack=pack, cutoff=cutoff, regime=regime,
                                 sort=sort, limit=limit, offset=offset)


@app.get('/api/credibility/personas/{persona_id}')
def credibility_persona(session_id: str, pack: Literal['finance', 'defense', 'supply_chain'],
                        persona_id: str = PathParam(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$'),
                        incognito: bool = False, cutoff: str | None = Query(default=None, max_length=40)):
    return _credibility_exchange('credibility_persona', session_id, incognito, pack=pack, persona_id=persona_id, cutoff=cutoff)


@app.get('/api/credibility/replays/{replay_id}')
def credibility_replay(session_id: str, replay_id: str = PathParam(pattern=r'^[0-9a-f]{64}$'), incognito: bool = False):
    return _credibility_exchange('credibility_replay', session_id, incognito, replay_id=replay_id)


def _telemetry_stream(request, payload):
    from utils.ipc import SOCKET_PATH
    async def events():
        # Separate short Unix exchanges cannot occupy chat worker slots indefinitely.
        for _ in range(60):
            if await request.is_disconnected():
                break
            writer = None
            try:
                async with asyncio.timeout(2):
                    reader, writer = await asyncio.open_unix_connection(str(SOCKET_PATH))
                    writer.write(json.dumps(payload).encode() + b'\n')
                    await writer.drain()
                    data = bytearray()
                    while True:
                        chunk = await reader.read(1024)
                        if not chunk:
                            break
                        data.extend(chunk)
                        if len(data) > 4096:
                            raise ValueError('Telemetry response too large')
                    state = json.loads(data)
                    if payload.get('operation') in ('action_events', 'watch_events') and state.get('events'):
                        payload['after'] = state['events'][-1]['id']
            except (OSError, ValueError, asyncio.TimeoutError):
                yield 'data: {"state":"unavailable","active":0,"progress":0}\n\n'
                break
            finally:
                if writer:
                    writer.close()
                    try:
                        await asyncio.wait_for(writer.wait_closed(), .2)
                    except (OSError, asyncio.TimeoutError):
                        pass
            yield 'data: ' + json.dumps(state) + '\n\n'
            await asyncio.sleep(.25)
    return StreamingResponse(events(), media_type='text/event-stream')


def run_web():
    import uvicorn
    from utils.lifecycle import ShutdownManager
    setup_service_logging("web")
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8000,
                           access_log=False, log_config=None, timeout_graceful_shutdown=0.2))
    shutdown = ShutdownManager(lambda: setattr(server, "should_exit", True))
    shutdown.install()
    worker = threading.Thread(target=server.run, name="maximus-web", daemon=True)
    try:
        worker.start()
        while worker.is_alive():
            worker.join(0.1)
    finally:
        server.should_exit = True
        if not shutdown.stopping:
            shutdown.restore()


if __name__ == "__main__":
    run_web()
