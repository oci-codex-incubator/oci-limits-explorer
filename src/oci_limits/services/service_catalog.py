"""Display-only grouping. Selection always uses exact service API names."""

GROUPS = [
    (
        "Compute & containers",
        ("compute", "container", "kubernetes", "oke", "functions", "autoscaling"),
    ),
    (
        "Networking",
        (
            "vcn",
            "network",
            "load-balancer",
            "loadbalancer",
            "dns",
            "fastconnect",
            "api-gateway",
            "apigateway",
            "waf",
        ),
    ),
    ("Storage", ("storage", "file-system", "filesystem", "backup", "recovery")),
    (
        "Databases",
        ("database", "mysql", "nosql", "postgres", "redis", "db", "autonomous", "exadata"),
    ),
    (
        "AI & analytics",
        (
            "generative",
            "ai-",
            "analy",
            "data-",
            "dataflow",
            "datawarehouse",
            "vision",
            "speech",
            "language",
            "big-data",
        ),
    ),
    (
        "Security & identity",
        (
            "identity",
            "vault",
            "kms",
            "security",
            "bastion",
            "cloud-guard",
            "certificate",
            "key-management",
        ),
    ),
    (
        "Operations & developer tools",
        (
            "logging",
            "monitor",
            "notification",
            "events",
            "devops",
            "resource-manager",
            "management",
            "stream",
            "queue",
            "apm",
            "ons",
        ),
    ),
    (
        "Applications & integration",
        (
            "integration",
            "fusion",
            "saas",
            "visual-builder",
            "process",
            "digital-assistant",
            "email",
            "content",
        ),
    ),
]
COMMON_GROUPS = {"Compute & containers", "Networking", "Storage", "Databases"}


def service_entry(name, description=None):
    text = name.lower()
    group = next(
        (label for label, patterns in GROUPS if any(p in text for p in patterns)), "Other services"
    )
    return {
        "id": name,
        "name": description or name,
        "group": group,
        "common": group in COMMON_GROUPS,
    }
