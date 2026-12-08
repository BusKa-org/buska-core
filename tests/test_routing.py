import http.client
import io
import json
import urllib.error

import pytest

import buska_core.routing as routing_module
from buska_core.config import Settings
from buska_core.exceptions import AppError, ValidationError
from buska_core.routing import OsrmClient

ROUTE = {
    "code": "Ok",
    "routes": [
        {
            "geometry": {"coordinates": [[-34.88, -7.11], [-34.86, -7.12]]},
            "distance": 1234.5,
            "duration": 180.2,
        }
    ],
}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("OSRM_BASE_URL", "http://osrm.test/route/v1/driving/")
    monkeypatch.setenv("OSRM_USER_AGENT", "test-agent")
    monkeypatch.setenv("OSRM_TIMEOUT_SECONDS", "3")
    return OsrmClient(Settings.load())


def _fake_urlopen(monkeypatch, result):
    calls: list = []

    def fake(request, timeout):
        calls.append((request, timeout))
        if isinstance(result, Exception):
            raise result
        return io.BytesIO(result if isinstance(result, bytes) else json.dumps(result).encode())

    monkeypatch.setattr(routing_module.urllib.request, "urlopen", fake)
    return calls


def _http_error(code: int, body: dict | None = None) -> urllib.error.HTTPError:
    fp = io.BytesIO(json.dumps(body).encode() if body is not None else b"<html>")
    return urllib.error.HTTPError("http://osrm.test", code, "err", {}, fp)  # type: ignore[arg-type]


def test_settings_defaults(monkeypatch):
    for key in ("OSRM_BASE_URL", "OSRM_USER_AGENT", "OSRM_TIMEOUT_SECONDS"):
        monkeypatch.delenv(key, raising=False)
    s = Settings.load()
    assert s.OSRM_BASE_URL == "https://router.project-osrm.org/route/v1/driving"
    assert s.OSRM_USER_AGENT.startswith("BusKa")
    assert s.OSRM_TIMEOUT_SECONDS == 10


def test_non_http_base_url_is_a_config_error(monkeypatch):
    monkeypatch.setenv("OSRM_BASE_URL", "router.project-osrm.org")
    assert "OSRM_BASE_URL must start with http:// or https://" in Settings()._errors


def test_route_returns_lat_lng_polyline_distance_and_duration(client, monkeypatch):
    calls = _fake_urlopen(monkeypatch, ROUTE)
    result = client.get_route(-7.11, -34.88, -7.12, -34.86)
    assert result == {
        "coordinates": [
            {"latitude": -7.11, "longitude": -34.88},
            {"latitude": -7.12, "longitude": -34.86},
        ],
        "distance_meters": 1234.5,
        "duration_seconds": 180.2,
    }
    request, timeout = calls[0]
    assert request.full_url == (
        "http://osrm.test/route/v1/driving/-34.88,-7.11;-34.86,-7.12"
        "?overview=full&geometries=geojson"
    )
    assert request.get_header("User-agent") == "test-agent"
    assert timeout == 3


def test_invalid_coordinates_make_no_call(client, monkeypatch):
    calls = _fake_urlopen(monkeypatch, ROUTE)
    with pytest.raises(ValidationError, match=r"lat=91.*\(origem\)"):
        client.get_route(91, 0, 0, 0)
    with pytest.raises(ValidationError, match=r"\(destino\)"):
        client.get_route(0, 0, 0, float("nan"))
    assert calls == []


@pytest.mark.parametrize(
    "result, status, code",
    [
        ({"code": "Ok", "routes": []}, 404, "NO_ROUTE_FOUND"),
        (_http_error(400, {"code": "NoRoute"}), 404, "NO_ROUTE_FOUND"),
        (_http_error(400, {"code": "NoSegment"}), 404, "NO_ROUTE_FOUND"),
        (_http_error(400, {"code": "InvalidQuery"}), 502, "ROUTING_ERROR"),
        (_http_error(500), 502, "ROUTING_ERROR"),
        (b"not json", 502, "ROUTING_ERROR"),
        (TimeoutError("read"), 503, "ROUTING_TIMEOUT"),
        (urllib.error.URLError(TimeoutError("connect")), 503, "ROUTING_TIMEOUT"),
        (urllib.error.URLError(ConnectionRefusedError()), 503, "ROUTING_UNAVAILABLE"),
        (http.client.RemoteDisconnected("closed"), 503, "ROUTING_UNAVAILABLE"),
        (http.client.IncompleteRead(b""), 503, "ROUTING_UNAVAILABLE"),
    ],
)
def test_osrm_failures_are_mapped(client, monkeypatch, result, status, code):
    _fake_urlopen(monkeypatch, result)
    with pytest.raises(AppError) as exc_info:
        client.get_route(-7.11, -34.88, -7.12, -34.86)
    assert (exc_info.value.status_code, exc_info.value.code) == (status, code)


def test_null_geometry_gives_empty_polyline(client, monkeypatch):
    _fake_urlopen(monkeypatch, {"routes": [{"geometry": None, "distance": 1, "duration": 2}]})
    assert client.get_route(-7.11, -34.88, -7.12, -34.86)["coordinates"] == []


def test_subclass_can_reshape_result(client, monkeypatch):
    class Custom(OsrmClient):
        def build_result(self, route):
            return {"km": route["distance"] / 1000}

    _fake_urlopen(monkeypatch, ROUTE)
    custom = Custom(Settings.load())
    assert custom.get_route(-7.11, -34.88, -7.12, -34.86) == {"km": 1.2345}
