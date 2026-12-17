import json, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import deploy

REPOSITORY = "owner/app"
CONFIG = {"domains": ["https://app.example.com", "https://www.example.com"], "port": 80}


class FakeCoolify:
    def __init__(self):
        self.projects, self.apps, self.calls, self.failures = [], [], [], []
        self.statuses = ["queued", "in_progress", "finished"]
        self.github_apps = [{"uuid": "public", "is_public": True}, {"uuid": "private", "is_public": False}]

    def handle(self, method, path, body):
        self.calls.append((method, path, body))
        if self.failures:
            return self.failures.pop(0), {"message": "failed"}
        if (method, path) == ("GET", "/projects"):
            return 200, self.projects
        if (method, path) == ("POST", "/projects"):
            self.projects.append({"uuid": "project", **body})
            return 201, {"uuid": "project"}
        if (method, path) == ("GET", "/servers"):
            return 200, [{"uuid": "server", "name": "localhost"}]
        if (method, path) == ("GET", "/github-apps"):
            return 200, self.github_apps
        if (method, path) == ("GET", "/applications"):
            return 200, self.apps
        if (method, path) == ("POST", "/applications/private-github-app"):
            self.apps.append({"uuid": "app", **body})
            return 201, {"uuid": "app"}
        if (method, path) == ("PATCH", "/applications/app"):
            self.apps[0].update(body)
            return 200, {"uuid": "app"}
        if (method, path) == ("POST", "/deploy"):
            return 200, {"deployments": [{"message": "queued", "resource_uuid": body["uuid"], "deployment_uuid": "deployment"}]}
        if (method, path) == ("GET", "/deployments/deployment"):
            return 200, {"status": self.statuses.pop(0)}
        return 404, {"message": "Not found."}


@pytest.fixture
def fake(monkeypatch, tmp_path):
    fake = FakeCoolify()

    class Handler(BaseHTTPRequestHandler):
        def respond(self):
            assert self.headers["Authorization"] == "Bearer secret-token"
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length)) if length else None
            status, answer = fake.handle(self.command, self.path.removeprefix("/api/v1"), body)
            self.send_response(status)
            self.end_headers()
            self.wfile.write(json.dumps(answer).encode())

        do_GET = do_POST = do_PATCH = respond

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    config = tmp_path / "coolify.json"
    config.write_text(json.dumps(CONFIG))
    monkeypatch.setattr(deploy, "POLL_SECONDS", 0)
    monkeypatch.setattr(deploy.sys, "argv", ["deploy.py", str(config)])
    for name, value in {
        "COOLIFY_TOKEN": "secret-token",
        "COOLIFY_URL": f"http://127.0.0.1:{server.server_port}",
        "GITHUB_REPOSITORY": REPOSITORY,
        "GITHUB_REF_NAME": "main",
        "GITHUB_SHA": "abc123",
    }.items():
        monkeypatch.setenv(name, value)
    yield fake
    server.shutdown()
    server.server_close()


def test_first_run_creates_and_deploys(fake, capsys):
    deploy.main()
    app = fake.apps[0]
    assert app["git_repository"] == REPOSITORY
    assert app["git_commit_sha"] == "abc123"
    assert app["domains"] == "https://app.example.com,https://www.example.com"
    assert app["ports_exposes"] == "80"
    assert app["github_app_uuid"] == "private"
    assert app["is_auto_deploy_enabled"] is False
    assert "Live at" in capsys.readouterr().out


def test_second_run_updates_the_same_app(fake, monkeypatch):
    deploy.main()
    fake.statuses = ["finished"]
    monkeypatch.setenv("GITHUB_SHA", "def456")
    deploy.main()
    assert len(fake.apps) == len(fake.projects) == 1
    assert fake.apps[0]["git_commit_sha"] == "def456"


@pytest.mark.parametrize("status", ["failed", "cancelled-by-user", "skipped"])
def test_unsuccessful_deployment_fails(fake, status):
    fake.statuses = ["in_progress", status]
    with pytest.raises(deploy.DeployError, match=status):
        deploy.main()


def test_reads_are_retried(fake):
    fake.failures = [503, 429]
    deploy.main()
    assert len(fake.apps) == 1


def test_rejected_token_is_reported_without_retry(fake):
    fake.failures = [401]
    with pytest.raises(deploy.DeployError, match="401"):
        deploy.main()
    assert len(fake.calls) == 1


def test_missing_token(fake, monkeypatch):
    monkeypatch.setenv("COOLIFY_TOKEN", "")
    with pytest.raises(deploy.DeployError, match="COOLIFY_TOKEN"):
        deploy.main()
    assert fake.calls == []


def test_several_github_apps_are_ambiguous(fake):
    fake.github_apps.append({"uuid": "other", "is_public": False})
    with pytest.raises(deploy.DeployError, match="found 2"):
        deploy.main()
    assert fake.projects == []
