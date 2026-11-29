"""One run of the Ask agent: a question in, steps recorded, an answer out.

The loop is short on purpose. The model proposes; everything else here is plain code:
  - every tool call gets a verdict from the guard before anything is sent,
  - a change stops and waits for a person, and only their go produces the token the tool needs,
  - every step is written to the flight recorder first. If a step cannot be recorded, the run stops.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from importlib import resources

from aegis_contracts import Caller, Event, ToolCall
from aegis_guard import approval, policy
from janus_risk import risk as janus
from pydantic import ValidationError

from .services import Outside, Settings, Unavailable

PROMPT = resources.files("aegis_agents").joinpath("prompts/ask.md").read_text()
MAX_TOOL_TEXT = 6000  # how much of one tool's answer the model is shown
MAX_CALLS_PER_STEP = 5


@dataclass
class Run:
    id: str
    tenant: str
    asked_by: Caller
    question: str
    model: str


@dataclass
class _Waiting:
    tenant: str
    fingerprint: str
    answered: threading.Event
    go: bool = False
    reason: str = ""
    approver: str = ""
    given_up: bool = False  # the service is stopping; nobody decided


class WaitingRoom:
    """Runs that have stopped until a person says go or no-go."""

    def __init__(self) -> None:
        self._runs: dict[str, _Waiting] = {}
        self._approved: dict[tuple[str, str], list[float]] = {}  # when each (tenant, fingerprint) got a go
        self._lock = threading.Lock()

    def wait(self, run: Run, fingerprint: str, minutes: float) -> _Waiting | None:
        """Block until someone decides. None when nobody did in time."""
        waiting = _Waiting(run.tenant, fingerprint, threading.Event())
        with self._lock:
            self._runs[run.id] = waiting
        try:
            return waiting if waiting.answered.wait(minutes * 60) and not waiting.given_up else None
        finally:
            with self._lock:
                self._runs.pop(run.id, None)

    def give_up(self) -> None:
        """The service is stopping. Let every waiting run end now, as if nobody answered, instead of holding the process up."""
        with self._lock:
            for waiting in self._runs.values():
                waiting.given_up = True
                waiting.answered.set()

    def decide(self, run_id: str, tenant: str, fingerprint: str, go: bool, reason: str, approver: str) -> bool:
        """Record a person's decision. False when no run is waiting for exactly this."""
        with self._lock:
            waiting = self._runs.get(run_id)
            if waiting is None or waiting.tenant != tenant or waiting.fingerprint != fingerprint or waiting.answered.is_set():
                return False
            waiting.go, waiting.reason, waiting.approver = go, reason, approver
            if go:
                self._approved.setdefault((tenant, fingerprint), []).append(time.monotonic())
            waiting.answered.set()
            return True

    def approved_lately(self, tenant: str, fingerprint: str) -> int:
        """How many times exactly this change got a go in the last hour. Kept in memory: a restart of the service forgets."""
        hour_ago = time.monotonic() - 3600
        with self._lock:
            recent = [at for at in self._approved.get((tenant, fingerprint), []) if at > hour_ago]
            self._approved[(tenant, fingerprint)] = recent
            return len(recent)


def _for_the_model(name: str) -> str:
    # Model providers allow only letters, digits, '_' and '-' in a tool's name, so the dot is swapped out and back.
    return name.replace(".", "__")


def _in_words(call: ToolCall) -> str:
    return f"{call.tool} " + " ".join(f"{key}={value}" for key, value in call.arguments.items())


LOOK = "kubernetes.list_deployments"  # the read tool that says how many copies a deployment runs
CANNOT_READ = janus.Risk(
    level="high", score=100, reasons=[janus.Reason(points=100, why="the target of this change is not a name Kubernetes allows")]
)


