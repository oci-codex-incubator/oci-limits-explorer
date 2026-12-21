import json
from types import SimpleNamespace
from unittest.mock import ANY, Mock

import oci
import pytest

from oci_limits.services import oci_gateway
from oci_limits.services.oci_gateway import (
    Gateway,
    all_pages,
    increase_summary,
    oci_config_file,
    profiles,
    request_summary,
)


def gateway():
    g = Gateway.__new__(Gateway)
    g.config = {"user": "synthetic-user", "region": "us-ashburn-1"}
    g.tenancy = "synthetic-tenancy"
    g.profile = "Synthetic profile"
    g.home = "us-ashburn-1"
    g.regions = ["us-ashburn-1", "us-phoenix-1"]
    g.compartments = [
        {"id": "synthetic-tenancy", "name": "Tenancy root"},
        {"id": "synthetic-child", "name": "Child"},
    ]
    return g


def test_blank_oci_config_path_uses_home_config(monkeypatch, tmp_path):
    home = tmp_path / "home"
    config_dir = home / ".oci"
    config_dir.mkdir(parents=True)
    (config_dir / "config").write_text("[LOCAL]\nuser=synthetic-user\n")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OCI_CONFIG_FILE", "")

    assert oci_config_file() == str(config_dir / "config")
    assert profiles() == ["LOCAL"]


@pytest.mark.parametrize("profile", ["API_KEY", "DEFAULT", "SESSION", "INHERITED_SESSION"])
def test_api_key_profile_overrides_inherited_session_token(monkeypatch, tmp_path, profile):
    config_file = tmp_path / "config"
    key_file = tmp_path / "synthetic-key"
    key_file.write_text("synthetic placeholder; SDK client is mocked")
    config_file.write_text(
        "[DEFAULT]\nsecurity_token_file=synthetic-token\n"
        "region=us-ashburn-1\ntenancy=synthetic-tenancy\n"
        f"fingerprint=synthetic-fingerprint\nkey_file={key_file}\n"
        "[API_KEY]\nuser=synthetic-user\n"
        "[SESSION]\nuser=synthetic-user\nsecurity_token_file=explicit-token\n"
        "[INHERITED_SESSION]\nregion=us-phoenix-1\n"
    )
    monkeypatch.setenv("OCI_CONFIG_FILE", str(config_file))
    monkeypatch.delenv("OCI_LIMITS_RESOURCE_PRINCIPAL", raising=False)
    validate = Mock()
    monkeypatch.setattr(oci.config, "validate_config", validate)
    identity = Mock()
    identity.list_region_subscriptions.return_value.data = [
        SimpleNamespace(region_name="us-ashburn-1", status="READY", is_home_region=True)
    ]
    identity.get_tenancy.return_value.data.name = "Synthetic tenancy"
    identity.list_compartments.return_value = oci.response.Response(200, {}, [], None)
    client = Mock(return_value=identity)
    monkeypatch.setattr(Gateway, "client", client)

    if profile != "API_KEY":
        with pytest.raises(ValueError, match="Only API-key profiles"):
            Gateway(profile)
        client.assert_not_called()
        return

    result = Gateway(profile)
    assert result.config["user"] == "synthetic-user"
    assert "security_token_file" not in result.config
    validate.assert_called_once_with(result.config)
    assert result.regions == ["us-ashburn-1"]


@pytest.mark.parametrize("resource_principal", [False, True])
def test_client_uses_sdk_default_signer_for_local_profile(monkeypatch, resource_principal):
    g = gateway()
    signer = object() if resource_principal else None
    g.signer = signer
    captured = {}

    class Client:
        def __init__(self, config, **kwargs):
            captured["config"] = config
            captured["kwargs"] = kwargs

    monkeypatch.setattr(oci_gateway, "instrument", lambda client, profile, region: client)

    g.client(Client)

    assert captured["config"]["region"] == g.config["region"]
    assert ("signer" in captured["kwargs"]) is resource_principal
    if resource_principal:
        assert captured["kwargs"]["signer"] is signer


def test_pagination():
    seen = []

    def fetch(**kwargs):
        seen.append(kwargs.get("page"))
        if not kwargs.get("page"):
            return oci.response.Response(200, {"opc-next-page": "page2"}, [1], None)
        return oci.response.Response(200, {}, [2], None)

    assert all_pages(fetch) == [1, 2]
    assert seen == [None, "page2"]


