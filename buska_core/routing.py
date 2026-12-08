"""OSRM driving-route proxy, so clients never call the routing server directly."""

import http.client
import json
import logging
import urllib.error
import urllib.request
from typing import Any

from buska_core.config import Settings
from buska_core.exceptions import AppError, ValidationError
from buska_core.validation import validate_coordinates

logger = logging.getLogger(__name__)

# OSRM answers HTTP 400 with these codes when the points can't be routed: not a server fault.
NO_ROUTE_CODES = {"NoRoute", "NoSegment"}


class OsrmClient:
    """Subclass and override `build_result()` to return a different shape."""

    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.OSRM_BASE_URL
        self.user_agent = settings.OSRM_USER_AGENT
        self.timeout = settings.OSRM_TIMEOUT_SECONDS

    def get_route(
        self, origin_lat: float, origin_lng: float, dest_lat: float, dest_lng: float
    ) -> dict[str, Any]:
        """Driving route between two points.

        Raises ValidationError (bad coordinates), AppError 404 (no route), 502 (unexpected
        OSRM response) or 503 (OSRM unreachable or timed out).
        """
        for point, lat, lng in (
            ("origem", origin_lat, origin_lng),
            ("destino", dest_lat, dest_lng),
        ):
            try:
                validate_coordinates(lat, lng)
            except ValidationError as exc:
                raise ValidationError(f"{exc.message} ({point})")
        url = (
            f"{self.base_url}/{origin_lng},{origin_lat};{dest_lng},{dest_lat}"
            "?overview=full&geometries=geojson"
        )
        request = urllib.request.Request(url, headers={"User-Agent": self.user_agent})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                data = json.load(response)
        except urllib.error.HTTPError as exc:
            if _osrm_code(exc) in NO_ROUTE_CODES:
                raise _no_route()
            logger.warning("OSRM returned HTTP %s", exc.code)
            raise AppError("Serviço de roteamento retornou erro inesperado", 502, "ROUTING_ERROR")
        except (OSError, http.client.HTTPException) as exc:
            # Connect errors arrive wrapped in URLError; read timeouts and drops
            # (RemoteDisconnected, IncompleteRead) arrive bare.
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, TimeoutError):
                logger.warning("OSRM request timed out")
                raise AppError(
                    "Serviço de roteamento indisponível (timeout)", 503, "ROUTING_TIMEOUT"
                )
            logger.warning("OSRM connection error: %r", reason)
            raise AppError("Serviço de roteamento indisponível", 503, "ROUTING_UNAVAILABLE")
        except ValueError:
            logger.warning("OSRM returned invalid JSON")
            raise AppError("Serviço de roteamento retornou erro inesperado", 502, "ROUTING_ERROR")

        routes = data.get("routes") if isinstance(data, dict) else None
        if not routes:
            raise _no_route()
        return self.build_result(routes[0])

    def build_result(self, route: dict[str, Any]) -> dict[str, Any]:
        # GeoJSON is [lng, lat].
        coords = (route.get("geometry") or {}).get("coordinates") or []
        return {
            "coordinates": [{"latitude": lat, "longitude": lng} for lng, lat in coords],
            "distance_meters": route.get("distance"),
            "duration_seconds": route.get("duration"),
        }


def _osrm_code(exc: urllib.error.HTTPError) -> str | None:
    try:
        body = json.load(exc)
    except Exception:
        return None
    return body.get("code") if isinstance(body, dict) else None


def _no_route() -> AppError:
    return AppError("Nenhuma rota encontrada entre os pontos informados", 404, "NO_ROUTE_FOUND")
