"""FastAPI web dashboard to manage TikTok usernames and trigger Kaggle Save Version."""

import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel

import db
import trigger_kaggle
import vps_staging

app = FastAPI(title="TikTok Kaggle Manager")

COOKIE_NAME = "tkm_session"
COOKIE_MAX_AGE = 365 * 24 * 3600  # 365 days
WEB_PASSWORD = os.environ.get("WEB_PASSWORD", "jMd0nlfFM9fr6SQp")


def _get_session_secret() -> bytes:
    secret_file = db.DATA_DIR / ".session_secret"
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    if secret_file.exists():
        val = secret_file.read_text(encoding="utf-8").strip()
        if val:
            return val.encode("utf-8")
    val = secrets.token_hex(32)
    secret_file.write_text(val, encoding="utf-8")
    try:
        os.chmod(secret_file, 0o600)
    except OSError:
        pass
    return val.encode("utf-8")


def _make_session_token(days: int = 365) -> str:
    exp = int(time.time()) + days * 86400
    payload = f"admin:{exp}"
    sig = hmac.new(_get_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}:{sig}"


def _verify_session_token(token: Optional[str]) -> bool:
    if not token:
        return False
    parts = token.split(":")
    if len(parts) != 3:
        return False
    user, exp_str, sig = parts
    try:
        if int(exp_str) < int(time.time()):
            return False
    except ValueError:
        return False
    payload = f"{user}:{exp_str}"
    expected = hmac.new(_get_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


def _is_direct_local_request(request: Request) -> bool:
    # Requests coming through Caddy/reverse proxy always carry X-Forwarded-For / X-Forwarded-Proto
    if request.headers.get("x-forwarded-for") or request.headers.get("x-forwarded-proto"):
        return False
    client_host = request.client.host if request.client else ""
    return client_host in ("127.0.0.1", "::1", "localhost") or client_host.startswith("172.")


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path in ("/health", "/login", "/api/login", "/logout"):
        return await call_next(request)
    if _is_direct_local_request(request):
        return await call_next(request)
    if _verify_session_token(request.cookies.get(COOKIE_NAME)):
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return RedirectResponse(url="/login", status_code=302)


@app.on_event("startup")
def _startup() -> None:
    db.init_db()
    _get_session_secret()
    vps_staging.restore_all_staged()


class LoginReq(BaseModel):
    password: str
    remember: bool = True


class AddAccountsReq(BaseModel):
    usernames_text: str
    shard: Optional[int] = None
    notes: str = ""


class UpdateAccountReq(BaseModel):
    shard: Optional[int] = None
    enabled: Optional[bool] = None


class UpdateSettingsReq(BaseModel):
    settings: Dict[str, str]


class PushReq(BaseModel):
    shard: Optional[int] = None
    force: bool = False


@app.get("/health")
def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.post("/api/login")
def api_login(req: LoginReq, request: Request):
    if not hmac.compare_digest(req.password, WEB_PASSWORD):
        raise HTTPException(status_code=401, detail="Sai mật khẩu.")
    days = 365 if req.remember else 1
    token = _make_session_token(days=days)
    is_https = request.headers.get("x-forwarded-proto", "") == "https" or request.url.scheme == "https"
    resp = JSONResponse({"ok": True})
    resp.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=days * 86400,
        httponly=True,
        secure=is_https,
        samesite="lax",
        path="/",
    )
    return resp


@app.get("/logout")
def logout():
    resp = RedirectResponse(url="/login", status_code=302)
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


