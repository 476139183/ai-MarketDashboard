"""Reuse decoded documents from atomically replaced local snapshots."""
from functools import lru_cache
import json


@lru_cache(maxsize=8)
def _read_version(path, version):
    return json.loads(path.read_bytes())


@lru_cache(maxsize=4)
def _project_version(path, version, project):
    return project(_read_version(path, version))


def read_published_json(path, *, project=None):
    """Return cached content for read-only use. Replacing the file invalidates the entry."""
    stat = path.stat()
    version = (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size)
    if project is not None:
        return _project_version(path, version, project)
    return _read_version(path, version)
