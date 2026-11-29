"""A change: the run stops, a person decides, and only their go produces a token the tool will accept."""

import pytest

from tests.conftest import says, wants

RESTART = wants("kubernetes.restart_deployment", namespace="shop", name="checkout")


def waiting_run(agents, world, who):
    """Ask for something that needs a change, and wait until the run is waiting for a person."""
    world.script = [RESTART, says("I restarted checkout after you approved it.")]
    run_id = agents.post("/v1/asks", json={"question": "Restart checkout"}, headers=who).json()["run_id"]
    wanted = world.until("approval_wanted")
    return run_id, wanted["data"]["fingerprint"]


def decide(agents, who, run_id, fingerprint, go=True, **more):
    return agents.post(f"/v1/runs/{run_id}/decision", json={"fingerprint": fingerprint, "go": go} | more, headers=who)


def test_a_change_waits_and_shows_the_admin_exactly_what_would_run(agents, world, reader):
    waiting_run(agents, world, reader)
    wanted = world.last("approval_wanted")
    assert wanted["text"] == "waiting for an admin to approve: kubernetes.restart_deployment namespace=shop name=checkout"
    assert wanted["data"]["tool"] == "kubernetes.restart_deployment"
    assert wanted["data"]["arguments"] == {"namespace": "shop", "name": "checkout"}
    assert all(check["ok"] for check in wanted["data"]["checks"]) and len(wanted["data"]["fingerprint"]) == 64
    assert world.changes == [] and world.change.posts() == [], "nothing is sent while it waits"
    assert world.kinds()[-1] == "approval_wanted"


def test_an_admins_go_runs_the_change_with_a_token_the_tool_accepts(agents, world, reader, admin):
    run_id, fingerprint = waiting_run(agents, world, reader)
    assert decide(agents, admin, run_id, fingerprint).json() == {"recorded": True}
    assert world.until("answer")["text"] == "I restarted checkout after you approved it."
    assert world.changes == [({"namespace": "shop", "name": "checkout"}, "u-admin")], (
        "the tool checked the token and saw who approved"
    )
    decision = world.last("decision")
    assert (decision["actor"], decision["text"], decision["data"]["go"]) == ("u-admin", "go", True)
    assert world.kinds() == [
        "asked",
        "model",
        "tool_call",
        "verdict",
        "tool_call",  # Janus looks up how many copies run, for the person who approves
        "verdict",
        "tool_result",
        "approval_wanted",
        "decision",
        "tool_result",
        "model",
        "answer",
    ]


def test_a_no_go_ends_the_run_and_nothing_is_changed(agents, world, reader, admin):
    run_id, fingerprint = waiting_run(agents, world, reader)
    decide(agents, admin, run_id, fingerprint, go=False, reason="not during the sale")
    decision = world.until("decision")
    assert decision["text"] == "no-go: not during the sale" and decision["data"]["go"] is False
    assert world.kinds()[-1] == "decision", "the run stops there"
    assert world.changes == [] and world.change.posts() == []
    assert len(world.model.posts()) == 1, "the model is not asked again"


def test_only_an_admin_of_the_same_tenant_can_decide_and_only_on_exactly_what_is_waiting(agents, world, keycloak, reader, admin):
    run_id, fingerprint = waiting_run(agents, world, reader)
    assert agents.post(f"/v1/runs/{run_id}/decision", json={"fingerprint": fingerprint, "go": True}).status_code == 401
    assert decide(agents, reader, run_id, fingerprint).json()["error"]["code"] == "admins_only"
    service = keycloak.bearer(azp="aegis-agents") | {"X-Aegis-Tenant": "acme"}
    assert decide(agents, service, run_id, fingerprint).json()["error"]["code"] == "admins_only", "a service is not a person"

    nothing_waiting = [
        decide(agents, keycloak.bearer(groups=["admin"], tenant="globex"), run_id, fingerprint),  # another tenant's admin
        decide(agents, admin, run_id, "0" * 64),  # a different call
        decide(agents, admin, "r-0000000000000000", fingerprint),  # a run that does not exist
    ]
    assert [answer.status_code for answer in nothing_waiting] == [409, 409, 409]
    assert len({answer.text for answer in nothing_waiting}) == 1, "all three look the same from outside"
    assert decide(agents, admin, run_id, "not-a-fingerprint").status_code == 400
    assert world.changes == [] and "decision" not in world.kinds()

    assert decide(agents, admin, run_id, fingerprint).status_code == 200
    world.until("answer")
    assert decide(agents, admin, run_id, fingerprint).status_code == 409, "a decision is taken once"
    assert len(world.changes) == 1


