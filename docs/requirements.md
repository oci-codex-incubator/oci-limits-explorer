# Runtime and OCI access reference

The [README](../README.md) covers setup and features; this reference maps implemented API calls to their scopes and access requirements. Policy examples have not been live-validated with a minimally privileged group.

## Runtime

Python 3.12+, uv, and a browser are needed locally. Local live access uses an OCI API-key profile. Container deployment uses the OCI CLI, an existing compartment, subnet, NSG, and availability domain. Private OCIR pulls use a Service Gateway. Public GHCR pulls use DNS and outbound HTTPS through a NAT Gateway, with `crane` for registry preflight. Docker is used by the publisher. The NSG needs ingress TCP 8000 from the separately managed private Load Balancer. See [run/README.md](../run/README.md) for configuration and commands.

## Operations and scopes

| Workflow | SDK operation(s) | Scope / access requirement |
| --- | --- | --- |
| Connect | Identity `list_region_subscriptions` | Tenancy; `TENANCY_INSPECT`. |
| Compartment picker | Identity `list_compartments` with subtree and `ACCESSIBLE` | Tenancy subtree; `COMPARTMENT_INSPECT` for discoverable compartments. Denial is reported as partial discovery. |
| Limit catalog | Limits `list_services`, `list_limit_definitions`, `list_limit_values` | Subscribed ready regions; grant `inspect limits` in tenancy. |
| Resource details | Limits `get_resource_availability` | Selected compartment; `read resource-availability`. AD parameter is included for AD-scoped rows. |
| Quota list/details | Quotas `list_quotas`, `get_quota` | Home-region endpoint. The default list queries the tenancy root; settings can query every accessible compartment. Requires `QUOTA_INSPECT` / `QUOTA_READ`; inaccessible compartments are reported as partial results. Listing omits statements until detail is opened. |
| Quota create/edit/delete | Quotas `create_quota`, `update_quota`, `delete_quota` | Policies can be stored in a selected compartment and are managed through the home region. Requires `QUOTA_CREATE` / `QUOTA_UPDATE` / `QUOTA_DELETE`; edits and deletes send the original ETag. The UI permits updates only through 100 statements. |
| Modern requests | Limits Increase `list_limits_increase_requests`, `get_limits_increase_request` | Tenancy root across subscribed ready regions; details use the request's region. Confirm authorization for these operations with your administrator; a minimal IAM recipe is not yet verified. |
| Modern request create | Limits Increase `list_limits_increase_questions`, `create_limits_increase_request` | Tenancy root; questions and create calls use the selected limit's region. The request item preserves the limit's global, regional, or AD scope. |
| Modern withdrawal | Limits Increase `cancel_limits_increase_request` | Request's region. Separate write authorization; app requires IN_PROGRESS and a matching ETag. Cancels all request items. |
| Legacy requests | CIMS `list_incidents`, `get_incident`, `list_incident_resource_types` | Tenancy root/home region, `LIMIT` problem type, configured API-key user; applicable support registration and user-group visibility. |
| Legacy create/comment | CIMS `create_incident`, `update_incident` | Applicable support create/edit privileges; no successful live create verification claimed. |
| Technical support list/details | CIMS `list_incidents`, `get_incident` | Tenancy root/home region, `TECH` problem type, configured API-key user and support registration; separate from CIMS LIMIT incidents. |
| Technical support options/create/comment | CIMS `validate_user`, `create_incident`, `update_incident` | Options return authorized support user groups. Create sends title, description, severity, and an optional group. Comments require an active ticket and explicit Oracle write permission; updates send the returned ETag when available. Writes disable automatic SDK retries. |

CIMS receives user and home-region context and optional identity-domain context from the selected profile's `domain_id`, falling back to process-wide `OCI_SUPPORT_DOMAIN_ID`. Technical support requires a local API-key user profile; Resource Principal access is rejected. Live creation does not send structured service/category/region fields: include affected service and region in the description. Demo mode offers synthetic service/category/region choices. Support-account registration is not equivalent to IAM access to the separate Limits Increase API.

## Resource Principal and deployment permissions

Create a dynamic group whose matching rule selects only the intended Container Instance, for example by its resource OCID or by `resource.type='computecontainerinstance'` and a narrowly scoped compartment. Grant that dynamic group only the read operations the app needs: inspect limits in the tenancy, inspect/read compartments and tenancy metadata, read quota policies where required, and read/list modern limit-increase requests in subscribed regions. CIMS incidents remain available only with a local API-key user profile because the integration requires that user identity; Resource Principal mode does not show CIMS incidents. The app exposes quota updates and real increase-request creation and withdrawal; grant those write permissions only when operators are expected to use those controls. Validate exact service permissions with an administrator before granting them.

In OCI, create a dynamic group with a rule such as `ALL {resource.type='computecontainerinstance', resource.compartment.id='<container-instance-compartment-ocid>'}`. Add policies scoped to only that group and the resources it must read. Starting statements are `Allow dynamic-group <dynamic-group-name> to inspect limits in tenancy` and `Allow dynamic-group <dynamic-group-name> to read repos in compartment <registry-compartment-name>`. The latter lets the Container Instance pull its private image without injecting a registry password. Add quota, identity, modern request, and optional write statements only as needed by the app controls you plan to use. See Oracle's [Container Instances IAM policy reference](https://docs.oracle.com/en-us/iaas/Content/container-instances/permissions/policy-reference.htm), [service limits permissions](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/overview.htm), and [Python SDK Resource Principal signer reference](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/signing.html).

The deployment operator uses local OCI CLI API-key authentication, selected by `OCI_CLI_PROFILE` if needed, and needs permission to manage Container Instances and use the existing subnet and NSG. The OCIR publisher also needs permission to manage the OCIR repository. Public GHCR deployment needs no repository IAM grant. Docker uses the publisher's local credential storage for registry push. The running app uses Resource Principal for OCI APIs. `OCI_REDEPLOY=true` explicitly deletes and recreates the named instance after checking its current private IP and subnet. OCI releases that IP during replacement.

## Source references

- [IAM API permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/policyreference/iampolicyreference.htm)
- [Service limits and usage authorization](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/overview.htm)
- [Quota permission reference](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/quotaspolicyreference.htm)
- [Limits Increase listing](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/list-requests.htm) and [withdrawal](https://docs.oracle.com/en-us/iaas/Content/General/service-limits/withdraw-request.htm)
- [Support IncidentClient](https://docs.oracle.com/en-us/iaas/tools/python/latest/api/cims/client/oci.cims.IncidentClient.html)
- [Support account validation](https://docs.oracle.com/en-us/iaas/Content/GSG/support/validate-user.htm)

See [TODO.md](../TODO.md) for restricted-identity validation and future hardening/deployment work. Do not commit credentials, profiles, local environment files, real identifiers, or support content.
