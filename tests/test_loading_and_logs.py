from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import oci
import pytest
from fastapi.testclient import TestClient

from oci_limits.app import Connect, Workspace, create_app
from oci_limits.services.app_logs import LogBuffer, buffer, event, sanitize, set_level
from oci_limits.services.demo import DemoGateway
from oci_limits.services.oci_gateway import Gateway, safe_error


def wait_state(ws, target):
    deadline = monotonic() + 3
    while monotonic() < deadline:
        if ws.data["status"] == target:
            return
        sleep(0.01)
    pytest.fail(f"Workspace remained {ws.data['status']}; expected {target}")


@pytest.fixture
def client():
    set_level("INFO")
    buffer.clear()
    with TestClient(create_app()) as c:
        c.get("/")
        c.headers["X-CSRF-Token"] = c.get("/api/session").json()["csrf"]
        response = c.post(
            "/api/connect", json={"mode": "demo", "profile": "Demo", "auto_load": False}
        )
        c.headers["X-Context"] = response.json()["context"]
        deadline = monotonic() + 2
        while monotonic() < deadline and c.get("/api/state").json()["status"] != "choosing":
            sleep(0.01)
        yield c
    set_level("INFO")


def test_discovery_does_not_fetch_limits_until_selected(client):
    state = client.get("/api/state").json()
    assert state["status"] == "choosing"
    assert state["rows"] == []
    assert len(state["services"]) == 7
    assert client.get("/api/requests").status_code == 200
    client.post("/api/scan", json={"selected_services": ["vcn"]})
    deadline = monotonic() + 2
    while monotonic() < deadline:
        state = client.get("/api/state").json()
        if state["status"] == "ready":
            break
    assert len(state["rows"]) == 2
    assert {r["service"] for r in state["rows"]} == {"vcn"}
    assert state["selected_services"] == ["vcn"]


def test_empty_selection_is_not_all_services(client):
    client.post("/api/scan", json={"selected_services": []})
    state = client.get("/api/state").json()
    assert state["rows"] == []
    assert state["selected_services"] == []


def test_gateway_never_fetches_excluded_service_data():
    g = Gateway.__new__(Gateway)
    g.regions = [g.home] = ["us-ashburn-1"]
    g.tenancy = "synthetic-tenancy"
    g.catalog_by_region = {
        g.home: [
            SimpleNamespace(name="compute", description="Compute"),
            SimpleNamespace(name="vcn", description="Networking"),
        ]
    }
    c = Mock()
    c.list_limit_definitions.return_value = oci.response.Response(200, {}, [], None)
    c.list_limit_values.return_value = oci.response.Response(200, {}, [], None)
    g.client = Mock(return_value=c)
    g.scan(lambda *a: None, lambda: False, selected_services=["vcn"])
    c.list_services.assert_not_called()
    assert c.list_limit_definitions.call_count == 1
    assert c.list_limit_definitions.call_args.kwargs["service_name"] == "vcn"
    assert c.list_limit_values.call_args.args[1] == "vcn"


def test_rescan_and_cancel_discard_late_rows_without_resetting_requests(monkeypatch):
    started, release, finished = Event(), Event(), Event()

    class SlowDemo(DemoGateway):
        def scan(self, publish, canceled, regions=None, selected_services=None):
            started.set()
            release.wait(2)
            publish("rows", [{"id": "stale"}])
            finished.set()

    import oci_limits.app as app_module

    monkeypatch.setattr(app_module, "DemoGateway", SlowDemo)
    ws = Workspace()
    ws.connect(Connect(mode="demo", profile="Demo", auto_load=False))
    wait_state(ws, "choosing")
    ws.operations["keep"] = {"result": 1}
    ws.start_scan(["compute"], ws.generation)
    assert started.wait(1)
    ws.cancel_scan()
    release.set()
    assert finished.wait(1)
    assert ws.data["status"] == "canceled"
    assert ws.data["rows"] == []
    assert "keep" in ws.operations


def test_logs_newest_first_live_cursor_and_clear_epoch(client):
    client.delete("/api/logs")
    event("INFO", "first event")
    event("WARNING", "second event")
    snap = client.get("/api/logs").json()
    assert [e["message"] for e in snap["entries"]] == ["second event", "first event"]
    event("INFO", "third event")
    new = client.get("/api/logs", params={"after": snap["cursor"], "epoch": snap["epoch"]}).json()
    assert [e["message"] for e in new["entries"]] == ["third event"]
    client.delete("/api/logs")
    cleared = client.get(
        "/api/logs", params={"after": snap["cursor"], "epoch": snap["epoch"]}
    ).json()
    assert cleared["reset"] is True
    assert cleared["entries"] == []
    event("INFO", "after clear")
    assert client.get("/api/logs").json()["entries"][0]["message"] == "after clear"