def test_scan_scope_deduplication_and_partial_failure():
    g = gateway()

    def client(cls, region):
        c = Mock()
        c.list_services.return_value = oci.response.Response(
            200,
            {},
            [
                SimpleNamespace(name="compute", description="Compute"),
                SimpleNamespace(name="broken", description="Broken"),
            ],
            None,
        )
        c.list_limit_definitions.return_value = oci.response.Response(
            200,
            {},
            [
                SimpleNamespace(
                    name="global-limit",
                    description="Global allowance",
                    is_eligible_for_limit_increase=True,
                )
            ],
            None,
        )

        def values(tenancy, service, **kwargs):
            if service == "broken":
                raise TimeoutError("Do not expose me")
            return oci.response.Response(
                200,
                {},
                [
                    SimpleNamespace(
                        name="global-limit", scope_type="GLOBAL", availability_domain=None, value=10
                    ),
                    SimpleNamespace(
                        name="ad-limit", scope_type="AD", availability_domain="AD-one", value=20
                    ),
                ],
                None,
            )

        c.list_limit_values.side_effect = values
        return c

    g.client = client
    events = []
    g.scan(lambda kind, value: events.append((kind, value)), lambda: False)
    rows = [r for kind, values in events if kind == "rows" for r in values]
    assert len([r for r in rows if r["scope"] == "GLOBAL"]) == 1
    assert len([r for r in rows if r["scope"] == "AD"]) == 2
    errors = [e for kind, values in events if kind == "errors" for e in values]
    assert len(errors) == 2
    assert not any("Do not expose" in e for e in errors)


def test_availability_ad_parameter_and_fractional_values():
    g = gateway()
    c = Mock()
    c.get_resource_availability.return_value = oci.response.Response(
        200,
        {},
        oci.limits.models.ResourceAvailability(fractional_usage=1.5, fractional_availability=2.5),
        None,
    )
    g.client = Mock(return_value=c)
    result = g.availability(
        {"scope": "AD", "ad": "AD-one", "region": g.home, "service": "compute", "name": "cpu"},
        "synthetic-tenancy",
    )
    assert result["fractional_usage"] == 1.5
    assert c.get_resource_availability.call_args.kwargs["availability_domain"] == "AD-one"


def test_limit_increase_create_uses_modern_sdk_models_and_retry_token():
    g = gateway()
    c = Mock()
    response = oci.response.Response(
        200,
        {},
        oci.limits_increase.models.LimitsIncreaseRequest(id="synthetic-request"),
        None,
    )
    c.create_limits_increase_request.return_value = response
    c.list_limits_increase_questions.return_value = oci.response.Response(200, {}, [], None)
    g.client = Mock(return_value=c)
    row = {
        "service": "compute",
        "name": "cpu-count",
        "value": 20,
        "region": "us-phoenix-1",
        "ad": "AD-one",
    }
    result = g.create_request(row, 40, "Scale up the test workload", [], "unique-operation-token")
    payload = c.create_limits_increase_request.call_args.args[0]
    assert payload.compartment_id == "synthetic-tenancy"
    item = payload.limits_increase_item_requests[0]
    assert item.service_name == "compute"
    assert item.limit_name == "cpu-count"
    assert item.region == "us-phoenix-1"
    assert item.scope == "AD-one"
    assert item.value == 40
    assert (
        c.create_limits_increase_request.call_args.kwargs["opc_retry_token"]
        == "unique-operation-token"
    )
    assert isinstance(
        c.create_limits_increase_request.call_args.kwargs["retry_strategy"],
        oci.retry.NoneRetryStrategy,
    )
    assert [call.args[1] for call in g.client.call_args_list] == ["us-phoenix-1", "us-phoenix-1"]
    assert result == increase_summary(oci.util.to_dict(response.data), row["region"])


