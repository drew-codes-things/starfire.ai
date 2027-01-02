from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass

ADMIN_ROLE = "admin"
USER_ROLE = "user"
BUILT_IN_ROLES = (ADMIN_ROLE, USER_ROLE)
ANYONE = "anyone"
SIGNED_IN = "signed-in"
MODELS_API = "models.api"
CHAT = "chat.use"
AUTOMATE = "automations.write"
MANAGE_ACCOUNTS = "accounts.manage"
MANAGE_ROLES = "roles.manage"
OWN_KEYS = "keys.own"
FULL_ADMIN_AREA = "arty.manage"
MANAGE_WEBHOOKS = "webhooks.manage"
SEE_ANALYTICS = "analytics.read"
MANAGE_PLUGINS = "plugins.manage"
HOST_CONTROL = "host.control"
MAKE_MEDIA = "media.write"
USE_CHANNELS = "channels.use"
MAKE_CHANNELS = "channels.create"
MCP_TOOL_PREFIX = "mcp__"


@dataclass(frozen=True)
class Permission:
    name: str
    label: str
    group: str
    everyone: bool = True
    for_roles: bool = True
    for_keys: bool = True

    def public(self) -> dict:
        return {"name": self.name, "label": self.label, "group": self.group, "for_roles": self.for_roles,
                "for_keys": self.for_keys}


def _by_name(*listed: Permission) -> dict[str, Permission]:
    return {permission.name: permission for permission in listed}


PERMISSIONS = _by_name(
    Permission(CHAT, "Chat with models in starfire", "Chat", for_keys=False),
    Permission(MODELS_API, "Use models through an app key at /v1", "Chat"),
    Permission("chats.read", "Read saved chats and folders", "Chat"),
    Permission("chats.write", "Change and delete saved chats and folders", "Chat"),
    Permission(USE_CHANNELS, "Take part in team channels", "Chat", for_keys=False),
    Permission(MAKE_CHANNELS, "Make team channels", "Chat", everyone=False, for_keys=False),
    Permission("knowledge.read", "Read knowledge documents", "Workspace"),
    Permission("knowledge.write", "Add and delete knowledge documents", "Workspace"),
    Permission("library.read", "Read prompts and presets", "Workspace"),
    Permission("library.write", "Change and delete prompts and presets", "Workspace"),
    Permission("media.read", "Read generated files", "Workspace"),
    Permission("media.write", "Make and delete generated files", "Workspace"),
    Permission("usage.read", "Read usage figures", "Workspace"),
    Permission("memory.read", "Read memory", "Personal"),
    Permission("memory.write", "Change and delete memory", "Personal"),
    Permission("notes.read", "Read notes and templates", "Personal"),
    Permission("notes.write", "Change and delete notes and templates", "Personal"),
    Permission("automations.read", "Read automations and their results", "Personal"),
    Permission(AUTOMATE, "Make, run and delete automations and email rules", "Personal", for_keys=False),
    Permission("email.read", "Read email", "Personal"),
    Permission("email.write", "Send, move and delete email, and set up mail accounts", "Personal"),
    Permission("connections.manage", "Manage model connections", "Admin", everyone=False, for_keys=False),
    Permission("hardware.manage", "See the hardware and download models", "Admin", everyone=False,
               for_keys=False),
    Permission(MANAGE_ACCOUNTS, "Manage accounts that hold no more than this role", "Admin", everyone=False,
               for_keys=False),
    Permission(MANAGE_ROLES, "Manage roles that hold no more than this role", "Admin", everyone=False, for_keys=False),
    Permission(OWN_KEYS, "Make app keys for their own account", "Admin", everyone=False, for_keys=False),
    Permission("models.limit", "Choose which models accounts may use", "Full admin", False, False, False),
    Permission("host.control", "Run tools and change files on the server", "Full admin", False, False, False),
    Permission("backup.manage", "Back up and restore everything", "Full admin", False, False, False),
    Permission(MANAGE_WEBHOOKS, "Send events to outgoing webhooks", "Full admin", False, False, False),
    Permission(SEE_ANALYTICS, "See usage figures of every account", "Full admin", False, False, False),
    Permission(MANAGE_PLUGINS, "Install plugins that change requests and replies", "Full admin", False, False, False),
    Permission(FULL_ADMIN_AREA, "Use and manage Arty", "Full admin", False, False, False),
)
EVERYTHING = frozenset(PERMISSIONS)
EVERYONE = frozenset(name for name, permission in PERMISSIONS.items() if permission.everyone)
FOR_ROLES = frozenset(name for name, permission in PERMISSIONS.items() if permission.for_roles)
FOR_KEYS = frozenset(name for name, permission in PERMISSIONS.items() if permission.for_keys)

