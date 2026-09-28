import json
from unittest.mock import Mock

import oci
import pytest

from oci_limits.services.api_trace import instrument
from oci_limits.services.app_logs import buffer, set_level
from oci_limits.services.oci_gateway import all_pages


def client(call):
    c = oci.cims.IncidentClient(
        {"region": "us-ashburn-1"},
        signer=Mock(spec=oci.auth.signers.SecurityTokenSigner),
        retry_strategy=oci.retry.NoneRetryStrategy(),
    )
    c.base_client.call_api = call
    return instrument(c, "Test profile", "us-ashburn-1")


def test_actual_sdk_list_call_logs_parameters_and_each_page():
    set_level("INFO")
    buffer.clear()
    call = Mock(
        side_effect=[
            oci.response.Response(
                200, {"opc-request-id": "request-one", "opc-next-page": "private-page"}, [1], None
            ),
            oci.response.Response(200, {"opc-request-id": "request-two"}, [], None),
        ]
    )
    c = client(call)
    assert all_pages(
        c.list_incidents,
        "synthetic-tenancy",
        problem_type="LIMIT",
        ocid="synthetic-user",
        homeregion="us-ashburn-1",
    ) == [1]
    entries = buffer.snapshot()["entries"]
    assert len(entries) == 4
    first = entries[-1]["fields"]
    assert first["api"] == "list_incidents"
    assert first["method"] == "GET"
    assert first["path"] == "/20181231/v2/incidents"
    assert json.loads(first["query"])["problemType"] == "LIMIT"
    assert json.loads(first["support_headers"])["domainid"] == "not sent"
    assert json.loads(first["filters"])["lifecycleState"] == "not sent"
    assert entries[0]["fields"]["items"] == "0"
    assert entries[0]["fields"]["request_id"] == "request-two"
    assert entries[0]["fields"]["call_id"] == entries[1]["fields"]["call_id"]
    serialized = json.dumps(entries)
    assert "synthetic-user" not in serialized
    assert "synthetic-tenancy" not in serialized
    assert "private-page" not in serialized
    assert call.call_args.kwargs["query_params"]["page"] == "private-page"


def test_api_failure_logs_code_request_id_and_raises_original():
    buffer.clear()
    error = oci.exceptions.ServiceError(
        403,
        "SUPPORT_ACCOUNT_NOT_FOUND",
        {"opc-request-id": "test-request"},
        "Support account does not exist",
    )
    c = client(Mock(side_effect=error))
    with pytest.raises(oci.exceptions.ServiceError) as result:
        c.list_incidents("synthetic-tenancy", ocid="synthetic-user")
    assert result.value is error
    entry = buffer.snapshot()["entries"][0]
    assert entry["level"] == "WARNING"
    assert "SUPPORT_ACCOUNT_NOT_FOUND" in entry["message"]
    assert entry["fields"]["request_id"] == "test-request"


def test_create_trace_omits_private_body_and_credentials():
    buffer.clear()
    call = Mock(return_value=oci.response.Response(200, {}, None, None))
    c = client(call)
    m = oci.cims.models
    body = m.CreateIncident(
        compartment_id="synthetic-tenancy",
        problem_type="LIMIT",
        ticket=m.CreateTicketDetails(
            title="Private title",
            description="Private business details",
            resource_list=[
                m.CreateResourceDetails(
                    region="us-ashburn-1",
                    item=m.CreateLimitItemDetails(
                        name="cpu-count", current_limit=10, requested_limit=20
                    ),
                )
            ],
        ),
    )
    c.create_incident(body, ocid="synthetic-user", bearertoken="private-credential")
    entries = buffer.snapshot()["entries"]
    serialized = json.dumps(entries)
    for value in [
        "Private title",
        "Private business details",
        "private-credential",
        "synthetic-tenancy",
    ]:
        assert value not in serialized
    routing = json.loads(entries[-1]["fields"]["body_routing"])
    assert routing["resources"][0]["requestedLimit"] == 20
    assert call.call_args.kwargs["body"] is body
