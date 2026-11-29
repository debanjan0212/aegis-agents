"""Everything outside this process that a run needs: the model, the tools, the record, and our own sign-in.

The agent service never passes a person's token on. It signs in as itself and says which tenant it is working for.
"""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx2 as httpx
from aegis_contracts import Event, Run, Tool, ToolCall, ToolResult
from aegis_contracts.identity import SAFE_URL


class Unavailable(Exception):
    """One of the other services did not do its part. The message says which and is safe to record."""


@dataclass
class Settings:
    iris: str = "http://127.0.0.1:8080"
    clio: str = "http://127.0.0.1:8081"
    read_tools: str = "http://127.0.0.1:8082"
    change_tools: str = ""  # empty: this installation cannot change anything
    issuer: str = ""
    token_url: str = ""  # where to get our own token, when a pod cannot reach the issuer's public address
    client_id: str = "aegis-agents"
    client_secret_file: str = ""
    policy: str = ""
    approval_private_key_file: str = ""
    risk_rules: str = ""  # the Janus rules file. Empty: the default pack
    max_steps: int = 8
    minutes_to_wait_for_a_person: float = 10
    runs_at_once: int = 8

    @classmethod
    def from_environment(cls) -> Settings:
        env = os.environ.get
        return cls(
            iris=env("IRIS_URL", cls.iris).rstrip("/"),
            clio=env("CLIO_URL", cls.clio).rstrip("/"),
            read_tools=env("CONNECTORS_READ_URL", cls.read_tools).rstrip("/"),
            change_tools=env("CONNECTORS_CHANGE_URL", "").rstrip("/"),
            issuer=env("AEGIS_ISSUER", "").rstrip("/"),
            token_url=env("AEGIS_TOKEN_URL", ""),
            client_id=env("AEGIS_CLIENT_ID", cls.client_id),
            client_secret_file=env("AEGIS_CLIENT_SECRET_FILE", ""),
            policy=env("AEGIS_POLICY", ""),
            approval_private_key_file=env("AEGIS_APPROVAL_PRIVATE_KEY_FILE", ""),
            risk_rules=env("AEGIS_RISK_RULES", ""),
            max_steps=int(env("AGENTS_MAX_STEPS", "8")),
            minutes_to_wait_for_a_person=float(env("AGENTS_APPROVAL_MINUTES", "10")),
        )


@dataclass
class OwnToken:
    """The agent service's own sign-in: a token for itself, fetched with its client secret and renewed before it expires."""

    settings: Settings
    http: httpx.Client
    _token: str = ""
    _good_until: float = 0
    _endpoint: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def headers(self) -> dict[str, str]:
        if not self.settings.issuer:
            return {}  # no identity provider: every service answers this machine only, and needs no token
        with self._lock:
            if time.monotonic() >= self._good_until:
                self._renew()
            return {"Authorization": f"Bearer {self._token}"}

    def _renew(self) -> None:
        try:
            if not self._endpoint:
                endpoint = self.settings.token_url
                if not endpoint:
                    found = self.http.get(f"{self.settings.issuer}/.well-known/openid-configuration").json()
                    endpoint = str(found.get("token_endpoint", ""))
                if not SAFE_URL.match(endpoint):  # the client secret is about to be sent there
                    raise Unavailable("sign-in: the identity provider's token address is not https")
                self._endpoint = endpoint
            form = {
                "grant_type": "client_credentials",
                "client_id": self.settings.client_id,
                "client_secret": Path(self.settings.client_secret_file).read_text().strip(),
            }
            answer = self.http.post(self._endpoint, data=form)
            granted = answer.json() if answer.status_code == 200 else {}
        except (httpx.HTTPError, OSError, ValueError, RuntimeError) as err:  # RuntimeError: the service is shutting down
            raise Unavailable(f"sign-in: could not get a token for the agent service ({type(err).__name__})") from err
        if not granted.get("access_token"):
            raise Unavailable(f"sign-in: the identity provider refused the agent service (HTTP {answer.status_code})")
        self._token = granted["access_token"]
        self._good_until = time.monotonic() + max(int(granted.get("expires_in", 60)) - 30, 5)


