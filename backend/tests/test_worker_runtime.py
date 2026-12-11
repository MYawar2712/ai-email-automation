"""Workers run in their own process, without the API routers that import every model."""

import subprocess
import sys

_CHECK = """
import app.workers.celery_app
import app.workers.tasks.email
from sqlalchemy.orm import configure_mappers
from app.database.base import Base

configure_mappers()
for table in Base.metadata.sorted_tables:
    for fk in table.foreign_keys:
        fk.column  # raises NoReferencedTableError if the target table is not registered
print("ok")
"""


def test_worker_process_registers_every_table_its_foreign_keys_reference() -> None:
    result = subprocess.run(  # noqa: S603 - fixed internal script
        [sys.executable, "-c", _CHECK], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "ok"
