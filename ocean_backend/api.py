import base64
import binascii
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException

from pathlib import Path
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .auth import authenticate, login, logout, register
from . import agent_settings, sharing
from .commands import PROJECT_ACCESS, PROJECT_VISIBLE, accessible_project, accessible_session, authority_ready, submit
from .access import require_path, permits, SESSION_SCOPE_SQL, EDITOR_SESSION_SCOPE_SQL
from psycopg.types.json import Jsonb
from .config import Settings
from .core import Problem, connect, path_parts
from .rpc import Rejected, Uncertain, client, storage_envelope

MAX_FILE = 16 * 1024 * 1024
MAX_BASE64 = 4 * ((MAX_FILE + 2) // 3)
ERROR_MESSAGES = {
    "RegistrationDisabled": "Самостоятельная регистрация отключена",
    "TooManyRegistrationAttempts": "Слишком много попыток регистрации. Повторите позже",
    "UsernameExists": "Этот логин уже занят",
    "InvalidUsername": "Логин: 3–128 символов a-z, цифры и _.@+-, первый символ — буква или цифра",
    "InvalidPassword": "Пароль: минимум 12 символов, максимум 1024 байта UTF-8",
    "Unauthenticated": "Требуется действительная сессия пользователя",
    "NotFound": "Ресурс не найден",
    "RevisionConflict": "Ревизия файла изменилась",
    "DirectoryNotEmpty": "Папка не пуста. Сначала удалите файлы и вложенные папки.",
    "FileOutcomeUnknown": "Предыдущая операция с этой папкой или файлом требует проверки результата. Изменения временно заблокированы.",
    "IdempotencyConflict": "Этот ключ уже использован для другого запроса",
    "OutcomeUnknown": "Результат внешнего вызова требует сверки",
    "OrchestrationUnavailable": "Исполнение операций временно недоступно",
    'InvalidAgentConfig': 'Проверьте синтаксис конфигурации: Codex — TOML, Claude и OpenCode — JSON-объект',
    'AgentSettingsUnavailable': 'Каталог настроек агентов недоступен',
}
Revision = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
PathString = Annotated[str, StringConstraints(max_length=4096)]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[!-~]{1,128}$")]
Limit = Annotated[int, Query(ge=1, le=100)]
MemberRole = Literal["reader", "editor"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Login(Input):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class Registration(Login):
    pass


class RegistrationState(BaseModel):
    enabled: bool


class Token(BaseModel):
    access_token: str
    token_type: str
    expires_in: int


class Account(BaseModel):
    id: UUID
    username: str
    admin: bool


class NewProject(Input):
    name: str = Field(min_length=1, max_length=200)
    quota_policy: str = Field(min_length=1, max_length=64)


class FileWrite(Input):
    content: str = Field(max_length=MAX_BASE64)
    expected_revision: Revision | None


class Directory(Input):
    path: PathString


AgentType = Literal['codex', 'claude', 'opencode']


class AgentConfigWrite(Input):
    content: str = Field(max_length=agent_settings.MAX_CONFIG, repr=False)
    expected_revision: Revision | None


class AgentConfig(BaseModel):
    agent_type: AgentType
    filename: str
    configured: bool
    revision: Revision | None
    content: str


class NewSession(Directory):
    title: str = Field(default='Новая сессия', min_length=1, max_length=200)
    agent_type: Literal['ocean-test', 'codex', 'claude', 'opencode'] = 'ocean-test'
    interface: Literal['terminal', 'chat'] = 'terminal'


class Rename(Input):
    path: PathString
    target: PathString
    expected_target_revision: Revision | None


class Turn(Input):
    text: str = Field(min_length=1, max_length=4096)


class ManifestEntry(BaseModel):
    path: str
    kind: Literal["file", "directory"]
    size: int
    version: str


class FileManifest(BaseModel):
    cursor: int
    entries: list[ManifestEntry]


class ChangeEvent(BaseModel):
    seq: int
    action: Literal["write", "mkdir", "remove", "rename", "chmod", "utimens", "reset"]
    path: str | None = None
    target: str | None = None
    revision: Revision | None = None
    source: Literal["backend", "agent"] | None = None
    version: str | None = None
    kind: Literal["file", "directory"] | None = None
    size: int | None = None


class FileChanges(BaseModel):
    cursor: int
    head: int
    reset: bool
    has_more: bool
    changes: list[ChangeEvent]


class SnapshotInfo(BaseModel):
    id: UUID
    cursor: int
    created_at: float


class Snapshots(BaseModel):
    head: int
    snapshots: list[SnapshotInfo]


class Accepted(BaseModel):
    operation_id: UUID
    status_url: str


class Error(BaseModel):
    code: str
    message: str
    trace_id: UUID
    operation_id: UUID | None = None


class ResourceAccess(BaseModel):
    kind: Literal["project", "directory", "file"]
    path: str
    role: Literal["owner", "reader", "editor"]


class Project(BaseModel):
    id: UUID
    name: str
    quota_policy: str
    status: str
    storage_id: str
    role: Literal["owner", "reader", "editor"]
    access: list[ResourceAccess]


class MemberPermission(Input):
    role: MemberRole


class CreateInvitation(MemberPermission):
    ttl_hours: int = Field(default=24, ge=1, le=168)
    target_kind: Literal["project", "directory", "file"] = "project"
    path: PathString = ""


class AcceptInvitation(Input):
    token: str = Field(min_length=101, max_length=101)


class Invitation(BaseModel):
    id: UUID
    role: MemberRole
    expires_at: datetime
    target_kind: Literal["project", "directory", "file"] = "project"
    path: str = ""


class IssuedInvitation(Invitation):
    token: str


class AcceptedInvitation(BaseModel):
    project_id: UUID
    role: MemberRole
    target_kind: Literal["project", "directory", "file"] = "project"
    path: str = ""


class Member(BaseModel):
    id: UUID
    role: MemberRole
    joined_at: datetime
    username: str | None
    user_id: UUID
    target_kind: Literal["project", "directory", "file"]
    path: str


class Session(BaseModel):
    title: str
    created_at: datetime
    last_attached_at: datetime | None
    last_activity_at: datetime
    stopped_at: datetime | None
    id: UUID
    project_id: UUID
    scope: str
    agent_type: str
    harness_version: str
    status: str
    reason: str | None
    revision: int
    phase: str
    epoch: int | None
    generation: UUID | None
    writers_stopped: bool
    checkpoint_confirmed: bool
    cleanup_confirmed: bool
    fenced: bool
    observed_at: datetime | None
    observation_fresh: bool
    created_by: UUID | None
    can_manage_account: bool


class Page[T](BaseModel):
    items: list[T]
    next_cursor: UUID | None


class Operation(BaseModel):
    id: UUID
    trace_id: UUID
    project_id: UUID | None
    session_id: UUID | None
    kind: str
    status: str
    stage: str
    outcome_known: bool
    result: dict | None
    error: Error | None = None


class Content(BaseModel):
    content: str
    revision: Revision


class Entries(BaseModel):
    entries: list[str]


class FileStat(BaseModel):
    type: str
    size: int
    mode: int
    mtime_ns: int
    revision: Revision | None


def error_payload(code, trace, operation=None):
    return {"code": code, "message": ERROR_MESSAGES.get(code, "Запрос не выполнен"),
            "trace_id": str(trace), **({"operation_id": str(operation)} if operation else {})}


def page(rows, limit):
    return {"items": rows[:limit], "next_cursor": rows[limit - 1]["id"] if len(rows) > limit else None}


def create_app(settings=None, verifier=None):
    settings = settings or Settings.load()
    app = FastAPI(title="Ocean Backend", version="0.1.0", responses={
        status: {"model": Error} for status in (401, 403, 404, 409, 413, 422, 429, 502, 503)
    })
    app.add_middleware(CORSMiddleware, allow_origins=list(settings.origins),
                       allow_methods=["GET", "POST", "PUT", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
                       expose_headers=["Location", "X-Trace-Id"])
    web = Path(__file__).with_name('web_technic_preview')
    if web.is_dir():
        app.mount('/terminal/assets', StaticFiles(directory=web), name='terminal-assets')

    @app.get('/terminal', include_in_schema=False)
    def terminal_page():
        return FileResponse(web / 'index.html')

    @app.get('/', include_in_schema=False)
    @app.get('/chat', include_in_schema=False)
    def chat_page():
        return FileResponse(web / 'chat.html')

    @app.websocket('/api/v1/sessions/{session_id}/terminal')
    async def terminal_socket(websocket: WebSocket, session_id: UUID):
        from .terminal import attach
        await attach(websocket, session_id, settings, lambda s, row, kind: client(s, row, kind))

    bearer = HTTPBearer(auto_error=False)
    prefix = "/api/v1"

    @app.middleware("http")
    async def trace(request, call_next):
        request.state.trace_id = uuid4()
        if request.method in {"POST", "PUT"}:
            # Bound chunked requests as well as bodies with Content-Length.
            total = 0
            receive = request.receive

            async def limited_receive():
                nonlocal total
                message = await receive()
                total += len(message.get("body", b""))
                if total > MAX_BASE64 + 32_768:
                    raise HTTPException(413)
                return message

            request._receive = limited_receive
        try:
            response = await call_next(request)
        except Exception:
            response = JSONResponse(error_payload("InternalError", request.state.trace_id), 500)
        response.headers["X-Trace-Id"] = str(request.state.trace_id)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    @app.exception_handler(Problem)
    async def problem(request, error):
        headers = {"WWW-Authenticate": "Bearer"} if error.status == 401 else {}
        return JSONResponse(error_payload(error.code, request.state.trace_id), error.status, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation(request, error):
        return JSONResponse(error_payload("InvalidRequest", request.state.trace_id), 422)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request, error):
        code = {404: "NotFound", 405: "MethodNotAllowed", 413: "FileTooLarge"}.get(error.status_code, "InvalidRequest")
        return JSONResponse(error_payload(code, request.state.trace_id), error.status_code, headers=error.headers)

    @app.exception_handler(psycopg.Error)
    async def database_error(request, error):
        return JSONResponse(error_payload("DatabaseUnavailable", request.state.trace_id), 503)

    def database():
        with connect(settings.dsn) as db:
            yield db

    def actor(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
              db=Depends(database)):
        token = credentials.credentials if credentials else None
        return verifier.authenticate(db, token) if verifier else authenticate(db, token)

    def accept(request, response, db, user, key, kind, data, **resource):
        op = submit(db, settings, user["id"], key, kind, data, trace=request.state.trace_id, **resource)
        location = f"{prefix}/operations/{op}"
        response.headers["Location"] = location
        return Accepted(operation_id=op, status_url=location)

    def session_view(row, actor_id):
        observed = row["observed_at"]
        return {**row, "can_manage_account": row["agent_owner_id"] == actor_id,
                "observation_fresh": observed is not None and
                0 <= (datetime.now(UTC) - observed).total_seconds() <= settings.timing.observation_max_age}

    @app.get(prefix + "/auth/register", response_model=RegistrationState)
    def registration_state():
        return {"enabled": settings.registration_enabled}

    @app.post(prefix + "/auth/register", status_code=201, response_model=Account)
    def sign_up(body: Registration, request: Request, db=Depends(database)):
        if not settings.registration_enabled:
            raise Problem("RegistrationDisabled", 403)
        return register(db, body.username, body.password,
                        request.client.host if request.client else "unknown")

    @app.post(prefix + "/auth/login", response_model=Token)
    def sign_in(body: Login, request: Request, db=Depends(database)):
        return login(db, body.username, body.password,
                     request.client.host if request.client else "unknown", settings.session_ttl)

    @app.get(prefix + "/auth/me", response_model=Account)
    def me(user=Depends(actor)):
        return user

    @app.get(prefix + '/agent-settings')
    def list_agent_settings(user=Depends(actor)):
        return {'items': [{k: v for k, v in agent_settings.read(settings, user['id'], agent).items()
                           if k != 'content'} for agent in agent_settings.FILES]}

    @app.get(prefix + '/agent-settings/{agent}', response_model=AgentConfig)
    def get_agent_settings(agent: AgentType, user=Depends(actor)):
        return agent_settings.read(settings, user['id'], agent)

    @app.put(prefix + '/agent-settings/{agent}', response_model=AgentConfig)
    def put_agent_settings(agent: AgentType, body: AgentConfigWrite,
                           user=Depends(actor), db=Depends(database)):
        return agent_settings.save(db, settings, user['id'], agent, body.content, body.expected_revision)

    @app.post(prefix + "/auth/logout", status_code=204)
    def sign_out(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
                 user=Depends(actor), db=Depends(database)):
        logout(db, credentials.credentials)
        return Response(status_code=204)

    @app.get("/live")
    def live():
        return {"process": "up"}

    @app.get("/ready")
    def ready(response: Response):
        try:
            with connect(settings.dsn) as db:
                orchestration = authority_ready(db, settings.timing)
                dependencies = all(db.execute(f"SELECT 1 FROM {table} WHERE enabled AND ready LIMIT 1")
                                   .fetchone() is not None for table in ("storages", "workers"))
        except psycopg.Error:
            response.status_code = 503
            return {"database": False, "orchestration": False, "dependencies": False}
        if not orchestration or not dependencies:
            response.status_code = 503
        return {"database": True, "orchestration": orchestration, "dependencies": dependencies}

    @app.get(prefix + "/admin/diagnostics")
    def diagnostics(user=Depends(actor), db=Depends(database)):
        if not user["admin"]:
            raise Problem("Forbidden", 403)
        return {"findings": db.execute("SELECT kind,resource,code,observed_at FROM diagnostics ORDER BY kind,resource LIMIT 200").fetchall(),
                "storages": db.execute("SELECT id,enabled,ready,observed_at FROM storages ORDER BY id").fetchall(),
                "workers": db.execute("SELECT id,enabled,ready,observed_at FROM workers ORDER BY id").fetchall()}

    @app.post(prefix + "/projects", status_code=202, response_model=Accepted)
    def create_project(body: NewProject, key: IdempotencyKey, request: Request, response: Response,
                       user=Depends(actor), db=Depends(database)):
        if not body.name.strip() or "\0" in body.name or any(0xD800 <= ord(c) <= 0xDFFF for c in body.name):
            raise Problem("InvalidProjectName", 422)
        return accept(request, response, db, user, key, "project.create", body.model_dump())

    @app.get(prefix + "/projects", response_model=Page[Project])
    def list_projects(limit: Limit = 50, cursor: UUID | None = None, user=Depends(actor), db=Depends(database)):
        actor_id = user["id"]
        rows = db.execute(PROJECT_ACCESS + " WHERE " + PROJECT_VISIBLE + """
            AND (%s::uuid IS NULL OR p.id>%s) ORDER BY p.id LIMIT %s""",
            (actor_id, cursor, cursor, limit + 1)).fetchall()
        return page(rows, limit)

    @app.get(prefix + "/projects/{project_id}", response_model=Project)
    def project(project_id: UUID, user=Depends(actor), db=Depends(database)):
        return accessible_project(db, user["id"], project_id)

    @app.post(prefix + "/projects/{project_id}/invites", status_code=201, response_model=IssuedInvitation)
    def create_invitation(project_id: UUID, body: CreateInvitation, key: IdempotencyKey, request: Request,
                          user=Depends(actor), db=Depends(database)):
        path_parts(body.path, root=body.target_kind == "project")
        if (body.target_kind == "project") != (body.path == ""):
            raise Problem("InvalidPath", 422)
        def validate():
            if body.target_kind != "project":
                stat = read_file(db, user, project_id, body.path, "file.stat", request.state.trace_id)
                if stat["type"] != body.target_kind:
                    raise Problem("InvalidPath", 422)
        return sharing.create_invite(db, settings.secrets, user["id"], project_id, key, body.role,
                                     body.ttl_hours, body.target_kind, body.path, validate)

    @app.get(prefix + "/projects/{project_id}/invites", response_model=Page[Invitation])
    def invitations(project_id: UUID, limit: Limit = 50, cursor: UUID | None = None,
                    user=Depends(actor), db=Depends(database)):
        accessible_project(db, user["id"], project_id, roles={"owner"})
        rows = db.execute("""SELECT id,role,expires_at,target_kind,path FROM project_invites WHERE project_id=%s AND NOT revoked
            AND accepted_by IS NULL AND expires_at > clock_timestamp()
            AND (%s::uuid IS NULL OR id>%s) ORDER BY id LIMIT %s""",
            (project_id, cursor, cursor, limit + 1)).fetchall()
        return page(rows, limit)

    @app.post(prefix + "/project-invites/accept", response_model=AcceptedInvitation, response_model_exclude_defaults=True)
    def accept_invitation(body: AcceptInvitation, key: IdempotencyKey, user=Depends(actor), db=Depends(database)):
        return sharing.accept_invite(db, settings.secrets, user["id"], key, body.token)

    @app.delete(prefix + "/projects/{project_id}/invites/{invite_id}", status_code=204)
    def revoke_invitation(project_id: UUID, invite_id: UUID, key: IdempotencyKey,
                          user=Depends(actor), db=Depends(database)):
        sharing.manage(db, settings.secrets, user["id"], project_id, key, "revoke_invite", invite_id)

    @app.get(prefix + "/projects/{project_id}/members", response_model=Page[Member])
    def members(project_id: UUID, limit: Limit = 50, cursor: UUID | None = None,
                user=Depends(actor), db=Depends(database)):
        accessible_project(db, user["id"], project_id, roles={"owner"})
        rows = db.execute("""SELECT m.*,c.username FROM (
            SELECT user_id AS id,user_id,role,joined_at,'project' AS target_kind,'' AS path
                FROM project_members WHERE project_id=%s
            UNION ALL SELECT id,user_id,role,joined_at,target_kind,path FROM resource_shares WHERE project_id=%s
            ) m LEFT JOIN local_credentials c ON c.user_id=m.user_id
            WHERE (%s::uuid IS NULL OR m.id>%s) ORDER BY m.id LIMIT %s""",
            (project_id, project_id, cursor, cursor, limit + 1)).fetchall()
        return page(rows, limit)

    @app.put(prefix + "/projects/{project_id}/members/{member_id}", status_code=204)
    def change_member(project_id: UUID, member_id: UUID, body: MemberPermission, key: IdempotencyKey,
                      user=Depends(actor), db=Depends(database)):
        sharing.manage(db, settings.secrets, user["id"], project_id, key, "change_role", member_id, body.role)

    @app.delete(prefix + "/projects/{project_id}/members/{member_id}", status_code=204)
    def remove_member(project_id: UUID, member_id: UUID, key: IdempotencyKey,
                      user=Depends(actor), db=Depends(database)):
        sharing.manage(db, settings.secrets, user["id"], project_id, key, "remove_member", member_id)

    def read_file(db, user, project_id, path, method, trace):
        path_parts(path, root=method in {"file.list", "file.stat"})
        row = accessible_project(db, user["id"], project_id)
        require_path(row, path, ancestors=method in {"file.list", "file.stat"},
                     directory=method == "file.list")
        if row["status"] != "Ready":
            raise Problem("ProjectNotReady")
        storage = db.execute("SELECT * FROM storages WHERE id=%s", (row["storage_id"],)).fetchone()
        if not storage["enabled"]:
            raise Problem("StorageUnavailable", 503)
        try:
            result = client(settings, storage, "storage").call(storage_envelope(
                method, {"project_id": str(project_id), "path": path}, uuid4(), trace))
            if method == "file.list":
                result = {**result, "entries": [name for name in result["entries"]
                    if permits(row, (path + "/" if path else "") + name, ancestors=True)]}
            return result
        except Rejected as error:
            if error.code == "NotFound":
                raise Problem("NotFound", 404) from None
            if error.code in {"InvalidPath", "NotDirectory", "NotFile", "Forbidden"}:
                raise Problem("InvalidPath", 422) from None
            raise Problem("StorageRejected", 502) from None
        except Uncertain:
            raise Problem("StorageUnavailable", 503) from None

    def file_state(db, user, project_id, method, data, trace, owner=False):
        project = accessible_project(db, user["id"], project_id, roles={"owner"} if owner else None)
        if project["status"] != "Ready":
            raise Problem("ProjectNotReady")
        storage = db.execute("SELECT * FROM storages WHERE id=%s", (project["storage_id"],)).fetchone()
        if not storage["enabled"]:
            raise Problem("StorageUnavailable", 503)
        try:
            result = client(settings, storage, "storage").call(storage_envelope(
                method, {"project_id": str(project_id), **data}, uuid4(), trace))
        except Rejected as error:
            if error.code == "NotFound":
                raise Problem("FileChangesUnavailable", 503) from None
            if error.code == "ManifestTooLarge":
                raise Problem("ManifestTooLarge", 413) from None
            raise Problem("StorageRejected", 502) from None
        except Uncertain:
            raise Problem("StorageUnavailable", 503) from None
        return project, result

    @app.get(prefix + "/projects/{project_id}/files/manifest", response_model=FileManifest)
    def file_manifest(project_id: UUID, request: Request, user=Depends(actor), db=Depends(database)):
        project, result = file_state(db, user, project_id, "files.manifest", {}, request.state.trace_id)
        return {**result, "entries": [entry for entry in result["entries"]
            if ".agents" not in entry["path"].split("/") and permits(project, entry["path"],
                directory=entry["kind"] == "directory", ancestors=True)]}

    @app.get(prefix + "/projects/{project_id}/files/changes", response_model=FileChanges,
             response_model_exclude_none=True)
    def file_changes(project_id: UUID, request: Request, after: Annotated[int, Query(ge=0)] = 0,
                     limit: Annotated[int, Query(ge=1, le=1000)] = 200,
                     user=Depends(actor), db=Depends(database)):
        project, result = file_state(db, user, project_id, "changes.read",
            {"after": after, "limit": limit}, request.state.trace_id)
        selected = []
        for event in result["changes"]:
            action, path = event["action"], event.get("path", "")
            if ".agents" in path.split("/"):
                continue
            if action == "reset":
                selected.append({"seq": event["seq"], "action": "reset"})
                continue
            visible = permits(project, path)
            if action == "rename":
                target = event["target"]
                target_visible = ".agents" not in target.split("/") and permits(project, target)
                if visible and target_visible:
                    selected.append(event)
                elif visible:
                    selected.append({"seq": event["seq"], "action": "remove", "path": path})
                elif target_visible or permits(project, path, ancestors=True) or permits(project, target, ancestors=True):
                    selected.append({"seq": event["seq"], "action": "reset"})
            elif visible:
                selected.append(event)
            elif action == "remove" and permits(project, path, ancestors=True):
                selected.append({"seq": event["seq"], "action": "reset"})
        # Advance the unfiltered cursor even if every event in a page is hidden.
        return {**result, "changes": selected}

    @app.get(prefix + "/projects/{project_id}/snapshots", response_model=Snapshots)
    def snapshots(project_id: UUID, request: Request, user=Depends(actor), db=Depends(database)):
        return file_state(db, user, project_id, "snapshot.list", {}, request.state.trace_id, owner=True)[1]

    @app.post(prefix + "/projects/{project_id}/snapshots", status_code=202, response_model=Accepted)
    def snapshot(project_id: UUID, key: IdempotencyKey, request: Request, response: Response,
                 user=Depends(actor), db=Depends(database)):
        return accept(request, response, db, user, key, "snapshot.create", {}, project_id=project_id)

    @app.get(prefix + "/projects/{project_id}/files", response_model=Entries)
    def list_files(project_id: UUID, request: Request, path: PathString = "",
                   user=Depends(actor), db=Depends(database)):
        return read_file(db, user, project_id, path, "file.list", request.state.trace_id)

    @app.get(prefix + "/projects/{project_id}/files/stat", response_model=FileStat)
    def stat_file(project_id: UUID, request: Request, path: PathString = "", include_revision: bool = True,
                  user=Depends(actor), db=Depends(database)):
        result = read_file(db, user, project_id, path, "file.stat", request.state.trace_id)
        revision = None
        if include_revision and result.get("type") == "file":
            # Storage stat has no revision. The read revision identifies the bytes served by Storage.
            revision = read_file(db, user, project_id, path, "file.read", request.state.trace_id)["revision"]
        return {**result, "revision": revision}

    @app.get(prefix + "/projects/{project_id}/files/content", response_model=Content)
    def get_file(project_id: UUID, request: Request, path: PathString,
                 user=Depends(actor), db=Depends(database)):
        return read_file(db, user, project_id, path, "file.read", request.state.trace_id)

    @app.put(prefix + "/projects/{project_id}/files/content", status_code=202, response_model=Accepted)
    def put_file(project_id: UUID, body: FileWrite, path: PathString, key: IdempotencyKey,
                 request: Request, response: Response, user=Depends(actor), db=Depends(database)):
        path_parts(path)
        try:
            content = base64.b64decode(body.content, validate=True)
        except (ValueError, binascii.Error):
            raise Problem("InvalidContent", 422) from None
        if len(content) > MAX_FILE:
            raise Problem("FileTooLarge", 413)
        return accept(request, response, db, user, key, "file.write",
                      {"path": path, **body.model_dump()}, project_id=project_id)

    @app.post(prefix + "/projects/{project_id}/directories", status_code=202, response_model=Accepted)
    def directory(project_id: UUID, body: Directory, key: IdempotencyKey,
                  request: Request, response: Response, user=Depends(actor), db=Depends(database)):
        path_parts(body.path)
        return accept(request, response, db, user, key, "file.mkdir", body.model_dump(), project_id=project_id)

    @app.post(prefix + "/projects/{project_id}/files/rename", status_code=202, response_model=Accepted)
    def rename(project_id: UUID, body: Rename, key: IdempotencyKey,
               request: Request, response: Response, user=Depends(actor), db=Depends(database)):
        path_parts(body.path)
        path_parts(body.target)
        return accept(request, response, db, user, key, "file.rename", body.model_dump(), project_id=project_id)

    @app.delete(prefix + "/projects/{project_id}/files", status_code=202, response_model=Accepted)
    def remove(project_id: UUID, path: PathString, key: IdempotencyKey, request: Request,
               response: Response, expected_revision: Revision | None = None,
               user=Depends(actor), db=Depends(database)):
        path_parts(path)
        return accept(request, response, db, user, key, "file.remove",
                      {"path": path, "expected_revision": expected_revision}, project_id=project_id)

    @app.post(prefix + "/projects/{project_id}/sessions", status_code=202, response_model=Accepted)
    def launch(project_id: UUID, body: NewSession, key: IdempotencyKey, request: Request, response: Response,
               user=Depends(actor), db=Depends(database)):
        path_parts(body.path, root=True)
        if not body.title.strip() or any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in body.title):
            raise Problem('InvalidSessionTitle', 422)
        if body.interface == 'chat' and body.agent_type == 'ocean-test':
            raise Problem('InvalidAgent', 422)
        data = body.model_dump(exclude={'interface'})
        if body.interface == 'chat':
            data['interface'] = 'chat'
        return accept(request, response, db, user, key, "session.launch", data, project_id=project_id)

    @app.get(prefix + "/projects/{project_id}/sessions", response_model=Page[Session])
    def list_sessions(project_id: UUID, limit: Limit = 50, cursor: UUID | None = None, path: PathString | None = None,
                      user=Depends(actor), db=Depends(database)):
        project = accessible_project(db, user["id"], project_id)
        if path is not None:
            path_parts(path, root=True)
            require_path(project, path, directory=True)
        rows = db.execute("""SELECT * FROM sessions WHERE project_id=%s AND
            (%s::uuid IS NULL OR id>%s) AND (%s::text IS NULL OR scope=%s)
            AND (%s OR harness_version='test-v1' OR (harness_version IN ('chat-v1','terminal-v1') AND """ + EDITOR_SESSION_SCOPE_SQL + ")) AND " + SESSION_SCOPE_SQL + " ORDER BY id LIMIT %s",
            (project_id, cursor, cursor, path, path, project["role"] == "owner", Jsonb(project["access"]),
             Jsonb(project["access"]), limit + 1)).fetchall()
        return page([session_view({**row, "agent_owner_id": row["created_by"] or project["owner_id"]}, user["id"]) for row in rows], limit)

    @app.get(prefix + "/sessions/{session_id}", response_model=Session)
    def session(session_id: UUID, user=Depends(actor), db=Depends(database)):
        return session_view(accessible_session(db, user["id"], session_id), user["id"])

    @app.post(prefix + "/sessions/{session_id}/turns", status_code=202, response_model=Accepted)
    def turn(session_id: UUID, body: Turn, key: IdempotencyKey, request: Request, response: Response,
             user=Depends(actor), db=Depends(database)):
        try:
            length = len(body.text.encode("utf-8"))
        except UnicodeError:
            raise Problem("InvalidTurnText", 422) from None
        if not 1 <= length <= 4096:
            raise Problem("InvalidTurnText", 422)
        return accept(request, response, db, user, key, "session.turn", body.model_dump(), session_id=session_id)

    @app.post(prefix + "/sessions/{session_id}/save", status_code=202, response_model=Accepted)
    def save(session_id: UUID, key: IdempotencyKey, request: Request, response: Response,
             user=Depends(actor), db=Depends(database)):
        return accept(request, response, db, user, key, "session.save", {}, session_id=session_id)

    @app.post(prefix + '/sessions/{session_id}/stop', status_code=202, response_model=Accepted)
    def stop(session_id: UUID, key: IdempotencyKey, request: Request, response: Response,
             user=Depends(actor), db=Depends(database)):
        return accept(request, response, db, user, key, 'session.stop', {}, session_id=session_id)

    @app.post(prefix + "/sessions/{session_id}/resume", status_code=202, response_model=Accepted)
    def resume(session_id: UUID, key: IdempotencyKey, request: Request, response: Response,
               user=Depends(actor), db=Depends(database)):
        return accept(request, response, db, user, key, "session.resume", {}, session_id=session_id)

    @app.get(prefix + "/operations/{operation_id}", response_model=Operation)
    def operation(operation_id: UUID, user=Depends(actor), db=Depends(database)):
        row = db.execute("""SELECT id,trace_id,project_id,session_id,kind,status,stage,
            outcome_known,result,error_code,actor_id,scope,target FROM operations
            WHERE id=%s AND kind<>'session.renew'""", (operation_id,)).fetchone()
        if not row:
            raise Problem("NotFound", 404)
        project = accessible_project(db, user["id"], row["project_id"])
        if project["role"] != "owner":
            if row["actor_id"] != user["id"] or row["scope"] is None:
                raise Problem("NotFound", 404)
            require_path(project, row["scope"])
            if row["target"] is not None:
                require_path(project, row["target"])
        if row["error_code"]:
            row["error"] = error_payload(row["error_code"], row["trace_id"], operation_id)
        return row

    from .chat import mount_routes
    mount_routes(app, settings, actor, database)
    return app