def test_limit_increase_create_requires_current_oci_question_answers():
    g = gateway()
    c = Mock()
    c.create_limits_increase_request.return_value = oci.response.Response(
        200, {}, oci.limits_increase.models.LimitsIncreaseRequest(id="synthetic-request"), None
    )
    c.list_limits_increase_questions.return_value = oci.response.Response(
        200,
        {},
        [
            oci.limits_increase.models.LimitsIncreaseQuestionSummary(
                id="question-one",
                service="compute",
                limit_name="cpu-count",
                question_text="Which processor generation?",
                question_type="TEXT",
                is_required=True,
            )
        ],
        None,
    )
    g.client = Mock(return_value=c)
    row = {"service": "compute", "name": "cpu-count", "value": 20, "region": g.home}
    with pytest.raises(ValueError, match="Answer all required"):
        g.create_request(row, 40, "Scale up the test workload", [], "unique-operation-token")
    g.create_request(
        row,
        40,
        "Scale up the test workload",
        [("question-one", "E5")],
        "unique-operation-token",
    )
    answer = (
        c.create_limits_increase_request.call_args.args[0]
        .limits_increase_item_requests[0]
        .questionnaire_response[0]
    )
    assert (answer.id, answer.question_response) == ("question-one", "E5")


def test_support_activities_are_renderable_comments():
    result = request_summary(
        {
            "key": "test",
            "ticket": {
                "resource_list": [
                    {
                        "item": {
                            "type": "activity",
                            "comments": "Please provide the region",
                            "activity_author": "Support",
                        }
                    },
                    {"region": "test-region", "item": {"type": "limit", "name": "cpu-count"}},
                ]
            },
        }
    )
    assert result["comments"][0]["text"] == "Please provide the region"
    assert len(result["resources"]) == 1


def test_quota_update_uses_home_region_and_original_etag():
    g = gateway()
    c = Mock()
    c.get_quota.return_value = oci.response.Response(
        200, {"etag": "new"}, oci.limits.models.Quota(name="Test", statements=["statement"]), None
    )
    g.client = Mock(return_value=c)
    g.update_quota("synthetic-quota", ["statement"], "old")
    assert c.update_quota.call_args.kwargs["if_match"] == "old"
    assert g.client.call_args.args[1] == g.home


def test_quota_create_uses_selected_compartment_and_home_region():
    g = gateway()
    c = Mock()
    c.create_quota.return_value = oci.response.Response(
        201,
        {"etag": "created-etag"},
        oci.limits.models.Quota(id="created-quota", name="A1 allocation", statements=["rule"]),
        None,
    )
    g.client = Mock(return_value=c)
    result = g.create_quota(
        "synthetic-child",
        "A1 allocation",
        "Cap A1 usage",
        ["set compute-core quota x to 4 in compartment Child"],
    )
    details = c.create_quota.call_args.args[0]
    assert details.compartment_id == "synthetic-child"
    assert details.name == "A1 allocation"
    assert details.statements == ["set compute-core quota x to 4 in compartment Child"]
    assert result["etag"] == "created-etag"
    assert g.client.call_args.args[1] == g.home


def test_quota_listing_excludes_policy_statements_until_detail_is_opened():
    g = gateway()
    c = Mock()
    c.list_quotas.return_value = oci.response.Response(
        200,
        {},
        [
            oci.limits.models.Quota(
                id="synthetic-quota", name="Large policy", statements=["rule"] * 2000
            )
        ],
        None,
    )
    g.client = Mock(return_value=c)
    listing = g.quotas()
    assert listing["errors"] == []
    assert listing["items"][0]["name"] == "Large policy"
    assert listing["items"][0]["container_name"] == "Tenancy root"
    assert "statements" not in listing["items"][0]
    c.list_quotas.assert_called_once_with("synthetic-tenancy", retry_strategy=ANY)


def test_quota_listing_all_compartments_collects_results_and_permission_errors():
    g = gateway()
    c = Mock()

    def list_quotas(compartment_id, **kwargs):
        if compartment_id == "synthetic-child":
            raise oci.exceptions.ServiceError(403, "NotAuthorized", {}, "denied")
        return oci.response.Response(
            200,
            {},
            [oci.limits.models.Quota(id="root-policy", name="Root policy", statements=["rule"])],
            None,
        )

    c.list_quotas.side_effect = list_quotas
    g.client = Mock(return_value=c)
    listing = g.quotas(all_compartments=True)

    assert listing["scope"] == "All accessible compartments"
    assert [row["id"] for row in listing["items"]] == ["root-policy"]
    assert listing["items"][0]["container_name"] == "Tenancy root"
    assert "QUOTA_INSPECT" in listing["errors"][0]
    assert c.list_quotas.call_count == 2


def test_quota_delete_uses_home_region_and_etag():
    g = gateway()
    c = Mock()
    g.client = Mock(return_value=c)

    result = g.delete_quota("synthetic-quota", "current-etag")

    c.delete_quota.assert_called_once_with("synthetic-quota", if_match="current-etag")
    assert result == {"deleted": True, "id": "synthetic-quota"}
    assert g.client.call_args.args[1] == g.home


