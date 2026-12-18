-- National Staffing · SQLite schema (D0)
-- Source of truth for ETL / loader. Production: DATABASE_PATH → staffing.db
-- Decisions: no calendar UNIQUE; no PRAGMA foreign_keys in phase 1;
--            project_list.row_version; app_user plaintext password (SSO later);
--            journal_mode set by connection factory (DELETE on SQLite < 3.51.3).

PRAGMA foreign_keys = OFF;

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER NOT NULL PRIMARY KEY,
    applied_at  TEXT    NOT NULL,  -- YYYY-MM-DD HH:MM:SS local
    note        TEXT    NOT NULL DEFAULT ''
);

-- Bump when DDL changes; app refuses to open mismatched DB.
INSERT OR IGNORE INTO schema_version (version, applied_at, note)
VALUES (1, datetime('now', 'localtime'), 'D0 initial');

CREATE TABLE IF NOT EXISTS staff_list (
    StaffNo          TEXT PRIMARY KEY,
    Staff            TEXT NOT NULL DEFAULT '',
    Chinese          TEXT NOT NULL DEFAULT '',
    Grade            TEXT NOT NULL DEFAULT '',
    Location         TEXT NOT NULL DEFAULT '',
    Region           TEXT NOT NULL DEFAULT '',
    Status           TEXT NOT NULL DEFAULT 'active',  -- active | inactive
    CN_HK            TEXT NOT NULL DEFAULT 'CN',      -- derived from Location on write
    Plan_join_date   TEXT,  -- YYYY-MM-DD or NULL
    Plan_leave_date  TEXT   -- YYYY-MM-DD or NULL
);

CREATE TABLE IF NOT EXISTS project_list (
    Opp_code           TEXT PRIMARY KEY,
    Engagement_Name    TEXT NOT NULL DEFAULT '',
    EP                 TEXT NOT NULL DEFAULT '',
    EM                 TEXT NOT NULL DEFAULT '',
    EP_StaffNo         TEXT NOT NULL DEFAULT '',
    EM_StaffNo         TEXT NOT NULL DEFAULT '',
    Project_direction  TEXT NOT NULL DEFAULT '',
    Client_type        TEXT NOT NULL DEFAULT '',
    Sector             TEXT NOT NULL DEFAULT '',
    project_begin      TEXT,              -- YYYY-MM-DD
    project_end        TEXT,              -- YYYY-MM-DD
    actual_end_date    TEXT,              -- YYYY-MM-DD or NULL
    budget             REAL,
    FRR                REAL,
    occupancy_type     TEXT NOT NULL DEFAULT '',  -- tentative | confirmed
    status             TEXT NOT NULL DEFAULT 'active',  -- active | inactive | expired …
    material_path      TEXT NOT NULL DEFAULT '',
    created_by         TEXT NOT NULL DEFAULT '',
    updated_by         TEXT NOT NULL DEFAULT '',
    row_version        INTEGER NOT NULL DEFAULT 1
);

CREATE INDEX IF NOT EXISTS idx_project_list_status
    ON project_list (status, occupancy_type);

CREATE TABLE IF NOT EXISTS staff_calendar (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    staff_name       TEXT NOT NULL DEFAULT '',
    StaffNo          TEXT NOT NULL,
    work_date        TEXT NOT NULL,   -- YYYY-MM-DD
    day_type         TEXT NOT NULL DEFAULT '',  -- workday | weekend | holiday …
    occupancy_type   TEXT,            -- NULL/empty = free; tentative|confirmed|leave|…
    occupancy_ref    TEXT,
    Opp_code         TEXT,            -- NULL/empty for free / NPT without opp
    allocation_pct   REAL,            -- 50 | 100 | NULL when free
    is_bookable      INTEGER NOT NULL DEFAULT 1,  -- 0/1
    last_updated     TEXT NOT NULL DEFAULT '',
    office           TEXT NOT NULL DEFAULT ''
    -- NO UNIQUE(StaffNo, work_date): multi-row per day is legal (50%+50%, dual tentative).
);

CREATE INDEX IF NOT EXISTS idx_cal_staff_date
    ON staff_calendar (StaffNo, work_date);
CREATE INDEX IF NOT EXISTS idx_cal_opp
    ON staff_calendar (Opp_code);
CREATE INDEX IF NOT EXISTS idx_cal_date
    ON staff_calendar (work_date);

CREATE TABLE IF NOT EXISTS project_experience (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    Staff              TEXT NOT NULL DEFAULT '',
    StaffNo            TEXT NOT NULL,
    Project_Role       TEXT NOT NULL DEFAULT '',  -- EM | Member
    "Engagement name"  TEXT NOT NULL DEFAULT '',  -- keep Excel column name for DF parity
    Opp_code           TEXT NOT NULL DEFAULT '',
    EP                 TEXT NOT NULL DEFAULT '',
    EM                 TEXT NOT NULL DEFAULT '',
    Project_direction  TEXT NOT NULL DEFAULT '',
    Client_type        TEXT NOT NULL DEFAULT '',
    Sector             TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_exp_staff ON project_experience (StaffNo);
CREATE INDEX IF NOT EXISTS idx_exp_opp ON project_experience (Opp_code);

CREATE TABLE IF NOT EXISTS charge_rate (
    Grade              TEXT NOT NULL,
    "Hourly standard"  REAL NOT NULL,
    CN_HK              TEXT NOT NULL,
    Currency           TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (Grade, CN_HK)
);

CREATE TABLE IF NOT EXISTS sector_list (
    Sector  TEXT NOT NULL PRIMARY KEY,
    Type    TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS operation_log (
    log_id           TEXT PRIMARY KEY,
    created_at       TEXT NOT NULL,
    operator         TEXT NOT NULL DEFAULT '',
    role             TEXT NOT NULL DEFAULT '',
    source           TEXT NOT NULL DEFAULT '',
    action_type      TEXT NOT NULL DEFAULT '',
    opp_code         TEXT NOT NULL DEFAULT '',
    staff_no         TEXT NOT NULL DEFAULT '',
    target_table     TEXT NOT NULL DEFAULT '',
    target_key       TEXT NOT NULL DEFAULT '',
    summary          TEXT NOT NULL DEFAULT '',
    before_snapshot  TEXT NOT NULL DEFAULT '',
    after_snapshot   TEXT NOT NULL DEFAULT '',
    flags            TEXT NOT NULL DEFAULT '',
    level            TEXT NOT NULL DEFAULT 'P2'
);

CREATE INDEX IF NOT EXISTS idx_oplog_created ON operation_log (created_at);
CREATE INDEX IF NOT EXISTS idx_oplog_opp ON operation_log (opp_code);
CREATE INDEX IF NOT EXISTS idx_oplog_action ON operation_log (action_type);

CREATE TABLE IF NOT EXISTS app_user (
    account    TEXT PRIMARY KEY,
    password   TEXT NOT NULL DEFAULT '',  -- phase-1 plaintext; drop/ignore after company SSO
    role       TEXT NOT NULL DEFAULT '',  -- partner | admin
    name       TEXT NOT NULL DEFAULT '',
    staff_no   TEXT NOT NULL DEFAULT ''
);

-- Holiday / makeup-work seeds (from calendar_year_holiday_template.xlsx). Phase 1 read path
-- may still use the xlsx; table is ready for T03 alignment.
CREATE TABLE IF NOT EXISTS holiday_calendar (
    region   TEXT NOT NULL,   -- CN | HK
    kind     TEXT NOT NULL,   -- holiday | workday (makeup)
    date     TEXT NOT NULL,   -- YYYY-MM-DD
    note     TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (region, kind, date)
);
