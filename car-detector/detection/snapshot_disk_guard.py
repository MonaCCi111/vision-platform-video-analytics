import logging
import os

LOG = logging.getLogger(__name__)
GIB = 1024 ** 3
_paused = True  # Fail closed after process restart

def snapshots_allowed():
    global _paused
    try:
        stat = os.statvfs("/")
        free = stat.f_bavail * stat.f_frsize
    except OSError:
        LOG.error("Disk space check failed; snapshots disabled")
        return False

    if not _paused and free < 2 * GIB:
        _paused = True
        LOG.error("Low disk space; snapshots paused")
    elif _paused and free > 3 * GIB:
        _paused = False
        LOG.warning("Disk space recovered; snapshots resumed")

    return not _paused