def test_new_limit_request_collection_pagination_and_details():
    g = gateway()
    m = oci.limits_increase.models
    c = Mock()
    g.regions = [g.home]
    c.list_limits_increase_requests.side_effect = [
        oci.response.Response(
            200,
            {"opc-next-page": "next"},
            m.LimitsIncreaseRequestCollection(
                items=[
                    m.LimitsIncreaseRequestSummary(
                        id="new-one",
                        display_name="Capacity expansion",
                        lifecycle_state="IN_PROGRESS",
                    )
                ]
            ),
            None,
        ),
        oci.response.Response(
            200,
            {},
            m.LimitsIncreaseRequestCollection(
                items=[
                    m.LimitsIncreaseRequestSummary(
                        id="new-two",
                        display_name="Completed expansion",
                        lifecycle_state="SUCCEEDED",
                    )
                ]
            ),
            None,
        ),
    ]
    c.get_limits_increase_request.return_value = oci.response.Response(
        200,
        {},
        m.LimitsIncreaseRequest(
            id="new-one",
            display_name="Capacity expansion",
            lifecycle_state="IN_PROGRESS",
            limits_increase_item_requests=[
                m.LimitsIncreaseItemRequest(
                    region="test-region", limit_name="cpu-count", current_value=10, value=20
                )
            ],
            customer_comments=[
                m.LimitsIncreaseRequestComment(
                    message="Additional information requested", sender_type="SUPPORT"
                )
            ],
        ),
        None,
    )
    legacy = Mock()
    legacy.list_incidents.return_value = oci.response.Response(200, {}, [], None)
    g.client = Mock(return_value=c)
    g.support = Mock(return_value=legacy)
    listing = g.request_listing()
    assert len(listing["items"]) == 2
    assert listing["items"][0]["id"] == "limits-increase:us-ashburn-1:new-one"
    assert listing["items"][0]["request_region"] == "us-ashburn-1"
    assert listing["items"][0]["status"] == "IN_PROGRESS"
    assert c.list_limits_increase_requests.call_args.kwargs["page"] == "next"
    details = g.request("limits-increase:new-one")
    assert details["resources"][0]["item"]["requested_limit"] == 20
    assert details["comments"][0]["text"] == "Additional information requested"
    assert details["writable"] is False
    legacy.get_incident.assert_not_called()


def test_legacy_support_failure_does_not_hide_new_requests():
    g = gateway()
    g.regions = [g.home]
    c = Mock()
    c.list_limits_increase_requests.return_value = oci.response.Response(
        200,
        {},
        oci.limits_increase.models.LimitsIncreaseRequestCollection(
            items=[oci.limits_increase.models.LimitsIncreaseRequestSummary(id="new-one")]
        ),
        None,
    )
    legacy = Mock()
    legacy.list_incidents.side_effect = oci.exceptions.ServiceError(
        403, "NotAuthorized", {}, "No access"
    )
    g.client = Mock(return_value=c)
    g.support = Mock(return_value=legacy)
    listing = g.request_listing()
    assert len(listing["items"]) == 1
    assert len(listing["errors"]) == 1
    assert "CIMS incidents" in listing["errors"][0]


def test_withdraw_uses_request_id_etag_and_idempotency_token():
    g = gateway()
    c = Mock()
    m = oci.limits_increase.models
    c.get_limits_increase_request.return_value = oci.response.Response(
        200,
        {"etag": "version-one"},
        m.LimitsIncreaseRequest(id="parent-id", lifecycle_state="IN_PROGRESS"),
        None,
    )
    c.cancel_limits_increase_request.return_value = oci.response.Response(
        200, {}, m.LimitsIncreaseRequest(id="parent-id", lifecycle_state="CANCELED"), None
    )
    g.client = Mock(return_value=c)
    result = g.withdraw("limits-increase:parent-id", "version-one", "unique-operation-token")
    assert result["status"] == "CANCELED"
    args = c.cancel_limits_increase_request.call_args
    assert args.args == ("parent-id",)
    assert args.kwargs["if_match"] == "version-one"
    assert args.kwargs["opc_retry_token"] == "unique-operation-token"
    assert isinstance(args.kwargs["retry_strategy"], oci.retry.NoneRetryStrategy)