ROUTES_BY_NEED = {
    (ANYONE,): (
        "GET /api/health", "POST /api/auth/login", "GET /api/auth/status", "POST /api/auth/setup",
        "POST /hooks/{user_id}/{task_id}", "GET /api/auth/passkey-login", "POST /api/auth/passkey-login",
        "POST /api/auth/passkey-login/options",
    ),
    (SIGNED_IN,): (
        "GET /api/auth/me", "POST /api/auth/password", "POST /api/auth/logout", "GET /api/config",
        "GET /api/desktop/latest", "GET /api/arty-wait", "GET /api/mcp/servers/sign-in/callback",
        "GET /preview-frame", "POST /api/auth/passkeys/confirm", "GET /api/auth/passkeys", "POST /api/auth/passkeys",
        "POST /api/auth/passkeys/options", "PATCH /api/auth/passkeys/{passkey_id}", "DELETE /api/auth/passkeys",
        "DELETE /api/auth/passkeys/{passkey_id}",
    ),
    (MODELS_API,): ("GET /v1/models", "POST /v1/chat/completions"),
    (CHAT,): (
        "GET /api/models", "POST /api/warm", "POST /api/speak", "GET /api/mcp/repository", "GET /api/mcp/servers",
        "GET /api/mcp/sign-in-services", "POST /api/attachments", "POST /api/documents/read", "GET /api/attachments/{attachment_id}",
        "POST /api/chat_stream", "GET /api/chat/replies/{run_id}/events", "POST /api/chat/replies/{run_id}/stop",
        "POST /api/chat/turns/{turn_id}/stop", "DELETE /api/chat/temporary/{chat}", "POST /api/quick-complete", "POST /api/code-check",
        "GET /api/model-capabilities", "GET /api/model-choice", "PUT /api/model-choice", "GET /api/approval-policy",
        "GET /api/artybox", "POST /api/artybox/chat",
        "GET /api/pending-shell", "POST /api/pending-shell/{pending_id}/approve",
        "POST /api/pending-shell/{pending_id}/reject", "GET /api/pending-edits",
        "POST /api/pending-edits/{edit_id}/reject", "GET /api/comfyui/status", "GET /api/custom-workflows",
        "POST /api/citations/check-page", "POST /api/threads/{thread_id}/stop", "GET /api/desktop-files/model",
        "POST /api/desktop-files/chat/completions", "GET /api/tool-selection", "PUT /api/tool-selection",
        "POST /api/chat/questions/{question_id}/answer",
    ),
    ("chats.read",): (
        "GET /api/chat/sessions", "GET /api/chat/sessions/export", "GET /api/chat/tags",
        "GET /api/chat/sessions/{session_id}/branches", "GET /api/chat/sessions/{session_id}", "GET /api/folders",
        "GET /api/chat/sessions/{session_id}/export",
        "GET /api/projects", "GET /api/chat/sessions/{session_id}/project",
    ),
    ("chats.read", CHAT): (
        "POST /api/chat/sessions/{session_id}/context", "GET /api/threads", "POST /api/threads/questions",
    ),
    ("chats.write",): (
        "POST /api/chat/sessions", "POST /api/chat/sessions/import", "POST /api/chat/sessions/archive-all",
        "POST /api/chat/sessions/unarchive-all", "DELETE /api/chat/sessions", "PUT /api/chat/sessions/{session_id}",
        "DELETE /api/chat/sessions/{session_id}",
        "POST /api/folders", "PUT /api/folders/{folder_id}", "DELETE /api/folders/{folder_id}",
        "POST /api/projects", "PUT /api/projects/{project_id}",
    ),
    ("chats.read", "chats.write"): (
        "POST /api/chat/sessions/{session_id}/clone", "POST /api/chat/sessions/{session_id}/compact/undo",
        "PUT /api/chat/sessions/{session_id}/project",
    ),
    ("chats.write", "knowledge.write", "memory.write"): ("DELETE /api/projects/{project_id}",),
    ("chats.read", "chats.write", CHAT): (
        "POST /api/chat/sessions/{session_id}/compact", "POST /api/threads/{thread_id}/deliver",
    ),
    (USE_CHANNELS,): (
        "GET /api/channels", "GET /api/channels/events", "GET /api/channels/search", "GET /api/channels/export",
        "GET /api/channels/{channel_id}", "PATCH /api/channels/{channel_id}", "DELETE /api/channels/{channel_id}",
        "POST /api/channels/{channel_id}/join", "POST /api/channels/{channel_id}/leave",
        "PUT /api/channels/{channel_id}/marks", "GET /api/channels/{channel_id}/candidates",
        "POST /api/channels/{channel_id}/members", "DELETE /api/channels/{channel_id}/members/{member_id}",
        "PUT /api/channels/{channel_id}/moderators/{member_id}",
        "DELETE /api/channels/{channel_id}/moderators/{member_id}",
        "GET /api/channels/{channel_id}/export", "GET /api/channels/{channel_id}/changes",
        "POST /api/channels/{channel_id}/files", "GET /api/channels/{channel_id}/messages",
        "POST /api/channels/{channel_id}/messages", "PATCH /api/channels/{channel_id}/messages/{message_id}",
        "DELETE /api/channels/{channel_id}/messages/{message_id}",
        "GET /api/channels/{channel_id}/messages/{message_id}/thread",
        "POST /api/channels/{channel_id}/messages/{message_id}/stop",
        "GET /api/channels/{channel_id}/messages/{message_id}/files/{file_id}",
    ),
    (USE_CHANNELS, MAKE_CHANNELS): ("POST /api/channels",),
    ("knowledge.read",): (
        "GET /api/documents", "GET /api/documents/{document_id}/text", "GET /api/documents/{document_id}/passage",
        "GET /api/documents/{document_id}/file", "GET /api/projects/{project_id}/documents",
        "GET /api/projects/{project_id}/documents/{document_id}/text",
        "GET /api/projects/{project_id}/documents/{document_id}/passage",
        "GET /api/projects/{project_id}/documents/{document_id}/file",
    ),
    ("knowledge.write",): (
        "POST /api/documents", "DELETE /api/documents/{document_id}", "POST /api/projects/{project_id}/documents",
        "DELETE /api/projects/{project_id}/documents/{document_id}",
    ),
    ("library.read",): ("GET /api/prompts", "GET /api/presets"),
    ("library.write",): (
        "POST /api/prompts", "PUT /api/prompts/{prompt_id}", "DELETE /api/prompts/{prompt_id}", "POST /api/presets",
        "DELETE /api/presets/{preset_id}",
    ),
    ("media.read",): ("GET /api/generated", "GET /api/generated/{file_id}"),
    ("media.write",): ("DELETE /api/generated/{file_id}",),
    ("usage.read",): ("GET /api/usage",),
    ("memory.read",): ("GET /api/memory",),
    ("memory.read", "knowledge.read"): ("GET /api/projects/{project_id}/memory",),
    ("memory.write",): (
        "POST /api/memory", "PUT /api/memory/{memory_id}", "DELETE /api/memory/{memory_id}",
        "POST /api/memory/{memory_id}/pin", "POST /api/projects/{project_id}/memory",
        "PUT /api/projects/{project_id}/memory/{memory_id}", "DELETE /api/projects/{project_id}/memory/{memory_id}",
        "POST /api/projects/{project_id}/memory/{memory_id}/pin",
    ),
    ("notes.read",): ("GET /api/notes", "GET /api/notes/{note_id}", "GET /api/note-templates"),
    ("notes.write",): (
        "POST /api/notes", "PUT /api/notes/{note_id}", "DELETE /api/notes/{note_id}", "POST /api/notes/{note_id}/pin",
        "POST /api/notes/{note_id}/archive", "POST /api/notes/{note_id}/items/{index}/toggle",
        "POST /api/note-templates", "DELETE /api/note-templates/{template_id}",
    ),
    ("notes.read", "notes.write"): ("POST /api/note-templates/{template_id}/use",),
    ("automations.read",): ("GET /api/tasks", "GET /api/tasks/{task_id}/runs", "GET /api/tasks/runs/recent"),
    (AUTOMATE,): ("POST /api/tasks/{task_id}/pause", "DELETE /api/tasks/{task_id}"),
    (AUTOMATE, CHAT): (
        "POST /api/tasks", "POST /api/tasks/{task_id}/resume", "POST /api/tasks/{task_id}/run",
        "POST /api/tasks/{task_id}/webhook-secret",
    ),
    ("email.read",): (
        "GET /api/email/accounts", "GET /api/email/{account_id}/folders", "GET /api/email/{account_id}/messages",
        "GET /api/email/{account_id}/message/{uid}", "GET /api/email/{account_id}/search", "GET /api/email/rules",
    ),
    ("email.read", CHAT): ("POST /api/email/{account_id}/message/{uid}/ai",),
    ("email.write",): (
        "POST /api/email/accounts", "DELETE /api/email/accounts/{account_id}", "POST /api/email/{account_id}/send",
        "POST /api/email/{account_id}/message/{uid}/reply", "POST /api/email/{account_id}/message/{uid}/mark-read",
        "POST /api/email/{account_id}/message/{uid}/archive", "DELETE /api/email/{account_id}/message/{uid}",
    ),
    ("email.write", AUTOMATE): (
        "POST /api/email/rules", "PATCH /api/email/rules/{rule_id}", "DELETE /api/email/rules/{rule_id}",
    ),
    ("connections.manage",): (
        "GET /api/model-endpoints", "POST /api/model-endpoints/test", "POST /api/model-endpoints",
        "DELETE /api/model-endpoints/{endpoint_id}", "GET /api/discover", "GET /api/model-checks", "POST /api/model-checks",
    ),
    ("hardware.manage",): (
        "GET /api/hardware", "GET /api/hardware/local-server", "GET /api/hardware/ollama",
        "POST /api/hardware/ollama/start", "POST /api/hardware/pull",
    ),
    (MANAGE_ACCOUNTS,): (
        "GET /api/auth/users", "POST /api/auth/users", "PATCH /api/auth/users/{user_id}",
        "POST /api/auth/users/{user_id}/password", "DELETE /api/auth/users/{user_id}",
        "DELETE /api/auth/users/{user_id}/passkeys",
    ),
    (MANAGE_ACCOUNTS, "backup.manage"): (
        "GET /api/auth/ownerless-channels", "PUT /api/auth/ownerless-channels/{channel_id}/owner",
        "DELETE /api/auth/ownerless-channels/{channel_id}",
    ),
    (MANAGE_ROLES,): ("GET /api/roles", "POST /api/roles", "PATCH /api/roles/{role_id}", "DELETE /api/roles/{role_id}"),
    (MANAGE_ROLES, "backup.manage"): ("POST /api/roles/repair",),
    (OWN_KEYS,): (
        "GET /api/app-keys", "GET /api/app-keys/models/{user_id}", "POST /api/app-keys", "PATCH /api/app-keys/{key_id}",
        "DELETE /api/app-keys/{key_id}",
    ),
    ("models.limit",): (
        "GET /api/auth/users/{user_id}/models", "PUT /api/auth/users/{user_id}/models",
        "GET /api/auth/new-account-models", "PUT /api/auth/new-account-models",
    ),
    ("host.control",): (
        "GET /api/browse-dir", "POST /api/mcp/servers", "PATCH /api/mcp/servers/{server_id}",
        "DELETE /api/mcp/servers/{server_id}", "POST /api/mcp/servers/sign-in", "GET /api/admin/data-problems",
        "GET /api/auto-model", "PUT /api/auto-model", "PUT /api/approval-policy",
        "PUT /api/artybox", "GET /api/search-server", "PUT /api/search-server", "POST /api/search-server/test",
        "POST /api/pending-edits/{edit_id}/approve", "POST /api/screen-looks/{request_id}/claim",
        "POST /api/screen-looks/{request_id}/result", "POST /api/control-steps/{request_id}/claim",
        "POST /api/control-steps/{request_id}/result", "POST /api/browser-opens/{request_id}/claim",
        "POST /api/browser-opens/{request_id}/result", "GET /api/comfyui/config", "PUT /api/comfyui/config",
        "POST /api/comfyui/pull-checkpoint", "GET /api/piper/config", "PUT /api/piper/config",
        "POST /api/piper/pull-voice", "POST /api/custom-workflows", "DELETE /api/custom-workflows/{workflow_id}",
    ),
    (MANAGE_WEBHOOKS,): (
        "GET /api/webhooks", "POST /api/webhooks", "PATCH /api/webhooks/{webhook_id}",
        "DELETE /api/webhooks/{webhook_id}", "POST /api/webhooks/{webhook_id}/secret",
        "POST /api/webhooks/{webhook_id}/test", "GET /api/webhooks/{webhook_id}/deliveries",
    ),
    (SEE_ANALYTICS,): ("GET /api/analytics",),
    (MANAGE_PLUGINS,): (
        "GET /api/plugins", "POST /api/plugins/check", "POST /api/plugins", "PATCH /api/plugins/{plugin_id}",
        "DELETE /api/plugins/{plugin_id}",
    ),
    ("backup.manage",): ("GET /api/backup", "POST /api/restore"),
    (FULL_ADMIN_AREA,): (
        "GET /api/arty-devices", "GET /api/arty-devices/status", "GET /api/arty-devices/pending",
        "POST /api/arty-devices/approve", "DELETE /api/arty-devices/{device_id}",
        "POST /api/arty-devices/{device_id}/remote-control", "POST /api/arty-devices/keys",
        "GET /api/arty-cli/sessions", "GET /api/arty-cli/sessions/{session_id}/events",
        "POST /api/arty-cli/sessions/{session_id}/messages", "POST /api/arty-cli/sessions/{session_id}/answers",
        "POST /api/arty-cli/sessions/{session_id}/interrupt", "GET /api/arty-memory", "POST /api/arty-memory/add",
        "POST /api/arty-memory/edit", "POST /api/arty-memory/delete", "GET /api/arty-memory/recent",
        "POST /api/arty-memory/forget-recent", "GET /api/arty-live/held", "POST /api/arty-live/held/{held_id}/undo",
        "GET /api/arty-live/later", "DELETE /api/arty-live/later/{item_id}", "POST /api/arty-live/ratings",
        "DELETE /api/arty-live/ratings/{rating_id}",
    ),
}
TOOL_NEEDS = {
    "manage_memory": ("memory.read", "memory.write"),
    "search_documents": ("knowledge.read", "knowledge.read"),
    "manage_tasks": ("automations.read", AUTOMATE),
    "manage_email": ("email.read", "email.write"),
    "manage_notes": ("notes.read", "notes.write"),
    "search_web": (CHAT, CHAT),
    "ask_user": (CHAT, CHAT),
    "deep_research": (CHAT, CHAT),
    "find_image": (MAKE_MEDIA, MAKE_MEDIA),
    "generate_image": ("media.write", "media.write"),
    "generate_audio": ("media.write", "media.write"),
    "generate_document": ("media.write", "media.write"),
    "generate_video": ("host.control", "host.control"),
    "github_cli": ("host.control", "host.control"),
    "edit_file": ("host.control", "host.control"),
    "run_shell": ("host.control", "host.control"),
    "look_at_screen": ("host.control", "host.control"),
    "open_in_browser": ("host.control", "host.control"),
    "control_my_pc": ("host.control", "host.control"),
}
RULE_ACTION_NEEDS = {
    "mark_read": frozenset({"email.read", "email.write"}),
    "archive": frozenset({"email.read", "email.write"}),
    "delete": frozenset({"email.read", "email.write"}),
    "add_note": frozenset({"email.read", "notes.write"}),
    "ai_summarize_note": frozenset({"email.read", CHAT, "notes.write"}),
}
UNKNOWN_NEED = ""
PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
full_admin_prefixes: list[str] = []


