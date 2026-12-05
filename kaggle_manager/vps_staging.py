"""Temporary VPS staging recorder for newly added usernames.

When a user is added via the Web UI, it is marked `vps_staged = 1` and immediately
monitored/recorded on the VPS by a lightweight `kaggle_runner.py` process (one per
shard that has staged users). Videos are remuxed and uploaded directly to Google Drive
(`tiktok:YYYY-MM-DD`) via `rclone move`, deleting local files immediately.

When that shard is next pushed to Kaggle (`push_shard`), `stop_staging_for_shard(shard)`
sends SIGTERM to the staging process so `kaggle_runner.py` gracefully flushes, remuxes,
and uploads any in-progress recording to Drive, deletes temp files, and exits.
"""

import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

import db

STAGING_DIR = db.DATA_DIR / "vps_staging"
RUNNER_SCRIPT_PATH = Path(
    os.environ.get(
        "RUNNER_SCRIPT_PATH",
        Path(__file__).resolve().parent.parent / "kaggle" / "kaggle_runner.py",
    )
)
VPS_COOKIES_PATH = Path(
    os.environ.get("VPS_COOKIES_PATH", "/secrets/cookies.json")
)
VPS_RCLONE_CONF_PATH = Path(
    os.environ.get("VPS_RCLONE_CONF_PATH", "/secrets/rclone.conf")
)


def _pid_file(shard: int) -> Path:
    return STAGING_DIR / f"shard_{shard}.pid"


def _users_file(shard: int) -> Path:
    return STAGING_DIR / f"shard_{shard}_users.txt"


def _log_file(shard: int) -> Path:
    return STAGING_DIR / f"shard_{shard}.log"


def _read_live_pid(shard: int) -> Optional[int]:
    pf = _pid_file(shard)
    if not pf.exists():
        return None
    try:
        pid = int(pf.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
        return pid
    except (ValueError, ProcessLookupError, PermissionError, OSError):
        try:
            pf.unlink()
        except OSError:
            pass
        return None


def stop_staging_for_shard(shard: int, wait_seconds: float = 15.0) -> bool:
    """Gracefully stop (SIGTERM) the VPS staging recorder for a shard.

    `kaggle_runner.py` traps SIGTERM, flushes/remuxes any active recording,
    uploads to Google Drive (`rclone move`), deletes local temp files, and exits.
    """
    pid = _read_live_pid(shard)
    if pid is None:
        return False
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    except OSError:
        return False

    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
            time.sleep(0.5)
        except ProcessLookupError:
            break
    try:
        _pid_file(shard).unlink()
    except OSError:
        pass
    return True


def sync_staging_for_shard(shard: int) -> Dict[str, object]:
    """Ensure VPS staging recorder for `shard` matches its current `vps_staged=1` users."""
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    users = db.get_staged_usernames(shard)

    # Stop existing staging process gracefully first (if running)
    was_running = stop_staging_for_shard(shard, wait_seconds=10.0)

    if not users:
        return {"shard": shard, "running": False, "users": [], "stopped_previous": was_running}

    if not RUNNER_SCRIPT_PATH.exists():
        return {"shard": shard, "running": False, "error": f"Runner not found: {RUNNER_SCRIPT_PATH}"}

    uf = _users_file(shard)
    uf.write_text("\n".join(users) + "\n", encoding="utf-8")

    settings = db.get_settings()
    rclone_remote = settings.get("rclone_remote", "tiktok:").strip()
    temp_dir = Path(f"/tmp/vps_staging_s{shard}")
    fallback_dir = STAGING_DIR / f"fallback_s{shard}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    fallback_dir.mkdir(parents=True, exist_ok=True)

    cmd: List[str] = [
        sys.executable, "-u", str(RUNNER_SCRIPT_PATH),
        "--usernames", str(uf),
        "--cookies", str(VPS_COOKIES_PATH),
        "--temp-dir", str(temp_dir),
        "--output-dir", str(fallback_dir),
        "--quota-root", str(STAGING_DIR),
        "--max-output-gb", "5.0",
        "--max-runtime-hours", "24.0",
        "--scan-workers", "2",
        "--scan-interval", "25",
        "--segment-minutes", settings.get("segment_minutes", "45"),
        "--segment-max-mb", settings.get("segment_max_mb", "1200"),
    ]
    if rclone_remote and VPS_RCLONE_CONF_PATH.exists():
        cmd.extend(["--rclone-remote", rclone_remote, "--rclone-conf", str(VPS_RCLONE_CONF_PATH)])

    env = os.environ.copy()
    tiktok_src = os.environ.get("TIKTOK_SRC_DIR", "/app/tiktok_src")
    if os.path.isdir(tiktok_src):
        prev = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{tiktok_src}:{prev}" if prev else tiktok_src

    log_fp = open(_log_file(shard), "a", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        stdout=log_fp,
        stderr=subprocess.STDOUT,
        env=env,
        start_new_session=True,
    )
    log_fp.close()
    _pid_file(shard).write_text(str(proc.pid), encoding="utf-8")
    return {"shard": shard, "running": True, "pid": proc.pid, "users": users}


def get_staging_status() -> Dict[int, Dict[str, object]]:
    out: Dict[int, Dict[str, object]] = {}
    for s in range(1, 6):
        users = db.get_staged_usernames(s)
        pid = _read_live_pid(s)
        out[s] = {"running": pid is not None, "pid": pid, "users": users}
    return out


def restore_all_staged() -> None:
    """On startup, resume VPS staging for any shards that still have vps_staged=1 users."""
    for s in range(1, 6):
        if db.get_staged_usernames(s) and _read_live_pid(s) is None:
            sync_staging_for_shard(s)