def test_withdraw_rejects_stale_closed_and_legacy_requests():
    import pytest

    from oci_limits.services.oci_gateway import RequestConflict

    g = gateway()
    g.request = Mock(return_value={"status": "IN_PROGRESS", "etag": "new"})
    g.client = Mock()
    with pytest.raises(RequestConflict):
        g.withdraw("limits-increase:parent-id", "old", "operation")
    g.request.return_value = {"status": "SUCCEEDED", "etag": "new"}
    with pytest.raises(RequestConflict):
        g.withdraw("limits-increase:parent-id", "new", "operation")
    with pytest.raises(RequestConflict):
        g.withdraw("legacy-id", "new", "operation")
    g.client.assert_not_called()


def test_identifiers_are_exact_and_distinguish_parent_from_item():
    from oci_limits.services.oci_gateway import increase_summary

    data = increase_summary(
        {
            "id": "full-parent-id",
            "display_name": "Human title",
            "limits_increase_item_requests": [{"id": "full-child-id"}],
        }
    )
    assert data["number"] is None
    assert data["ocid"] == "full-parent-id"
    assert data["resources"][0]["ocid"] == "full-child-id"


def test_scan_uses_eight_workers_even_for_one_region():
    from threading import Event, Lock, Thread

    from oci_limits.services.oci_gateway import SCAN_WORKERS

    g = gateway()
    g.regions = [g.home]
    g.catalog_by_region = {
        g.home: [SimpleNamespace(name=f"service-{i}", description="Test") for i in range(12)]
    }
    guard, reached, release = Lock(), Event(), Event()
    active = peak = 0

    def definitions(*args, **kwargs):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(active, peak)
            if active == 8:
                reached.set()
        assert release.wait(3)
        with guard:
            active -= 1
        return oci.response.Response(200, {}, [], None)

    c = Mock()
    c.list_limit_definitions.side_effect = definitions
    c.list_limit_values.return_value = oci.response.Response(200, {}, [], None)
    g.client = Mock(return_value=c)
    events = []
    thread = Thread(target=lambda: g.scan(lambda k, v: events.append((k, v)), lambda: False))
    thread.start()
    try:
        assert reached.wait(2)
        assert peak == SCAN_WORKERS == 8
        assert not any(k == "completed" for k, v in events)
    finally:
        release.set()
        thread.join(3)
    assert not thread.is_alive()
    assert c.list_limit_definitions.call_count == 12
    assert [v for k, v in events if k == "completed"] == [g.home]


def test_nonhome_created_request_keeps_endpoint_for_details_and_withdrawal():
    g = gateway()
    c = Mock()
    m = oci.limits_increase.models
    c.list_limits_increase_questions.return_value = oci.response.Response(200, {}, [], None)
    c.create_limits_increase_request.return_value = oci.response.Response(
        200, {}, m.LimitsIncreaseRequest(id="regional-request"), None
    )
    c.get_limits_increase_request.return_value = oci.response.Response(
        200,
        {"etag": "v1"},
        m.LimitsIncreaseRequest(id="regional-request", lifecycle_state="IN_PROGRESS"),
        None,
    )
    c.cancel_limits_increase_request.return_value = oci.response.Response(202, {}, None, None)
    g.client = Mock(return_value=c)
    row = {"service": "compute", "name": "cpu", "region": "us-phoenix-1"}
    created = g.create_request(row, 40, "Synthetic request", [], "create-token")
    detail = g.request(created["id"])
    g.withdraw(detail["id"], "v1", "withdraw-token")
    assert all(call.args[1] == "us-phoenix-1" for call in g.client.call_args_list)
    c.get_limits_increase_request.assert_called_with("regional-request")
    assert detail["request_region"] == "us-phoenix-1"


