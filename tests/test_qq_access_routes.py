"""Authentication and owner-immutability tests for the QQ access API."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from flask import Flask

from webui_public.routes import qq


EMPTY_ACCESS = {
    "whitelist": [],
    "blacklist": [],
    "super_users": [],
    "super_groups": [],
}


class QQAccessRouteTest(unittest.TestCase):
    OWNER = "10000001"

    def setUp(self):
        app = Flask(__name__)
        app.secret_key = "test"
        app.register_blueprint(qq.bp)
        self.client = app.test_client()

    def _login(self):
        with self.client.session_transaction() as sess:
            sess["authenticated"] = True

    def test_get_and_post_require_authentication(self):
        self.assertEqual(self.client.get("/api/qq/access").status_code, 401)
        self.assertEqual(
            self.client.post("/api/qq/access", json={}).status_code,
            401,
        )

    def test_authenticated_get_never_exposes_account_metadata(self):
        self._login()
        with (
            mock.patch.object(
                qq.qq_config,
                "load_qq_config",
                return_value={"owner_qq": "OWNER-CANARY", "bot_qq": "BOT-CANARY"},
            ),
            mock.patch.object(
                qq.qq_config, "load_access_lists", return_value=EMPTY_ACCESS,
            ),
        ):
            body = self.client.get("/api/qq/access").get_json()
        self.assertNotIn("owner_qq", body)
        self.assertNotIn("bot_qq", body)
        self.assertNotIn("OWNER-CANARY", str(body))
        self.assertNotIn("BOT-CANARY", str(body))

    def test_owner_cannot_be_added_to_any_user_list(self):
        self._login()
        for field in ("whitelist", "blacklist", "super_users"):
            with self.subTest(field=field), mock.patch.object(
                qq.qq_config, "load_owner_qq", return_value=self.OWNER,
            ):
                response = self.client.post(
                    "/api/qq/access",
                    json={field: [self.OWNER]},
                )
            self.assertEqual(response.status_code, 400)

    def test_super_lists_are_saved_without_owner_metadata_response(self):
        self._login()
        with (
            mock.patch.object(
                qq.qq_config, "load_owner_qq", return_value=self.OWNER,
            ),
            mock.patch.object(qq.qq_config, "save_access_lists") as save,
        ):
            response = self.client.post(
                "/api/qq/access",
                json={
                    "whitelist": ["11111"],
                    "blacklist": ["22222"],
                    "super_users": ["33333"],
                    "super_groups": ["44444"],
                },
            )
        self.assertEqual(response.status_code, 200)
        save.assert_called_once_with(
            ["11111"], ["22222"], ["33333"], ["44444"],
            owner_qq=self.OWNER,
        )
        self.assertNotIn("owner_qq", response.get_json())

    def test_storage_layer_also_rejects_owner(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
            qq.qq_config,
            "_ACCESS_PATH",
            str(Path(tmp) / "qq_access.json"),
        ):
            with self.assertRaises(ValueError):
                qq.qq_config.save_access_lists(
                    [self.OWNER], [], owner_qq=self.OWNER,
                )


if __name__ == "__main__":
    unittest.main()
