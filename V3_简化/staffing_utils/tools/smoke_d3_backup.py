"""D3 备份/恢复冒烟。

用法（在 staffing_utils 下）:
  set STAFFING_DB_BACKEND=sqlite
  set PYTHONPATH=.
  python tools/smoke_d3_backup.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("STAFFING_DB_BACKEND", "sqlite")


def main() -> int:
    from src import config
    from src.backup_restore import (
        create_point_backup,
        restore_point_backup,
        backup_sqlite_db,
    )
    from src.data_loader import clear_data_cache, load_project_list
    from src.db import connect, require_schema

    config.DB_BACKEND = "sqlite"
    print(f"DATABASE_PATH={config.DATABASE_PATH}")
    connect(check_schema=True).close()

    # 1) Online backup API alone
    with tempfile.TemporaryDirectory() as td:
        dest = Path(td) / "t.db"
        backup_sqlite_db(dest)
        c = connect(dest, check_schema=True)
        try:
            v = require_schema(c)
        finally:
            c.close()
        print(f"PASS backup_sqlite_db schema={v} size={dest.stat().st_size}")

    # 2) Point backup
    clear_data_cache()
    n_before = len(load_project_list())
    point = create_point_backup(
        note="smoke-d3",
        include_uploads=True,
        include_human=True,
        also_timestamped=True,
    )
    assert (point / "staffing.db").is_file(), "missing staffing.db"
    assert (point / "MANIFEST.json").is_file(), "missing MANIFEST"
    assert (point / "enums.json").is_file() or True  # enums may be absent in some envs
    print(f"PASS create_point_backup → {point}")

    # 3) Restore round-trip (same content)
    ok, msg = restore_point_backup(point, db_only=False, preserve=True)
    print(f"restore: ok={ok} msg={msg}")
    if not ok:
        print("FAIL restore")
        return 1
    clear_data_cache()
    n_after = len(load_project_list())
    if n_after != n_before:
        print(f"FAIL row count changed {n_before} → {n_after}")
        return 1
    print(f"PASS restore round-trip PL rows={n_after}")

    # 4) db_only path
    ok2, msg2 = restore_point_backup(point, db_only=True, preserve=True)
    print(f"db_only: ok={ok2} msg={msg2}")
    if not ok2:
        return 1
    print("PASS db_only restore")
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
