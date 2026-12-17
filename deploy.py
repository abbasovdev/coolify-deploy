#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

SERVER = "localhost"
ENVIRONMENT = "production"
POLL_SECONDS = 5
DEPLOY_TIMEOUT_SECONDS = 15 * 60
READ_ATTEMPTS = 5
RUNNING = {"queued", "in_progress"}


class DeployError(Exception):
    pass


class Coolify:
    def __init__(self, url, token):
        self.api = f"{url.rstrip('/')}/api/v1"
        self.token = token

    def get(self, path):
        for attempt in range(1, READ_ATTEMPTS + 1):
            try:
                return self.send("GET", path)
            except HTTPError as error:
                if error.code < 500 and error.code != 429 or attempt == READ_ATTEMPTS:
                    raise DeployError(describe("GET", path, error)) from error
            except (URLError, TimeoutError) as error:
                if attempt == READ_ATTEMPTS:
                    raise DeployError(f"GET {path}: {error}") from error
            time.sleep(POLL_SECONDS)

    def write(self, method, path, body):
        try:
            return self.send(method, path, body)
        except HTTPError as error:
            raise DeployError(describe(method, path, error)) from error
        except (URLError, TimeoutError) as error:
            raise DeployError(f"{method} {path}: {error}") from error

    def send(self, method, path, body=None):
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json", "Content-Type": "application/json"}
        data = None if body is None else json.dumps(body).encode()
        with urlopen(Request(self.api + path, data, headers, method=method), timeout=60) as response:
            return json.load(response)


def describe(method, path, error):
    return f"{method} {path}: HTTP {error.code} {error.read().decode(errors='replace')[:1000]}"


def only(items, what):
    if len(items) != 1:
        raise DeployError(f"expected exactly one {what} in Coolify, found {len(items)}")
    return items[0]


def app_settings(config, branch, commit):
    return {
        "git_branch": branch,
        "git_commit_sha": commit,
        "domains": ",".join(config["domains"]),
        "ports_exposes": str(config["port"]),
        "health_check_enabled": True,
        "health_check_path": config.get("health_check_path", "/"),
        "is_auto_deploy_enabled": False,
    }


def find_or_create_project(coolify, name):
    matches = [project for project in coolify.get("/projects") if project["name"] == name]
    if matches:
        return only(matches, f"project named {name}")["uuid"]
    print(f"Creating project {name}")
    return coolify.write("POST", "/projects", {"name": name})["uuid"]


def create_app(coolify, repository, settings):
    name = repository.split("/")[1]
    server = only([server for server in coolify.get("/servers") if server["name"] == SERVER], f"server named {SERVER}")
    github_app = only([app for app in coolify.get("/github-apps") if not app["is_public"]], "private GitHub App")
    project = find_or_create_project(coolify, name)
    print(f"Creating app {name}")
    return coolify.write("POST", "/applications/private-github-app", {
        "project_uuid": project,
        "environment_name": ENVIRONMENT,
        "server_uuid": server["uuid"],
        "github_app_uuid": github_app["uuid"],
        "git_repository": repository,
        "build_pack": "dockerfile",
        "name": name,
        **settings,
    })["uuid"]


def save_app(coolify, repository, settings):
    matches = [app for app in coolify.get("/applications") if app["git_repository"].lower() == repository.lower()]
    if not matches:
        return create_app(coolify, repository, settings)
    uuid = only(matches, f"app for {repository}")["uuid"]
    print(f"Updating app {repository}")
    coolify.write("PATCH", f"/applications/{uuid}", settings)
    return uuid


def deploy(coolify, uuid):
    started = coolify.write("POST", "/deploy", {"uuid": uuid})["deployments"][0]
    if "deployment_uuid" not in started:
        raise DeployError(started["message"])
    deadline = time.monotonic() + DEPLOY_TIMEOUT_SECONDS
    shown = None
    while time.monotonic() < deadline:
        status = coolify.get(f"/deployments/{started['deployment_uuid']}")["status"]
        if status != shown:
            print(f"Deployment {status}", flush=True)
            shown = status
        if status == "finished":
            return
        if status not in RUNNING:
            raise DeployError(f"deployment {status}, open the app in Coolify to see its log")
        time.sleep(POLL_SECONDS)
    raise DeployError(f"deployment still {shown} after {DEPLOY_TIMEOUT_SECONDS // 60} minutes")


def main():
    token = os.environ.get("COOLIFY_TOKEN")
    if not token:
        raise DeployError("COOLIFY_TOKEN is empty, add it with: gh secret set COOLIFY_TOKEN")
    config = json.loads(Path(sys.argv[1]).read_text())
    coolify = Coolify(os.environ["COOLIFY_URL"], token)
    settings = app_settings(config, os.environ["GITHUB_REF_NAME"], os.environ["GITHUB_SHA"])
    deploy(coolify, save_app(coolify, os.environ["GITHUB_REPOSITORY"], settings))
    print("Live at " + ", ".join(config["domains"]))


if __name__ == "__main__":
    try:
        main()
    except DeployError as error:
        sys.exit(f"Deploy failed: {error}")
