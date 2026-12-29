"""Роли и права доступа."""

from __future__ import annotations

ROLE_ADMIN = "admin"
ROLE_OPERATOR = "operator"
ROLE_VIEWER = "viewer"
ROLES = (ROLE_ADMIN, ROLE_OPERATOR, ROLE_VIEWER)

ROLE_LABELS = {
    ROLE_ADMIN: "Администратор",
    ROLE_OPERATOR: "Оператор",
    ROLE_VIEWER: "Наблюдатель",
}

PERM_SETTINGS = "settings"
PERM_CAMERAS = "cameras"
PERM_USERS = "users"
PERM_ARCHIVE_EXPORT = "archive_export"
PERM_ARCHIVE_DELETE = "archive_delete"
PERM_PTZ = "ptz"
PERM_RECORD = "record"
PERM_SNAPSHOT = "snapshot"
PERM_LIVE = "live"
PERM_ARCHIVE_VIEW = "archive_view"

_ROLE_PERMS = {
    ROLE_ADMIN: {
        PERM_SETTINGS,
        PERM_CAMERAS,
        PERM_USERS,
        PERM_ARCHIVE_EXPORT,
        PERM_ARCHIVE_DELETE,
        PERM_PTZ,
        PERM_RECORD,
        PERM_SNAPSHOT,
        PERM_LIVE,
        PERM_ARCHIVE_VIEW,
    },
    ROLE_OPERATOR: {
        PERM_ARCHIVE_EXPORT,
        PERM_PTZ,
        PERM_RECORD,
        PERM_SNAPSHOT,
        PERM_LIVE,
        PERM_ARCHIVE_VIEW,
    },
    ROLE_VIEWER: {
        PERM_SNAPSHOT,
        PERM_LIVE,
        PERM_ARCHIVE_VIEW,
    },
}


def normalize_role(role: str) -> str:
    value = (role or "").strip().lower()
    return value if value in ROLES else ROLE_VIEWER


def role_allows(role: str | None, permission: str) -> bool:
    """Без роли доступ полный: защита ещё не включена."""
    if not role:
        return True
    return permission in _ROLE_PERMS.get(normalize_role(role), set())
