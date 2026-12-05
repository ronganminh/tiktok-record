"""SQLite storage for TikTok Kaggle Manager."""

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent / "data"))
DB_PATH = DATA_DIR / "manager.db"
SEED_SHARDS_DIR = Path(
    os.environ.get("SEED_SHARDS_DIR", Path(__file__).resolve().parent.parent / "kaggle" / "shards")
)

VPS_ACTIVE_17 = {
    "_pullllllll_", "atuan2oo3", "duyycong_", "dyvuive", "hag.cos2772007",
    "hien310886", "hungtao62", "long26.1", "minhlinhtinh2407",
    "nguyn.thnh.long837", "phanthanhtu130502", "tam.cr10.26",
    "thichstriking", "thichthigiaoluuti", "tinquocngo", "vyluoi",
    "xuanhieu621",
}

DEFAULT_SETTINGS = {
    "kaggle_account": "thanhnguyen1423",
    "rotate_accounts": "1",
    "shard_1_account": "thanhnguyen1423",
    "shard_2_account": "thanhnguyen1423",
    "shard_3_account": "thanhnguyen1423",
    "shard_4_account": "thanhnguyen1423",
    "shard_5_account": "thanhnguyen1423",
    "kernel_prefix": "tiktok-live-shard",
    "rclone_remote": "tiktok:",
    "max_runtime_hours": "11.3",
    "max_output_gb": "17.5",
    "segment_minutes": "45",
    "segment_max_mb": "1200",
    "scan_workers": "3",
    "scan_interval": "25",
    "embed_vps_secrets": "1",
    "repo_url": "https://github.com/Juliolayme/tiktok_record_v6.8.git",
}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                shard INTEGER NOT NULL CHECK(shard BETWEEN 1 AND 5),
                enabled INTEGER NOT NULL DEFAULT 1,
                vps_staged INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS push_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shard INTEGER NOT NULL,
                kaggle_account TEXT NOT NULL,
                kernel_slug TEXT NOT NULL,
                action TEXT NOT NULL,
                status TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
            )

        # Safe migration for existing DBs without vps_staged column
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(accounts)").fetchall()}
        if "vps_staged" not in cols:
            conn.execute("ALTER TABLE accounts ADD COLUMN vps_staged INTEGER NOT NULL DEFAULT 0")

        count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        if count == 0 and SEED_SHARDS_DIR.exists():
            ts = now_str()
            for shard_id in range(1, 6):
                sf = SEED_SHARDS_DIR / f"shard_{shard_id}.txt"
                if not sf.exists():
                    continue
                for line in sf.read_text(encoding="utf-8").splitlines():
                    u = line.strip().lstrip("@")
                    if u and not u.startswith("#"):
                        conn.execute(
                            "INSERT OR IGNORE INTO accounts (username, shard, enabled, notes, created_at) "
                            "VALUES (?, ?, 1, 'seed-excel', ?)",
                            (u, shard_id, ts),
                        )
        conn.commit()
    finally:
        conn.close()


def get_settings() -> Dict[str, str]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        out = dict(DEFAULT_SETTINGS)
        for r in rows:
            out[r["key"]] = r["value"]
        return out
    finally:
        conn.close()


def get_account_for_shard(shard: int, settings: Optional[Dict[str, str]] = None) -> str:
    s = settings or get_settings()
    return (s.get(f"shard_{shard}_account") or s.get("kaggle_account") or "ronganminh").strip()


def update_settings(updates: Dict[str, str]) -> Dict[str, str]:
    conn = get_conn()
    try:
        for k, v in updates.items():
            if k in DEFAULT_SETTINGS:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, str(v)),
                )
        conn.commit()
    finally:
        conn.close()
    return get_settings()


def list_accounts(shard: Optional[int] = None, q: str = "") -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        sql = "SELECT id, username, shard, enabled, vps_staged, notes, created_at FROM accounts WHERE 1=1"
        params: List[Any] = []
        if shard is not None:
            sql += " AND shard = ?"
            params.append(shard)
        if q.strip():
            sql += " AND username LIKE ?"
            params.append(f"%{q.strip()}%")
        sql += " ORDER BY vps_staged DESC, shard ASC, enabled DESC, id DESC"
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_staged_usernames(shard: int) -> List[str]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT username FROM accounts WHERE shard = ? AND enabled = 1 AND vps_staged = 1 ORDER BY id ASC",
            (shard,),
        ).fetchall()
        return [r["username"] for r in rows]
    finally:
        conn.close()


