import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError


spec = importlib.util.spec_from_file_location("sandbox_secret", Path(__file__).with_name("install-plaid-sandbox-secret.py"))
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class SandboxSecretTest(unittest.TestCase):
    values = {"PLAID_CLIENT_ID": "fixture-client", "PLAID_SECRET": "fixture-secret"}
    args = ["installer", "--kubeconfig", "test-config", "--context", "test-context", "--update-plaid-keys"]

    def test_rejected_credentials_leave_kubernetes_untouched_and_output_safe(self):
        response = json.dumps({"error_code": "INVALID_API_KEYS", "error_message": "fixture-secret"}).encode()
        error = HTTPError("https://sandbox.plaid.com/link/token/create", 400, "Bad Request", {}, io.BytesIO(response))
        with (patch.dict(installer.os.environ, self.values, clear=True), patch.object(sys, "argv", self.args),
              patch.object(installer, "build_opener") as opener, patch.object(installer.subprocess, "run") as kubectl):
            opener.return_value.open.side_effect = error
            with self.assertRaisesRegex(SystemExit, "INVALID_API_KEYS") as raised:
                installer.main()
            self.assertNotIn("fixture-secret", str(raised.exception))
            kubectl.assert_not_called()

    def test_repairs_just_the_plaid_pair_and_guards_the_environment(self):
        response = io.BytesIO(b'{"link_token":"link-sandbox-fixture"}')
        env = dict(self.values, BUDGET_API_TOKEN="keep-existing-access", BUDGET_TOKEN_ENCRYPTION_KEY="keep-existing-key")
        with (patch.dict(installer.os.environ, env, clear=True), patch.object(sys, "argv", self.args),
              patch.object(installer, "build_opener") as opener, patch.object(installer.subprocess, "run") as kubectl,
              patch("sys.stdout", new_callable=io.StringIO) as output):
            opener.return_value.open.return_value = response
            kubectl.return_value = subprocess.CompletedProcess([], 0)
            installer.main()
            self.assertIn("Updated the Plaid keys", output.getvalue())
            self.assertNotIn("link-sandbox-fixture", output.getvalue())
        command = kubectl.call_args.args[0]
        options = kubectl.call_args.kwargs
        self.assertIn("--patch-file=/dev/stdin", command)
        self.assertIn("budget-plaid-credentials", command)
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual("https://sandbox.plaid.com/link/token/create", request.full_url)
        update = json.loads(options["input"])
        self.assertEqual({"op": "test", "path": "/data/PLAID_ENVIRONMENT", "value": "c2FuZGJveA=="}, update[0])
        self.assertEqual([("replace", "/data/PLAID_CLIENT_ID"), ("replace", "/data/PLAID_SECRET")],
                         [(item["op"], item["path"]) for item in update[1:]])
        self.assertFalse(set(env).intersection(options["env"]))


if __name__ == "__main__":
    unittest.main()