def test_log_level_is_global_and_filters_new_events(client):
    assert client.put("/api/logs/settings", json={"level": "WARNING"}).status_code == 200
    client.delete("/api/logs")
    event("DEBUG", "hidden debug")
    event("INFO", "hidden info")
    event("WARNING", "visible warning")
    snap = client.get("/api/logs").json()
    assert snap["level"] == "WARNING"
    assert [e["message"] for e in snap["entries"]] == ["visible warning"]
    assert client.put("/api/logs/settings", json={"level": "WIRE"}).status_code == 422
    assert client.delete("/api/logs", headers={"X-CSRF-Token": ""}).status_code == 403


def test_log_capacity_and_redaction():
    import logging

    store = LogBuffer(capacity=2)
    for i in range(3):
        store.emit(logging.LogRecord("test", 20, "", 0, str(i), (), None))
    assert [e["message"] for e in store.snapshot()["entries"]] == ["2", "1"]
    text = sanitize(
        "ocid1.user.oc1..synthetic person@example.com /Users/person/.oci/key.pem Authorization: Bearer secret"
    )
    assert "synthetic" not in text and "person@example.com" not in text and "secret" not in text


def test_oci_400_preserves_actionable_message_without_credentials():
    exc = oci.exceptions.ServiceError(
        400,
        "InvalidParameter",
        {"opc-request-id": "synthetic-request"},
        "Missing domainId for ocid1.user.oc1..synthetic",
    )
    text = safe_error(exc)
    assert "Missing domainId" in text
    assert "synthetic-request" in text
    assert "ocid1.user" not in text


def test_definitive_400_can_be_corrected_and_retried(client, monkeypatch):
    client.post("/api/scan", json={"selected_services": ["compute"]})
    deadline = monotonic() + 2
    while monotonic() < deadline:
        rows = client.get("/api/state").json()["rows"]
        if rows:
            break
    original = DemoGateway.create_request
    calls = []

    def reject_once(self, *args):
        calls.append(1)
        if len(calls) == 1:
            raise oci.exceptions.ServiceError(
                400, "InvalidParameter", {}, "Missing resource selection"
            )
        return original(self, *args)

    monkeypatch.setattr(DemoGateway, "create_request", reject_once)
    payload = {
        "row_id": rows[0]["id"],
        "target": 120,
        "justification": "Test workload increase",
        "operation_id": str(uuid4()),
    }
    assert client.post("/api/requests", json=payload).status_code == 400
    assert client.post("/api/requests", json=payload).status_code == 200
    assert any(
        "Missing resource selection" in e["message"]
        for e in client.get("/api/logs").json()["entries"]
    )


def test_upstream_echo_of_submission_body_is_redacted(client, monkeypatch):
    def reject(self, key, message):
        raise oci.exceptions.ServiceError(
            400, "InvalidParameter", {}, f"Invalid comments: {message}"
        )

    reject.__name__ = "comment"
    monkeypatch.setattr(DemoGateway, "comment", reject)
    response = client.post(
        "/api/request/comment?key=demo",
        json={"message": "Private workload details", "operation_id": str(uuid4())},
    )
    assert response.status_code == 400
    assert "Private workload" not in response.text
    assert "Private workload" not in client.get("/api/logs").text
    assert "REDACTED BODY" in response.text


def test_selection_replaces_all_rows_and_refresh_loads_full_selection(client):
    def scan(selection, scan_all_regions=False):
        result = client.post(
            "/api/scan", json={"selected_services": selection, "scan_all_regions": scan_all_regions}
        ).json()
        deadline = monotonic() + 2
        while monotonic() < deadline:
            state = client.get("/api/state").json()
            if state["status"] == "ready":
                assert state["scan_id"] == result["scan_id"]
                return state
            sleep(0.01)
        pytest.fail("scan did not finish")

    before = scan(None)
    assert len(before["rows"]) == 12
    assert before["scan_all_regions"] is False
    selected = scan(["vcn"])
    assert len(selected["rows"]) == 2
    assert {r["service"] for r in selected["rows"]} == {"vcn"}
    refreshed = scan(selected["selected_services"])
    assert len(refreshed["rows"]) == 2
    assert {r["id"] for r in refreshed["rows"]} == {r["id"] for r in selected["rows"]}
    all_regions = scan(["vcn"], scan_all_regions=True)
    assert len(all_regions["rows"]) == 6
    assert all_regions["scan_all_regions"] is True
    assert scan([])["rows"] == []


def test_demo_withdrawal_csrf_context_and_repeat_protection(client, monkeypatch):
    call = Mock(wraps=DemoGateway.withdraw)

    def withdraw(self, *args):
        return call(self, *args)

    monkeypatch.setattr(DemoGateway, "withdraw", withdraw)
    payload = {"etag": "demo-v1", "operation_id": str(uuid4())}
    path = "/api/request/withdraw?key=demo-sr-1042"
    assert client.post(path, json=payload, headers={"X-CSRF-Token": ""}).status_code == 403
    assert client.post(path, json=payload, headers={"X-Context": "stale"}).status_code == 409
    result = client.post(path, json=payload)
    assert result.status_code == 200
    assert result.json()["status"] == "CANCELED"
    assert client.post(path, json=payload).json() == result.json()
    assert call.call_count == 1
    assert client.get("/api/request?key=demo-sr-1042").json()["withdrawable"] is False