def test_regional_listing_preserves_endpoint_and_partial_failures():
    g = gateway()
    home, regional, legacy = Mock(), Mock(), Mock()
    home.list_limits_increase_requests.side_effect = oci.exceptions.ServiceError(
        403, "NotAuthorized", {}, "No access"
    )
    regional.list_limits_increase_requests.return_value = oci.response.Response(
        200,
        {},
        oci.limits_increase.models.LimitsIncreaseRequestCollection(
            items=[oci.limits_increase.models.LimitsIncreaseRequestSummary(id="regional-id")]
        ),
        None,
    )
    legacy.list_incidents.return_value = oci.response.Response(200, {}, [], None)
    g.support = Mock(return_value=legacy)
    g.client = Mock(side_effect=lambda cls, region: home if region == g.home else regional)
    listing = g.request_listing()
    assert [c.args[1] for c in g.client.call_args_list] == g.regions
    assert listing["items"][0]["id"] == "limits-increase:us-phoenix-1:regional-id"
    assert listing["items"][0]["request_region"] == "us-phoenix-1"
    assert listing["items"][0]["source"] == "Limits Increase API"
    assert len(listing["errors"]) == 1
    assert "us-ashburn-1" in listing["errors"][0]
    assert not listing["all_sources_failed"]
    with pytest.raises(ValueError):
        g.request("limits-increase:unknown-region:regional-id")


def technical_incident(**overrides):
    return {
        "key": "synthetic-tech",
        "problem_type": "TECH",
        "is_write_permitted": True,
        "ticket": {
            "title": "Synthetic incident",
            "ticket_number": "TEST-1",
            "description": "Synthetic description",
            "severity": "HIGH",
            "lifecycle_state": "ACTIVE",
            "time_updated": 1793280000000,
            "resource_list": [
                {
                    "region": "us-phoenix-1",
                    "item": {
                        "type": "tech",
                        "name": "Compute",
                        "sub_category": {"name": "Connectivity"},
                    },
                },
                {
                    "item": {
                        "type": "activity",
                        "comments": "Synthetic activity",
                        "activity_author": "Support",
                        "time_created": 1793280000000,
                    }
                },
            ],
        },
        "contact_list": {"private": "not-for-browser"},
        **overrides,
    }


def test_live_support_listing_profile_identity_pagination_and_redaction():
    g = gateway()
    g.config["domain_id"] = "synthetic-domain"
    c = Mock()
    c.list_incidents.side_effect = [
        oci.response.Response(200, {"opc-next-page": "next"}, [technical_incident()], None),
        oci.response.Response(200, {}, [], None),
    ]
    g.support = Mock(return_value=c)
    items = g.support_listing()
    assert items[0]["service"] == "Compute"
    assert items[0]["region"] == "us-phoenix-1"
    assert items[0]["comments"][0]["time"] == 1793280000000
    assert "not-for-browser" not in str(items)
    for call in c.list_incidents.call_args_list:
        assert call.args == (g.tenancy,)
        assert call.kwargs["problem_type"] == "TECH"
        assert call.kwargs["ocid"] == "synthetic-user"
        assert call.kwargs["homeregion"] == g.home
        assert call.kwargs["domainid"] == "synthetic-domain"
    assert c.list_incidents.call_args.kwargs["page"] == "next"


def test_live_support_create_sdk_body_and_comment_no_retry():
    g = gateway()
    c = Mock()
    c.create_incident.return_value = oci.response.Response(200, {}, technical_incident(), None)
    c.get_incident.return_value = oci.response.Response(
        200, {"etag": "test-etag"}, technical_incident(), None
    )
    c.update_incident.return_value = oci.response.Response(200, {}, technical_incident(), None)
    g.support = Mock(return_value=c)
    assert (
        g.create_support_ticket(
            {
                "title": "Test",
                "description": "Mock only",
                "severity": "HIGH",
                "user_group_id": "test-group",
            }
        )["id"]
        == "synthetic-tech"
    )
    body = c.create_incident.call_args.args[0]
    assert isinstance(body, oci.cims.models.CreateIncident)
    assert body.problem_type == "TECH"
    assert body.compartment_id == g.tenancy
    assert body.user_group_id == "test-group"
    assert body.ticket.title == "Test"
    assert body.ticket.description == "Mock only"
    assert body.ticket.severity == "HIGH"
    assert isinstance(
        c.create_incident.call_args.kwargs["retry_strategy"], oci.retry.NoneRetryStrategy
    )
    assert c.create_incident.call_args.kwargs["ocid"] == "synthetic-user"
    g.comment_support_ticket("synthetic-tech", "Mock comment")
    call = c.update_incident.call_args
    assert call.args[1].problem_type == "TECH"
    assert call.args[1].ticket.resource.item.comments == "Mock comment"
    assert call.kwargs["if_match"] == "test-etag"
    assert isinstance(call.kwargs["retry_strategy"], oci.retry.NoneRetryStrategy)
    assert c.get_incident.call_args.kwargs["problemtype"] == "TECH"


