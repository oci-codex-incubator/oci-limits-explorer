"""Normalize OCI CLI collection responses used by the run scripts."""

from __future__ import annotations

import json
import sys
from typing import Any


def collection_items(response: Any) -> list[dict[str, Any]]:
    data = response.get("data", response) if isinstance(response, dict) else response
    if isinstance(data, list):
        values = data
    elif isinstance(data, dict):
        values = next(
            (
                data[key]
                for key in ("items", "repositories", "container-images", "containerImages")
                if isinstance(data.get(key), list)
            ),
            [data] if "id" in data else None,
        )
        if values is None:
            raise ValueError(
                "OCI CLI returned an unrecognized collection shape; "
                f"data keys were: {', '.join(sorted(data)) or '(none)'}"
            )
    else:
        raise ValueError("OCI CLI response did not contain a JSON collection")

    if not isinstance(values, list) or any(not isinstance(item, dict) for item in values):
        raise ValueError("OCI CLI collection items were not JSON objects")
    return values


def repository_state(response: Any, name: str) -> tuple[str, bool]:
    repository = next(
        (
            item
            for item in collection_items(response)
            if item.get("display-name", item.get("displayName")) == name
        ),
        {},
    )
    public = repository.get("is-public", repository.get("isPublic", False))
    return str(repository.get("id", "")), str(public).lower() == "true"


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in {"count", "repository", "instance"}:
        raise SystemExit("usage: oci_cli_json.py count | repository NAME | instance NAME")
    try:
        response = json.load(sys.stdin)
        if sys.argv[1] == "count":
            print(len(collection_items(response)))
        elif sys.argv[1] == "repository":
            if len(sys.argv) != 3:
                raise SystemExit("usage: oci_cli_json.py repository NAME")
            repository_id, is_public = repository_state(response, sys.argv[2])
            print(f"{repository_id}|{str(is_public).lower()}")
        else:
            if len(sys.argv) != 3:
                raise SystemExit("usage: oci_cli_json.py instance NAME")
            instances = [
                item
                for item in collection_items(response)
                if item.get("display-name", item.get("displayName")) == sys.argv[2]
                and item.get("lifecycle-state", item.get("lifecycleState")) != "DELETED"
            ]
            if len(instances) > 1:
                raise ValueError("Multiple non-deleted Container Instances share the configured name.")
            print(instances[0]["id"] if instances else "")
    except (json.JSONDecodeError, ValueError) as error:
        raise SystemExit(f"Could not read OCI CLI JSON response: {error}") from error
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
