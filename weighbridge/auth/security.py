"""Authentication, scrypt password hashing, and role-based access control."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
import hmac
import secrets


class Role(StrEnum):
    ADMIN = "ADMIN"
    OPERATOR = "OPERATOR"
    VIEWER = "VIEWER"


class Permission(StrEnum):
    VIEW_DASHBOARD = "view_dashboard"
    WEIGH_TRUCK = "weigh_truck"
    MANUAL_WEIGHMENT = "manual_weighment"
    EDIT_FINALIZED_RECORD = "edit_finalized_record"
    DELETE_RECORD = "delete_record"
    REVIEW_FLAGGED = "review_flagged"
    MANAGE_MASTER_DATA = "manage_master_data"
    MANAGE_SETTINGS = "manage_settings"
    MANAGE_USERS = "manage_users"
    VERIFY_AUDIT = "verify_audit"
    EXPORT_REPORTS = "export_reports"
    RUN_BACKUP = "run_backup"


ROLE_PERMISSIONS: dict[Role, set[Permission]] = {
    Role.ADMIN: set(Permission),
    Role.OPERATOR: {
        Permission.VIEW_DASHBOARD,
        Permission.WEIGH_TRUCK,
        Permission.MANUAL_WEIGHMENT,
        Permission.MANAGE_MASTER_DATA,
        Permission.EXPORT_REPORTS,
    },
    Role.VIEWER: {
        Permission.VIEW_DASHBOARD,
        Permission.EXPORT_REPORTS,
    },
}


@dataclass(frozen=True)
class UserSession:
    user_id: int
    username: str
    full_name: str
    role: Role

    def has_permission(self, permission: Permission) -> bool:
        return permission in ROLE_PERMISSIONS.get(self.role, set())


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password using memory-hard scrypt KDF with per-user random salt."""
    if not password:
        raise ValueError("Password cannot be empty.")
    salt_bytes = salt if salt is not None else secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt_bytes,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return f"scrypt${salt_bytes.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored scrypt hash."""
    try:
        scheme, salt_hex, hash_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt_bytes = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False

    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt_bytes,
        n=2**14,
        r=8,
        p=1,
        dklen=32,
    )
    return hmac.compare_digest(derived, expected)
