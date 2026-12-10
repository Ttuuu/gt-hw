from pathlib import Path
import unittest


ROOT = next(
    path
    for path in Path(__file__).resolve().parents
    if (path / "package.json").exists()
)


class LoginSessionTest(unittest.TestCase):
    def test_login_flow_source_files_exist(self) -> None:
        expected = [
            "src/routes/login.ts",
            "src/services/auth-service.ts",
            "src/repositories/user-repository.ts",
            "src/middleware/auth-middleware.ts",
        ]
        for relative_path in expected:
            self.assertTrue((ROOT / relative_path).is_file(), relative_path)

    def test_session_helpers_exist(self) -> None:
        self.assertTrue((ROOT / "src/utils/token.ts").is_file())
        self.assertTrue((ROOT / "src/utils/password.ts").is_file())


if __name__ == "__main__":
    unittest.main()