LOGIN_HTML = """<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Đăng nhập — TikTok Kaggle Manager</title>
  <style>
    body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center; font-family:system-ui,-apple-system,sans-serif; background:#0f172a; color:#f1f5f9; }
    .box { width:100%; max-width:360px; background:#1e293b; border:1px solid #334155; border-radius:12px; padding:24px; }
    h2 { margin:0 0 6px; font-size:20px; }
    p { margin:0 0 16px; font-size:13px; color:#94a3b8; }
    input[type=password] { width:100%; box-sizing:border-box; background:#0b1220; color:#f1f5f9; border:1px solid #334155; border-radius:8px; padding:10px 12px; font-size:14px; }
    label { display:flex; align-items:center; gap:8px; margin:12px 0 16px; font-size:13px; color:#cbd5e1; }
    button { width:100%; background:#38bdf8; color:#082f49; border:0; border-radius:8px; padding:10px; font-weight:700; font-size:14px; cursor:pointer; }
    .err { margin-top:10px; font-size:13px; color:#fca5a5; min-height:18px; }
  </style>
</head>
<body>
  <div class="box">
    <h2>TikTok Kaggle Manager</h2>
    <p>Đăng nhập 1 lần để ghi nhớ thiết bị này suốt 365 ngày.</p>
    <form onsubmit="doLogin(event)">
      <input id="pw" type="password" placeholder="Nhập mật khẩu..." autofocus required>
      <label><input id="rem" type="checkbox" checked> Ghi nhớ thiết bị này (365 ngày)</label>
      <button type="submit">Đăng nhập</button>
    </form>
    <div id="err" class="err"></div>
  </div>
  <script>
    async function doLogin(e) {
      e.preventDefault();
      document.getElementById('err').textContent = '';
      const r = await fetch('/api/login', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({password: document.getElementById('pw').value, remember: document.getElementById('rem').checked})
      });
      if (r.ok) { location.href = '/'; return; }
      const d = await r.json().catch(() => ({}));
      document.getElementById('err').textContent = d.detail || 'Đăng nhập thất bại';
    }
  </script>
</body>
</html>
"""


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    if _verify_session_token(request.cookies.get(COOKIE_NAME)):
        return RedirectResponse(url="/", status_code=302)
    return LOGIN_HTML


@app.get("/api/overview")
def api_overview() -> Dict[str, Any]:
    counts = db.get_shard_counts()
    settings = db.get_settings()
    return {
        "shard_counts": counts,
        "total_accounts": sum(v["total"] for v in counts.values()),
        "total_enabled": sum(v["enabled"] for v in counts.values()),
        "settings": settings,
        "available_kaggle_accounts": trigger_kaggle.list_available_kaggle_accounts(),
        "vps_active_17_count": len(db.VPS_ACTIVE_17),
        "vps_staged_count": db.count_staged_accounts(),
        "vps_staging": vps_staging.get_staging_status(),
        "recent_logs": db.list_push_logs(30),
    }


@app.get("/api/accounts")
def api_list_accounts(shard: Optional[int] = None, q: str = "") -> Dict[str, Any]:
    return {"items": db.list_accounts(shard=shard, q=q)}


@app.post("/api/accounts")
def api_add_accounts(req: AddAccountsReq) -> Dict[str, Any]:
    tokens = [t for t in re.split(r"[\s,;]+", req.usernames_text.strip()) if t]
    if not tokens:
        raise HTTPException(status_code=400, detail="Chưa nhập username nào.")
    res = db.add_usernames(tokens, target_shard=req.shard, notes=req.notes)
    affected_shards = sorted({item["shard"] for item in res["added"]})
    staging_started = []
    for s in affected_shards:
        staging_started.append(vps_staging.sync_staging_for_shard(s))
    res["vps_staging"] = staging_started
    return res