def test_live_support_unknown_write_permission_is_readonly():
    g = gateway()
    c = Mock()
    c.get_incident.return_value = oci.response.Response(
        200, {}, technical_incident(is_write_permitted=None), None
    )
    g.support = Mock(return_value=c)
    with pytest.raises(PermissionError):
        g.comment_support_ticket("synthetic-tech", "Mock comment")
    c.update_incident.assert_not_called()


@pytest.mark.parametrize("model", ["Incident", "list[IncidentSummary]"])
@pytest.mark.parametrize(
    ("permission_fields", "writable"),
    [
        ({"writePermitted": True}, True),
        ({"writePermitted": False}, False),
        ({"isWritePermitted": True}, True),
        ({"isWritePermitted": False, "writePermitted": True}, False),
        ({"isWritePermitted": True, "writePermitted": False}, False),
        ({"writePermitted": "true"}, False),
        ({"writePermitted": 1}, False),
        ({}, False),
    ],
)
def test_support_permission_wire_alias_survives_sdk_deserialization(model, permission_fields, writable):
    g = gateway()
    sdk = oci.cims.IncidentClient(
        {"region": g.home}, signer=Mock(spec=oci.auth.signers.SecurityTokenSigner)
    )
    original_mapping = sdk.base_client.type_mappings["Incident"]
    g.client = Mock(return_value=sdk)
    client = g.support()
    payload = {
        "key": "synthetic-ticket",
        "problemType": "TECH",
        "ticket": {"lifecycleState": "ACTIVE", "resourceList": []},
        **permission_fields,
    }
    raw = json.dumps([payload] if model.startswith("list[") else payload).encode()
    parsed = client.base_client.deserialize_response_data(raw, model)
    incident = parsed[0] if isinstance(parsed, list) else parsed
    result = oci_gateway.support_summary(oci.util.to_dict(incident))
    assert result["writable"] is writable
    assert result["service"] == result["category"] == result["region"] == "Unknown"
    assert oci.cims.models.Incident is original_mapping
    assert sdk.base_client.complex_type_mappings["Incident"] is original_mapping


def test_support_closed_ticket_stays_readonly_with_wire_permission():
    data = technical_incident(is_write_permitted=None, write_permitted=True)
    data["ticket"]["lifecycle_state"] = "CLOSED"
    result = oci_gateway.support_summary(data)
    assert result["writable"] is False
    assert result["readonly_reason"] == "This ticket is closed."


def test_support_comments_preserve_formatting_without_active_content():
    data = technical_incident()
    data["ticket"]["resource_list"][1]["item"]["comments"] = (
        '<div onclick="attack()"><p>Update <strong>received</strong></p>'
        '<ul><li>Next step</li></ul><a href="https://example.com/help">Help</a>'
        '<script>attack()</script><img src="https://example.com/tracker">'
        '<iframe src="https://example.com"></iframe>'
        '<a href="javascript:attack()">Unsafe</a>'
        '<a href="/api/support/ticket">Relative</a>'
        '<svg onload="attack()"></svg></div>'
    )
    comment = oci_gateway.support_summary(data)["comments"][0]
    html = comment["html"]
    assert '<p>Update <strong>received</strong></p>' in html
    assert '<ul><li>Next step</li></ul>' in html
    assert 'href="https://example.com/help"' in html
    assert 'rel="noopener noreferrer"' in html
    for unsafe in ("onclick", "attack()", "<script", "<img", "<iframe", "javascript:",
                   'href="/api/', "<svg"):
        assert unsafe not in html
    assert comment["text"] == data["ticket"]["resource_list"][1]["item"]["comments"]


def test_support_comment_plain_text_stays_text():
    assert oci_gateway.support_comment_html("First line\nSecond & final") == (
        "First line\nSecond &amp; final"
    )


def test_live_support_user_groups_are_allowlisted():
    g = gateway()
    c = Mock()
    c.validate_user.return_value = oci.response.Response(
        200,
        {},
        {
            "is_valid_user": True,
            "private": "not-for-browser",
            "write_permitted_user_group_infos": [
                {"user_group_id": "synthetic-group", "user_group_name": "Synthetic group"}
            ],
        },
        None,
    )
    g.support = Mock(return_value=c)
    assert g.support_options() == {
        "valid": True,
        "groups": [{"id": "synthetic-group", "name": "Synthetic group"}],
    }
    assert c.validate_user.call_args.kwargs["ocid"] == "synthetic-user"
