"""OCI boundary. Credentials stay here and never enter API responses."""

import configparser
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from time import monotonic

import oci

from .api_trace import instrument
from .app_logs import event, sanitize
from .service_catalog import service_entry


def profiles():
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(os.path.expanduser(os.getenv("OCI_CONFIG_FILE", "~/.oci/config")))
    return (["DEFAULT"] if parser.defaults() else []) + parser.sections()


SCAN_WORKERS = 8


class RequestConflict(Exception):
    """Request state no longer permits the requested action."""


class QuotaConflict(Exception):
    """A policy changed after the user opened it."""


def read_retry():
    return oci.retry.RetryStrategyBuilder(
        max_attempts_check=True,
        max_attempts=3,
        total_elapsed_time_check=True,
        total_elapsed_time_seconds=15,
        retry_max_wait_between_calls_seconds=4,
    ).get_retry_strategy()


def all_pages(fn, *args, **kwargs):
    kwargs.setdefault("retry_strategy", read_retry())
    # Paginate explicitly: the SDK convenience helper adds its own default retries.
    results = []
    seen = set()
    while True:
        response = fn(*args, **kwargs)
        page_items = response.data if isinstance(response.data, list) else response.data.items
        results.extend(page_items)
        token = response.headers.get("opc-next-page")
        if not token:
            return results
        if token in seen:
            raise RuntimeError("OCI repeated a pagination token")
        seen.add(token)
        kwargs["page"] = token


def safe_error(exc):
    if isinstance(exc, RequestConflict):
        return str(exc)
    if isinstance(exc, QuotaConflict):
        return "The policy changed since you opened it. Preserve your draft, reopen, and reconcile."
    if isinstance(exc, oci.exceptions.ServiceError):
        if exc.status == 412:
            return "The resource changed since you opened it. Refresh its details and review the change again."
        if exc.status == 429:
            return "OCI is throttling requests. Wait briefly and refresh the affected view."
        return (
            f"OCI {exc.status} ({exc.code}): {sanitize(exc.message)}. "
            f"Request ID: {exc.request_id or 'unavailable'}"
        )
    if isinstance(
        exc,
        (
            ValueError,
            oci.exceptions.ConfigFileNotFound,
            oci.exceptions.InvalidConfig,
            oci.exceptions.ProfileNotFound,
        ),
    ):
        return (
            "Profile configuration is invalid or unsupported. Check the local OCI config and key."
        )
    return f"{type(exc).__name__}: the operation could not complete. Check connectivity and configuration."


def request_summary(data):
    ticket = data.get("ticket") or {}
    resources = ticket.get("resource_list") or []
    return {
        "id": data.get("key"),
        "number": ticket.get("ticket_number") or data.get("key"),
        "title": ticket.get("title") or "Limit increase",
        "status": ticket.get("lifecycle_state") or "UNKNOWN",
        "description": ticket.get("description") or "",
        "updated": ticket.get("time_updated"),
        "writable": data.get("is_write_permitted"),
        "resources": [r for r in resources if (r.get("item") or {}).get("type") != "activity"],
        "comments": [
            {
                "text": r["item"].get("comments", ""),
                "author": r["item"].get("activity_author") or "Support activity",
            }
            for r in resources
            if (r.get("item") or {}).get("type") == "activity"
            and (r.get("item") or {}).get("comments")
        ],
        "problem_type": data.get("problem_type") or "LIMIT",
    }


def increase_summary(data, region=None):
    items = data.get("limits_increase_item_requests") or []
    return {
        "id": "limits-increase:" + (region + ":" if region else "") + data["id"],
        "request_region": region,
        "number": None,
        "ocid": data["id"],
        "withdrawable": data.get("lifecycle_state") == "IN_PROGRESS",
        "title": data.get("display_name") or "Limit increase",
        "status": data.get("lifecycle_state") or "UNKNOWN",
        "description": data.get("justification") or "",
        "updated": data.get("time_updated") or data.get("time_created"),
        "source": "Limits Increase API",
        "writable": False,
        "readonly_reason": "Comments for Limits Increase API requests currently need the OCI Console. This app supports viewing their details and activity.",
        "resources": [
            {
                "region": i.get("region"),
                "ocid": i.get("id"),
                "item": {
                    "name": i.get("limit_name"),
                    "current_limit": i.get("current_value"),
                    "requested_limit": i.get("value"),
                    "type": "limit",
                },
            }
            for i in items
        ],
        "comments": [
            {
                "text": c.get("message", ""),
                "author": c.get("sender_type") or "Support",
                "time": c.get("time_created"),
            }
            for c in data.get("customer_comments") or []
        ],
        "problem_type": "LIMIT",
    }