ROUTE_NEEDS = {route: needs for needs, routes in ROUTES_BY_NEED.items() for route in routes}


def _shape(method: str, path: str) -> tuple[str, int]:
    return ("GET" if method == "HEAD" else method), path.count("/")


def _path_pattern(template: str) -> re.Pattern:
    return re.compile("[^/]+".join(re.escape(part) for part in PLACEHOLDER.split(template)))


def _indexed() -> dict[tuple[str, int], list[tuple[re.Pattern, tuple[str, ...]]]]:
    index = defaultdict(list)
    for route, needs in ROUTE_NEEDS.items():
        method, template = route.split(" ", 1)
        index[_shape(method, template)].append((_path_pattern(template), needs))
    return index


_ROUTE_INDEX = _indexed()


def _tidied(path: str) -> str:
    return "/" + posixpath.normpath(re.sub(r"\\|%5c", "/", path, flags=re.IGNORECASE)).lstrip("/").casefold()


def in_full_admin_prefix(path: str) -> bool:
    return bool(full_admin_prefixes) and _tidied(path).startswith(tuple(_tidied(prefix) for prefix in full_admin_prefixes))


def needs_of(method: str, path: str) -> frozenset[str] | None:
    needs = {need for pattern, listed in _ROUTE_INDEX.get(_shape(method, path), ()) if pattern.fullmatch(path)
             for need in listed}
    if in_full_admin_prefix(path):
        needs.add(FULL_ADMIN_AREA)
    return frozenset(needs) or None