def run_ask(
    run: Run,
    outside: Outside,
    rules: policy.Policy,
    private_key: str,
    room: WaitingRoom,
    settings: Settings,
    risk_rules: janus.Rules,
) -> None:
    """Carry one question through to an answer. The first step ('asked') is already recorded by the caller."""

    def record(kind: str, text: str = "", actor: str = "ask", **data) -> None:
        outside.record(Event(run_id=run.id, tenant=run.tenant, actor=actor, kind=kind, text=text, data=data))

    def copies(call: ToolCall) -> tuple[int | None, int | None]:
        """How many copies the deployment is meant to run and how many are healthy: looked up, never taken from the model."""
        look = ToolCall(id=f"{call.id}-look", tool=LOOK, arguments={"namespace": call.arguments.get("namespace", "")})
        tool, base = tools.get(LOOK, (None, ""))
        allowed = policy.verdict(rules, tool, look)
        if call.tool != "kubernetes.restart_deployment" or allowed.outcome != "allow":
            return None, None
        record("tool_call", _in_words(look), actor="janus", tool=LOOK, arguments=look.arguments)
        record("verdict", "allowed", actor="janus", **allowed.model_dump())
        result = outside.use(base, run.tenant, run.id, look)
        record("tool_result", result.content[:2000], actor="janus", ok=result.ok)
        line = rf"^{re.escape(str(call.arguments.get('name', '')))}  ready (\d+)/(\d+)"
        found = re.search(line, result.content, re.MULTILINE) if result.ok else None
        return (int(found.group(2)), int(found.group(1))) if found else (None, None)

    def risk_of(call: ToolCall, fingerprint: str) -> janus.Risk:
        """What Janus makes of this change. Advice for the person who approves; it decides nothing."""
        wanted, healthy = copies(call)
        try:
            change = janus.Change(
                tool=call.tool,
                namespace=str(call.arguments.get("namespace", "")),
                name=str(call.arguments.get("name", "")),
                replicas=wanted,
                ready=healthy,
                changes_last_hour=room.approved_lately(run.tenant, fingerprint),
                failures_last_hour=outside.failed_lately(run.tenant),
            )
        except ValidationError:
            return CANNOT_READ
        return janus.assess(change, risk_rules)

    try:
        tools = outside.tools(run.tenant)
        offered = [
            {
                "type": "function",
                "function": {"name": _for_the_model(t.name), "description": t.description, "parameters": t.parameters},
            }
            for t, _ in tools.values()
        ]
        messages: list[dict] = [{"role": "system", "content": PROMPT}, {"role": "user", "content": run.question}]

        for _ in range(settings.max_steps):
            message, facts = outside.model(run.tenant, run.model, messages, offered)
            record("model", "asked the model", **facts)
            asked_for = message.get("tool_calls") or []
            if not asked_for:
                record("answer", str(message.get("content") or "The model gave no answer."))
                return
            messages.append(message)

            for position, wanted in enumerate(asked_for):
                call_id = str(wanted.get("id") or f"call-{position}")
                function = wanted.get("function") or {}
                name = str(function.get("name", "")).replace("__", ".")

                def tell_the_model(text: str, call_id: str = call_id) -> None:
                    messages.append({"role": "tool", "tool_call_id": call_id, "content": text[:MAX_TOOL_TEXT]})

                if position >= MAX_CALLS_PER_STEP:
                    tell_the_model("Not run: too many tool calls in one step. Ask for fewer at a time.")
                    continue
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                    if not isinstance(arguments, dict):
                        raise ValueError
                except ValueError:
                    record("tool_call", f"{name} with arguments that could not be read", tool=name)
                    tell_the_model("Not run: the arguments were not a JSON object.")
                    continue

                call = ToolCall(id=call_id, tool=name, arguments=arguments)
                tool, base = tools.get(name, (None, ""))
                record("tool_call", _in_words(call), tool=name, arguments=arguments)
                verdict = policy.verdict(rules, tool, call)
                failed = "; ".join(f"{check.check} ({check.detail})" for check in verdict.checks if not check.ok)
                said = {"allow": "allowed", "ask_a_person": "needs a person", "refuse": f"refused: {failed}"}[verdict.outcome]
                record("verdict", said, **verdict.model_dump())
                if verdict.outcome == "refuse":
                    tell_the_model(f"REFUSED by policy: {failed}. Do not try this call again.")
                    continue

                token = ""
                if verdict.outcome == "ask_a_person":
                    risk = risk_of(call, verdict.fingerprint)
                    record("approval_wanted", f"waiting for an admin to approve: {_in_words(call)}",
                           fingerprint=verdict.fingerprint, tool=name, arguments=arguments, risk=risk.level, score=risk.score,
                           reasons=[reason.model_dump() for reason in risk.reasons],
                           checks=[check.model_dump() for check in verdict.checks])  # fmt: skip
                    decided = room.wait(run, verdict.fingerprint, settings.minutes_to_wait_for_a_person)
                    if decided is None:
                        record("error", "nobody answered in time, so nothing was changed")
                        return
                    record("decision", "go" if decided.go else f"no-go: {decided.reason or 'no reason given'}",
                           actor=decided.approver, go=decided.go, fingerprint=verdict.fingerprint)  # fmt: skip
                    if not decided.go:
                        return  # the record closes the run as refused; nothing more is done
                    token = approval.sign(private_key, fingerprint=verdict.fingerprint, run_id=run.id, tenant=run.tenant,
                                          approver=decided.approver)  # fmt: skip

                result = outside.use(base, run.tenant, run.id, call, token)
                record("tool_result", result.content[:2000], ok=result.ok, set_aside=[q.model_dump() for q in result.quarantined])
                # Only the cleaned content goes back to the model. What was set aside is in the record for people.
                tell_the_model(result.content if result.ok else f"The tool failed: {result.content}")

        record("error", f"stopped after {settings.max_steps} steps without an answer")
    except Unavailable as why:
        try:
            record("error", str(why))
        except Unavailable:
            pass  # the recorder itself is down; there is nowhere left to write
