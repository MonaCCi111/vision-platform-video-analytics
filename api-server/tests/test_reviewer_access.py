from __future__ import annotations
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")
from fastapi import HTTPException
from starlette.requests import Request
from src import dependencies
from src.db_models import GlobalRole
from src.routers.cameras import _has_global_camera_access
from src.routers.analytics import _is_admin


class ReviewerAccessTests(unittest.TestCase):
    def user(self, role=GlobalRole.reviewer):
        return SimpleNamespace(global_role=role, permissions=[SimpleNamespace(permission="cameras.delete")],
                               memberships=[], user_id=42)

    def test_extra_permissions_do_not_escalate_reviewer(self):
        user = self.user()
        user.memberships = [SimpleNamespace(user_role="partner_owner", partner=SimpleNamespace(is_active=True))]
        permissions = dependencies.get_effective_permissions(user)
        self.assertTrue({"cameras.view", "analytics.view", "admin.users.view"} <= permissions)
        self.assertTrue(all(permission.endswith(".view") for permission in permissions))
        self.assertNotIn("cameras.delete", permissions)
        self.assertNotIn("routing.create", permissions)

    def test_reviewer_has_global_read_scope(self):
        self.assertTrue(_has_global_camera_access(self.user()))
        self.assertTrue(_is_admin(self.user()))

    def test_protected_mutations_rejected_even_without_permission_dependency(self):
        user = self.user()
        with patch.object(dependencies, "resolve_current_user", return_value=user):
            for method in ("POST", "PUT", "PATCH", "DELETE"):
                request = Request({"type": "http", "headers": [], "method": method, "path": "/api/v1/users/me"})
                with self.subTest(method=method), self.assertRaises(HTTPException) as caught:
                    dependencies.get_current_user(None, None, request)
                self.assertEqual(caught.exception.status_code, 403)
            for method, path in (("GET", "/api/v1/cameras"), ("POST", "/api/v1/auth/logout")):
                request = Request({"type": "http", "headers": [], "method": method, "path": path})
                self.assertIs(dependencies.get_current_user(None, None, request), user)

    def test_admin_write_access_preserved(self):
        user = self.user(GlobalRole.admin)
        with patch.object(dependencies, "resolve_current_user", return_value=user):
            request = Request({"type": "http", "headers": [], "method": "PUT", "path": "/api/v1/cameras/1"})
            self.assertIs(dependencies.get_current_user(None, None, request), user)


if __name__ == "__main__":
    unittest.main()
