from threading import Event
from time import monotonic, sleep
from uuid import uuid4

import oci
import pytest
from fastapi.testclient import TestClient

from oci_limits.app import Connect, Workspace, create_app, flatten_metadata
from oci_limits.services.demo import DemoGateway


@pytest.fixture
def client():
    with TestClient(create_app()) as c:
        c.get("/")
        csrf = c.get("/api/session").json()["csrf"]
        c.headers["X-CSRF-Token"] = csrf
        result = c.post("/api/connect", json={"profile": "Demo", "mode": "demo"})
        c.headers["X-Context"] = result.json()["context"]
        deadline = monotonic() + 3
        while monotonic() < deadline:
            if c.get("/api/state").json()["status"] == "ready":
                break
            sleep(0.01)
        else:
            pytest.fail("Demo scan did not complete")
        yield c


def test_session_origin_and_csrf_boundary(client):
    with TestClient(create_app()) as untrusted:
        assert untrusted.get("/api/state").status_code == 401
        assert untrusted.get("/", headers={"host": "evil.example"}).status_code == 400
    assert client.get("/api/state", headers={"Origin": "https://evil.example"}).status_code == 403
    assert (
        client.post(
            "/api/connect", json={"profile": "Demo", "mode": "demo"}, headers={"X-CSRF-Token": ""}
        ).status_code
        == 403
    )
    assert client.get("/api/state", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_demo_isolated_and_unknown_usage_preserved(client):
    rows = client.get("/api/state").json()["rows"]
    assert len(rows) == 12
    unknown = next(r for r in rows if not r["availability_supported"])
    assert client.get(
        "/api/availability", params={"row_id": unknown["id"], "compartment": "demo-root"}
    ).json() == {"unsupported": True}
    a1 = rows[0]
    availability = client.get(
        "/api/availability", params={"row_id": a1["id"], "compartment": "demo-development"}
    ).json()
    assert availability["effective_quota_value"] == 24
    assert availability["fractional_usage"] == 22


def test_request_create_comment_and_deduplication(client):
    row = client.get("/api/state").json()["rows"][0]
    payload = {
        "row_id": row["id"],
        "target": 120,
        "justification": "Need additional fleet capacity",
        "operation_id": str(uuid4()),
    }
    first = client.post("/api/requests", json=payload)
    assert first.status_code == 200, first.text
    second = client.post("/api/requests", json=payload)
    assert first.json()["id"] == second.json()["id"]
    assert len(client.get("/api/requests").json()) == 3
    key = first.json()["id"]
    comment = {"message": "<script>untrusted text</script>", "operation_id": str(uuid4())}
    result = client.post("/api/request/comment", params={"key": key}, json=comment)
    assert result.status_code == 200
    client.post("/api/request/comment", params={"key": key}, json=comment)
    detail = client.get("/api/request", params={"key": key}).json()
    assert len(detail["comments"]) == 1
    assert detail["comments"][0]["text"] == comment["message"]
    assert (
        client.post(
            "/api/request/comment",
            params={"key": "demo-sr-1038"},
            json={"message": "Hello", "operation_id": str(uuid4())},
        ).status_code
        == 403
    )


def test_increase_validation_and_stale_context(client):
    row = client.get("/api/state").json()["rows"][0]
    payload = {
        "row_id": row["id"],
        "target": row["value"],
        "justification": "Requested increase",
        "operation_id": str(uuid4()),
    }
    assert client.post("/api/requests", json=payload).status_code == 422
    payload["target"] = 120
    assert (
        client.post("/api/requests", json=payload, headers={"X-Context": "old"}).status_code == 409
    )


def test_quota_conflict_preserves_existing_document(client):
    policy = client.get("/api/quota", params={"key": "demo-quota"}).json()
    body = {
        "statements": [
            "set compute-core quota standard-a1-core-count to 30 in compartment Development"
        ],
        "etag": policy["etag"],
    }
    first = client.put("/api/quota", params={"key": "demo-quota"}, json=body)
    assert first.status_code == 200
    body["statements"] = ["zero compute-core quotas /*/ in compartment Development"]
    assert client.put("/api/quota", params={"key": "demo-quota"}, json=body).status_code >= 400
    current = client.get("/api/quota", params={"key": "demo-quota"}).json()
    assert "to 30" in current["statements"][0]


def test_quota_update_rejects_policies_larger_than_editor_limit(client):
    policy = client.get("/api/quota", params={"key": "demo-quota"}).json()
    response = client.put(
        "/api/quota",
        params={"key": "demo-quota"},
        json={"statements": ["statement"] * 101, "etag": policy["etag"]},
    )
    assert response.status_code == 422


def test_quota_create_and_deduplication(client):
    payload = {
        "compartment_id": "demo-root",
        "name": "Production A1 allowance",
        "description": "Limit A1 cores for the production compartment.",
        "statements": [
            "set compute-core quota standard-a1-core-count to 48 in compartment Production"
        ],
        "operation_id": str(uuid4()),
    }
    created = client.post("/api/quotas", json=payload)
    assert created.status_code == 200, created.text
    replay = client.post("/api/quotas", json=payload)
    assert replay.json()["id"] == created.json()["id"]
    assert created.json()["statements"] == payload["statements"]
    assert any(
        item["id"] == created.json()["id"] for item in client.get("/api/quotas").json()["items"]
    )


def test_quota_create_selects_compartment_and_delete_removes_policy(client):
    payload = {
        "compartment_id": "demo-production",
        "name": "Production cap",
        "description": "Demo policy in Production.",
        "statements": [
            "set compute-core quota standard-a1-core-count to 20 in compartment Production"
        ],
        "operation_id": str(uuid4()),
    }
    created = client.post("/api/quotas", json=payload)
    assert created.status_code == 200
    assert created.json()["container_name"] == "Production"
    assert created.json()["compartment_id"] == "demo-production"
    assert created.json()["id"] not in {
        policy["id"] for policy in client.get("/api/quotas?scope=root").json()["items"]
    }
    assert any(
        policy["id"] == created.json()["id"]
        for policy in client.get("/api/quotas?scope=all").json()["items"]
    )

    deleted = client.request(
        "DELETE",
        "/api/quota",
        params={"key": created.json()["id"]},
        json={"etag": created.json()["etag"], "operation_id": str(uuid4())},
    )
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert all(
        policy["id"] != created.json()["id"]
        for policy in client.get("/api/quotas?scope=all").json()["items"]
    )


def test_quota_permission_denial_is_clear_and_logged(client, monkeypatch):
    def delete_quota(self, key, etag):
        raise oci.exceptions.ServiceError(
            403, "NotAuthorized", {"opc-request-id": "request-id"}, "denied"
        )

    monkeypatch.setattr(DemoGateway, "delete_quota", delete_quota)
    response = client.request(
        "DELETE",
        "/api/quota",
        params={"key": "demo-quota"},
        json={"etag": "1", "operation_id": str(uuid4())},
    )

    assert response.status_code == 403
    assert "QUOTA_DELETE" in response.json()["detail"]
    entries = client.get("/api/logs").json()["entries"]
    assert any("QUOTA_DELETE" in entry["message"] for entry in entries)


def test_uncertain_quota_delete_is_not_replayed(client, monkeypatch):
    calls = []

    def delete_quota(self, key, etag):
        calls.append(key)
        raise TimeoutError("uncertain delete")

    monkeypatch.setattr(DemoGateway, "delete_quota", delete_quota)
    body = {"etag": "1", "operation_id": str(uuid4())}
    first = client.request("DELETE", "/api/quota?key=demo-quota", json=body)
    retry = client.request("DELETE", "/api/quota?key=demo-quota", json=body)

    assert first.status_code == 502
    assert retry.status_code == 409
    assert calls == ["demo-quota"]


def test_uncertain_write_not_replayed(client, monkeypatch):
    calls = []

    def fail(*args):
        calls.append(1)
        raise TimeoutError("sensitive exception content")

    monkeypatch.setattr(DemoGateway, "create_request", fail)
    row = client.get("/api/state").json()["rows"][0]
    payload = {
        "row_id": row["id"],
        "target": 120,
        "justification": "Requested increase",
        "operation_id": str(uuid4()),
    }
    first = client.post("/api/requests", json=payload)
    assert first.status_code == 502
    assert "sensitive exception content" not in first.text
    assert client.post("/api/requests", json=payload).status_code == 409
    assert len(calls) == 1


def test_profile_switch_discards_late_scan_results(monkeypatch):
    started, release = Event(), Event()

    class SlowDemo(DemoGateway):
        def scan(self, publish, canceled, regions=None, selected_services=None):
            started.set()
            release.wait(2)
            publish("rows", [{"id": "old-result"}])

    import oci_limits.app as app_module

    monkeypatch.setattr(app_module, "DemoGateway", SlowDemo)
    ws = Workspace()
    ws.connect(Connect(profile="first", mode="demo"))
    assert started.wait(1)
    monkeypatch.setattr(app_module, "DemoGateway", DemoGateway)
    ws.connect(Connect(profile="second", mode="demo"))
    release.set()
    deadline = monotonic() + 2
    while monotonic() < deadline and ws.data["status"] != "ready":
        sleep(0.01)
    assert all(r["id"] != "old-result" for r in ws.data["rows"])
    assert ws.data["profile"] == "second"


def test_support_metadata_keeps_ambiguous_choices():
    result = flatten_metadata(
        [
            {
                "resource_type_key": "compute",
                "name": "Compute",
                "service_category_list": [
                    {
                        "key": "a1",
                        "name": "a1-count",
                        "limit_id": "a1-count",
                        "issue_type_list": [
                            {"issue_type_key": "ad-one", "label": "AD 1"},
                            {"issue_type_key": "ad-two", "label": "AD 2"},
                        ],
                    }
                ],
            }
        ]
    )
    assert len(result) == 2
    assert {v["issue"] for v in result.values()} == {"ad-one", "ad-two"}


def support_payload():
    return {
        "title": "Synthetic connectivity issue",
        "description": "<script>synthetic text, never executable</script>",
        "service": "Compute",
        "category": "Instance connectivity",
        "region": "us-ashburn-1",
        "severity": "MEDIUM",
        "operation_id": str(uuid4()),
    }


def test_support_demo_create_comment_and_isolation(client, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Demo support must never construct an OCI support client")

    monkeypatch.setattr(oci.cims, "IncidentClient", forbidden)
    listing = client.get("/api/support/tickets").json()
    assert len(listing["items"]) == 3
    assert "Compute" in listing["catalog"]
    assert len(client.get("/api/requests").json()) == 2
    body = support_payload()
    first = client.post("/api/support/tickets", json=body)
    assert first.status_code == 200, first.text
    assert first.json() == client.post("/api/support/tickets", json=body).json()
    assert len(client.get("/api/support/tickets").json()["items"]) == 4
    key = first.json()["id"]
    assert first.json()["description"] == body["description"]
    comment = {"message": "<img src=x onerror=alert(1)>", "operation_id": str(uuid4())}
    result = client.post("/api/support/ticket/comment", params={"key": key}, json=comment)
    assert result.status_code == 200
    assert (
        client.post("/api/support/ticket/comment", params={"key": key}, json=comment).json()
        == result.json()
    )
    detail = client.get("/api/support/ticket", params={"key": key}).json()
    assert len(detail["comments"]) == 1
    assert detail["comments"][0]["text"] == comment["message"]
    logs = client.get("/api/logs").text
    assert body["description"] not in logs
    assert comment["message"] not in logs
    reconnect = client.post("/api/connect", json={"profile": "Demo", "mode": "demo"}).json()
    client.headers["X-Context"] = reconnect["context"]
    deadline = monotonic() + 3
    while monotonic() < deadline:
        if client.get("/api/state").json()["status"] == "ready":
            break
        sleep(0.01)
    assert len(client.get("/api/support/tickets").json()["items"]) == 3
    assert client.get("/api/support/ticket", params={"key": key}).status_code == 404


@pytest.mark.parametrize(
    "field,value",
    [
        ("title", "   "),
        ("description", " "),
        ("severity", "INVALID"),
        ("service", "Unknown"),
        ("category", "Unknown"),
        ("region", "Unknown"),
    ],
)
def test_support_validation(client, field, value):
    body = support_payload() | {field: value}
    assert client.post("/api/support/tickets", json=body).status_code == 422


def test_support_boundaries_and_readonly(client):
    comment = {"message": "Synthetic follow-up", "operation_id": str(uuid4())}
    for key in ["demo-tech-2002", "demo-tech-2003"]:
        assert (
            client.post(
                "/api/support/ticket/comment", params={"key": key}, json=comment
            ).status_code
            == 403
        )
    for method, path, body in [
        ("get", "/api/support/ticket?key=unknown", None),
        ("post", "/api/support/ticket/comment?key=unknown", comment),
    ]:
        assert client.request(method, path, json=body).status_code == 404
    assert (
        client.post(
            "/api/support/ticket/comment?key=demo-tech-2001", json=comment | {"message": " "}
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/support/tickets", json=support_payload(), headers={"X-CSRF-Token": ""}
        ).status_code
        == 403
    )
    assert client.get("/api/support/tickets", headers={"X-Context": "stale"}).status_code == 409
    assert (
        client.post(
            "/api/support/tickets", json=support_payload(), headers={"X-Context": "stale"}
        ).status_code
        == 409
    )


def test_support_resource_principal_rejected(client, monkeypatch):
    fake = DemoGateway()
    fake.signer = object()
    monkeypatch.setattr("oci_limits.app.Gateway", lambda profile: fake)
    result = client.post("/api/connect", json={"profile": "synthetic", "mode": "live"})
    client.headers["X-Context"] = result.json()["context"]
    deadline = monotonic() + 3
    while monotonic() < deadline:
        if client.get("/api/state").json()["status"] == "ready":
            break
        sleep(0.01)
    for method, path, body in [
        ("get", "/api/support/tickets", None),
        ("get", "/api/support/ticket?key=demo-tech-2001", None),
        ("post", "/api/support/tickets", support_payload()),
        (
            "post",
            "/api/support/ticket/comment?key=demo-tech-2001",
            {"message": "Synthetic", "operation_id": str(uuid4())},
        ),
    ]:
        assert client.request(method, path, json=body).status_code == 403


def test_support_uncertain_create_not_retried(client, monkeypatch):
    calls = []

    def uncertain(self, fields):
        calls.append(fields)
        raise RuntimeError("Synthetic uncertain failure")

    monkeypatch.setattr(DemoGateway, "create_support_ticket", uncertain)
    body = support_payload()
    assert client.post("/api/support/tickets", json=body).status_code == 502
    assert client.post("/api/support/tickets", json=body).status_code == 409
    assert len(calls) == 1


def test_support_selected_profile_live_routing(client, monkeypatch):
    selected = []

    class FakeLiveGateway(DemoGateway):
        def __init__(self, profile):
            super().__init__()
            selected.append(profile)

        def support_options(self):
            return {"valid": True, "groups": [{"id": "test-group", "name": "Test group"}]}

    monkeypatch.setattr("oci_limits.app.Gateway", FakeLiveGateway)
    result = client.post("/api/connect", json={"profile": "selected-test-profile", "mode": "live"})
    client.headers["X-Context"] = result.json()["context"]
    deadline = monotonic() + 3
    while monotonic() < deadline:
        if client.get("/api/state").json()["status"] == "ready":
            break
        sleep(0.01)
    assert selected == ["selected-test-profile"]
    assert client.get("/api/support/tickets").json()["catalog"] == {}
    assert client.get("/api/support/options").json()["groups"][0]["id"] == "test-group"
    payload = {
        "title": "Synthetic live test",
        "description": "Only mocked support",
        "severity": "HIGH",
        "user_group_id": "test-group",
        "operation_id": str(uuid4()),
    }
    created = client.post("/api/support/tickets", json=payload)
    assert created.status_code == 200, created.text
    key = created.json()["id"]
    assert client.post("/api/support/tickets", json=payload).json()["id"] == key
    assert client.get("/api/support/ticket", params={"key": key}).status_code == 200
    assert (
        client.post(
            "/api/support/ticket/comment",
            params={"key": key},
            json={"message": "Mocked follow-up", "operation_id": str(uuid4())},
        ).status_code
        == 200
    )
