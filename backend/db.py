# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("PVLAMIN_DATA") or "/data")
DB_PATH = DATA / "pvlamin.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS glass_inbound(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  glass_lot TEXT NOT NULL,
  vendor TEXT NOT NULL,
  thick_mm REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS string_layout(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  layout_no TEXT NOT NULL,
  glass_lot TEXT NOT NULL,
  cell_count REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT,
  lock_code TEXT,
  lock_reason TEXT,
  lock_at TEXT,
  lock_count INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lamin_batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT NOT NULL,
  layout_no TEXT NOT NULL,
  stack_pcs REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT,
  track TEXT NOT NULL DEFAULT 'formal'
);
CREATE TABLE IF NOT EXISTS vacuum_segment(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vac_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  mbar REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cure_zone(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  zone_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  hold_c REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS el_inspect(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  el_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  dark_pct REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS frame_pack(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  frame_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  seal_mm REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS lamin_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL,
  batch_no TEXT NOT NULL,
  power_w REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
-- PV02 试排锁：开批切流账册（甲路 formal 认领/拒单 + 乙路 shadow 留痕）
CREATE TABLE IF NOT EXISTS lamin_open_claim(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  request_id TEXT,
  track TEXT NOT NULL,
  outcome TEXT NOT NULL,
  layout_id INTEGER,
  layout_no TEXT NOT NULL,
  batch_id INTEGER,
  batch_no TEXT,
  code TEXT,
  reason TEXT,
  actor TEXT,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_lamin_claim_layout ON lamin_open_claim(layout_no);
-- 同一排版卡的正式开批至多一路 opened（并发争用的数据库级兜底）
CREATE UNIQUE INDEX IF NOT EXISTS ux_lamin_claim_formal_open
  ON lamin_open_claim(layout_no)
  WHERE track='formal' AND outcome='opened';
-- PV02 乙路：开批意图旁路账册（与影子票双写）
CREATE TABLE IF NOT EXISTS trial_open_ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  intent_no TEXT UNIQUE NOT NULL,
  request_id TEXT,
  layout_id INTEGER,
  layout_no TEXT NOT NULL,
  want_batch_no TEXT,
  stack_pcs REAL,
  payload_json TEXT,
  state TEXT NOT NULL DEFAULT 'logged',
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_trial_ledger_layout ON trial_open_ledger(layout_no);
-- PV02 乙路：两轨影子层压票（track='shadow'，永不进正式读轨）
CREATE TABLE IF NOT EXISTS shadow_lamin_ticket(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket_no TEXT UNIQUE NOT NULL,
  intent_no TEXT NOT NULL,
  ledger_id INTEGER,
  layout_no TEXT NOT NULL,
  batch_no TEXT,
  stack_pcs REAL,
  track TEXT NOT NULL DEFAULT 'shadow',
  state TEXT NOT NULL DEFAULT 'shadow',
  promoted_batch_id INTEGER,
  actor TEXT,
  request_id TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_shadow_ticket_layout ON shadow_lamin_ticket(layout_no);
-- PV02：排版升正后的试排只读归档包
CREATE TABLE IF NOT EXISTS trial_archive(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  archive_no TEXT UNIQUE NOT NULL,
  layout_no TEXT NOT NULL,
  package_json TEXT NOT NULL,
  reason TEXT,
  actor TEXT,
  created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_trial_archive_layout ON trial_archive(layout_no);
"""

# 幂等列迁移：旧库（CRLF 快照 / 既有 /data 卷）补齐 PV02 锁列与 track 列。
_MIGRATIONS = {
    "string_layout": [
        ("lock_code", "TEXT"),
        ("lock_reason", "TEXT"),
        ("lock_at", "TEXT"),
        ("lock_count", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "lamin_batch": [
        ("track", "TEXT NOT NULL DEFAULT 'formal'"),
    ],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=8000")
    # 落盘同步档位：生产默认 FULL（崩溃耐久）；本沙箱 overlay 上单次 fsync
    # 约 0.25s，测试与一次性 14501 演示库可用 PVLAMIN_SYNCHRONOUS=OFF 消除
    # 提交延迟（仅影响崩溃耐久，不影响事务原子性/锁/唯一索引语义）。
    sync_mode = os.environ.get("PVLAMIN_SYNCHRONOUS", "FULL").strip().upper()
    if sync_mode in ("OFF", "NORMAL", "FULL"):
        conn.execute(f"PRAGMA synchronous={sync_mode}")
    conn.execute("PRAGMA temp_store=MEMORY")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    for table, cols in _MIGRATIONS.items():
        existing = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, decl in cols:
            if name not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        _migrate(conn)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()
