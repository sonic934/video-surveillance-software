"""Локальные пользователи. Пароли хранятся только как PBKDF2-хеш."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from nvr.access import ROLE_ADMIN, ROLES, normalize_role
from nvr.paths import app_data_dir

log = logging.getLogger(__name__)

USERS_NAME = "users.json"
PBKDF2_ITERATIONS = 210_000
MIN_PASSWORD_LEN = 8


@dataclass
class User:
    username: str
    role: str
    salt: str
    password_hash: str
    iterations: int = PBKDF2_ITERATIONS

    def to_dict(self) -> dict:
        return {
            "username": self.username,
            "role": self.role,
            "salt": self.salt,
            "password_hash": self.password_hash,
            "iterations": self.iterations,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "User":
        return cls(
            username=str(data.get("username") or "").strip(),
            role=normalize_role(str(data.get("role") or "")),
            salt=str(data.get("salt") or ""),
            password_hash=str(data.get("password_hash") or ""),
            iterations=int(data.get("iterations") or PBKDF2_ITERATIONS),
        )


def users_path() -> Path:
    return app_data_dir() / USERS_NAME


def hash_password(password: str, salt: bytes | None = None, iterations: int = PBKDF2_ITERATIONS) -> tuple[str, str, int]:
    if salt is None:
        salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return salt.hex(), digest.hex(), iterations


def verify_password(password: str, user: User) -> bool:
    if not user.salt or not user.password_hash:
        return False
    try:
        salt = bytes.fromhex(user.salt)
        expected = bytes.fromhex(user.password_hash)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(user.iterations or PBKDF2_ITERATIONS))
    return hmac.compare_digest(digest, expected)


def load_users(path: Path | None = None) -> list[User]:
    file_path = path or users_path()
    if not file_path.exists():
        return []
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.exception("Повреждён файл пользователей")
        return []
    items = raw.get("users") if isinstance(raw, dict) else raw
    users: list[User] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        user = User.from_dict(item)
        if user.username and user.password_hash and user.salt:
            users.append(user)
    return users


def save_users(users: list[User], path: Path | None = None) -> None:
    file_path = path or users_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"users": [user.to_dict() for user in users]}
    tmp = file_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(file_path)
    try:
        os.chmod(file_path, 0o600)
    except OSError:
        pass


def auth_enabled(path: Path | None = None) -> bool:
    return bool(load_users(path))


def find_user(username: str, path: Path | None = None) -> User | None:
    needle = (username or "").strip().lower()
    for user in load_users(path):
        if user.username.lower() == needle:
            return user
    return None


def authenticate(username: str, password: str, path: Path | None = None) -> User | None:
    user = find_user(username, path)
    if user is None or not verify_password(password, user):
        return None
    return user


def _validate_password(password: str) -> None:
    if len(password or "") < MIN_PASSWORD_LEN:
        raise ValueError(f"Пароль должен быть не короче {MIN_PASSWORD_LEN} символов")


def upsert_user(username: str, password: str, role: str, path: Path | None = None) -> User:
    name = (username or "").strip()
    if not name:
        raise ValueError("Укажите имя пользователя")
    role = normalize_role(role)
    if role not in ROLES:
        raise ValueError("Неизвестная роль")
    users = load_users(path)
    existing = next((item for item in users if item.username.lower() == name.lower()), None)
    if password:
        _validate_password(password)
        salt, digest, iterations = hash_password(password)
    elif existing is not None:
        salt, digest, iterations = existing.salt, existing.password_hash, existing.iterations
    else:
        raise ValueError("Задайте пароль нового пользователя")
    if existing is None:
        user = User(name, role, salt, digest, iterations)
        users.append(user)
    else:
        if existing.role == ROLE_ADMIN and role != ROLE_ADMIN and _admin_count(users) <= 1:
            raise ValueError("Нельзя снять роль последнего администратора")
        existing.username = name
        existing.role = role
        existing.salt = salt
        existing.password_hash = digest
        existing.iterations = iterations
        user = existing
    save_users(users, path)
    return user


def delete_user(username: str, path: Path | None = None) -> None:
    users = load_users(path)
    target = next((item for item in users if item.username.lower() == username.strip().lower()), None)
    if target is None:
        return
    if target.role == ROLE_ADMIN and _admin_count(users) <= 1:
        raise ValueError("Нельзя удалить последнего администратора")
    save_users([item for item in users if item is not target], path)


def disable_auth(path: Path | None = None) -> None:
    """Снимает защиту. Нужен для восстановления, если забыт пароль администратора."""
    file_path = path or users_path()
    if file_path.exists():
        file_path.unlink()


def _admin_count(users: list[User]) -> int:
    return sum(1 for item in users if item.role == ROLE_ADMIN)
