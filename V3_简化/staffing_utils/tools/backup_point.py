"""D3：生成同点备份（.db + uploads + enums + 人读导出）。

用法（在 staffing_utils 下）:
  set STAFFING_DB_BACKEND=sqlite
  set PYTHONPATH=.
  python tools/backup_point.py
  python tools/backup_point.py --note "试用前基线"
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description="Create staffing point backup")
    parser.add_argument("--note", default="", help="manifest note")
    parser.add_argument("--no-uploads", action="store_true")
    parser.add_argument("--no-human", action="store_true")
    parser.add_argument("--no-snapshot", action="store_true", help="skip timestamped copy under backups/")
    args = parser.parse_args()

    from src import config
    from src.backup_restore import create_point_backup, point_backup_dir

    print(f"DB_BACKEND={config.DB_BACKEND}")
    print(f"DATABASE_PATH={config.DATABASE_PATH}")
    dest = create_point_backup(
        include_uploads=not args.no_uploads,
        include_human=not args.no_human,
        note=args.note,
        also_timestamped=not args.no_snapshot,
    )
    print(f"point backup → {dest}")
    print(f"(default restore source: {point_backup_dir()})")
    man = dest / "MANIFEST.json"
    if man.is_file():
        print(man.read_text(encoding="utf-8")[:500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
