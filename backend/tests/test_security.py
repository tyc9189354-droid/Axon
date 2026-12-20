"""Offline contract tests for security primitives (stdlib unittest)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.security import (
    ALLOWED_CORS_ORIGINS,
    WorkspacePathError,
    is_allowed_origin,
    resolve_workspace_path,
    verify_bearer_token,
    verify_session_token,
)


class WorkspacePathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base / "workspace"
        self.root.mkdir()
        self.documents = self.root / "documents"
        self.documents.mkdir()
        self.file = self.documents / "註記.txt"
        self.file.write_text("test", encoding="utf-8")
        self.outside = self.base / "workspace-other"
        self.outside.mkdir()
        (self.outside / "outside.txt").write_text("outside", encoding="utf-8")

    def test_normalizes_valid_path(self) -> None:
        self.assertEqual(
            resolve_workspace_path(self.root, "documents//./註記.txt", require_exists=True),
            self.file,
        )

    def test_missing_path_for_future_creation(self) -> None:
        self.assertEqual(
            resolve_workspace_path(self.root, "projects/new/result.txt"),
            self.root / "projects/new/result.txt",
        )

    def test_require_exists_rejects_missing(self) -> None:
        with self.assertRaises(WorkspacePathError):
            resolve_workspace_path(self.root, "missing", require_exists=True)

    def test_rejects_absolute_traversal_and_windows_escapes(self) -> None:
        for path in (
            "", ".", "./", "../workspace-other/outside.txt", "documents/../x",
            "/etc/passwd", "//host/share/file", r"\windows\system.ini",
            r"C:\Windows\system.ini", "C:/Windows/system.ini", "C:relative",
            r"\\host\share\file", r"\\?\C:\Windows", "documents\\..\\x",
            "documents/file.txt:secret", "documents/NUL.txt", "documents/com1",
            "documents/PRN", "documents/LPT9.txt", "documents/CON .txt",
            "documents/trailing.", "documents/trailing ", "documents/a?b",
            "documents/a\x00b", "documents/a\nb", "documents/a\x7fb",
        ):
            with self.subTest(path=path), self.assertRaises(WorkspacePathError):
                resolve_workspace_path(self.root, path)

    def test_rejects_parent_that_is_regular_file(self) -> None:
        with self.assertRaises(WorkspacePathError):
            resolve_workspace_path(self.root, "documents/註記.txt/child")

    def test_rejects_missing_or_non_directory_root(self) -> None:
        for root in (self.base / "missing-root", self.file):
            with self.subTest(root=root), self.assertRaises(WorkspacePathError):
                resolve_workspace_path(root, "child")

    def _symlink(self, link: Path, target: Path, *, directory: bool = False) -> None:
        try:
            link.symlink_to(target, target_is_directory=directory)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"Symlinks unavailable on this runner: {type(exc).__name__}")

    def test_internal_symlink_is_resolved(self) -> None:
        self._symlink(self.root / "inside", self.documents, directory=True)
        self.assertEqual(
            resolve_workspace_path(self.root, "inside/註記.txt", require_exists=True),
            self.file,
        )

    def test_external_file_and_directory_symlinks_are_rejected(self) -> None:
        self._symlink(self.root / "outside-file", self.outside / "outside.txt")
        self._symlink(self.root / "outside-dir", self.outside, directory=True)
        for path in ("outside-file", "outside-dir/outside.txt", "outside-dir/new.txt"):
            with self.subTest(path=path), self.assertRaises(WorkspacePathError):
                resolve_workspace_path(self.root, path)

    def test_rejects_external_prefix_even_if_later_reenters(self) -> None:
        self._symlink(self.root / "outside-dir", self.outside, directory=True)
        self._symlink(self.outside / "back", self.documents, directory=True)
        with self.assertRaises(WorkspacePathError):
            resolve_workspace_path(self.root, "outside-dir/back/註記.txt")

    def test_dangling_external_symlink_is_rejected(self) -> None:
        self._symlink(self.root / "dangling", self.outside / "missing.txt")
        with self.assertRaises(WorkspacePathError):
            resolve_workspace_path(self.root, "dangling")

    def test_symlink_to_workspace_root_is_rejected(self) -> None:
        self._symlink(self.root / "alias-root", self.root, directory=True)
        with self.assertRaises(WorkspacePathError):
            resolve_workspace_path(self.root, "alias-root")

    def test_symlink_loop_is_rejected(self) -> None:
        self._symlink(self.root / "loop", self.root / "loop")
        with self.assertRaises(WorkspacePathError):
            resolve_workspace_path(self.root, "loop")

    def test_error_does_not_echo_user_path(self) -> None:
        with self.assertRaises(WorkspacePathError) as caught:
            resolve_workspace_path(self.root, "/private/user-sensitive-path")
        self.assertNotIn("user-sensitive-path", str(caught.exception))


class AuthenticationTests(unittest.TestCase):
    # Deliberately synthetic unit-test fixture, never a credential.
    fixture = "test-only_token-42"

    def test_correct_session_token(self) -> None:
        self.assertTrue(verify_session_token(self.fixture, self.fixture))

    def test_token_validation_fails_closed(self) -> None:
        for provided, expected in (
            (None, self.fixture), ("", self.fixture), (self.fixture, None),
            (self.fixture, ""), ("", ""), (None, None), ("mismatch", self.fixture),
            (self.fixture.upper(), self.fixture), (self.fixture + " ", self.fixture),
            ("invalid\n", "invalid\n"), ("非ASCII", "非ASCII"),
            ("comma,joined", "comma,joined"),
        ):
            with self.subTest(provided=provided, expected=expected):
                self.assertFalse(verify_session_token(provided, expected))

    def test_constant_time_comparison_used(self) -> None:
        with patch("app.security.auth.hmac.compare_digest", return_value=False) as compare:
            self.assertFalse(verify_session_token(self.fixture, self.fixture))
            compare.assert_called_once_with(self.fixture.encode("ascii"), self.fixture.encode("ascii"))

    def test_valid_authorization_header(self) -> None:
        self.assertTrue(verify_bearer_token(f"Bearer {self.fixture}", self.fixture))
        self.assertTrue(verify_bearer_token(f"bEaReR  {self.fixture}", self.fixture))

    def test_invalid_authorization_header(self) -> None:
        for header in (
            None, "", self.fixture, "Bearer", "Bearer ", f"Basic {self.fixture}",
            f"Bearer\t{self.fixture}", f" Bearer {self.fixture}", f"Bearer {self.fixture} ",
            f"Bearer {self.fixture}, Bearer {self.fixture}", "Bearer wrong",
        ):
            with self.subTest(header=header):
                self.assertFalse(verify_bearer_token(header, self.fixture))
        self.assertFalse(verify_bearer_token(f"Bearer {self.fixture}", None))

    def test_exact_allowed_origins(self) -> None:
        self.assertEqual(
            set(ALLOWED_CORS_ORIGINS),
            {"tauri://localhost", "http://tauri.localhost", "http://localhost:1420"},
        )
        for origin in ALLOWED_CORS_ORIGINS:
            self.assertTrue(is_allowed_origin(origin))
        for origin in (
            None, "", "null", "*", "http://localhost", "http://localhost:1421",
            "https://localhost:1420", "http://localhost:1420/", "http://127.0.0.1:1420",
            "http://tauri.localhost.attacker.test", "tauri://localhost.attacker.test",
        ):
            with self.subTest(origin=origin):
                self.assertFalse(is_allowed_origin(origin))


if __name__ == "__main__":
    unittest.main()
