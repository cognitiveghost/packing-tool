"""How each worker likes the order drawn on the packing screen.

One small file per worker under Workers/views/, not a field in workers.json:
WorkerProfile refuses unknown keys, so an older app version would fail to load
the registry. A missing or unreadable file means the default view.
"""

import json
import logging
import re
from pathlib import Path

from shared.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

VIEWS = ("table", "bench", "tiles", "count")
DEFAULT_VIEW = VIEWS[0]


def _path(base_path, worker_id: str) -> Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", str(worker_id))
    return Path(base_path) / "Workers" / "views" / f"{safe}.json"


def load_view(base_path, worker_id: str) -> str:
    try:
        view = json.loads(_path(base_path, worker_id).read_text(encoding="utf-8"))["view"]
    except FileNotFoundError:
        return DEFAULT_VIEW
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("Could not read the view of %s", worker_id, exc_info=True)
        return DEFAULT_VIEW
    return view if view in VIEWS else DEFAULT_VIEW


def save_view(base_path, worker_id: str, view: str) -> None:
    """Best effort: a view that cannot be saved still holds for this run."""
    try:
        path = _path(base_path, worker_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(path, {"view": view})
    except OSError:
        logger.warning("Could not save the view of %s", worker_id, exc_info=True)
