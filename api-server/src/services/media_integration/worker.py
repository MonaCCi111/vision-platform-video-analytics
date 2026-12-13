"""Run separately: python -m src.services.media_integration.worker."""
import logging
import time
from datetime import datetime, timezone
from sqlalchemy import text
from ...database import engine
from .config import MediaSettings
from .repository import SqlCheckpoints
from .reconcile import Reconciler

LOG = logging.getLogger(__name__)
LOCK_ID = 746325191


def run():
    settings = MediaSettings.from_env()
    if not settings.enabled:
        raise SystemExit("MEDIA_INTEGRATION_ENABLED is false")
    client = settings.client()
    checkpoints = SqlCheckpoints()
    from .source_resolver import SourceResolver
    reconciler = Reconciler(client, checkpoints, lambda: datetime.now(timezone.utc), SourceResolver())
    # A dedicated session owns the lock for the worker lifetime. Loss of this
    # connection exits the worker; never reconnect silently while assuming ownership.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as owner:
        if not owner.execute(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}).scalar():
            raise SystemExit("Another media integration worker is running")
        try:
            while True:
                after = ""
                while rows := checkpoints.bindings(after):
                    for row in rows:
                        owner.execute(text("SELECT 1"))
                        remote_id = reconciler.binding(row) or row.get("remote_id")
                        if remote_id:
                            job_after = ""
                            while jobs := checkpoints.jobs(row["id"], job_after):
                                for job in jobs:
                                    owner.execute(text("SELECT 1"))
                                    reconciler.job(job, remote_id)
                                job_after = jobs[-1]["id"]
                    after = rows[-1]["id"]
                time.sleep(5)
        finally:
            if not owner.invalidated:
                owner.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": LOCK_ID})


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        run()
    except KeyboardInterrupt:
        pass
    except Exception:
        # Exceptions from drivers may contain connection strings or SQL parameters.
        LOG.error("Media worker stopped; inspect service/database availability")
        raise SystemExit(1) from None
