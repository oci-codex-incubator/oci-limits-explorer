from types import SimpleNamespace
from unittest.mock import Mock

import oci

from oci_limits.services.oci_gateway import Gateway, all_pages, request_summary


def gateway():
    g = Gateway.__new__(Gateway)
    g.config = {"user": "synthetic-user", "region": "us-ashburn-1"}
    g.tenancy = "synthetic-tenancy"
    g.home = "us-ashburn-1"
    g.regions = ["us-ashburn-1", "us-phoenix-1"]
    g.compartments = [{"id": "synthetic-root", "name": "Root"}]
    return g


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
        "synthetic-root",
    )
    assert result["fractional_usage"] == 1.5
    assert c.get_resource_availability.call_args.kwargs["availability_domain"] == "AD-one"


def test_support_create_and_comment_use_correct_sdk_models():
    g = gateway()
    c = Mock()
    response = oci.response.Response(
        200,
        {},
        oci.cims.models.Incident(
            key="synthetic-ticket",
            is_write_permitted=True,
            ticket=oci.cims.models.Ticket(title="Test increase", lifecycle_state="ACTIVE"),
        ),
        None,
    )
    c.create_incident.return_value = c.get_incident.return_value = (
        c.update_incident.return_value
    ) = response
    g.support = Mock(return_value=c)
    row = {"name": "cpu-count", "value": 20, "region": g.home, "ad": "AD-one"}
    g.create_request(row, 40, "Scale up the test workload", "compute", "cpu", "AD-one")
    payload = c.create_incident.call_args.args[0]
    assert payload.problem_type == "LIMIT"
    item = payload.ticket.resource_list[0].item
    assert item.type == "limit"
    assert item.requested_limit == 40
    assert item.category.category_key == "compute"
    assert item.sub_category.sub_category_key == "cpu"
    assert item.issue_type.issue_type_key == "AD-one"
    assert "AD-one" in payload.ticket.description
    assert c.create_incident.call_args.kwargs["ocid"] == "synthetic-user"
    g.comment("synthetic-ticket", "Additional context")
    update = c.update_incident.call_args.args[1]
    assert update.ticket.resource.item.activity_type == "UPDATE"
    assert update.ticket.resource.item.comments == "Additional context"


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


def test_new_limit_request_collection_pagination_and_details():
    g = gateway()
    m = oci.limits_increase.models
    c = Mock()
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
    assert listing["items"][0]["id"] == "limits-increase:new-one"
    assert listing["items"][0]["status"] == "IN_PROGRESS"
    assert c.list_limits_increase_requests.call_args.kwargs["page"] == "next"
    details = g.request("limits-increase:new-one")
    assert details["resources"][0]["item"]["requested_limit"] == 20
    assert details["comments"][0]["text"] == "Additional information requested"
    assert details["writable"] is False
    legacy.get_incident.assert_not_called()


def test_legacy_support_failure_does_not_hide_new_requests():
    g = gateway()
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
