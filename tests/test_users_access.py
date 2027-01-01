from nvr.access import (
    PERM_ARCHIVE_EXPORT,
    PERM_CAMERAS,
    PERM_PTZ,
    PERM_RECORD,
    PERM_SETTINGS,
    ROLE_ADMIN,
    ROLE_OPERATOR,
    ROLE_VIEWER,
    role_allows,
)
from nvr.users import (
    authenticate,
    delete_user,
    disable_auth,
    load_users,
    upsert_user,
)


def test_password_is_hashed_and_checked(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "users.json"
    upsert_user("Даниил", "secret12", ROLE_ADMIN, path)
    raw = path.read_text(encoding="utf-8")
    assert "secret12" not in raw
    assert "password_hash" in raw
    assert authenticate("Даниил", "secret12", path) is not None
    assert authenticate("Даниил", "wrong-password", path) is None
    assert authenticate("нет", "secret12", path) is None


def test_roles_restrict_sensitive_actions():
    assert role_allows(ROLE_ADMIN, PERM_SETTINGS)
    assert role_allows(ROLE_ADMIN, PERM_CAMERAS)
    assert role_allows(ROLE_OPERATOR, PERM_PTZ)
    assert role_allows(ROLE_OPERATOR, PERM_RECORD)
    assert role_allows(ROLE_OPERATOR, PERM_ARCHIVE_EXPORT)
    assert not role_allows(ROLE_OPERATOR, PERM_SETTINGS)
    assert not role_allows(ROLE_OPERATOR, PERM_CAMERAS)
    assert not role_allows(ROLE_VIEWER, PERM_PTZ)
    assert not role_allows(ROLE_VIEWER, PERM_ARCHIVE_EXPORT)
    assert not role_allows(ROLE_VIEWER, PERM_RECORD)
    assert role_allows(None, PERM_SETTINGS)


def test_last_admin_cannot_be_removed(tmp_path):
    path = tmp_path / "users.json"
    upsert_user("admin", "secret12", ROLE_ADMIN, path)
    upsert_user("guard", "secret12", ROLE_VIEWER, path)
    try:
        delete_user("admin", path)
        raised = False
    except ValueError:
        raised = True
    assert raised
    delete_user("guard", path)
    assert [user.username for user in load_users(path)] == ["admin"]


def test_disable_auth_removes_users_file(tmp_path):
    path = tmp_path / "users.json"
    upsert_user("admin", "secret12", ROLE_ADMIN, path)
    disable_auth(path)
    assert not path.exists()
    assert load_users(path) == []


def test_short_password_rejected(tmp_path):
    path = tmp_path / "users.json"
    try:
        upsert_user("admin", "123", ROLE_ADMIN, path)
        raised = False
    except ValueError:
        raised = True
    assert raised