@app.patch("/api/accounts/{account_id}")
def api_update_account(account_id: int, req: UpdateAccountReq) -> Dict[str, Any]:
    ok = db.update_account(
        account_id,
        shard=req.shard,
        enabled=(1 if req.enabled else 0) if req.enabled is not None else None,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    for s in range(1, 6):
        st = vps_staging.get_staging_status()[s]
        if st["running"] or st["users"]:
            vps_staging.sync_staging_for_shard(s)
    return {"ok": True}


@app.delete("/api/accounts/{account_id}")
def api_delete_account(account_id: int) -> Dict[str, Any]:
    if not db.delete_account(account_id):
        raise HTTPException(status_code=404, detail="Không tìm thấy tài khoản.")
    for s in range(1, 6):
        st = vps_staging.get_staging_status()[s]
        if st["running"] or st["users"]:
            vps_staging.sync_staging_for_shard(s)
    return {"ok": True}


@app.put("/api/settings")
def api_update_settings(req: UpdateSettingsReq) -> Dict[str, Any]:
    return {"settings": db.update_settings(req.settings)}


@app.get("/api/kaggle/status")
def api_kaggle_status() -> Dict[str, Any]:
    settings = db.get_settings()
    return {"shards": [trigger_kaggle.get_shard_status(s, settings) for s in range(1, 6)]}


@app.post("/api/kaggle/push")
def api_kaggle_push(req: PushReq) -> Dict[str, Any]:
    shards = [req.shard] if req.shard in (1, 2, 3, 4, 5) else [1, 2, 3, 4, 5]
    results = [trigger_kaggle.push_shard(s, force=req.force, source="web") for s in shards]
    return {"results": results}


HTML_PAGE = """<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>TikTok Kaggle Manager</title>
  <style>
    :root { --bg:#0f172a; --card:#1e293b; --muted:#94a3b8; --text:#f1f5f9; --accent:#38bdf8; --ok:#22c55e; --warn:#f59e0b; --err:#ef4444; --border:#334155; }
    * { box-sizing: border-box; }
    body { margin:0; font-family: system-ui, -apple-system, sans-serif; background:var(--bg); color:var(--text); }
    .wrap { max-width: 1200px; margin: 0 auto; padding: 20px; }
    h1 { margin: 0 0 6px; font-size: 22px; }
    .sub { color: var(--muted); font-size: 13px; margin-bottom: 18px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; margin-bottom: 18px; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px; }
    .stat-num { font-size: 24px; font-weight: 700; margin-top: 4px; }
    .row { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
    .cols { display: grid; grid-template-columns: 1.1fr 1fr; gap: 16px; margin-bottom: 18px; }
    @media (max-width: 900px) { .cols { grid-template-columns: 1fr; } }
    textarea, input, select { background: #0b1220; color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; font-size: 13px; }
    textarea { width: 100%; min-height: 96px; resize: vertical; }
    button { background: var(--accent); color: #082f49; border: 0; border-radius: 8px; padding: 8px 14px; font-weight: 600; cursor: pointer; font-size: 13px; }
    button.sec { background: #334155; color: var(--text); }
    button.danger { background: var(--err); color: #fff; padding: 4px 8px; font-size: 12px; }
    button:disabled { opacity: 0.5; cursor: wait; }
    table { width: 100%; border-collapse: collapse; font-size: 13px; }
    th, td { text-align: left; padding: 8px; border-bottom: 1px solid var(--border); }
    th { color: var(--muted); font-weight: 600; }
    .badge { display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }
    .b-ok { background:#14532d; color:#86efac; }
    .b-run { background:#0c4a6e; color:#7dd3fc; }
    .b-warn { background:#78350f; color:#fde68a; }
    .b-err { background:#7f1d1d; color:#fca5a5; }
    .msg { margin-top: 8px; font-size: 13px; color: #7dd3fc; white-space: pre-wrap; }
    .scroll { max-height: 420px; overflow: auto; }
  </style>
</head>
<body>
<div class="wrap">
  <div class="row" style="justify-content:space-between;margin-bottom:6px">
    <h1 style="margin:0">TikTok Kaggle Save Version Manager</h1>
    <a href="/logout" style="color:var(--muted);font-size:13px;text-decoration:none;border:1px solid var(--border);padding:5px 10px;border-radius:8px">Đăng xuất</a>
  </div>
  <div class="sub">Cron trên VPS tự kiểm tra mỗi <b>30 phút</b> để giữ đủ 5 shard chạy 24/24 · Tự động đẩy video lên Drive theo ngày (<code>YYYY-MM-DD</code>) hoặc fallback &lt; 17.5 GB.</div>

  <div class="grid">
    <div class="card"><div class="sub">Tổng user đang bật</div><div class="stat-num" id="st-enabled">-</div></div>
    <div class="card"><div class="sub">Tài khoản Kaggle đang dùng</div><div class="stat-num" style="font-size:18px" id="st-acc">-</div></div>
    <div class="card"><div class="sub">Đang chạy tạm VPS (chờ push)</div><div class="stat-num" id="st-staged">0</div></div>
    <div class="card"><div class="sub">Rclone Remote</div><div class="stat-num" style="font-size:18px" id="st-remote">-</div></div>
  </div>

  <div class="cols">
    <div class="card">
      <h3 style="margin-top:0">1. Thêm Username mới</h3>
      <textarea id="add-text" placeholder="Dán 1 hoặc nhiều username (mỗi dòng 1 acc, có hoặc không có @)..."></textarea>
      <div class="row" style="margin-top:10px">
        <select id="add-shard">
          <option value="">Tự chia đều vào 5 shard</option>
          <option value="1">Shard 1</option><option value="2">Shard 2</option>
          <option value="3">Shard 3</option><option value="4">Shard 4</option>
          <option value="5">Shard 5</option>
        </select>
        <input id="add-notes" placeholder="Ghi chú (tùy chọn)" style="flex:1">
        <button onclick="addUsers()">+ Thêm vào danh sách</button>
      </div>
      <div id="add-msg" class="msg"></div>
    </div>

    <div class="card">
      <h3 style="margin-top:0">2. Cấu hình Kaggle &amp; Lưu trữ</h3>
      <div class="row" style="margin-bottom:8px">
        <label style="width:130px;font-size:13px">Tài khoản Kaggle</label>
        <select id="cfg-account" style="flex:1"></select>
      </div>
      <div class="row" style="margin-bottom:8px">
        <label style="width:130px;font-size:13px">Rclone Remote</label>
        <input id="cfg-remote" style="flex:1" placeholder="tiktok: (để trống = chỉ lưu Kaggle Output)">
      </div>
      <div class="row" style="margin-bottom:8px">
        <label style="width:130px;font-size:13px">Max giờ / Max GB</label>
        <input id="cfg-hours" style="width:90px" type="number" step="0.1">
        <input id="cfg-gb" style="width:90px" type="number" step="0.5">
        <label style="font-size:12px;color:var(--muted)"><input type="checkbox" id="cfg-embed"> Nhúng cookies &amp; rclone VPS vào private kernel</label>
      </div>
      <button class="sec" onclick="saveSettings()">Lưu cấu hình</button>
      <div id="cfg-msg" class="msg"></div>
    </div>
  </div>

  <div class="card" style="margin-bottom:18px">
    <div class="row" style="justify-content:space-between;margin-bottom:10px">
      <h3 style="margin:0">3. Trạng thái &amp; Kích hoạt 5 Kaggle Shards</h3>
      <div class="row">
        <label style="font-size:12px;color:var(--muted)"><input type="checkbox" id="force-push"> Force push (kể cả đang RUNNING)</label>
        <button class="sec" onclick="checkStatus(this)">Kiểm tra trạng thái Kaggle</button>
        <button onclick="pushShard(null, this)">Push tất cả 5 Shards</button>
      </div>
    </div>
    <table>
      <thead><tr><th>Shard</th><th>Tài khoản Kaggle</th><th>Số acc bật / tổng</th><th>Kernel Ref</th><th>Trạng thái Kaggle</th><th>Thao tác</th></tr></thead>
      <tbody id="shard-tbody"></tbody>
    </table>
    <div id="push-msg" class="msg"></div>
  </div>

  <div class="cols">
    <div class="card">
      <div class="row" style="justify-content:space-between;margin-bottom:10px">
        <h3 style="margin:0">4. Danh sách Username</h3>
        <div class="row">
          <select id="filter-shard" onchange="loadAccounts()">
            <option value="">Tất cả shard</option>
            <option value="1">Shard 1</option><option value="2">Shard 2</option>
            <option value="3">Shard 3</option><option value="4">Shard 4</option>
            <option value="5">Shard 5</option>
          </select>
          <input id="filter-q" placeholder="Tìm username..." oninput="loadAccounts()">
        </div>
      </div>
      <div class="scroll">
        <table>
          <thead><tr><th>Username</th><th>Shard</th><th>Trạng thái</th><th>Xóa</th></tr></thead>
          <tbody id="acc-tbody"></tbody>
        </table>
      </div>
    </div>

    <div class="card">
      <h3 style="margin-top:0">5. Lịch sử Push / Cron gần đây</h3>
      <div class="scroll">
        <table>
          <thead><tr><th>Thời gian</th><th>Shard</th><th>Nguồn</th><th>Kết quả</th><th>Chi tiết</th></tr></thead>
          <tbody id="log-tbody"></tbody>
        </table>
      </div>
    </div>
  </div>
</div>

<script>
let overview = null;
let liveStatuses = {};

async function loadOverview() {
  const r = await fetch('/api/overview');
  overview = await r.json();
  document.getElementById('st-enabled').textContent = `${overview.total_enabled} / ${overview.total_accounts}`;
  document.getElementById('st-acc').textContent = overview.settings.kaggle_account;
  document.getElementById('st-remote').textContent = overview.settings.rclone_remote || '(Fallback <17.5GB)';
  document.getElementById('st-staged').textContent = overview.vps_staged_count || 0;

  const sel = document.getElementById('cfg-account');
  sel.innerHTML = '';
  const accs = overview.available_kaggle_accounts.length ? overview.available_kaggle_accounts : [overview.settings.kaggle_account];
  for (const a of accs) {
    const opt = document.createElement('option');
    opt.value = a; opt.textContent = a;
    if (a === overview.settings.kaggle_account) opt.selected = true;
    sel.appendChild(opt);
  }
  document.getElementById('cfg-remote').value = overview.settings.rclone_remote;
  document.getElementById('cfg-hours').value = overview.settings.max_runtime_hours;
  document.getElementById('cfg-gb').value = overview.settings.max_output_gb;
  document.getElementById('cfg-embed').checked = overview.settings.embed_vps_secrets === '1';

  renderShards();
  renderLogs();
}

function badgeFor(st) {
  if (!st) return '<span class="badge b-warn">Chưa kiểm tra</span>';
  if (st.includes('RUN') || st.includes('QUEUE')) return `<span class="badge b-run">${st}</span>`;
  if (st.includes('COMPLETE') || st === 'PUSHED') return `<span class="badge b-ok">${st}</span>`;
  if (st.includes('SKIP')) return `<span class="badge b-warn">${st}</span>`;
  return `<span class="badge b-err">${st}</span>`;
}

function renderShards() {
  const tb = document.getElementById('shard-tbody');
  tb.innerHTML = '';
  const prefix = overview.settings.kernel_prefix;
  const accList = overview.available_kaggle_accounts.length ? overview.available_kaggle_accounts : [overview.settings.kaggle_account];
  for (let s = 1; s <= 5; s++) {
    const c = overview.shard_counts[s] || {total:0, enabled:0};
    const acc = overview.settings[`shard_${s}_account`] || overview.settings.kaggle_account;
    const st = liveStatuses[s];
    const vpsSt = (overview.vps_staging && overview.vps_staging[s]) || {running:false, users:[]};
    const vpsBadge = vpsSt.running ? ` <span class="badge b-run">VPS tạm: ${vpsSt.users.length} acc</span>` : '';
    const opts = accList.map(a => `<option value="${a}" ${a===acc?'selected':''}>${a}</option>`).join('');
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><b>Shard ${s}</b>${vpsBadge}</td>
      <td><select onchange="setShardAccount(${s}, this.value)">${opts}</select></td>
      <td>${c.enabled} / ${c.total}</td>
      <td><code>${acc}/${prefix}-${s}</code></td>
      <td>${badgeFor(st ? st.status : '')} ${st && st.failure_message ? '<br><small style="color:#fca5a5">' + st.failure_message + '</small>' : ''}</td>
      <td><button class="sec" onclick="pushShard(${s}, this)">Push Shard ${s}</button></td>
    `;
    tb.appendChild(tr);
  }
}

async function setShardAccount(shard, account) {
  await fetch('/api/settings', {
    method:'PUT', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({settings: {[`shard_${shard}_account`]: account}})
  });
  await loadOverview();
}

function renderLogs() {
  const tb = document.getElementById('log-tbody');
  tb.innerHTML = '';
  for (const l of overview.recent_logs) {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${l.created_at}</td><td>S${l.shard}</td><td>${l.action}</td><td>${badgeFor(l.status)}</td><td style="font-size:12px;color:var(--muted)">${l.message}</td>`;
    tb.appendChild(tr);
  }
}

async function loadAccounts() {
  const s = document.getElementById('filter-shard').value;
  const q = document.getElementById('filter-q').value;
  const params = new URLSearchParams();
  if (s) params.set('shard', s);
  if (q) params.set('q', q);
  const r = await fetch('/api/accounts?' + params.toString());
  const data = await r.json();
  const tb = document.getElementById('acc-tbody');
  tb.innerHTML = '';
  for (const it of data.items) {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><b>${it.username}</b>${it.vps_staged ? ' <span class="badge b-run">Chạy tạm VPS</span>' : ''}${it.notes ? ' <small style="color:var(--muted)">(' + it.notes + ')</small>' : ''}</td>
      <td>
        <select onchange="changeShard(${it.id}, this.value)">
          ${[1,2,3,4,5].map(n => `<option value="${n}" ${n===it.shard?'selected':''}>S${n}</option>`).join('')}
        </select>
      </td>
      <td><button class="sec" style="padding:4px 8px;font-size:12px" onclick="toggleEnabled(${it.id}, ${it.enabled?0:1})">${it.enabled ? 'Đang bật' : 'Tạm dừng'}</button></td>
      <td><button class="danger" onclick="delAccount(${it.id}, '${it.username}')">Xóa</button></td>
    `;
    tb.appendChild(tr);
  }
}

async function addUsers() {
  const text = document.getElementById('add-text').value;
  const shardVal = document.getElementById('add-shard').value;
  const notes = document.getElementById('add-notes').value;
  const r = await fetch('/api/accounts', {
    method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({usernames_text: text, shard: shardVal ? parseInt(shardVal) : null, notes})
  });
  const data = await r.json();
  if (!r.ok) { document.getElementById('add-msg').textContent = data.detail || 'Lỗi'; return; }
  let msg = `Đã thêm ${data.added.length} tài khoản (tự bật record tạm trên VPS ngay, sẽ tự tắt & bàn giao khi shard push lên Kaggle).`;
  if (data.skipped_existing.length) msg += ` Bỏ qua ${data.skipped_existing.length} tài khoản đã có.`;
  if (data.warn_vps_17.length) msg += ` Lưu ý: ${data.warn_vps_17.join(', ')} đang record trên VPS.`;
  document.getElementById('add-msg').textContent = msg;
  document.getElementById('add-text').value = '';
  await loadOverview(); await loadAccounts();
}

async function changeShard(id, shard) {
  await fetch(`/api/accounts/${id}`, {
    method:'PATCH', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({shard: parseInt(shard)})
  });
  await loadOverview();
}

async function toggleEnabled(id, enabled) {
  await fetch(`/api/accounts/${id}`, {
    method:'PATCH', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({enabled: !!enabled})
  });
  await loadOverview(); await loadAccounts();
}

async function delAccount(id, name) {
  if (!confirm(`Xóa tài khoản ${name}?`)) return;
  await fetch(`/api/accounts/${id}`, {method:'DELETE'});
  await loadOverview(); await loadAccounts();
}

async function saveSettings() {
  const settings = {
    kaggle_account: document.getElementById('cfg-account').value,
    rclone_remote: document.getElementById('cfg-remote').value.trim(),
    max_runtime_hours: document.getElementById('cfg-hours').value,
    max_output_gb: document.getElementById('cfg-gb').value,
    embed_vps_secrets: document.getElementById('cfg-embed').checked ? '1' : '0',
  };
  await fetch('/api/settings', {
    method:'PUT', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({settings})
  });
  document.getElementById('cfg-msg').textContent = 'Đã lưu cấu hình.';
  await loadOverview();
}

async function checkStatus(btn) {
  btn.disabled = true;
  document.getElementById('push-msg').textContent = 'Đang hỏi Kaggle API...';
  try {
    const r = await fetch('/api/kaggle/status');
    const data = await r.json();
    liveStatuses = {};
    for (const s of data.shards) liveStatuses[s.shard] = s;
    renderShards();
    document.getElementById('push-msg').textContent = 'Đã cập nhật trạng thái từ Kaggle.';
  } finally { btn.disabled = false; }
}

async function pushShard(shard, btn) {
  btn.disabled = true;
  const force = document.getElementById('force-push').checked;
  document.getElementById('push-msg').textContent = shard ? `Đang push Shard ${shard}...` : 'Đang push cả 5 shards...';
  try {
    const r = await fetch('/api/kaggle/push', {
      method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({shard, force})
    });
    const data = await r.json();
    document.getElementById('push-msg').textContent = data.results.map(x => `Shard ${x.shard}: [${x.status}] ${x.message}`).join('\\n');
    await loadOverview();
  } finally { btn.disabled = false; }
}

loadOverview();
loadAccounts();
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return HTML_PAGE
