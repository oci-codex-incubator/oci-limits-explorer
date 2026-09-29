# Runtime and OCI access reference

The [README](../README.md#tenancy-permissions) is the canonical setup and permission guide, including example read-only/catalog and quota-editor policies. This reference maps the implemented API calls to their scopes. Policy examples have not been live-validated with a minimally privileged group.

## Runtime

Python 3.12+, uv, a browser, and an OCI API-key profile for live access. Demo needs no OCI identity. Outbound HTTPS to subscribed-region service endpoints is required; the local HTTP listener binds to 127.0.0.1. There is no database, hosted deployment, or provisioned OCI infrastructure. See [run/README.md](../run/README.md) for environment and launcher behavior.

## Operations and scopes

| Workflow | SDK operation(s) | Scope / access requirement |
| --- | --- | --- |
| Connect | Identity `list_region_subscriptions` | Tenancy; `TENANCY_INSPECT`. |
| Compartment picker | Identity `list_compartments` with subtree and `ACCESSIBLE` | Tenancy subtree; `COMPARTMENT_INSPECT` for discoverable compartments. Denial is reported as partial discovery. |
| Limit catalog | Limits `list_services`, `list_limit_definitions`, `list_limit_values` | Subscribed ready regions; grant `inspect limits` in tenancy. |
| Resource details | Limits `get_resource_availability` | Selected compartment; `read resource-availability`. AD parameter is included for AD-scoped rows. |
| Quota list/details | Quotas `list_quotas`, `get_quota` | Home-region endpoint, tenancy root; `QUOTA_INSPECT` / `QUOTA_READ`. Listing omits statements until detail is opened. |
| Quota edit | Quotas `update_quota` | Tenancy-root policy; `QUOTA_UPDATE`; original ETag supplied. The UI permits updates only through 100 statements. |
| Modern requests | Limits Increase `list_limits_increase_requests`, `get_limits_increase_request` | Tenancy root across subscribed ready regions; details use the request's region. Confirm authorization for these operations with your administrator; a minimal IAM recipe is not yet verified. |
| Modern request create | Limits Increase `list_limits_increase_questions`, `create_limits_increase_request` | Tenancy root; questions and create calls use the selected limit's region. The request item preserves the limit's global, regional, or AD scope. |
| Modern withdrawal | Limits Increase `cancel_limits_increase_request` | Request's region. Separate write authorization; app requires IN_PROGRESS and a matching ETag. Cancels all request items. |
| Legacy requests | CIMS `list_incidents`, `get_incident`, `list_incident_resource_types` | Tenancy root/home region, `LIMIT` problem type, configured API-key user; applicable support registration and user-group visibility. |
| Legacy create/comment | CIMS `create_incident`, `update_incident` | Applicable support create/edit privileges; no successful live create verification claimed. |

CIMS receives user and home-region context and optional `OCI_SUPPORT_DOMAIN_ID`. That variable is process-wide. Support-account registration is not equivalent to IAM access to the separate Limits Increase API. Modern comments, quota create/delete, resource-principal authentication, and hosted access are outside current scope.

## Source references

- [IAM API permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/policyreference/iampolicyreference.htm)
- [Service limits and usage authorization](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/overview.htm)
- [Quota permission reference](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/quotaspolicyreference.htm)
- [Limits Increase listing](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/list-requests.htm) and [withdrawal](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/withdraw-request.htm)
- [Support IncidentClient](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/cims/client/oci.cims.IncidentClient.html)
- [Support account validation](https://docs.oracle.com/en-us/iaas/Content/GSG/support/validate-user.htm)

See [TODO.md](../TODO.md) for restricted-identity validation and future hardening/deployment work. Do not commit credentials, profiles, local environment files, real identifiers, or support content.
