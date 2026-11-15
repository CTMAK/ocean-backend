"""Check sharing over HTTP with two local Ocean sessions on a dedicated VM fixture."""

import argparse
import os
import time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2


def request(client, method, path, expected, *, key=None, **kwargs):
    headers = {} if method == "GET" else {"Idempotency-Key": key or str(uuid4())}
    response = client.request(method, path, headers=headers, **kwargs)
    if response.status_code != expected:
        raise RuntimeError(f"{method} {path}: HTTP {response.status_code}, trace={response.headers.get('X-Trace-Id')}")
    return response.json() if expected != 204 else None


def wait_for(client, accepted):
    url = accepted["status_url"]
    if not url.startswith("/api/v1/operations/"):
        raise RuntimeError("Unexpected polling URL")
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        operation = request(client, "GET", url, 200)
        if operation["status"] == "Succeeded":
            return operation["result"]
        if operation["status"] in {"Failed", "RecoveryRequired"}:
            raise RuntimeError(f"{operation['status']}: trace={operation['trace_id']}")
        time.sleep(0.5)
    raise RuntimeError("Operation polling timed out")


def smoke(owner, guest):
    project = wait_for(owner, request(owner, "POST", "/api/v1/projects", 202,
                       json={"name": f"backend-vm-sharing-{uuid4().hex}", "quota_policy": "test"}))
    project_path = f"/api/v1/projects/{project['project_id']}"
    request(guest, "GET", project_path, 404)
    invitation = request(owner, "POST", project_path + "/invites", 201, json={"role": "reader"})
    request(guest, "POST", "/api/v1/project-invites/accept", 200, json={"token": invitation["token"]})
    if request(guest, "GET", project_path, 200)["role"] != "reader":
        raise RuntimeError("Unexpected initial project role")
    file_path = project_path + "/files/content?path=shared.txt"
    file = {"content": "T2NlYW4gZml4dHVyZQo=", "expected_revision": None}
    request(guest, "PUT", file_path, 403, json=file)
    member = request(owner, "GET", project_path + "/members", 200)["items"][0]
    member_path = project_path + "/members/" + member["id"]
    request(owner, "PUT", member_path, 204, json={"role": "editor"})
    operation = request(guest, "PUT", file_path, 202, json=file)
    wait_for(guest, operation)
    request(guest, "GET", file_path, 200)
    request(owner, "DELETE", member_path, 204)
    request(guest, "GET", file_path, 404)
    request(guest, "GET", operation["status_url"], 404)
    print("PASS sharing, role change and revocation", project["project_id"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    target = urlsplit(args.url)
    if target.scheme != "https" and (target.scheme != "http" or target.hostname not in {"localhost", "127.0.0.1"}):
        parser.error("Use HTTPS or a local HTTP endpoint")
    try:
        options = {"base_url": args.url, "follow_redirects": False, "timeout": 15, "trust_env": False}
        owner = {"Authorization": "Bearer " + os.environ["OCEAN_TEST_BEARER"]}
        guest = {"Authorization": "Bearer " + os.environ["OCEAN_TEST_GUEST_BEARER"]}
        with httpx2.Client(**options, headers=owner) as first, httpx2.Client(**options, headers=guest) as second:
            smoke(first, second)
    except (KeyError, httpx2.HTTPError, RuntimeError) as error:
        parser.exit(1, (str(error) if isinstance(error, RuntimeError) else "VM sharing smoke failed") + "\n")


if __name__ == "__main__":
    main()
