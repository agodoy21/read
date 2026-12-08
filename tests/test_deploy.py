"""What a server needs: a health check, one place for what must be kept, and a password for whoever wants one."""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from readily.cli import build_parser, main
from readily.config import DATABASE
from readily.demo import seed
from readily.web.app import create_app
from readily.web.gate import knows


@pytest.fixture
def client(store, library, tmp_path) -> TestClient:
    seed(store, library)
    return TestClient(create_app(store, data=tmp_path, password="open sesame"), follow_redirects=False)


def test_with_a_password_every_page_asks_for_it_and_the_health_check_does_not(client):
    refused = client.get("/")
    assert refused.status_code == 401 and refused.headers["www-authenticate"].startswith('Basic realm="Readily"')
    assert client.get("/static/style.css").status_code == 401 and client.post("/reviews").status_code == 401  # nothing is left outside
    assert client.get("/", auth=("anyone", "wrong")).status_code == 401
    assert "Readiness" in client.get("/", auth=("anyone", "open sesame")).text  # one password, any name
    assert client.get("/healthz").json() == {"ok": True}


def test_without_a_password_the_app_is_open_as_it_is_on_her_own_machine(store, library, tmp_path):
    seed(store, library)
    assert TestClient(create_app(store, data=tmp_path)).get("/").status_code == 200


def test_only_a_well_formed_header_with_the_password_is_let_in():
    assert knows("Basic YTpvcGVuIHNlc2FtZQ==", "open sesame")  # "a:open sesame"
    assert not knows("Basic YTpvcGVuIHNlc2FtZQ==", "open sesame!") and not knows("Bearer open sesame", "open sesame")
    assert not knows("Basic not-base64!", "open sesame") and not knows("", "open sesame")


def test_it_serves_where_it_is_told_and_says_so_when_that_is_beyond_this_machine_with_no_password(tmp_path, monkeypatch, caplog):
    served = {}
    monkeypatch.setattr("readily.cli.load_keys", lambda: None)
    monkeypatch.setattr("uvicorn.run", lambda app, **where: served.update(where))  # the server itself is not started
    monkeypatch.delenv("READILY_PASSWORD", raising=False)
    main(["--db", str(tmp_path / "t.sqlite"), "serve", "--host", "0.0.0.0", "--port", "10000"])
    assert served == {"host": "0.0.0.0", "port": 10000}
    assert "with no password" in caplog.text and "READILY_PASSWORD" in caplog.text  # her choice, and it is in the log

    caplog.clear()
    main(["--db", str(tmp_path / "t.sqlite"), "serve"])
    assert served == {"host": "127.0.0.1", "port": 8787} and "password" not in caplog.text  # on her own machine there is nothing to say


def test_what_must_be_kept_lives_in_one_place_named_by_the_environment():
    assert build_parser().parse_args(["serve"]).db == str(DATABASE) == "readily.sqlite"  # here, unless told otherwise
    asked = "from readily import config; print(config.DATABASE, config.DATA, config.TRIALS)"
    told = subprocess.run([sys.executable, "-c", asked], env={"READILY_HOME": "/var/readily", "PYTHONPATH": "."}, capture_output=True, text=True, check=True)
    assert told.stdout.split() == ["/var/readily/readily.sqlite", "/var/readily/data", "/var/readily/data/trials"]


def test_the_blueprint_starts_the_app_the_way_the_app_expects():
    (service,) = yaml.safe_load(Path("render.yaml").read_text())["services"]
    assert "--host 0.0.0.0 --port $PORT" in service["startCommand"] and service["healthCheckPath"] == "/healthz"
    settings = {entry["key"]: entry for entry in service["envVars"]}
    assert settings["READILY_HOME"]["value"] == service["disk"]["mountPath"]  # what is kept is kept on the disk
    assert "READILY_PASSWORD" not in settings  # no password is asked for unless she adds one
    assert all(settings[key] == {"key": key, "sync": False} for key in ("ANTHROPIC_API_KEY", "TYPESAFE_API_KEY"))  # no secret is written down
