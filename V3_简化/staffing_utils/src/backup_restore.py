"""D3：同点备份 / 恢复（.db + uploads + enums；可选人读 xlsx/csv）。

- 备份：SQLite `Connection.backup()`（含已提交内容；本机 journal=DELETE 同样适用）
- 恢复：先保全现库旁路，再覆盖；支持「只恢复库」逃生口
- 侧栏「重置数据」走 `restore_point_backup()`
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config


MANIFEST_NAME = "MANIFEST.json"
DB_NAME = "staffing.db"
HUMAN_DIRNAME = "human"
UPLOADS_DIRNAME = "uploads"
ENUMS_NAME = "enums.json"


@dataclass
class BackupManifest:
    created_at: str
    schema_version: int | None
    db_backend: str
    include_uploads: bool
    include_human: bool
    note: str = ""
    files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "BackupManifest":
        return cls(
            created_at=str(d.get("created_at") or ""),
            schema_version=d.get("schema_version"),
            db_backend=str(d.get("db_backend") or ""),
            include_uploads=bool(d.get("include_uploads", True)),
            include_human=bool(d.get("include_human", False)),
            note=str(d.get("note") or ""),
            files=list(d.get("files") or []),
        )


def point_backup_dir() -> Path:
    return Path(config.POINT_BACKUP_DIR)


def snapshots_dir() -> Path:
    return Path(config.SNAPSHOTS_DIR)


def data_backup_dir() -> Path:
    """侧栏历史快照根：`00 data_backup/`（不存在则创建）。"""
    root = Path(config.DATA_BACKUP_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def _data_backup_stamp_folder() -> Path:
    """`00 data_backup/data_YYYYMMDD_HHMM`；同分钟冲突则带秒。"""
    root = data_backup_dir()
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    dest = root / f"data_{stamp}"
    if dest.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = root / f"data_{stamp}"
    return dest


def _copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    if src.is_dir():
        shutil.copytree(src, dst)
    else:
        dst.mkdir(parents=True, exist_ok=True)


def _list_rel_files(root: Path) -> list[str]:
    if not root.is_dir():
        return []
    out: list[str] = []
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out.append(p.relative_to(root).as_posix())
    return out


def backup_sqlite_db(dest_db: Path, *, src_db: Path | None = None) -> Path:
    """用 Online Backup API 写出一致的 .db 副本。"""
    src = Path(src_db or config.DATABASE_PATH)
    if not src.is_file():
        raise FileNotFoundError(f"源库不存在：{src}")
    dest_db = Path(dest_db)
    dest_db.parent.mkdir(parents=True, exist_ok=True)
    if dest_db.exists():
        dest_db.unlink()

    src_conn = sqlite3.connect(str(src), timeout=30.0)
    try:
        # 与运行时一致：短超时；备份过程持有读锁
        src_conn.execute("PRAGMA busy_timeout = 30000")
        dst_conn = sqlite3.connect(str(dest_db))
        try:
            src_conn.backup(dst_conn)
            dst_conn.commit()
        finally:
            dst_conn.close()
    finally:
        src_conn.close()
    return dest_db


def _export_human_readable(dest_human: Path) -> list[str]:
    """从当前 backend 导出人读 xlsx/csv 到 dest_human/。"""
    from .data_loader import load_project_list, load_staff_calendar, load_staff_list
    from .data_writer import _fmt_calendar_date, _fmt_date

    dest_human.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    staff = load_staff_list()
    staff_path = dest_human / config.STAFF_LIST_FILE
    staff.to_excel(staff_path, index=False)
    written.append(staff_path.name)

    pl = load_project_list()
    pl_out = pl.copy()
    for c in ("project_begin", "project_end", "actual_end_date"):
        if c in pl_out.columns:
            pl_out[c] = pl_out[c].map(
                lambda x: _fmt_date(x) if x is not None and str(x) != "NaT" else ""
            )
    pl_path = dest_human / "Project List.xlsx"
    pl_out.to_excel(pl_path, index=False)
    written.append(pl_path.name)

    cal = load_staff_calendar()
    cal_out = cal.copy()
    if "work_date" in cal_out.columns:
        cal_out["work_date"] = cal_out["work_date"].map(_fmt_calendar_date)
    cal_path = dest_human / "Staff Calendar.csv"
    cal_out.to_csv(cal_path, index=False, encoding="utf-8-sig")
    written.append(cal_path.name)

    return written


def create_point_backup(
    dest: Path | str | None = None,
    *,
    include_uploads: bool = True,
    include_human: bool = True,
    note: str = "",
    also_timestamped: bool = True,
) -> Path:
    """写同点备份到 POINT_BACKUP_DIR（覆盖），可选再留一份带时间戳快照。

    返回主备份目录路径。
    """
    dest_root = Path(dest) if dest else point_backup_dir()
    if dest_root.exists():
        shutil.rmtree(dest_root)
    dest_root.mkdir(parents=True, exist_ok=True)

    files: list[str] = []
    schema_ver: int | None = None

    if config.DB_BACKEND == "sqlite":
        from .db import connect, require_schema

        backup_sqlite_db(dest_root / DB_NAME)
        files.append(DB_NAME)
        conn = connect(dest_root / DB_NAME, check_schema=True)
        try:
            schema_ver = require_schema(conn)
        finally:
            conn.close()
    else:
        # Excel 模式：拷贝主库文件（与旧 reset 行为对齐）
        for name in (
            config.STAFF_LIST_FILE,
            "Staff Calendar.csv",
            "Project List.xlsx",
            "user.csv",
            "operation_log.csv",
            ENUMS_NAME,
        ):
            src = config.INPUT_DIR / name
            if src.is_file():
                _copy_file(src, dest_root / name)
                files.append(name)

    enums_src = Path(config.ENUMS_JSON)
    if enums_src.is_file():
        _copy_file(enums_src, dest_root / ENUMS_NAME)
        if ENUMS_NAME not in files:
            files.append(ENUMS_NAME)

    if include_uploads:
        up_src = Path(config.UPLOADS_DIR)
        up_dst = dest_root / UPLOADS_DIRNAME
        if up_src.is_dir():
            _copy_tree(up_src, up_dst)
            files.extend(f"{UPLOADS_DIRNAME}/{r}" for r in _list_rel_files(up_dst))
        else:
            up_dst.mkdir(parents=True, exist_ok=True)

    if include_human and config.DB_BACKEND == "sqlite":
        human_written = _export_human_readable(dest_root / HUMAN_DIRNAME)
        files.extend(f"{HUMAN_DIRNAME}/{n}" for n in human_written)

    manifest = BackupManifest(
        created_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        schema_version=schema_ver,
        db_backend=str(config.DB_BACKEND),
        include_uploads=include_uploads,
        include_human=include_human and config.DB_BACKEND == "sqlite",
        note=note,
        files=files,
    )
    (dest_root / MANIFEST_NAME).write_text(
        json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    if also_timestamped:
        snap = snapshots_dir() / _stamp()
        if snap.exists():
            shutil.rmtree(snap)
        shutil.copytree(dest_root, snap)

    return dest_root


def create_sidebar_backup(*, note: str = "sidebar") -> tuple[bool, str, Path | None]:
    """侧栏「备份数据库」：写入 `00 data_backup/data_{date}_{hhmm}/`，并覆盖同点备份。

    同点备份供「重置数据」一键恢复；历史目录可保留多份。不导出 human/（恢复不需要，更快）。
    同点目录：先写临时目录再替换，失败时保留旧同点备份。
    """
    try:
        dest = _data_backup_stamp_folder()
        create_point_backup(
            dest,
            include_uploads=True,
            include_human=False,
            note=note,
            also_timestamped=False,
        )
        point = point_backup_dir()
        point.parent.mkdir(parents=True, exist_ok=True)
        staging = point.parent / f"_point_staging_{_stamp()}"
        if staging.exists():
            shutil.rmtree(staging)
        shutil.copytree(dest, staging)
        old_hold = point.parent / f"_point_old_{_stamp()}"
        if point.exists():
            if old_hold.exists():
                shutil.rmtree(old_hold)
            point.rename(old_hold)
        try:
            staging.rename(point)
        except Exception:
            # 回滚：尽量恢复旧同点
            if point.exists():
                shutil.rmtree(point, ignore_errors=True)
            if old_hold.exists():
                old_hold.rename(point)
            raise
        if old_hold.exists():
            shutil.rmtree(old_hold, ignore_errors=True)
        rel = dest.relative_to(config.UTILS_ROOT).as_posix()
        return (
            True,
            f"已备份 → {rel}；并已更新同点备份（重置数据可用）",
            dest,
        )
    except Exception as e:
        return False, f"备份失败：{e}", None


def _sidecar_paths(db_path: Path) -> list[Path]:
    return [Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")]


def _preserve_current(tag: str) -> Path:
    """恢复前把现库/uploads 挪到旁路目录，避免半恢复。"""
    safe = config.UTILS_ROOT / f"_restore_preserve_{tag}"
    if safe.exists():
        shutil.rmtree(safe)
    safe.mkdir(parents=True, exist_ok=True)

    db = Path(config.DATABASE_PATH)
    if db.is_file():
        _copy_file(db, safe / db.name)
        for side in _sidecar_paths(db):
            if side.is_file():
                _copy_file(side, safe / side.name)

    enums = Path(config.ENUMS_JSON)
    if enums.is_file():
        _copy_file(enums, safe / ENUMS_NAME)

    up = Path(config.UPLOADS_DIR)
    if up.is_dir() and any(up.iterdir()):
        _copy_tree(up, safe / UPLOADS_DIRNAME)

    return safe


def restore_point_backup(
    src: Path | str | None = None,
    *,
    db_only: bool = False,
    preserve: bool = True,
) -> tuple[bool, str]:
    """从同点备份恢复。

    db_only=True：只恢复 staffing.db（逃生口），不动 uploads/enums。
    """
    from .data_loader import clear_data_cache

    src_root = Path(src) if src else point_backup_dir()
    if not src_root.is_dir():
        # 兼容旧 Excel 备份目录
        legacy = Path(config.BACKUP_DIR)
        if legacy.is_dir() and config.DB_BACKEND != "sqlite":
            return _restore_excel_legacy(legacy)
        return False, f"备份目录不存在：{src_root}"

    manifest_path = src_root / MANIFEST_NAME
    has_db = (src_root / DB_NAME).is_file()

    if config.DB_BACKEND == "sqlite":
        if not has_db:
            return False, (
                f"同点备份缺少 {DB_NAME}。请先运行 tools/backup_point.py 生成点备份，"
                f"或指定含 staffing.db 的快照目录。"
            )
        # 校验备份库 schema
        try:
            from .db import connect, require_schema
            c = connect(src_root / DB_NAME, check_schema=True)
            try:
                require_schema(c)
            finally:
                c.close()
        except Exception as e:
            return False, f"备份库校验失败：{e}"

        tag = _stamp()
        # 记录恢复前 uploads 是否存在，失败时还原「存在/缺失」状态
        uploads_existed_before = Path(config.UPLOADS_DIR).is_dir()
        preserve_dir = _preserve_current(tag) if preserve else None

        try:
            dst_db = Path(config.DATABASE_PATH)
            dst_db.parent.mkdir(parents=True, exist_ok=True)

            # 先准备附件/enums 到临时目录，成功后再替换库，避免「库已盖、附件半新」
            up_staging: Path | None = None
            enums_staging: Path | None = None
            if not db_only:
                enums_src = src_root / ENUMS_NAME
                if enums_src.is_file():
                    enums_staging = Path(config.ENUMS_JSON).with_suffix(".restore_tmp")
                    _copy_file(enums_src, enums_staging)

                up_src = src_root / UPLOADS_DIRNAME
                if up_src.is_dir():
                    up_staging = Path(config.UPLOADS_DIR).parent / f"_uploads_restore_{tag}"
                    if up_staging.exists():
                        shutil.rmtree(up_staging)
                    _copy_tree(up_src, up_staging)

            for side in _sidecar_paths(dst_db):
                if side.exists():
                    side.unlink()
            _copy_file(src_root / DB_NAME, dst_db)

            if not db_only:
                # 附件先切换；旧目录保留到 enums 也成功后再删，便于末段失败回切
                up_dst: Path | None = None
                up_old: Path | None = None
                if up_staging is not None and up_staging.is_dir():
                    up_dst = Path(config.UPLOADS_DIR)
                    up_old_path = up_dst.parent / f"_uploads_old_{tag}"
                    if up_old_path.exists():
                        shutil.rmtree(up_old_path)
                    if up_dst.exists():
                        up_dst.rename(up_old_path)
                        up_old = up_old_path
                    else:
                        up_old = None  # 原先无 uploads：失败时应删掉新切上来的目录
                    try:
                        up_staging.rename(up_dst)
                    except Exception:
                        if up_dst.exists():
                            shutil.rmtree(up_dst, ignore_errors=True)
                        if up_old is not None and up_old.exists():
                            up_old.rename(up_dst)
                        raise

                if enums_staging is not None and enums_staging.is_file():
                    enums_dst = Path(config.ENUMS_JSON)
                    enums_dst.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        if enums_dst.exists():
                            enums_dst.unlink()
                        enums_staging.replace(enums_dst)
                    except Exception:
                        # enums 失败：还原附件存在状态（有则回切，无则删除）
                        if up_dst is not None and up_dst.exists():
                            if up_old is not None and up_old.exists():
                                shutil.rmtree(up_dst, ignore_errors=True)
                                up_old.rename(up_dst)
                            elif not uploads_existed_before:
                                shutil.rmtree(up_dst, ignore_errors=True)
                        raise

                if up_old is not None and up_old.exists():
                    shutil.rmtree(up_old, ignore_errors=True)
        except OSError as e:
            # 尽量从旁路保全把库/enums/附件拷回，避免三者长期不一致
            if preserve_dir is not None:
                try:
                    safe_db = Path(preserve_dir) / DB_NAME
                    if safe_db.is_file():
                        _copy_file(safe_db, Path(config.DATABASE_PATH))
                except OSError:
                    pass
                if not db_only:
                    try:
                        safe_enums = Path(preserve_dir) / ENUMS_NAME
                        if safe_enums.is_file():
                            enums_dst = Path(config.ENUMS_JSON)
                            enums_dst.parent.mkdir(parents=True, exist_ok=True)
                            _copy_file(safe_enums, enums_dst)
                    except OSError:
                        pass
                    try:
                        up_dst = Path(config.UPLOADS_DIR)
                        safe_up = Path(preserve_dir) / UPLOADS_DIRNAME
                        if safe_up.is_dir():
                            if up_dst.exists():
                                shutil.rmtree(up_dst, ignore_errors=True)
                            _copy_tree(safe_up, up_dst)
                        elif not uploads_existed_before and up_dst.exists():
                            # 恢复前本无 uploads：删掉失败留下的备份附件目录
                            shutil.rmtree(up_dst, ignore_errors=True)
                    except OSError:
                        pass
            return False, f"恢复失败：{e}（旁路保全：{preserve_dir}）"

        clear_data_cache()
        try:
            from .enums import clear_cache as clear_enums_cache
            clear_enums_cache()
        except Exception:
            pass

        bits = [f"已恢复 {DB_NAME}"]
        if not db_only:
            bits.append("enums.json")
            bits.append("uploads/")
        if preserve_dir:
            bits.append(f"原库旁路→{preserve_dir.name}")
        return True, "；".join(bits)

    # Excel backend：优先 MANIFEST 目录下的人读文件，否则整目录文件覆盖
    return _restore_excel_legacy(src_root)


def _restore_excel_legacy(src: Path) -> tuple[bool, str]:
    from .data_loader import clear_data_cache

    files = [p for p in src.iterdir() if p.is_file()]
    # 若是点备份结构，人读文件可能在 human/
    human = src / HUMAN_DIRNAME
    if human.is_dir():
        files = [p for p in human.iterdir() if p.is_file()] + [
            p for p in src.iterdir() if p.is_file() and p.name == ENUMS_NAME
        ]
    if not files:
        return False, f"备份目录为空：{src}"
    dst = Path(config.INPUT_DIR)
    dst.mkdir(parents=True, exist_ok=True)
    copied: list[str] = []
    try:
        for p in files:
            if p.name == MANIFEST_NAME:
                continue
            if p.suffix.lower() not in (".xlsx", ".csv", ".json") and p.name != "user.csv":
                continue
            shutil.copy2(p, dst / p.name)
            copied.append(p.name)
    except OSError as e:
        return False, f"覆盖失败：{e}"
    clear_data_cache()
    return True, f"已从备份覆盖 {len(copied)} 个文件：{', '.join(sorted(copied))}"


def reset_database_from_backup(*, db_only: bool = False) -> tuple[bool, str]:
    """侧栏「重置数据」入口：恢复同点备份。"""
    return restore_point_backup(db_only=db_only)
