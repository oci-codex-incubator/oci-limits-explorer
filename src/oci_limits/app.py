"""Local API and UI boundary. One isolated workspace per browser session."""

import os
import secrets
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock, Thread
from time import monotonic
from typing import Literal
from uuid import uuid4

import oci
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .services.app_logs import buffer as log_buffer
from .services.app_logs import context as log_context
from .services.app_logs import event, sensitive_text, set_level
from .services.demo import SUPPORT_CATALOG, DemoGateway
from .services.oci_gateway import (
    Gateway,
    QuotaConflict,
    RequestConflict,
    profiles,
    resource_principal_enabled,
    safe_error,
)

BASE = Path(__file__).parent


class Connect(BaseModel):
    profile: str = Field(default="", max_length=200)
    mode: Literal["demo", "live"] = "live"
    auto_load: bool = True
    selected_services: list[str] | None = Field(default=None, max_length=2000)
    scan_all_regions: bool = False


class ScanSelection(BaseModel):
    selected_services: list[str] | None = Field(default=None, max_length=2000)
    scan_all_regions: bool = False


class LogSettings(BaseModel):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Increase(BaseModel):
    row_id: str
    target: int = Field(gt=0)
    justification: str = Field(min_length=10, max_length=10000)
    mapping_id: str = ""
    operation_id: str = Field(min_length=16, max_length=100)
    answers: list["QuestionAnswer"] = Field(default_factory=list, max_length=100)


class QuestionAnswer(BaseModel):
    id: str = Field(min_length=1, max_length=1000)
    response: str = Field(min_length=1, max_length=10000)


class Comment(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    operation_id: str = Field(min_length=16, max_length=100)


class SupportTicketCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=10000)
    service: str = ""
    category: str = ""
    region: str = ""
    user_group_id: str = Field(default="", max_length=255)
    severity: Literal["LOW", "MEDIUM", "HIGH", "HIGHEST"] = "MEDIUM"
    operation_id: str = Field(min_length=16, max_length=100)


class Withdraw(BaseModel):
    etag: str = Field(min_length=1, max_length=1000)
    operation_id: str = Field(min_length=16, max_length=100)


class QuotaEdit(BaseModel):
    statements: list[str] = Field(min_length=1, max_length=100)
    etag: str = Field(min_length=1)


class QuotaCreate(BaseModel):
    compartment_id: str = Field(min_length=1, max_length=255)
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(min_length=1, max_length=1000)
    statements: list[str] = Field(min_length=1, max_length=100)
    operation_id: str = Field(min_length=16, max_length=100)


class QuotaDelete(BaseModel):
    etag: str = Field(min_length=1, max_length=1000)
    operation_id: str = Field(min_length=16, max_length=100)


