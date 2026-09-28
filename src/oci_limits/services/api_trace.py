"""Trace SDK calls using an allowlist, without HTTP bodies or signing headers."""

import hashlib
import json
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

from .app_logs import event

QUERY_VALUES = {
    "problemType",
    "lifecycleState",
    "sortBy",
    "sortOrder",
    "limit",
    "timeUpdatedGreaterThanOrEqualTo",
    "serviceName",
    "name",
    "scopeType",
    "availabilityDomain",
    "compartmentIdInSubtree",
    "accessLevel",
}


def reference(value):
    return "sha256:" + hashlib.sha256(str(value).encode()).hexdigest()[:12]


def safe_parameters(params):
    result = {}
    for key, value in (params or {}).items():
        if value is None:
            continue
        if key in QUERY_VALUES:
            result[key] = value
        else:
            result[key] = reference(value)
    return result


def instrument(client, profile, region):
    base = client.base_client
    original = base.call_api

    def call(resource_path, method, *args, **kwargs):
        url = urlsplit(base.endpoint)
        query = safe_parameters(kwargs.get("query_params"))
        headers = kwargs.get("header_params") or {}
        operation = kwargs.get("operation_name", "unknown")
        details = {
            "call_id": uuid4().hex[:12],
            "profile": profile,
            "region": region,
            "api": operation,
            "method": method,
            "host": url.netloc,
            "path": url.path.rstrip("/") + resource_path,
            "query": json.dumps(query, default=str, sort_keys=True),
        }
        if kwargs.get("path_params"):
            details["path_parameters"] = json.dumps(safe_parameters(kwargs["path_params"]))
        if client.__class__.__name__ == "IncidentClient":
            details["support_headers"] = json.dumps(
                {
                    "ocid": reference(headers["ocid"]) if headers.get("ocid") else "not sent",
                    "homeregion": headers.get("homeregion", "not sent"),
                    "domainid": reference(headers["domainid"])
                    if headers.get("domainid")
                    else "not sent",
                },
                sort_keys=True,
            )
            if operation == "list_incidents":
                details["filters"] = json.dumps(
                    {
                        k: query.get(k, "not sent")
                        for k in (
                            "problemType",
                            "lifecycleState",
                            "timeUpdatedGreaterThanOrEqualTo",
                            "page",
                        )
                    }
                )
        body = kwargs.get("body")
        if body is not None:
            details["body_model"] = type(body).__name__
            # Only structured routing/quantity fields; never descriptions, comments or policies.
            if operation == "create_incident":
                resources = getattr(getattr(body, "ticket", None), "resource_list", None) or []
                details["body_routing"] = json.dumps(
                    {
                        "problemType": getattr(body, "problem_type", None),
                        "compartmentId": reference(getattr(body, "compartment_id", "")),
                        "resources": [
                            {
                                "region": r.region,
                                "name": getattr(r.item, "name", None),
                                "currentLimit": getattr(r.item, "current_limit", None),
                                "requestedLimit": getattr(r.item, "requested_limit", None),
                                "categoryKey": getattr(
                                    getattr(r.item, "category", None), "category_key", None
                                ),
                                "subCategoryKey": getattr(
                                    getattr(r.item, "sub_category", None), "sub_category_key", None
                                ),
                                "issueTypeKey": getattr(
                                    getattr(r.item, "issue_type", None), "issue_type_key", None
                                ),
                            }
                            for r in resources
                        ],
                    },
                    default=str,
                )
            elif operation == "create_limits_increase_request":
                items = getattr(body, "limits_increase_item_requests", None) or []
                details["body_routing"] = json.dumps(
                    {
                        "compartmentId": reference(getattr(body, "compartment_id", "")),
                        "items": [
                            {
                                "serviceName": item.service_name,
                                "limitName": item.limit_name,
                                "region": item.region,
                                "scope": item.scope,
                                "value": item.value,
                                "questionCount": len(item.questionnaire_response or []),
                            }
                            for item in items
                        ],
                    },
                    default=str,
                )
        started = monotonic()
        event("INFO", "OCI API call started", **details)
        try:
            response = original(resource_path, method, *args, **kwargs)
        except Exception as exc:
            from .oci_gateway import safe_error

            event(
                "WARNING",
                "OCI API call failed: " + safe_error(exc),
                **details,
                seconds=round(monotonic() - started, 3),
                http_status=getattr(exc, "status", None),
                request_id=getattr(exc, "request_id", None),
            )
            raise
        page_items = (
            response.data
            if isinstance(response.data, list)
            else getattr(response.data, "items", None)
        )
        event(
            "INFO",
            "OCI API call succeeded",
            **details,
            seconds=round(monotonic() - started, 3),
            http_status=response.status,
            request_id=response.headers.get("opc-request-id", "not returned"),
            items=len(page_items) if isinstance(page_items, list) else None,
            next_page=bool(response.headers.get("opc-next-page")),
        )
        return response

    base.call_api = call
    return client
