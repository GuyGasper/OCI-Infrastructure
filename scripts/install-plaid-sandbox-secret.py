#!/usr/bin/env python3
"""Create the Personal OS Plaid Sandbox Secret without replacing existing credentials."""

import argparse
import base64
import binascii
import json
import os
import subprocess


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kubeconfig", required=True)
    parser.add_argument("--context", required=True)
    args = parser.parse_args()
    keys = ("BUDGET_API_TOKEN", "BUDGET_TOKEN_ENCRYPTION_KEY", "PLAID_CLIENT_ID", "PLAID_SECRET")
    values = {key: os.environ.get(key, "") for key in keys}
    for name, value in values.items():
        if not value or any(not (33 <= ord(char) <= 126) for char in value):
            parser.error(f"Set {name} to a non-empty value without whitespace")
    if len(values["BUDGET_API_TOKEN"]) < 32:
        parser.error("BUDGET_API_TOKEN must have at least 32 characters")
    try:
        key_length = len(base64.b64decode(values["BUDGET_TOKEN_ENCRYPTION_KEY"], validate=True))
    except binascii.Error:
        key_length = 0
    if key_length != 32:
        parser.error("BUDGET_TOKEN_ENCRYPTION_KEY must be Base64-encoded 32 bytes")

    namespace = "personal-os"
    values.update(BUDGET_ENABLED="true", PLAID_ENVIRONMENT="sandbox")
    manifest = {
        "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
        "metadata": {"name": "budget-plaid-credentials", "namespace": namespace},
        "data": {key: base64.b64encode(value.encode()).decode() for key, value in values.items()},
    }
    command = ["kubectl", "--kubeconfig", args.kubeconfig, "--context", args.context, "-n", namespace,
               "create", "--request-timeout=30s", "-f", "-"]
    # The kubectl child only needs its normal environment. Send credentials over stdin rather than flags.
    child_env = {name: value for name, value in os.environ.items() if name not in values}
    try:
        result = subprocess.run(command, input=json.dumps(manifest), text=True, capture_output=True, timeout=40, env=child_env)
    except (OSError, subprocess.TimeoutExpired):
        parser.exit(1, "Could not reach Kubernetes to create the Sandbox Secret.\n")
    if result.returncode:
        if "AlreadyExists" in result.stderr:
            parser.exit(1, "budget-plaid-credentials already exists. Its credentials were preserved.\n")
        parser.exit(1, "Could not create the Sandbox Secret. Check the selected context and Secret write access.\n")
    print(f"Created budget-plaid-credentials in {namespace}. Restart the deployed budgeting API to load the Secret.")


if __name__ == "__main__":
    main()