class Workspace:
    def __init__(self):
        self.lock = Lock()
        self.write_lock = Lock()
        self.generation = ""
        self.scan_id = None
        self.gateway = None
        self.operations = {}
        self.mappings = {}
        self.discovery_errors = []
        self.data = {
            "status": "disconnected",
            "rows": [],
            "errors": [],
            "completed": [],
            "services": [],
        }

    def connect(self, body):
        generation = str(uuid4())
        with self.lock:
            self.generation = generation
            self.scan_id = None
            self.gateway = None
            self.operations = {}
            self.mappings = {}
            self.discovery_errors = []
            self.data = {
                "context": generation,
                "mode": body.mode,
                "profile": body.profile,
                "status": "connecting",
                "rows": [],
                "errors": [],
                "completed": [],
                "regions": [],
                "compartments": [],
                "services": [],
                "selected_services": body.selected_services,
                "scan_all_regions": body.scan_all_regions,
            }
        event("INFO", "Connecting workspace", profile=body.profile, mode=body.mode)

        def work():
            try:
                gateway = DemoGateway() if body.mode == "demo" else Gateway(body.profile)
                with self.lock:
                    if self.generation != generation:
                        return
                    self.gateway = gateway
                    self.data.update(
                        status="discovering",
                        regions=gateway.regions,
                        compartments=gateway.compartments,
                        default_region=gateway.profile_region,
                        tenancy_name=getattr(gateway, "tenancy_name", None),
                        identity_mode=(
                            "resource_principal" if resource_principal_enabled() else "profile"
                        ),
                    )
                    if gateway.discovery_error:
                        self.data["errors"].append(gateway.discovery_error)

                def publish(kind, value):
                    with self.lock:
                        if self.generation != generation:
                            return
                        if kind == "services":
                            by_id = {s["id"]: s for s in self.data["services"]}
                            by_id.update({s["id"]: s for s in value})
                            self.data["services"] = sorted(
                                by_id.values(), key=lambda s: s["name"].lower()
                            )
                        else:
                            self.data[kind].extend(value)

                gateway.discover_services(publish, lambda: self.generation != generation)
                with self.lock:
                    if self.generation != generation:
                        return
                    self.discovery_errors = list(self.data["errors"])
                    self.data["status"] = "choosing"
                event(
                    "INFO",
                    "Service discovery finished; ready to choose services",
                    profile=body.profile,
                    services=len(self.data["services"]),
                )
                if body.auto_load:
                    self.start_scan(body.selected_services, generation, body.scan_all_regions)
            except Exception as exc:
                with self.lock:
                    if self.generation != generation:
                        return
                    self.data["status"] = "error"
                    self.data["errors"].append(safe_error(exc))
                event("WARNING", safe_error(exc), operation="connect", profile=body.profile)

        Thread(target=work, daemon=True).start()
        return {"context": generation}

    def start_scan(self, selected_services, expected_context, scan_all_regions=False):
        scan_id = str(uuid4())
        with self.lock:
            if expected_context != self.generation or not self.gateway:
                raise HTTPException(409, "Workspace changed; reconnect before scanning.")
            if self.data["status"] in {"connecting", "discovering"}:
                raise HTTPException(409, "Service discovery is still running.")
            gateway = self.gateway
            generation = self.generation
            profile = self.data["profile"]
            known = {s["id"] for s in self.data["services"]}
            # Saved selections may contain services no longer exposed by this profile.
            selected = None if selected_services is None else sorted(set(selected_services) & known)
            selected_regions = gateway.regions if scan_all_regions else [gateway.home]
            self.scan_id = scan_id
            self.data.update(
                status="loading",
                scan_id=scan_id,
                rows=[],
                completed=[],
                errors=list(self.discovery_errors),
                selected_services=selected,
                selected_regions=selected_regions,
                scan_all_regions=scan_all_regions,
            )
        event(
            "INFO",
            "Limit scan started",
            profile=profile,
            selected=len(known) if selected is None else len(selected),
            regions=len(selected_regions),
            ignored=0 if selected is None else len(known - set(selected)),
        )

        def canceled():
            return self.generation != generation or self.scan_id != scan_id

        def publish(kind, value):
            with self.lock:
                if canceled():
                    return
                if kind == "rows":
                    self.data[kind].extend(
                        r for r in value if selected is None or r.get("service") in selected
                    )
                elif kind == "completed":
                    self.data[kind].append(value)
                else:
                    self.data[kind].extend(value)

        def work():
            try:
                gateway.scan(
                    publish,
                    canceled,
                    regions=selected_regions,
                    selected_services=selected,
                )
                with self.lock:
                    if canceled():
                        return
                    self.data["status"] = "partial" if self.data["errors"] else "ready"
                    self.data["updated"] = datetime.now(UTC).isoformat()
                    count = len(self.data["rows"])
                event("INFO", "Limit scan finished", profile=profile, limits=count)
            except Exception as exc:
                with self.lock:
                    if canceled():
                        return
                    self.data["status"] = "partial"
                    self.data["errors"].append(safe_error(exc))
                event("WARNING", safe_error(exc), operation="scan", profile=profile)

        Thread(target=work, daemon=True).start()
        return {
            "context": generation,
            "scan_id": scan_id,
            "selected_services": selected,
            "selected_regions": selected_regions,
            "scan_all_regions": scan_all_regions,
        }

    def cancel_scan(self):
        with self.lock:
            if self.data["status"] == "loading":
                self.scan_id = None
                self.data["status"] = "canceled"
                event(
                    "INFO",
                    "Scan canceled; in-flight calls will finish without publishing results",
                    profile=self.data["profile"],
                )
        return {"status": self.data["status"]}

    def row(self, key):
        with self.lock:
            found = next((r for r in self.data["rows"] if r["id"] == key), None)
        if found is None:
            raise HTTPException(404, "Resource is no longer in this workspace. Refresh the view.")
        return found


