#!/usr/bin/env python3
"""Build and push private Kaggle notebooks (Save Version) for TikTok LIVE shards.

Can be invoked directly by VPS cron (e.g. `0 0,12 * * *`) or imported by app.py.
"""

import argparse
import base64
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import db
import vps_staging

KAGGLE_ACCOUNTS_DIR = Path(
    os.environ.get("KAGGLE_ACCOUNTS_DIR", "/home/nduythanh/kaggle_scal_tool/config")
)
RUNNER_SCRIPT_PATH = Path(
    os.environ.get(
        "RUNNER_SCRIPT_PATH",
        Path(__file__).resolve().parent.parent / "kaggle" / "kaggle_runner.py",
    )
)
TIKTOK_SRC_DIR = Path(
    os.environ.get(
        "TIKTOK_SRC_DIR",
        Path(__file__).resolve().parent.parent / "src",
    )
)
VPS_COOKIES_PATH = Path(
    os.environ.get("VPS_COOKIES_PATH", "/home/nduythanh/apps/tiktok-live/src/cookies.json")
)
VPS_RCLONE_CONF_PATH = Path(
    os.environ.get("VPS_RCLONE_CONF_PATH", "/home/nduythanh/.config/rclone/tiktok_upload.conf")
)


def list_available_kaggle_accounts() -> List[str]:
    if not KAGGLE_ACCOUNTS_DIR.exists():
        return []
    out = []
    for entry in sorted(KAGGLE_ACCOUNTS_DIR.iterdir()):
        if entry.is_dir() and ((entry / "access_token").exists() or (entry / "kaggle.json").exists()):
            out.append(entry.name)
    return out


def get_kaggle_api(account: str):
    cfg_dir = KAGGLE_ACCOUNTS_DIR / account
    token_file = cfg_dir / "access_token"
    cfg_file = cfg_dir / "kaggle.json"
    if not token_file.exists() and not cfg_file.exists():
        raise FileNotFoundError(
            f"No access_token or kaggle.json found for account '{account}' in {cfg_dir}"
        )

    os.environ["KAGGLE_CONFIG_DIR"] = str(cfg_dir)
    os.environ.pop("KAGGLE_API_TOKEN", None)
    if token_file.exists():
        tok = token_file.read_text(encoding="utf-8").strip()
        if tok:
            os.environ["KAGGLE_API_TOKEN"] = tok
    elif cfg_file.exists():
        try:
            data = json.loads(cfg_file.read_text(encoding="utf-8"))
            key = str(data.get("key", "")).strip()
            if key.startswith("KGAT_"):
                os.environ["KAGGLE_API_TOKEN"] = key
        except Exception:
            pass

    from kaggle.api.kaggle_api_extended import KaggleApi

    api = KaggleApi()
    if cfg_file.exists():
        api.config = str(cfg_file)
    api.authenticate()
    return api


def kernel_slug_for(shard: int, settings: Dict[str, str]) -> str:
    prefix = settings.get("kernel_prefix", "tiktok-live-shard").strip() or "tiktok-live-shard"
    return f"{prefix}-{shard}"


