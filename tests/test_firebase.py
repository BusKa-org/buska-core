import json

import firebase_admin
import pytest

from buska_core import firebase
from buska_core.config import Settings


@pytest.fixture()
def calls(monkeypatch):
    calls = []
    monkeypatch.setattr(firebase_admin, "_apps", {})
    monkeypatch.setattr(firebase.credentials, "Certificate", lambda src: ("cert", src))
    monkeypatch.setattr(firebase_admin, "initialize_app", lambda cred: calls.append(cred))
    return calls


def _settings(monkeypatch, **env):
    for key in ("FLASK_ENV", "FIREBASE_CREDENTIALS", "FIREBASE_CREDENTIALS_FILE"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    return Settings.load()


def test_initializes_from_env_json(monkeypatch, calls):
    s = _settings(monkeypatch, FIREBASE_CREDENTIALS=json.dumps({"type": "service_account"}))
    firebase.init_firebase(s)
    assert calls == [("cert", {"type": "service_account"})]


def test_skips_when_already_initialized(monkeypatch, calls):
    monkeypatch.setattr(firebase_admin, "_apps", {"[DEFAULT]": object()})
    firebase.init_firebase(_settings(monkeypatch, FIREBASE_CREDENTIALS="{}"))
    assert calls == []


def test_dev_without_credentials_only_warns(monkeypatch, calls, tmp_path):
    s = _settings(monkeypatch, FIREBASE_CREDENTIALS_FILE=str(tmp_path / "missing.json"))
    firebase.init_firebase(s)
    assert calls == []


def test_falls_back_to_file(monkeypatch, calls, tmp_path):
    path = tmp_path / "creds.json"
    path.write_text("{}")
    firebase.init_firebase(_settings(monkeypatch, FIREBASE_CREDENTIALS_FILE=str(path)))
    assert calls == [("cert", str(path))]