def flatten_metadata(data):
    result = {}
    for group in data:
        for category in group.get("service_category_list") or []:
            issues = category.get("issue_type_list") or [None]
            for issue in issues:
                key = str(len(result))
                result[key] = {
                    "id": key,
                    "category": group.get("resource_type_key"),
                    "subcategory": category.get("key"),
                    "issue": issue.get("issue_type_key") if issue else None,
                    "limit_id": category.get("limit_id"),
                    "name": category.get("name"),
                    "label": " / ".join(
                        str(x)
                        for x in [
                            group.get("label") or group.get("name"),
                            category.get("label") or category.get("name"),
                            (issue.get("label") or issue.get("name")) if issue else None,
                        ]
                        if x
                    ),
                }
    return {k: v for k, v in result.items() if v["category"] and v["subcategory"]}


def create_app():
    app = FastAPI(title="OCI Limits Explorer", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=[
            "127.0.0.1",
            "localhost",
            "[::1]",
            "testserver",
            *filter(None, os.getenv("OCI_LIMITS_ALLOWED_HOSTS", "").split(",")),
        ],
    )
    sessions = {}
    session_lock = Lock()

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
            return JSONResponse({"detail": "Cross-origin access is not allowed."}, status_code=403)
        if request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "Cross-site access is not allowed."}, status_code=403)
        sid = request.cookies.get("oci_limits_session")
        if request.url.path.startswith("/api/"):
            with session_lock:
                session = sessions.get(sid)
            if not session:
                return JSONResponse(
                    {"detail": "Open the app to start a local session."}, status_code=401
                )
            if request.method != "GET" and not secrets.compare_digest(
                request.headers.get("x-csrf-token", ""), session["csrf"]
            ):
                return JSONResponse({"detail": "Invalid session token."}, status_code=403)
            request.state.session = session
        session = getattr(request.state, "session", {})
        ws = session.get("workspace")
        token = log_context.set({"profile": ws.data.get("profile")} if ws else {})
        try:
            response = await call_next(request)
        finally:
            log_context.reset(token)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        return response

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        sid = request.cookies.get("oci_limits_session")
        with session_lock:
            if sid not in sessions:
                sid = secrets.token_urlsafe(32)
                sessions[sid] = {"csrf": secrets.token_urlsafe(32), "workspace": Workspace()}
        response = HTMLResponse((BASE / "templates/index.html").read_text())
        response.set_cookie(
            "oci_limits_session",
            sid,
            httponly=True,
            samesite="strict",
            secure=os.getenv("OCI_LIMITS_COOKIE_SECURE", "false").lower() == "true",
        )
        return response

    @app.get("/health")
    def health():
        return {"status": "ok", "version": os.getenv("OCI_LIMITS_BUILD_VERSION", "dev")}

    @app.get("/api/session")
    def session(request: Request):
        try:
            names = [] if resource_principal_enabled() else profiles()
            error = None
        except Exception:
            names, error = [], "Unable to read the OCI config file."
        return {
            "csrf": request.state.session["csrf"],
            "profiles": names,
            "profile_error": error,
            "resource_principal": resource_principal_enabled(),
            "version": os.getenv("OCI_LIMITS_BUILD_VERSION", "dev"),
        }

    def workspace(request, connected=True):
        ws = request.state.session["workspace"]
        if connected and (not ws.gateway or request.headers.get("x-context") != ws.generation):
            raise HTTPException(409, "Connection changed. Refresh and try again.")
        return ws

    def invoke(fn, *args):
        operation = fn.__name__
        started = monotonic()
        bodies = ()
        if operation == "create_request":
            bodies = (args[2], *(answer for _, answer in args[3]))
        elif operation == "comment":
            bodies = (args[1],)
        elif operation == "create_support_ticket":
            bodies = (args[0]["title"], args[0]["description"])
        elif operation == "comment_support_ticket":
            bodies = (args[1],)
        elif operation == "update_quota":
            bodies = tuple(args[1])
        elif operation == "create_quota":
            bodies = (args[0], args[1], *args[2])
        redaction_token = sensitive_text.set(bodies)
        event("INFO", "Operation started", operation=operation)
        try:
            result = fn(*args)
            event(
                "INFO",
                "Operation succeeded",
                operation=operation,
                seconds=round(monotonic() - started, 2),
            )
            return result
        except HTTPException:
            raise
        except (QuotaConflict, RequestConflict) as exc:
            event("WARNING", safe_error(exc), operation=operation)
            raise HTTPException(409, safe_error(exc)) from None
        except oci.exceptions.ServiceError as exc:
            quota_permissions = {
                "quotas": "QUOTA_INSPECT",
                "quota": "QUOTA_READ",
                "create_quota": "QUOTA_CREATE",
                "update_quota": "QUOTA_UPDATE",
                "delete_quota": "QUOTA_DELETE",
            }
            permission = quota_permissions.get(operation) if exc.status == 403 else None
            if permission:
                message = f"Missing OCI IAM permission {permission} for this quota operation."
                event(
                    "WARNING",
                    message,
                    operation=operation,
                    http_status=exc.status,
                    request_id=exc.request_id,
                )
                raise HTTPException(403, message) from None
            event(
                "WARNING",
                safe_error(exc),
                operation=operation,
                seconds=round(monotonic() - started, 2),
            )
            raise HTTPException(
                exc.status if 400 <= exc.status < 500 else 502, safe_error(exc)
            ) from None
        except PermissionError:
            event("WARNING", "Support request is read-only for this account", operation=operation)
            raise HTTPException(
                403, "This support request is read-only for your account."
            ) from None
        except Exception as exc:
            event(
                "WARNING",
                safe_error(exc),
                operation=operation,
                seconds=round(monotonic() - started, 2),
            )
            status = (
                exc.status
                if isinstance(exc, oci.exceptions.ServiceError) and 400 <= exc.status < 500
                else 502
            )
            raise HTTPException(status, safe_error(exc)) from None
        finally:
            sensitive_text.reset(redaction_token)

    @app.get("/api/logs")
    def logs(request: Request, after: int = 0, epoch: int | None = None):
        return log_buffer.snapshot(after=max(0, after), epoch=epoch)

    @app.delete("/api/logs")
    def clear_logs(request: Request):
        return log_buffer.clear()

    @app.put("/api/logs/settings")
    def log_settings(body: LogSettings, request: Request):
        return set_level(body.level)

    @app.post("/api/scan")
    def scan(body: ScanSelection, request: Request):
        ws = workspace(request)
        with ws.write_lock:
            return ws.start_scan(
                body.selected_services, request.headers.get("x-context"), body.scan_all_regions
            )

    @app.post("/api/scan/cancel")
    def cancel_scan(request: Request):
        ws = workspace(request)
        with ws.write_lock:
            workspace(request)
            return ws.cancel_scan()

    @app.post("/api/connect")
    def connect(body: Connect, request: Request):
        ws = workspace(request, False)
        with ws.write_lock:
            return ws.connect(body)

    @app.get("/api/state")
    def state(request: Request):
        ws = workspace(request, False)
        with ws.lock:
            return deepcopy(ws.data)

    @app.get("/api/availability")
    def availability(request: Request, row_id: str, compartment: str):
        ws = workspace(request)
        row = ws.row(row_id)
        if not row.get("availability_supported"):
            return {"unsupported": True}
        return invoke(ws.gateway.availability, row, compartment)

    @app.get("/api/quotas")
    def quotas(request: Request, scope: Literal["root", "all"] = "root"):
        return invoke(workspace(request).gateway.quotas, scope == "all")

    @app.get("/api/quota")
    def quota(request: Request, key: str):
        return invoke(workspace(request).gateway.quota, key)

    @app.post("/api/quotas")
    def create_quota(body: QuotaCreate, request: Request):
        ws = workspace(request)
        with ws.write_lock:
            workspace(request)
            if not body.name.strip() or not body.description.strip():
                raise HTTPException(422, "Enter a policy name and description.")
            if not all(statement.strip() for statement in body.statements):
                raise HTTPException(422, "Quota statements must not be blank.")
            return write_once(
                ws,
                body.operation_id,
                lambda: invoke(
                    ws.gateway.create_quota,
                    body.compartment_id,
                    body.name.strip(),
                    body.description.strip(),
                    [statement.strip() for statement in body.statements],
                ),
            )

    @app.put("/api/quota")
    def update_quota(request: Request, key: str, body: QuotaEdit):
        ws = workspace(request)
        with ws.write_lock:
            workspace(request)
            if not all(s.strip() for s in body.statements):
                raise HTTPException(422, "Statements must not be blank.")
            return invoke(ws.gateway.update_quota, key, body.statements, body.etag)

    @app.delete("/api/quota")
    def delete_quota(request: Request, key: str, body: QuotaDelete):
        ws = workspace(request)
        with ws.write_lock:
            workspace(request)
            return write_once(
                ws,
                "delete-quota:" + body.operation_id,
                lambda: invoke(ws.gateway.delete_quota, key, body.etag),
            )

    @app.get("/api/requests")
    def requests(request: Request, include_diagnostics: bool = False):
        gateway = workspace(request).gateway
        if include_diagnostics:
            if hasattr(gateway, "request_listing"):
                return invoke(gateway.request_listing)
            return {"items": invoke(gateway.requests), "errors": [], "scope": "Demo requests"}
        return invoke(gateway.requests)

    @app.get("/api/request")
    def detail(request: Request, key: str):
        return invoke(workspace(request).gateway.request, key)

    @app.get("/api/request-metadata")
    def metadata(request: Request):
        ws = workspace(request)
        mappings = flatten_metadata(invoke(ws.gateway.metadata))
        with ws.lock:
            workspace(request)
            ws.mappings = mappings
        return list(mappings.values())

    @app.get("/api/request-questions")
    def request_questions(request: Request, row_id: str):
        ws = workspace(request)
        return invoke(ws.gateway.increase_questions, ws.row(row_id))

    def write_once(ws, operation_id, action):
        # An uncertain failure is retained: retrying must not duplicate an external write.
        if operation_id in ws.operations:
            prior = ws.operations[operation_id]
            if "result" in prior:
                return prior["result"]
            raise HTTPException(
                409,
                "This submission was already attempted. Refresh requests to "
                "check its outcome before starting a new submission.",
            )
        ws.operations[operation_id] = {"attempted": True}
        try:
            result = action()
        except HTTPException as exc:
            # An explicit client rejection is definitive, unlike a timeout or server failure.
            if exc.status_code in {400, 401, 403, 404, 412, 422, 429}:
                ws.operations.pop(operation_id, None)
            raise
        ws.operations[operation_id] = {"result": result}
        return result

    def support_workspace(request):
        ws = workspace(request)
        if ws.data.get("mode") != "demo" and getattr(ws.gateway, "signer", None) is not None:
            raise HTTPException(
                403,
                "Technical support requires a local OCI API-key user profile. Resource Principal authentication is not supported.",
            )
        return ws

    @app.get("/api/support/tickets")
    def support_tickets(request: Request):
        ws = support_workspace(request)
        with ws.write_lock:
            support_workspace(request)
            return {
                "items": invoke(ws.gateway.support_listing),
                "catalog": SUPPORT_CATALOG if ws.data.get("mode") == "demo" else {},
            }

    @app.get("/api/support/options")
    def support_options(request: Request):
        ws = support_workspace(request)
        with ws.write_lock:
            support_workspace(request)
            return (
                {"valid": True, "groups": []}
                if ws.data.get("mode") == "demo"
                else invoke(ws.gateway.support_options)
            )

    @app.get("/api/support/ticket")
    def support_ticket(request: Request, key: str):
        ws = support_workspace(request)
        with ws.write_lock:
            support_workspace(request)
            return find_support_ticket(ws, key)

    def find_support_ticket(ws, key):
        try:
            return (
                ws.gateway.support_ticket(key)
                if ws.data.get("mode") == "demo"
                else invoke(ws.gateway.support_ticket, key)
            )
        except KeyError:
            raise HTTPException(404, "Support ticket not found.") from None

    @app.post("/api/support/tickets")
    def create_support_ticket(body: SupportTicketCreate, request: Request):
        ws = support_workspace(request)
        with ws.write_lock:
            support_workspace(request)
            fields = {k: v.strip() for k, v in body.model_dump(exclude={"operation_id"}).items()}
            if not fields["title"] or not fields["description"]:
                raise HTTPException(422, "Enter a title and description.")
            if ws.data.get("mode") == "demo" and (
                fields["category"] not in SUPPORT_CATALOG.get(fields["service"], [])
                or fields["region"] not in ws.gateway.regions
            ):
                raise HTTPException(
                    422,
                    "Enter a title and description and choose a demo service, category, and region.",
                )
            return write_once(
                ws,
                "support-create:" + body.operation_id,
                lambda: invoke(ws.gateway.create_support_ticket, fields),
            )

    @app.post("/api/support/ticket/comment")
    def comment_support_ticket(body: Comment, request: Request, key: str):
        ws = support_workspace(request)
        with ws.write_lock:
            support_workspace(request)
            find_support_ticket(ws, key)
            if not body.message.strip():
                raise HTTPException(422, "Enter a comment.")
            return write_once(
                ws,
                "support-comment:" + body.operation_id,
                lambda: invoke(ws.gateway.comment_support_ticket, key, body.message.strip()),
            )

    @app.post("/api/requests")
    def increase(body: Increase, request: Request):
        ws = workspace(request)
        with ws.write_lock:
            workspace(request)
            row = ws.row(body.row_id)
            if not row.get("increase") or row["value"] is None or body.target <= row["value"]:
                raise HTTPException(
                    422, "Choose an eligible resource and a target above its current limit."
                )
            answers = [(answer.id, answer.response.strip()) for answer in body.answers]
            return write_once(
                ws,
                body.operation_id,
                lambda: invoke(
                    ws.gateway.create_request,
                    row,
                    body.target,
                    body.justification.strip(),
                    answers,
                    body.operation_id,
                ),
            )

    @app.post("/api/request/comment")
    def comment(body: Comment, request: Request, key: str):
        ws = workspace(request)
        with ws.write_lock:
            workspace(request)
            if not body.message.strip():
                raise HTTPException(422, "Enter a comment.")
            return write_once(
                ws, body.operation_id, lambda: invoke(ws.gateway.comment, key, body.message.strip())
            )

    @app.post("/api/request/withdraw")
    def withdraw(body: Withdraw, request: Request, key: str):
        ws = workspace(request)
        with ws.write_lock:
            workspace(request)
            return write_once(
                ws,
                "withdraw:" + body.operation_id,
                lambda: invoke(ws.gateway.withdraw, key, body.etag, body.operation_id),
            )

    app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
    return app


app = create_app()