def clear_staged_for_shard(shard: int) -> int:
    conn = get_conn()
    try:
        cur = conn.execute(
            "UPDATE accounts SET vps_staged = 0 WHERE shard = ? AND vps_staged = 1",
            (shard,),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def count_staged_accounts() -> int:
    conn = get_conn()
    try:
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM accounts WHERE enabled = 1 AND vps_staged = 1"
            ).fetchone()[0]
        )
    finally:
        conn.close()


def get_shard_usernames(shard: int) -> List[str]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT username FROM accounts WHERE shard = ? AND enabled = 1 ORDER BY id ASC",
            (shard,),
        ).fetchall()
        return [r["username"] for r in rows]
    finally:
        conn.close()


def get_shard_counts() -> Dict[int, Dict[str, int]]:
    conn = get_conn()
    try:
        counts = {i: {"total": 0, "enabled": 0} for i in range(1, 6)}
        rows = conn.execute(
            "SELECT shard, COUNT(*) AS total, SUM(enabled) AS enabled FROM accounts GROUP BY shard"
        ).fetchall()
        for r in rows:
            counts[r["shard"]] = {
                "total": int(r["total"]),
                "enabled": int(r["enabled"] or 0),
            }
        return counts
    finally:
        conn.close()


def add_usernames(
    raw_usernames: List[str], target_shard: Optional[int] = None, notes: str = ""
) -> Dict[str, Any]:
    conn = get_conn()
    added: List[Tuple[str, int]] = []
    skipped_existing: List[str] = []
    warn_vps: List[str] = []
    try:
        counts = {i: 0 for i in range(1, 6)}
        for r in conn.execute(
            "SELECT shard, COUNT(*) AS c FROM accounts WHERE enabled = 1 GROUP BY shard"
        ).fetchall():
            counts[r["shard"]] = int(r["c"])

        ts = now_str()
        seen_batch = set()
        for raw in raw_usernames:
            u = raw.strip().lstrip("@")
            if not u or u.startswith("#") or u in seen_batch:
                continue
            seen_batch.add(u)
            if u in VPS_ACTIVE_17:
                warn_vps.append(u)
            exists = conn.execute(
                "SELECT 1 FROM accounts WHERE LOWER(username) = LOWER(?)", (u,)
            ).fetchone()
            if exists:
                skipped_existing.append(u)
                continue
            shard = target_shard if (target_shard in (1, 2, 3, 4, 5)) else min(
                counts, key=lambda s: (counts[s], s)
            )
            conn.execute(
                "INSERT INTO accounts (username, shard, enabled, vps_staged, notes, created_at) "
                "VALUES (?, ?, 1, 1, ?, ?)",
                (u, shard, notes.strip(), ts),
            )
            counts[shard] += 1
            added.append((u, shard))
        conn.commit()
    finally:
        conn.close()
    return {
        "added": [{"username": u, "shard": s} for u, s in added],
        "skipped_existing": skipped_existing,
        "warn_vps_17": warn_vps,
    }


def update_account(account_id: int, shard: Optional[int] = None, enabled: Optional[int] = None) -> bool:
    conn = get_conn()
    try:
        sets = []
        params: List[Any] = []
        if shard is not None and shard in (1, 2, 3, 4, 5):
            sets.append("shard = ?")
            params.append(shard)
        if enabled is not None:
            sets.append("enabled = ?")
            params.append(1 if enabled else 0)
        if not sets:
            return False
        params.append(account_id)
        cur = conn.execute(f"UPDATE accounts SET {', '.join(sets)} WHERE id = ?", params)
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def delete_account(account_id: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def log_push(
    shard: int, kaggle_account: str, kernel_slug: str, action: str, status: str, message: str
) -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO push_logs (shard, kaggle_account, kernel_slug, action, status, message, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (shard, kaggle_account, kernel_slug, action, status, message[:1000], now_str()),
        )
        conn.commit()
    finally:
        conn.close()


def list_push_logs(limit: int = 40) -> List[Dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT id, shard, kaggle_account, kernel_slug, action, status, message, created_at "
            "FROM push_logs ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