def test_when_nobody_answers_in_time_nothing_is_changed(agents, world, reader):
    world.settings.minutes_to_wait_for_a_person = 0.005
    waiting_run(agents, world, reader)
    assert "nobody answered" in world.until("error")["text"]
    assert world.changes == [] and world.change.posts() == []


def test_a_changed_call_after_the_go_would_be_refused_by_the_tool(agents, world, reader, admin, approval_keys):
    """The token is for one fingerprint. This shows the stand-in really checks it, as aegis-connectors does."""
    from aegis_contracts import ToolCall
    from aegis_guard import approval
    from aegis_guard.policy import fingerprint as fingerprint_of

    approved = ToolCall(id="t-1", tool="kubernetes.restart_deployment", arguments={"namespace": "shop", "name": "checkout"})
    token = approval.sign(approval_keys[0], fingerprint=fingerprint_of(approved), run_id="r-1", tenant="acme", approver="u-admin")
    other = {"call": {"id": "t-1", "tool": "kubernetes.restart_deployment", "arguments": {"namespace": "shop", "name": "cart"}}}
    import httpx2

    refused = httpx2.post(
        f"{world.change.url}/v1/tools/x",
        json=other | {"run_id": "r-1"},
        headers={"X-Aegis-Approval": token, "X-Aegis-Tenant": "acme"},
    )
    assert refused.status_code == 403 and "different fingerprint" in refused.text


def test_an_installation_that_can_change_things_will_not_start_without_the_signing_key(world, tmp_path):
    from aegis_agents.app import create_app

    world.settings.approval_private_key_file = str(tmp_path / "nowhere.pem")
    with pytest.raises(ValueError, match="AEGIS_APPROVAL_PRIVATE_KEY_FILE"):
        create_app(world.settings)


def test_with_no_change_tools_configured_there_is_nothing_to_approve(world, keycloak, reader):
    from aegis_contracts.identity import Door
    from aegis_contracts.testing import AUDIENCE
    from fastapi.testclient import TestClient

    from aegis_agents.app import create_app
    from tests.conftest import RULES

    world.settings.change_tools, world.settings.approval_private_key_file = "", ""
    world.script = [RESTART, says("I cannot restart anything here.")]
    with TestClient(create_app(world.settings, Door(keycloak.issuer, AUDIENCE), RULES), client=("10.0.0.7", 40000)) as agents:
        assert agents.get("/healthz").json()["can_change"] is False
        agents.post("/v1/asks", json={"question": "Restart checkout"}, headers=reader)
        world.until("answer")
    assert "The tool exists" in world.last("verdict")["text"], "with no change copy the tool does not exist, so it is refused"
    assert "approval_wanted" not in world.kinds() and world.change.requests == []


def test_stopping_the_service_lets_a_waiting_run_go_without_changing_anything(world, keycloak, reader):
    import threading
    import time

    from aegis_contracts.identity import Door
    from aegis_contracts.testing import AUDIENCE
    from fastapi.testclient import TestClient

    from aegis_agents.app import create_app
    from tests.conftest import RULES

    world.settings.minutes_to_wait_for_a_person = 10
    with TestClient(create_app(world.settings, Door(keycloak.issuer, AUDIENCE), RULES), client=("10.0.0.7", 40000)) as agents:
        waiting_run(agents, world, reader)
    deadline = time.monotonic() + 3
    while any(thread.name.startswith("run") for thread in threading.enumerate()) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not any(thread.name.startswith("run") for thread in threading.enumerate()), (
        "the run let go at once, not after ten minutes"
    )
    assert world.changes == [] and world.change.posts() == []