class Gateway:
    def __init__(self, profile):
        if profile not in profiles():
            raise ValueError("Unknown profile")
        self.profile = profile
        self.catalog_by_region = {}
        self.config = oci.config.from_file(
            os.path.expanduser(os.getenv("OCI_CONFIG_FILE", "~/.oci/config")), profile
        )
        if self.config.get("security_token_file"):
            raise ValueError("Only API-key profiles are supported")
        oci.config.validate_config(self.config)
        self.tenancy = self.config["tenancy"]
        self.profile_region = self.config["region"]
        identity = self.client(oci.identity.IdentityClient)
        regions = identity.list_region_subscriptions(self.tenancy).data
        self.regions = [r.region_name for r in regions if r.status == "READY"]
        self.home = next(r.region_name for r in regions if r.is_home_region)
        self.compartments = [{"id": self.tenancy, "name": "Tenancy root"}]
        self.discovery_error = None
        try:
            self.compartments += [
                {"id": c.id, "name": c.name}
                for c in all_pages(
                    identity.list_compartments,
                    self.tenancy,
                    compartment_id_in_subtree=True,
                    access_level="ACCESSIBLE",
                )
                if c.lifecycle_state == "ACTIVE"
            ]
        except Exception as exc:
            self.discovery_error = safe_error(exc)

    def client(self, cls, region=None):
        config = dict(self.config, region=region or self.config["region"])
        return instrument(
            cls(config, timeout=(5, 30), retry_strategy=oci.retry.NoneRetryStrategy()),
            getattr(self, "profile", "unknown"),
            config["region"],
        )

    def discover_services(self, publish, canceled):
        def regional(region):
            if canceled():
                return
            client = self.client(oci.limits.LimitsClient, region)
            services = all_pages(client.list_services, self.tenancy)
            self.catalog_by_region[region] = services
            publish("services", [service_entry(s.name, s.description) for s in services])
            event(
                "INFO",
                "Service catalog discovered",
                profile=self.profile,
                region=region,
                services=len(services),
            )

        with ThreadPoolExecutor(max_workers=SCAN_WORKERS) as pool:
            futures = {pool.submit(regional, region): region for region in self.regions}
            for future in as_completed(futures):
                try:
                    future.result()
                except Exception as exc:
                    message = f"{futures[future]} catalog: {safe_error(exc)}"
                    publish("errors", [message])
                    event("WARNING", message, profile=self.profile, operation="discover_services")

    def scan(self, publish, canceled, regions=None, selected_services=None):
        def load_service(region, service):
            if canceled():
                return
            client = self.client(oci.limits.LimitsClient, region)

            started = monotonic()
            event(
                "INFO",
                "Loading service limits",
                profile=getattr(self, "profile", None),
                region=region,
                service=service.name,
            )
            try:
                definitions = {
                    d.name: d
                    for d in all_pages(
                        client.list_limit_definitions, self.tenancy, service_name=service.name
                    )
                }
                values = all_pages(client.list_limit_values, self.tenancy, service.name)
                rows = []
                for value in values:
                    d = definitions.get(value.name)
                    if value.scope_type == "GLOBAL" and region != self.home:
                        continue
                    rows.append(
                        {
                            "id": "|".join(
                                [
                                    region,
                                    service.name,
                                    value.name,
                                    value.availability_domain or "",
                                ]
                            ),
                            "name": value.name,
                            "description": getattr(d, "description", None) or value.name,
                            "service": service.name,
                            "service_label": service.description,
                            "region": region,
                            "scope": value.scope_type,
                            "ad": value.availability_domain,
                            "value": value.value,
                            "increase": getattr(d, "is_eligible_for_limit_increase", False),
                            "availability_supported": getattr(
                                d, "is_resource_availability_supported", False
                            ),
                            "quota_supported": getattr(d, "are_quotas_supported", False),
                        }
                    )
                publish("rows", rows)
                event(
                    "INFO",
                    "Service limits loaded",
                    region=region,
                    service=service.name,
                    count=len(rows),
                    seconds=round(monotonic() - started, 2),
                    profile=getattr(self, "profile", None),
                )
            except Exception as exc:
                message = f"{region} / {service.name}: {safe_error(exc)}"
                publish("errors", [message])
                event(
                    "WARNING",
                    message,
                    operation="load_limits",
                    region=region,
                    service=service.name,
                    profile=getattr(self, "profile", None),
                )

        jobs = []
        chosen = None if selected_services is None else set(selected_services)
        for region in regions or self.regions:
            if canceled():
                return
            try:
                cached = getattr(self, "catalog_by_region", {}).get(region)
                services = (
                    cached
                    if cached is not None
                    else all_pages(
                        self.client(oci.limits.LimitsClient, region).list_services, self.tenancy
                    )
                )
                selected = [s for s in services if chosen is None or s.name in chosen]
                jobs.extend((region, service) for service in selected)
                if not selected:
                    publish("completed", region)
            except Exception as exc:
                publish("errors", [f"{region}: {safe_error(exc)}"])
                event("WARNING", safe_error(exc), region=region, operation="scan_catalog")
        remaining = Counter(region for region, _ in jobs)
        event(
            "INFO",
            "Scan worker pool started",
            workers=SCAN_WORKERS,
            jobs=len(jobs),
            profile=getattr(self, "profile", None),
        )
        with ThreadPoolExecutor(max_workers=SCAN_WORKERS) as pool:
            futures = {pool.submit(load_service, r, service): r for r, service in jobs}
            for future in as_completed(futures):
                region = futures[future]
                try:
                    future.result()
                except Exception as exc:
                    publish("errors", [f"{region}: {safe_error(exc)}"])
                remaining[region] -= 1
                if not remaining[region] and not canceled():
                    publish("completed", region)

    def availability(self, row, compartment):
        if compartment not in {c["id"] for c in self.compartments}:
            raise ValueError("Unknown compartment")
        kwargs = {"availability_domain": row["ad"]} if row["scope"] == "AD" else {}
        return oci.util.to_dict(
            self.client(oci.limits.LimitsClient, row["region"])
            .get_resource_availability(row["service"], row["name"], compartment, **kwargs)
            .data
        )

    def quotas(self):
        client = self.client(oci.limits.QuotasClient, self.home)
        compartment = next(
            (compartment for compartment in self.compartments if compartment["id"] == self.tenancy),
            self.compartments[0],
        )
        rows = [
            {key: value for key, value in oci.util.to_dict(quota).items() if key != "statements"}
            | {"container_name": compartment["name"]}
            for quota in all_pages(client.list_quotas, self.tenancy)
        ]
        return {"items": rows, "errors": [], "scope": compartment["name"]}

    def quota(self, key):
        response = self.client(oci.limits.QuotasClient, self.home).get_quota(key)
        return oci.util.to_dict(response.data) | {"etag": response.headers.get("etag")}

    def update_quota(self, key, statements, etag):
        client = self.client(oci.limits.QuotasClient, self.home)
        client.update_quota(
            key, oci.limits.models.UpdateQuotaDetails(statements=statements), if_match=etag
        )
        return self.quota(key)

    def support(self):
        return self.client(oci.cims.IncidentClient, self.home)

    def support_args(self):
        args = {"ocid": self.config["user"], "homeregion": self.home}
        if os.getenv("OCI_SUPPORT_DOMAIN_ID"):
            args["domainid"] = os.environ["OCI_SUPPORT_DOMAIN_ID"]
        return args

    def request_listing(self):
        rows, errors = [], []
        sources = [
            (
                f"Limits Increase API ({region})",
                lambda region=region: all_pages(
                    self.client(
                        oci.limits_increase.LimitsIncreaseClient, region
                    ).list_limits_increase_requests,
                    self.tenancy,
                    sort_by="timeCreated",
                    sort_order="DESC",
                ),
                lambda data, region=region: increase_summary(data, region),
                region,
            )
            for region in dict.fromkeys([self.home, *self.regions])
        ] + [
            (
                "CIMS incidents",
                lambda: all_pages(
                    self.support().list_incidents,
                    self.tenancy,
                    problem_type="LIMIT",
                    **self.support_args(),
                ),
                request_summary,
                self.home,
            ),
        ]
        for source, fetch, convert, region in sources:
            try:
                data = fetch()
                for entry in data:
                    item = convert(oci.util.to_dict(entry))
                    item["request_region"] = item.get("request_region") or region
                    item["source"] = (
                        "Limits Increase API"
                        if source.startswith("Limits Increase")
                        else source
                    )
                    rows.append(item)
                event(
                    "INFO",
                    "Request source loaded",
                    source=source,
                    items=len(data),
                    profile=getattr(self, "profile", None),
                    region=region,
                    scope="tenancy root",
                )
            except Exception as exc:
                message = f"{source}: {safe_error(exc)}"
                errors.append(message)
                event("WARNING", message, operation="requests", source=source)
        return {
            "items": rows,
            "errors": errors,
            "all_sources_failed": len(errors) == len(sources),
            "scope": "Tenancy root across subscribed ready regions; CIMS LIMIT incidents in the home region",
        }

    def requests(self):
        return self.request_listing()["items"]

    def request_location(self, key):
        value = key.removeprefix("limits-increase:")
        if ":" not in value:
            return self.home, value  # Compatibility for older home-region links.
        region, request_id = value.split(":", 1)
        if region not in {self.home, *self.regions} or not request_id:
            raise ValueError("Invalid request region or identifier")
        return region, request_id

    def request(self, key):
        if key.startswith("limits-increase:"):
            region, request_id = self.request_location(key)
            response = self.client(
                oci.limits_increase.LimitsIncreaseClient, region
            ).get_limits_increase_request(request_id)
            data = oci.util.to_dict(response.data)
            return increase_summary(data, region) | {
                "detail": data,
                "home_region": self.home,
                "etag": response.headers.get("etag"),
                "withdrawable": data.get("lifecycle_state") == "IN_PROGRESS"
                and bool(response.headers.get("etag")),
            }
        data = self.support().get_incident(
            key, self.tenancy, problemtype="LIMIT", **self.support_args()
        )
        result = request_summary(oci.util.to_dict(data.data))
        result["detail"] = oci.util.to_dict(data.data)
        return result

    def withdraw(self, key, etag, operation_id):
        if not key.startswith("limits-increase:"):
            raise RequestConflict("Withdrawal is supported only for Limits Increase API requests.")
        current = self.request(key)
        if current["status"] != "IN_PROGRESS":
            raise RequestConflict("This request is no longer in progress. Refresh its details.")
        if not etag or current.get("etag") != etag:
            raise RequestConflict("The request changed. Reopen its details before withdrawing.")
        region, request_id = self.request_location(key)
        response = self.client(
            oci.limits_increase.LimitsIncreaseClient, region
        ).cancel_limits_increase_request(
            request_id,
            if_match=etag,
            opc_retry_token=operation_id,
            retry_strategy=oci.retry.NoneRetryStrategy(),
        )
        return (
            increase_summary(oci.util.to_dict(response.data), region)
            if response.data
            else {"id": key, "status": "WITHDRAWING"}
        )

    def metadata(self):
        return oci.util.to_dict(
            all_pages(
                self.support().list_incident_resource_types,
                "LIMIT",
                self.tenancy,
                **self.support_args(),
            )
        )

    def increase_questions(self, row):
        questions = all_pages(
            self.client(
                oci.limits_increase.LimitsIncreaseClient, row["region"]
            ).list_limits_increase_questions,
            self.tenancy,
            service_name=row["service"],
            limit_name=row["name"],
        )
        return [oci.util.to_dict(question) for question in questions]

    def create_request(self, row, target, justification, answers, operation_id):
        questions = {question["id"]: question for question in self.increase_questions(row)}
        answer_map = dict(answers)
        if len(answer_map) != len(answers) or any(key not in questions for key in answer_map):
            raise ValueError(
                "The limit request questions changed. Reopen the request and answer them again."
            )
        missing = [
            q["question_text"]
            for q in questions.values()
            if q.get("is_required") and not answer_map.get(q["id"])
        ]
        if missing:
            raise ValueError("Answer all required OCI limit request questions before submitting.")
        m = oci.limits_increase.models
        item = m.CreateLimitsIncreaseItemRequestDetails(
            service_name=row["service"],
            limit_name=row["name"],
            region=row["region"],
            scope=row.get("ad"),
            value=target,
            questionnaire_response=[
                m.LimitsIncreaseItemQuestionRequest(id=key, question_response=value)
                for key, value in answers
            ]
            or None,
        )
        body = m.CreateLimitsIncreaseRequestDetails(
            display_name=f"Increase {row.get('description') or row['name']} to {target}",
            compartment_id=self.tenancy,
            justification=justification,
            limits_increase_item_requests=[item],
        )
        response = self.client(
            oci.limits_increase.LimitsIncreaseClient, row["region"]
        ).create_limits_increase_request(
            body,
            opc_retry_token=operation_id,
            retry_strategy=oci.retry.NoneRetryStrategy(),
        )
        return increase_summary(oci.util.to_dict(response.data), row["region"])

    def comment(self, key, message):
        current = self.request(key)
        if current["writable"] is False:
            raise PermissionError("Support request is read-only")
        m = oci.cims.models
        body = m.UpdateIncident(
            problem_type="LIMIT",
            ticket=m.UpdateTicketDetails(
                resource=m.UpdateResourceDetails(
                    item=m.UpdateActivityItemDetails(activity_type="UPDATE", comments=message)
                )
            ),
        )
        return request_summary(
            oci.util.to_dict(
                self.support().update_incident(key, body, self.tenancy, **self.support_args()).data
            )
        )
