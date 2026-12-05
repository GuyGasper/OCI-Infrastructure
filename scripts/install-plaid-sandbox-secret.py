#!/usr/bin/env python3
"""Install or correct the Personal OS Plaid Sandbox credentials."""

import argparse
import base64
import binascii
import json
import os
import subprocess
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener


NAMESPACE = "personal-os"
SECRET_NAME = "budget-plaid-credentials"
PLAID_KEYS = ("PLAID_CLIENT_ID", "PLAID_SECRET")
APP_KEYS = ("BUDGET_API_TOKEN", "BUDGET_TOKEN_ENCRYPTION_KEY")
MANAGED_KEYS = (*APP_KEYS, *PLAID_KEYS, "BUDGET_ENABLED", "PLAID_ENVIRONMENT")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_plaid_keys(values):
    body = {"client_id": values["PLAID_CLIENT_ID"], "secret": values["PLAID_SECRET"],
            "user": {"client_user_id": "personal-os-owner"}, "client_name": "Personal OS", "language": "en",
            "products": ["transactions"], "country_codes": ["US"]}
    request = Request("https://sandbox.plaid.com/link/token/create", json.dumps(body).encode(),
                      {"Content-Type": "application/json", "Plaid-Version": "2020-09-14"}, method="POST")
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=15) as response:
            link_token = json.load(response).get("link_token", "")
            if not isinstance(link_token, str) or not link_token.startswith("link-sandbox-"):
                raise SystemExit("Plaid did not issue a Sandbox Link token. The Kubernetes Secret was left unchanged.")
    except HTTPError as error:
        try:
            with error:
                code = json.load(error).get("error_code")
        except (ValueError, OSError, AttributeError):
            code = None
        if code == "INVALID_API_KEYS":
            raise SystemExit("Plaid rejected the client ID and Sandbox secret (INVALID_API_KEYS). "
                             "Copy both values from the same Plaid team and try again. The Kubernetes Secret was left unchanged.") from None
        raise SystemExit(f"Plaid Sandbox validation returned HTTP {error.code}. The Kubernetes Secret was left unchanged.") from None
    except (URLError, OSError, ValueError, AttributeError):
        raise SystemExit("Could not validate the credentials with Plaid Sandbox. The Kubernetes Secret was left unchanged.") from None


def encoded(value):
    return base64.b64encode(value.encode()).decode()


def secret_update(values):
    # Check the target environment and replace just the two provider keys atomically.
    return [{"op": "test", "path": "/data/PLAID_ENVIRONMENT", "value": encoded("sandbox")},
            *[{"op": "replace", "path": f"/data/{key}", "value": encoded(values[key])} for key in PLAID_KEYS]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kubeconfig", required=True)
    parser.add_argument("--context", required=True)
    parser.add_argument("--update-plaid-keys", action="store_true", help="Replace only the two Plaid keys in the existing Sandbox Secret")
    args = parser.parse_args()
    keys = PLAID_KEYS if args.update_plaid_keys else (*APP_KEYS, *PLAID_KEYS)
    values = {key: os.environ.get(key, "") for key in keys}
    for name, value in values.items():
        if not value or any(not (33 <= ord(char) <= 126) for char in value):
            parser.error(f"Set {name} to a non-empty value without whitespace")
    command = ["kubectl", "--kubeconfig", args.kubeconfig, "--context", args.context, "-n", NAMESPACE, "--request-timeout=30s"]
    if args.update_plaid_keys:
        command += ["patch", "secret", SECRET_NAME, "--type=json", "--patch-file=/dev/stdin", "-o", "name"]
        payload = secret_update(values)
    else:
        if len(values["BUDGET_API_TOKEN"]) < 32:
            parser.error("BUDGET_API_TOKEN must have at least 32 characters")
        try:
            key_length = len(base64.b64decode(values["BUDGET_TOKEN_ENCRYPTION_KEY"], validate=True))
        except binascii.Error:
            key_length = 0
        if key_length != 32:
            parser.error("BUDGET_TOKEN_ENCRYPTION_KEY must be Base64-encoded 32 bytes")
        values.update(BUDGET_ENABLED="true", PLAID_ENVIRONMENT="sandbox")
        payload = {
            "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
            "metadata": {"name": SECRET_NAME, "namespace": NAMESPACE},
            "data": {key: encoded(value) for key, value in values.items()},
        }
        command += ["create", "-f", "-"]
    validate_plaid_keys(values)
    # The kubectl child only needs its normal environment. Send credentials over stdin rather than flags.
    child_env = {name: value for name, value in os.environ.items() if name not in MANAGED_KEYS}
    try:
        result = subprocess.run(command, input=json.dumps(payload), text=True, capture_output=True, timeout=40, env=child_env)
    except (OSError, subprocess.TimeoutExpired):
        parser.exit(1, "Could not reach Kubernetes to configure the Sandbox Secret.\n")
    if result.returncode:
        if "AlreadyExists" in result.stderr:
            parser.exit(1, f"{SECRET_NAME} already exists. Use --update-plaid-keys to correct only the Plaid keys.\n")
        if args.update_plaid_keys:
            parser.exit(1, f"Could not update {SECRET_NAME}. Check Secret write access and that the current Secret is set to Sandbox.\n")
        parser.exit(1, "Could not create the Sandbox Secret. Check the selected context and Secret write access.\n")
    action = "Updated the Plaid keys in" if args.update_plaid_keys else "Created"
    print(f"{action} {SECRET_NAME} in {NAMESPACE}. Restart the deployed budgeting API to load the Secret.")


if __name__ == "__main__":
    main()