class Outside:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.http = httpx.Client(timeout=httpx.Timeout(150, connect=5), follow_redirects=False)
        self.token = OwnToken(settings, self.http)

    def close(self) -> None:
        self.http.close()

    def _send(self, what: str, method: str, url: str, tenant: str, **more) -> httpx.Response:
        headers = self.token.headers() | {"X-Aegis-Tenant": tenant} | more.pop("headers", {})
        try:
            return self.http.request(method, url, headers=headers, **more)
        except httpx.HTTPError as err:
            raise Unavailable(f"{what} could not be reached ({type(err).__name__})") from err
        except RuntimeError as err:  # the connection pool was closed under us
            raise Unavailable("the agent service is shutting down") from err

    def record(self, event: Event) -> Event:
        """Write one step to the flight recorder. A run that cannot be recorded does not go on."""
        answer = self._send(
            "the flight recorder", "POST", f"{self.settings.clio}/v1/events", event.tenant, json=event.model_dump(mode="json")
        )
        if answer.status_code != 201:
            raise Unavailable(f"the flight recorder answered HTTP {answer.status_code}")
        return Event.model_validate(answer.json())

    def failed_lately(self, tenant: str) -> int:
        """How many of the tenant's runs from the last hour ended in failure. One of the facts behind the risk of a change."""
        answer = self._send("the flight recorder", "GET", f"{self.settings.clio}/v1/runs", tenant, params={"limit": 200})
        if answer.status_code != 200:
            raise Unavailable(f"the flight recorder answered HTTP {answer.status_code}")
        try:
            runs = [Run.model_validate(run) for run in answer.json().get("runs", [])]
        except ValueError as err:
            raise Unavailable("the flight recorder's list of runs was not in a shape this service understands") from err
        hour_ago = datetime.now(UTC) - timedelta(hours=1)
        return sum(1 for run in runs if run.status == "failed" and run.started > hour_ago)

    def tools(self, tenant: str) -> dict[str, tuple[Tool, str]]:
        """Every tool on offer, with the address of the copy that runs it."""
        found: dict[str, tuple[Tool, str]] = {}
        for base in filter(None, (self.settings.read_tools, self.settings.change_tools)):
            answer = self._send("the tool service", "GET", f"{base}/v1/tools", tenant)
            if answer.status_code != 200:
                raise Unavailable(f"the tool service answered HTTP {answer.status_code}")
            for one in answer.json().get("tools", []):
                tool = Tool.model_validate(one)
                found[tool.name] = (tool, base)
        return found

    def model(self, tenant: str, model: str, messages: list[dict], tools: list[dict]) -> tuple[dict, dict]:
        """Ask the model for its next message. Returns the message and a few facts about the call."""
        body = {"model": model or "auto", "messages": messages} | ({"tools": tools} if tools else {})
        answer = self._send("the model router", "POST", f"{self.settings.iris}/v1/chat/completions", tenant, json=body)
        try:
            said = answer.json()
        except ValueError:
            said = {}
        if answer.status_code != 200:
            reason = str(said.get("error", {}).get("message", ""))[:300] if isinstance(said.get("error"), dict) else ""
            raise Unavailable(f"the model router answered HTTP {answer.status_code}: {reason or 'no reason given'}")
        try:
            message = said["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as err:
            raise Unavailable("the model's answer was not in a shape this service understands") from err
        return message, {"answered_by": answer.headers.get("x-iris-model", ""), "usage": said.get("usage") or {}}

    def use(self, base: str, tenant: str, run_id: str, call: ToolCall, approval: str = "") -> ToolResult:
        """Run one tool. `approval` is the signed token for a change."""
        body = {"call": call.model_dump(mode="json"), "run_id": run_id}
        headers = {"X-Aegis-Approval": approval} if approval else {}
        answer = self._send("the tool service", "POST", f"{base}/v1/tools/{call.tool}", tenant, json=body, headers=headers)
        if answer.status_code == 200:
            return ToolResult.model_validate(answer.json())
        try:
            why = answer.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            why = f"HTTP {answer.status_code}"
        return ToolResult(call_id=call.id, ok=False, content=f"The tool service refused: {why}")
