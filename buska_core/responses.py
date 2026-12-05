from collections.abc import Sized
from typing import Any


def list_envelope(items: Sized) -> dict[str, Any]:
    """Wrap a sequence in the ``{"items": ..., "total": ...}`` list envelope."""
    return {"items": items, "total": len(items)}
