"""Temp file + rename for files a library writes by path (xlsx, csv).

JSON goes through shared.atomic_write.atomic_write_json.
"""

import logging
import uuid
from contextlib import contextmanager
from pathlib import Path

from shared.atomic_write import replace_with_retry

logger = logging.getLogger(__name__)


@contextmanager
def atomic_path(path):
    """Yield a temp path beside `path`; it replaces `path` if the block succeeds.

    On failure the previous file is left as it was and the temp file removed.
    The temp name keeps the extension, which pandas picks its engine by.
    """
    path = Path(path)
    tmp = path.with_name(f".{path.stem}_tmp_{uuid.uuid4().hex[:8]}{path.suffix}")
    try:
        yield tmp
        replace_with_retry(tmp, path)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            logger.warning(f"Could not remove temp file {tmp}")
