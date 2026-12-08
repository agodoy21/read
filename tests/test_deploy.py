"""What a server needs: a health check, and one place for what must be kept."""

import subprocess
import sys
from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from readily.cli import build_parser, main
from readily.config import DATABASE
from readily.demo import seed
from readily.web.app import create_app


def test_the_health_check_answers_and_there_is_no_sign_in(store, library, tmp_path, monkeypatch):
    monkeypatch.setenv("READILY_PASSWORD", "left over on the host")  # a setting from before means nothing now
    seed(store, library)
    client = TestClient(create_app(store, data=tmp_path))
    assert client.get("/healthz").json() == {"ok": True}
    assert client.get("/").status_code == 200 and "www-authenticate" not in client.get("/").headers


def test_it_serves_where_it_is_told_and_says_so_when_that_is_beyond_this_machine(tmp_path, monkeypatch, caplog):
    served = {}
    monkeypatch.setattr("readily.cli.load_keys", lambda: None)
    monkeypatch.setattr("uvicorn.run", lambda app, **where: served.update(where))  # the server itself is not started
    main(["--db", str(tmp_path / "t.sqlite"), "serve", "--host", "0.0.0.0", "--port", "10000"])
    assert served == {"host": "0.0.0.0", "port": 10000}
    assert "anyone with the address" in caplog.text  # there is no sign-in, and the log says so

    caplog.clear()
    main(["--db", str(tmp_path / "t.sqlite"), "serve"])
    assert served == {"host": "127.0.0.1", "port": 8787} and "anyone" not in caplog.text  # on her own machine there is nothing to say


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
    assert "READILY_PASSWORD" not in settings  # there is no sign-in
    assert all(settings[key] == {"key": key, "sync": False} for key in ("ANTHROPIC_API_KEY", "TYPESAFE_API_KEY"))  # no secret is written down
