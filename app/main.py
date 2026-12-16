import json
import logging
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from uuid import uuid4
from fastapi import FastAPI, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import database
from .composer import LocalComposer
from .conversations import LocalHandler, respond
from .dataset import ROOT
from .schemas import Ack, Actions, Context, Decision, Health, Metadata, Reply, Tick
from .selector import select_actions

load_dotenv(ROOT / ".env")


def team_settings():
    return dict(team_name=os.getenv("TEAM_NAME", "").strip(),
                team_members=[m.strip() for m in os.getenv("TEAM_MEMBERS", "").split(",") if m.strip()],
                contact_email=os.getenv("CONTACT_EMAIL", "").strip(),
                submitted_at=os.getenv("SUBMITTED_AT", "").strip())


def invalid(reason, details):
    return JSONResponse(status_code=400, content={"accepted": False, "reason": reason, "details": details})


class JsonGuard:
    """Bound the body before FastAPI parses it, including chunked uploads."""
    limit = 500 * 1024

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"] not in (
                "/v1/context", "/v1/tick", "/v1/reply"):
            return await self.app(scope, receive, send)
        body = bytearray()
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunk = event.get("body", b"")
            if len(body) + len(chunk) > self.limit:
                return await invalid("invalid_request", "Body exceeds 500 KB")(scope, receive, send)
            body.extend(chunk)
            if not event.get("more_body"):
                break
        try:
            # Reject non-finite numbers and unpaired Unicode escapes even in extra fields.
            data = json.loads(body.decode("utf-8"))
            json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError, OverflowError):
            return await invalid("invalid_request", "Invalid UTF-8 JSON")(scope, receive, send)

        async def replay():
            return {"type": "http.request", "body": bytes(body), "more_body": False}
        await self.app(scope, replay, send)


def create_app(path=None, preload=None, composer=None, handler=None):
    if preload is None:
        preload = os.getenv("VERA_PRELOAD", "true").lower() in ("true", "1", "yes")
    default = ROOT / "data" / ("dev.sqlite3" if preload else "judge.sqlite3")
    path = Path(path or os.getenv("VERA_DB") or default)
    composer = composer or LocalComposer()
    handler = handler or LocalHandler()

    @asynccontextmanager
    async def lifespan(app):
        missing = [key.upper() for key, value in team_settings().items() if not value]
        if missing:
            logging.getLogger("uvicorn.error").error(
                "/v1/metadata is incomplete. Set %s before submission.", ", ".join(missing))
        app.state.instance = uuid4().hex
        app.state.started = time.monotonic()
        database.initialize(path, preload)
        yield

    api = FastAPI(title="VERA", lifespan=lifespan)
    api.add_middleware(JsonGuard)

    @api.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        error = exc.errors()[0]
        reason = "invalid_scope" if error["loc"][-1:] == ("scope",) else "invalid_request"
        return invalid(reason, ".".join(map(str, error["loc"])) + " " + error["msg"])

    @api.get("/", include_in_schema=False)
    @api.get("/v1/healthz")
    def health(response: Response) -> Health:
        response.headers["X-VERA-Instance"] = api.state.instance
        response.headers["Cache-Control"] = "no-store"
        with database.transaction(path, False) as db:
            return Health(uptime_seconds=int(time.monotonic() - api.state.started),
                          contexts_loaded=database.counts(db))

    @api.get("/v1/metadata")
    def metadata() -> Metadata:
        return Metadata(**team_settings(),
                        model=os.getenv("MODEL", "rules-v3"),
                        approach=os.getenv("APPROACH", "Ranked opportunities and category-specific deterministic templates"),
                        version=os.getenv("VERSION", "0.3.0"))

    @api.post("/v1/context", response_model=Ack, responses={400: {}, 409: {}})
    def context(item: Context):
        with database.transaction(path) as db:
            try:
                result = database.store(db, item)
            except ValueError:
                return invalid("invalid_request", "Invalid JSON value")
            if isinstance(result, int):
                return JSONResponse(status_code=409, content={
                    "accepted": False, "reason": "stale_version", "current_version": result})
            return result

    @api.post("/v1/tick")
    def tick(item: Tick) -> Actions:
        with database.transaction(path) as db:
            return select_actions(db, item, composer)

    @api.post("/v1/reply")
    def reply(item: Reply) -> Decision:
        with database.transaction(path) as db:
            return respond(db, item, handler)

    @api.post("/v1/teardown")
    def teardown():
        with database.transaction(path) as db:
            database.wipe(db)
        return {"cleared": True}

    return api


app = create_app()