def get_shard_status(shard: int, settings: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    settings = settings or db.get_settings()
    account = db.get_account_for_shard(shard, settings)
    slug = kernel_slug_for(shard, settings)
    ref = f"{account}/{slug}"
    try:
        api = get_kaggle_api(account)
        resp = api.kernels_status(ref)
        status = getattr(resp, "status", None)
        if status is None and isinstance(resp, dict):
            status = resp.get("status")
        status_str = str(status).upper() if status is not None else "UNKNOWN"
        # Normalize enum strings like "KernelWorkerStatus.RUNNING"
        if "." in status_str:
            status_str = status_str.split(".")[-1]
        failure = getattr(resp, "failure_message", None) or (
            resp.get("failureMessage") if isinstance(resp, dict) else ""
        )
        return {
            "shard": shard,
            "account": account,
            "ref": ref,
            "status": status_str,
            "failure_message": str(failure or ""),
        }
    except Exception as e:
        msg = str(e)
        if any(k in msg for k in ("404", "Not Found", "403", "Cannot access kernel", "kernels.get")):
            return {
                "shard": shard,
                "account": account,
                "ref": ref,
                "status": "NOT_PUSHED",
                "failure_message": "",
            }
        return {
            "shard": shard,
            "account": account,
            "ref": ref,
            "status": "CHECK_ERROR",
            "failure_message": msg[:300],
        }


def _read_b64_if_exists(path: Path) -> str:
    if path.exists():
        return base64.b64encode(path.read_bytes()).decode("ascii")
    return ""


def _pack_tiktok_src_b64() -> str:
    """Pack core/, http_utils/, utils/ into an in-memory tar.gz base64 string."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for sub in ("core", "http_utils", "utils"):
            sub_dir = TIKTOK_SRC_DIR / sub
            if not sub_dir.exists():
                continue
            for py_file in sorted(sub_dir.rglob("*.py")):
                rel = py_file.relative_to(TIKTOK_SRC_DIR)
                tf.add(py_file, arcname=str(rel))
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _build_notebook_dict(shard: int, usernames: List[str], settings: Dict[str, str]) -> dict:
    runner_b64 = _read_b64_if_exists(RUNNER_SCRIPT_PATH)
    if not runner_b64:
        raise FileNotFoundError(f"kaggle_runner.py not found at {RUNNER_SCRIPT_PATH}")
    src_b64 = _pack_tiktok_src_b64()

    embed_secrets = settings.get("embed_vps_secrets", "1") == "1"
    cookies_b64 = _read_b64_if_exists(VPS_COOKIES_PATH) if embed_secrets else ""
    rclone_b64 = _read_b64_if_exists(VPS_RCLONE_CONF_PATH) if embed_secrets else ""

    rclone_remote = settings.get("rclone_remote", "tiktok:")
    max_hours = float(settings.get("max_runtime_hours", "11.3"))
    max_gb = float(settings.get("max_output_gb", "17.5"))
    seg_min = int(settings.get("segment_minutes", "45"))
    seg_mb = int(settings.get("segment_max_mb", "1200"))
    scan_workers = int(settings.get("scan_workers", "3"))
    scan_interval = int(settings.get("scan_interval", "25"))

    cells = [
        {
            "cell_type": "markdown",
            "metadata": {},
            "source": [
                f"# TikTok LIVE Recorder — Shard {shard}/5 ({len(usernames)} accounts)\n",
                "\n",
                "Auto-generated & pushed by VPS Kaggle Manager (private kernel, self-contained).\n",
            ],
        },
        {
            "cell_type": "code",
            "metadata": {},
            "execution_count": None,
            "outputs": [],
            "source": [
                f"SHARD_ID = {shard}\n",
                f"RCLONE_REMOTE = {rclone_remote!r}\n",
                f"MAX_RUNTIME_HOURS = {max_hours}\n",
                f"MAX_OUTPUT_GB = {max_gb}\n",
                f"SEGMENT_MINUTES = {seg_min}\n",
                f"SEGMENT_MAX_MB = {seg_mb}\n",
                f"SCAN_WORKERS = {scan_workers}\n",
                f"SCAN_INTERVAL = {scan_interval}\n",
                f"USERNAMES = {json.dumps(usernames, ensure_ascii=False)}\n",
                "print(f'Shard {SHARD_ID}: {len(USERNAMES)} active accounts')\n",
            ],
        },
        {
            "cell_type": "code",
            "metadata": {},
            "execution_count": None,
            "outputs": [],
            "source": [
                "!apt-get -qq update && apt-get -qq install -y ffmpeg rclone > /dev/null 2>&1 && echo 'ffmpeg & rclone OK'\n",
                "!pip -q install curl_cffi ffmpeg-python requests distro && echo 'Python deps OK'\n",
            ],
        },
        {
            "cell_type": "code",
            "metadata": {},
            "execution_count": None,
            "outputs": [],
            "source": [
                "import base64, io, os, tarfile\n",
                "from pathlib import Path\n",
                "\n",
                f"RUNNER_B64 = {runner_b64!r}\n",
                f"SRC_TAR_B64 = {src_b64!r}\n",
                f"FALLBACK_COOKIES_B64 = {cookies_b64!r}\n",
                f"FALLBACK_RCLONE_B64 = {rclone_b64!r}\n",
                "\n",
                "Path('/tmp/repo/src').mkdir(parents=True, exist_ok=True)\n",
                "Path('/tmp/repo/kaggle').mkdir(parents=True, exist_ok=True)\n",
                "with tarfile.open(fileobj=io.BytesIO(base64.b64decode(SRC_TAR_B64)), mode='r:gz') as tf:\n",
                "    tf.extractall('/tmp/repo/src')\n",
                "RUNNER_PATH = '/tmp/repo/kaggle/kaggle_runner.py'\n",
                "Path(RUNNER_PATH).write_bytes(base64.b64decode(RUNNER_B64))\n",
                "SHARD_PATH = f'/tmp/shard_{SHARD_ID}.txt'\n",
                "Path(SHARD_PATH).write_text('\\n'.join(USERNAMES) + '\\n', encoding='utf-8')\n",
                "print('Unpacked self-contained TikTok src + runner OK.')\n",
                "\n",
                "try:\n",
                "    from kaggle_secrets import UserSecretsClient\n",
                "    _sec = UserSecretsClient()\n",
                "except Exception:\n",
                "    _sec = None\n",
                "\n",
                "def _get_secret(name):\n",
                "    if _sec is not None:\n",
                "        try:\n",
                "            return (_sec.get_secret(name) or '').strip()\n",
                "        except Exception:\n",
                "            pass\n",
                "    return os.environ.get(name, '').strip()\n",
                "\n",
                "COOKIES_PATH = '/tmp/cookies.json'\n",
                "c_raw = _get_secret('TIKTOK_COOKIES')\n",
                "if c_raw:\n",
                "    Path(COOKIES_PATH).write_text(c_raw, encoding='utf-8')\n",
                "    print('Cookies loaded from Kaggle Secrets.')\n",
                "elif FALLBACK_COOKIES_B64:\n",
                "    Path(COOKIES_PATH).write_bytes(base64.b64decode(FALLBACK_COOKIES_B64))\n",
                "    print('Cookies loaded from private kernel bundle.')\n",
                "else:\n",
                "    Path(COOKIES_PATH).write_text('{}', encoding='utf-8')\n",
                "    print('WARN: No cookies configured.')\n",
                "\n",
                "RCLONE_CONF_PATH = '/tmp/rclone.conf'\n",
                "r_raw = _get_secret('RCLONE_CONF')\n",
                "if r_raw:\n",
                "    if '[' not in r_raw:\n",
                "        try:\n",
                "            r_raw = base64.b64decode(r_raw).decode('utf-8')\n",
                "        except Exception:\n",
                "            pass\n",
                "    Path(RCLONE_CONF_PATH).write_text(r_raw, encoding='utf-8')\n",
                "    print('rclone.conf loaded from Kaggle Secrets.')\n",
                "elif FALLBACK_RCLONE_B64:\n",
                "    Path(RCLONE_CONF_PATH).write_bytes(base64.b64decode(FALLBACK_RCLONE_B64))\n",
                "    print('rclone.conf loaded from private kernel bundle.')\n",
                "else:\n",
                "    RCLONE_CONF_PATH = ''\n",
                "    print('No rclone.conf -> using Kaggle Output fallback (< 17.5 GB).')\n",
            ],
        },
        {
            "cell_type": "code",
            "metadata": {},
            "execution_count": None,
            "outputs": [],
            "source": [
                "import subprocess, sys\n",
                "cmd = [\n",
                "    sys.executable, RUNNER_PATH,\n",
                "    '--usernames', SHARD_PATH,\n",
                "    '--cookies', COOKIES_PATH,\n",
                "    '--temp-dir', '/tmp/tiktok_rec',\n",
                "    '--output-dir', '/kaggle/working/videos',\n",
                "    '--quota-root', '/kaggle/working',\n",
                "    '--max-output-gb', str(MAX_OUTPUT_GB),\n",
                "    '--max-runtime-hours', str(MAX_RUNTIME_HOURS),\n",
                "    '--scan-workers', str(SCAN_WORKERS),\n",
                "    '--scan-interval', str(SCAN_INTERVAL),\n",
                "    '--segment-minutes', str(SEGMENT_MINUTES),\n",
                "    '--segment-max-mb', str(SEGMENT_MAX_MB),\n",
                "]\n",
                "if RCLONE_REMOTE and RCLONE_CONF_PATH:\n",
                "    cmd.extend(['--rclone-remote', RCLONE_REMOTE, '--rclone-conf', RCLONE_CONF_PATH])\n",
                "res = subprocess.run(cmd)\n",
                "print('Runner exited with code:', res.returncode)\n",
                "if res.returncode != 0:\n",
                "    raise RuntimeError(f'kaggle_runner exited with code {res.returncode}')\n",
            ],
        },
    ]

    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.10.0"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def list_rotation_pool() -> List[str]:
    """Accounts that have a modern access_token file (ready for automatic rotation)."""
    if not KAGGLE_ACCOUNTS_DIR.exists():
        return []
    out = []
    for entry in sorted(KAGGLE_ACCOUNTS_DIR.iterdir()):
        if entry.is_dir() and (entry / "access_token").exists():
            if (entry / "access_token").read_text(encoding="utf-8").strip():
                out.append(entry.name)
    return out


def pick_next_account(current_account: str, settings: Dict[str, str]) -> str:
    if settings.get("rotate_accounts", "1") != "1":
        return current_account
    pool = list_rotation_pool()
    if len(pool) < 2:
        return current_account
    if current_account in pool:
        idx = (pool.index(current_account) + 1) % len(pool)
        return pool[idx]
    return pool[0]


def push_shard(shard: int, force: bool = False, source: str = "manual") -> Dict[str, Any]:
    settings = db.get_settings()
    current_account = db.get_account_for_shard(shard, settings)
    slug = kernel_slug_for(shard, settings)

    usernames = db.get_shard_usernames(shard)
    if not usernames:
        msg = f"Shard {shard} has 0 enabled accounts; skipped."
        db.log_push(shard, current_account, slug, source, "SKIPPED_EMPTY", msg)
        return {"shard": shard, "status": "SKIPPED_EMPTY", "message": msg}

    if not force:
        st = get_shard_status(shard, settings)
        if st["status"] in ("RUNNING", "QUEUED"):
            msg = f"Kernel {current_account}/{slug} is already {st['status']}; skipped."
            db.log_push(shard, current_account, slug, source, f"SKIPPED_{st['status']}", msg)
            return {"shard": shard, "status": f"SKIPPED_{st['status']}", "message": msg}

    # Rotate to the next active Kaggle account for this run
    account = pick_next_account(current_account, settings)
    ref = f"{account}/{slug}"

    tmp_dir = Path(tempfile.mkdtemp(prefix=f"kg_shard_{shard}_"))
    try:
        nb_filename = f"{slug}.ipynb"
        nb_dict = _build_notebook_dict(shard, usernames, settings)
        (tmp_dir / nb_filename).write_text(
            json.dumps(nb_dict, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        metadata = {
            "id": ref,
            "title": f"TikTok Live Shard {shard}",
            "code_file": nb_filename,
            "language": "python",
            "kernel_type": "notebook",
            "is_private": True,
            "enable_gpu": False,
            "enable_tpu": False,
            "enable_internet": True,
            "dataset_sources": [],
            "competition_sources": [],
            "kernel_sources": [],
            "model_sources": [],
        }
        (tmp_dir / "kernel-metadata.json").write_text(
            json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
        )

        api = get_kaggle_api(account)
        resp = api.kernels_push(str(tmp_dir))
        ver = getattr(resp, "version_number", None) or (
            resp.get("versionNumber") if isinstance(resp, dict) else ""
        )
        url = getattr(resp, "url", None) or (
            resp.get("url") if isinstance(resp, dict) else f"https://www.kaggle.com/code/{ref}"
        )
        msg = f"Pushed {len(usernames)} users -> v{ver} ({url})"
        if account != current_account:
            db.update_settings({f"shard_{shard}_account": account})
            msg += f" [rotated {current_account} -> {account}]"
        cleared = db.clear_staged_for_shard(shard)
        stopped_vps = vps_staging.stop_staging_for_shard(shard, wait_seconds=20.0)
        if cleared or stopped_vps:
            msg += f" | Stopped VPS staging ({cleared} staged accs handed off to Kaggle)"
        db.log_push(shard, account, slug, source, "PUSHED", msg)
        return {"shard": shard, "status": "PUSHED", "message": msg, "url": str(url)}
    except Exception as e:
        msg = f"Push failed for {ref}: {e}"
        db.log_push(shard, account, slug, source, "ERROR", msg)
        return {"shard": shard, "status": "ERROR", "message": msg}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def main() -> int:
    db.init_db()
    parser = argparse.ArgumentParser(description="Trigger Kaggle Save Version for TikTok shards")
    parser.add_argument("--shard", type=int, choices=[1, 2, 3, 4, 5], help="Push a single shard")
    parser.add_argument("--all", action="store_true", help="Push all 5 shards")
    parser.add_argument("--status", action="store_true", help="Print status of all 5 shards")
    parser.add_argument("--force", action="store_true", help="Push even if currently RUNNING")
    parser.add_argument("--source", default="cron", help="Log action label (cron/manual)")
    args = parser.parse_args()

    if args.status:
        for s in range(1, 6):
            print(json.dumps(get_shard_status(s), ensure_ascii=False))
        return 0

    shards = [args.shard] if args.shard else ([1, 2, 3, 4, 5] if args.all else [])
    if not shards:
        parser.print_help()
        return 1

    errors = 0
    for s in shards:
        res = push_shard(s, force=args.force, source=args.source)
        print(json.dumps(res, ensure_ascii=False), flush=True)
        if res["status"] == "ERROR":
            errors += 1
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
