"""Use an equivalent relative mesh path for Windows builds of Bullet."""

import os
from contextlib import contextmanager
from threading import RLock

_LOCK = RLock()


@contextmanager
def mesh_paths():
    """Bullet uses narrow filenames. Keep the original data root outside the call."""
    if os.name != "nt":
        yield
        return
    with _LOCK:
        root = os.environ.get("BRICKNET_DATA")
        if not root or root.isascii():
            yield
            return
        try:
            relative = os.path.relpath(root)
        except ValueError:  # Different drive
            relative = root
        if not relative.isascii():
            yield
            return
        os.environ["BRICKNET_DATA"] = relative
        try:
            yield
        finally:
            os.environ["BRICKNET_DATA"] = root
