"""How each worker likes the order drawn on the packing screen.

One small file per worker under Workers/views/, not a field in workers.json:
WorkerProfile refuses unknown keys, so an older app version would fail to load
the registry. A missing or unreadable file means the default view.
"""

import json
import logging
import re
import threading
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


class ViewSaver:
    """Writes views off the UI thread, one at a time, the newest choice last.

    A dead share can block a write for seconds mid-packing, and two writes
    racing could leave the older choice on disk.
    """

    def __init__(self):
        self._pending: dict[tuple, str] = {}
        self._lock = threading.Lock()
        self._writer: threading.Thread | None = None

    def save(self, base_path, worker_id: str, view: str) -> None:
        with self._lock:
            self._pending[(base_path, worker_id)] = view
            if self._writer is None:
                self._writer = threading.Thread(target=self._write, name="save-view", daemon=True)
                self._writer.start()

    def _write(self) -> None:
        while True:
            with self._lock:
                if not self._pending:
                    self._writer = None
                    return
                key = next(iter(self._pending))
                view = self._pending.pop(key)
            save_view(*key, view)
