"""Synthetic, in-memory workspace. Never calls OCI."""

import re
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

from .oci_gateway import QuotaConflict
from .service_catalog import service_entry


def now():
    return datetime.now(UTC).isoformat()


class DemoGateway:
    profile_region = home = "us-ashburn-1"
    regions = ["us-ashburn-1", "us-phoenix-1", "eu-frankfurt-1"]
    compartments = [
        {"id": "demo-root", "name": "Tenancy root"},
        {"id": "demo-production", "name": "Production"},
        {"id": "demo-development", "name": "Development"},
    ]
    discovery_error = None

    def __init__(self):
        self.tickets = [
            {
                "id": "demo-sr-1042",
                "number": "DEMO-1042",
                "title": "Increase A1 cores for the application fleet",
                "status": "ACTIVE",
                "description": "Requesting 120 cores to expand the production application fleet.",
                "updated": now(),
                "writable": True,
                "withdrawable": True,
                "etag": "demo-v1",
                "resources": [],
                "comments": [
                    {
                        "text": "We are reviewing capacity in the requested region.",
                        "author": "Oracle Support (demo)",
                    }
                ],
            },
            {
                "id": "demo-sr-1038",
                "number": "DEMO-1038",
                "title": "Additional block volume capacity",
                "status": "CLOSED",
                "description": "Increase approved for the storage migration.",
                "updated": now(),
                "writable": False,
                "resources": [],
                "comments": [],
            },
        ]
        self.policy = {
            "id": "demo-quota",
            "name": "Development compute allowance",
            "description": "Keep development consumption within its allocated budget.",
            "container_name": "Tenancy root",
            "etag": "1",
            "statements": [
                "set compute-core quota standard-a1-core-count to 24 in compartment Development"
            ],
        }

    def discover_services(self, publish, canceled):
        services = [
            ("compute", "Compute"),
            ("block-storage", "Block Storage"),
            ("vcn", "Networking"),
            ("database", "Database"),
            ("object-storage", "Object Storage"),
            ("load-balancer", "Load Balancer"),
            ("functions", "Functions"),
        ]
        publish("services", [service_entry(name, label) for name, label in services])

    def scan(self, publish, canceled, regions=None, selected_services=None):
        definitions = [
            ("compute", "Compute", "standard-a1-core-count", "Ampere A1 cores", 80, 68, "AD"),
            ("compute", "Compute", "standard-e4-core-count", "AMD E4 cores", 200, 72, "AD"),
            ("compute", "Compute", "standard-e5-core-count", "AMD E5 cores", 200, 46, "AD"),
            (
                "compute",
                "Compute",
                "standard-a1-memory-count",
                "Ampere A1 memory (GB)",
                512,
                280,
                "AD",
            ),
            (
                "block-storage",
                "Block Storage",
                "total-storage-gb",
                "Block volume storage (GB)",
                50000,
                19000,
                "AD",
            ),
            ("vcn", "Networking", "vcn-count", "Virtual cloud networks", 10, 9, "REGION"),
            (
                "vcn",
                "Networking",
                "public-ip-count",
                "Reserved public IP addresses",
                50,
                12,
                "REGION",
            ),
            (
                "database",
                "Database",
                "atp-ocpu-count",
                "Autonomous database OCPUs",
                32,
                18,
                "REGION",
            ),
            (
                "object-storage",
                "Object Storage",
                "bucket-count",
                "Object storage buckets",
                100,
                24,
                "REGION",
            ),
            (
                "load-balancer",
                "Load Balancer",
                "lb-count",
                "Flexible load balancers",
                10,
                10,
                "REGION",
            ),
            ("functions", "Functions", "function-count", "Functions", 100, 8, "REGION"),
            ("compute", "Compute", "image-count", "Custom images", 25, None, "REGION"),
        ]
        for region in regions or self.regions:
            if canceled():
                return
            rows = []
            for service, label, name, description, value, used, scope in definitions:
                if selected_services is not None and service not in selected_services:
                    continue
                rows.append(
                    {
                        "id": "|".join([region, service, name]),
                        "name": name,
                        "description": description,
                        "service": service,
                        "service_label": label,
                        "region": region,
                        "scope": scope,
                        "ad": "Demo AD-1" if scope == "AD" else None,
                        "value": value,
                        "used": used,
                        "available": value - used if used is not None else None,
                        "increase": True,
                        "quota_supported": True,
                        "availability_supported": used is not None,
                    }
                )
            publish("rows", rows)
            publish("completed", region)

    def availability(self, row, compartment):
        used = row.get("used")
        quota = None
        if compartment == "demo-development" and row["name"] == "standard-a1-core-count":
            # Deliberately interpret only the single synthetic demo rule, not arbitrary OCI policy.
            pattern = (
                r"set compute-core quota standard-a1-core-count to (\d+) in compartment Development"
            )
            for statement in self.policy["statements"]:
                match = re.fullmatch(pattern, statement)
                if match:
                    quota = int(match.group(1))
        if compartment != "demo-root" and used is not None:
            used //= 3
        return {
            "fractional_usage": used,
            "fractional_availability": max(0, (quota if quota is not None else row["value"]) - used)
            if used is not None
            else None,
            "effective_quota_value": quota,
        }

    def quotas(self):
        return {
            "items": [
                {key: value for key, value in deepcopy(self.policy).items() if key != "statements"}
            ],
            "errors": [],
            "scope": "Tenancy root",
        }

    def quota(self, key):
        if key != self.policy["id"]:
            raise KeyError(key)
        return deepcopy(self.policy)

    def update_quota(self, key, statements, etag):
        self.quota(key)
        if etag != self.policy["etag"]:
            raise QuotaConflict()
        self.policy["statements"] = statements
        self.policy["etag"] = str(int(etag) + 1)
        return deepcopy(self.policy)

    def requests(self):
        return deepcopy(self.tickets)

    def request(self, key):
        return deepcopy(next(t for t in self.tickets if t["id"] == key))

    def metadata(self):
        return [
            {
                "resource_type_key": "demo-compute",
                "name": "Compute",
                "service_category_list": [
                    {
                        "key": "demo-a1",
                        "name": "standard-a1-core-count",
                        "label": "Ampere A1 cores",
                        "issue_type_list": [],
                    }
                ],
            }
        ]

    def increase_questions(self, row):
        return []

    def create_request(self, row, target, justification, answers, operation_id):
        ticket = {
            "id": str(uuid4()),
            "number": f"DEMO-{1043 + len(self.tickets) - 2}",
            "title": f"Increase {row['description']} to {target}",
            "status": "ACTIVE",
            "description": justification,
            "updated": now(),
            "writable": True,
            "resources": [
                {
                    "region": row["region"],
                    "item": {
                        "name": row["name"],
                        "current_limit": row["value"],
                        "requested_limit": target,
                    },
                }
            ],
            "comments": [],
        }
        self.tickets.insert(0, ticket)
        return deepcopy(ticket)

    def withdraw(self, key, etag, operation_id):
        from .oci_gateway import RequestConflict

        ticket = next(t for t in self.tickets if t["id"] == key)
        if not ticket.get("withdrawable") or ticket.get("etag") != etag:
            raise RequestConflict("This request changed or is no longer open.")
        ticket.update(status="CANCELED", withdrawable=False, writable=False, etag="demo-v2")
        return deepcopy(ticket)

    def comment(self, key, message):
        ticket = next(t for t in self.tickets if t["id"] == key)
        if not ticket["writable"]:
            raise PermissionError("Request is read-only")
        ticket["comments"].append({"text": message, "author": "You (demo)"})
        ticket["updated"] = now()
        return deepcopy(ticket)