def allows(held: frozenset[str], method: str, path: str, signed_in: bool = True) -> bool:
    needs = needs_of(method, path)
    if needs is None:
        return False
    given = (held & EVERYTHING) | {ANYONE} | ({SIGNED_IN} if signed_in else set())
    return needs <= given


def _needs_of_listed_routes_before(path: str, method: str | None) -> list[frozenset[str]]:
    return [frozenset(needs) for (listed_method, _), entries in _ROUTE_INDEX.items() for pattern, needs in entries
            if method in (None, listed_method) and pattern.match(path)]


def is_under_a_closed_route(held: frozenset[str], method: str, path: str) -> bool:
    asked = "GET" if method == "HEAD" else method
    nearby = _needs_of_listed_routes_before(path, asked) or _needs_of_listed_routes_before(path, None)
    return any(not needs <= held | {ANYONE, SIGNED_IN} for needs in nearby)


def need_of_tool(name: str, changes_something: bool) -> str:
    if name.startswith(MCP_TOOL_PREFIX):
        return HOST_CONTROL
    return TOOL_NEEDS.get(name, (UNKNOWN_NEED, UNKNOWN_NEED))[1 if changes_something else 0]


def needs_of_task(tools, mcp_servers) -> frozenset[str]:
    servers = {HOST_CONTROL} if mcp_servers else set()
    return frozenset({AUTOMATE, CHAT} | servers | {need_of_tool(name, False) for name in tools})


def needs_of_rule(action: str) -> frozenset[str]:
    return RULE_ACTION_NEEDS.get(action, frozenset({UNKNOWN_NEED})) | {AUTOMATE}


def labels(names) -> str:
    return ", ".join(PERMISSIONS[name].label if name in PERMISSIONS else str(name) or "something starfire does not know"
                     for name in sorted(names))
