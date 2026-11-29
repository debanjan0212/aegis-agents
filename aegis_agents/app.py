"""The agent service's API.

  POST /v1/asks                     ask a question. Answers at once with the run's id; the work goes on behind it
  POST /v1/runs/{id}/decision       an admin's go or no-go on the change a run is waiting for

To follow a run, read it from the flight recorder (clio): every step is there as soon as it happens.
"""

from __future__ import annotations

import logging
import re
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

from aegis_contracts import Ask, Caller, Event
from aegis_contracts.identity import Door, NotAllowed
from aegis_guard import policy
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from janus_risk import risk as janus
from pydantic import BaseModel, Field, ValidationError

from .ask import Run, WaitingRoom, run_ask
from .services import Outside, Settings, Unavailable

log = logging.getLogger("agents")


class Decided(BaseModel):
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    go: bool
    reason: str = Field(default="", max_length=500)


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status, self.code, self.message = status, code, message


def create_app(settings: Settings | None = None, door: Door | None = None, rules: policy.Policy | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()
    door = door or Door.from_environment()
    rules = rules or policy.load(settings.policy or None)
    risk_rules = janus.load(settings.risk_rules or None)
    private_key = ""
    if settings.change_tools:
        if not settings.approval_private_key_file or not Path(settings.approval_private_key_file).is_file():
            raise ValueError("CONNECTORS_CHANGE_URL is set, so AEGIS_APPROVAL_PRIVATE_KEY_FILE is needed to sign approvals")
        private_key = Path(settings.approval_private_key_file).read_text()
    room = WaitingRoom()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.outside = Outside(settings)
        app.state.workers = ThreadPoolExecutor(max_workers=settings.runs_at_once, thread_name_prefix="run")
        app.state.slots = threading.BoundedSemaphore(settings.runs_at_once)  # how many runs may be in progress at once
        yield
        room.give_up()  # a run waiting for a person must not keep the process alive for ten more minutes
        app.state.workers.shutdown(wait=False, cancel_futures=True)
        app.state.outside.close()

    app = FastAPI(title="aegis-agents", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(Refused)
    async def refused(_: Request, why: Refused) -> JSONResponse:
        return JSONResponse({"error": {"code": why.code, "message": why.message}}, status_code=why.status)

    def caller_of(request: Request) -> Caller:
        try:
            return door.caller(request.headers.get("authorization"), request.client.host if request.client else None)
        except NotAllowed as why:
            log.warning("refused a caller: %s", why)
            raise Refused(401, "not_signed_in", "a valid sign-in token is required") from why

    def tenant_of(request: Request, caller: Caller) -> str:
        try:
            return door.tenant(caller, request.headers.get("x-aegis-tenant"))
        except NotAllowed as why:
            raise Refused(400, "bad_tenant", str(why)) from why

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok", "can_change": bool(settings.change_tools)}

    @app.post("/v1/asks", status_code=202)
    def ask(request: Request, body: dict, caller: Caller = Depends(caller_of)) -> dict:  # noqa: B008 - FastAPI's way
        if int(request.headers.get("content-length") or 0) > 16_000:
            raise Refused(413, "bad_question", "a question is at most 4000 characters")
        try:
            asked = Ask.model_validate(body)
        except ValidationError as why:
            raise Refused(400, "bad_question", 'send {"question": "..."}, at most 4000 characters') from why
        if not re.match(r"^[a-z0-9._-]{0,63}$", asked.model):
            raise Refused(400, "bad_question", "the model name is not one the router could know")
        state = request.app.state
        tenant = tenant_of(request, caller)
        if not state.slots.acquire(blocking=False):
            raise Refused(429, "busy", "too many questions are being worked on. Try again in a moment")
        run = Run(id=f"r-{secrets.token_hex(8)}", tenant=tenant, asked_by=caller, question=asked.question, model=asked.model)
        try:
            # Recorded before anything else happens. If the recorder is down, no run starts: no record, no run.
            state.outside.record(
                Event(
                    run_id=run.id,
                    tenant=run.tenant,
                    actor=caller.subject,
                    kind="asked",
                    text=run.question,
                    data={"name": caller.name, "model": run.model or "default"},
                )  # fmt: skip
            )
        except Unavailable as why:
            state.slots.release()
            log.error("could not start a run: %s", why)
            raise Refused(503, "cannot_record", f"the question was not started because {why}") from why

        def work() -> None:
            try:
                run_ask(run, state.outside, rules, private_key, room, settings, risk_rules)
            except Exception:  # noqa: BLE001 - a worker must never die silently
                log.exception("run %s stopped on an unexpected error", run.id)
            finally:
                state.slots.release()

        state.workers.submit(work)
        log.info("tenant=%s run=%s asked_by=%s", run.tenant, run.id, caller.subject)
        return {"run_id": run.id}

    @app.post("/v1/runs/{run_id}/decision")
    def decide(request: Request, run_id: str, body: dict, caller: Caller = Depends(caller_of)) -> dict:  # noqa: B008
        if caller.role != "admin":
            raise Refused(403, "admins_only", "only a person in the admin group can approve or refuse a change")
        try:
            decided = Decided.model_validate(body)
        except ValidationError as why:
            raise Refused(400, "bad_decision", 'send {"fingerprint": "...", "go": true or false}') from why
        matched = room.decide(run_id, caller.tenant, decided.fingerprint, decided.go, decided.reason, caller.subject)
        if not matched:
            # The same answer for a run that does not exist, another tenant's run, and a call that is not the one waiting.
            raise Refused(409, "nothing_waiting", "no run is waiting for a decision on exactly this")
        log.info("tenant=%s run=%s decided_by=%s go=%s", caller.tenant, run_id, caller.subject, decided.go)
        return {"recorded": True}

    return app
