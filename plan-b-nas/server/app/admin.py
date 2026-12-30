"""L1 设备管理：设备注册表（data/devices.json）+ 管理 HTTP（默认 8767）+ 单页管理界面。

- 设备注册表：持久化「sn / name / token / enabled / created_at」；启动时把 config.json 的
  devices[] 合并进来（首次导入，之后以注册表为准，管理页改动立即写盘并热生效）。
- 鉴权：管理接口要求请求头 `X-Admin-Password`（常量时间比较）；页面本身不含敏感数据，
  口令仅保存在浏览器 sessionStorage。仅面向局域网，不暴露公网。
- 热生效：新增/禁用/启用/轮换 token 后立即重建在线白名单；被禁/被轮换的在线设备发送
  err{disabled|bad_token} 后断开，端侧重连会被拒绝。
- 观测：设备在线状态、IP、app 版本、最近识别结果、最近日志（读当天 JSONL 尾部）。
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from . import protocol as P

log = logging.getLogger("dingnas.admin")

MAX_BODY = 65536
_SN_RE = re.compile(r"^[A-Za-z0-9_.\-]{2,32}$")
_KEEP_KINDS = {"hello", "result", "ack", "close", "err", "slow_client", "session_start",
               "session_replaced", "bad_state", "admin", "admin_kick", "internal"}


def _iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class DeviceRegistry:
    """设备注册表（JSON 文件，原子写）。enabled=false 的设备保留记录但拒绝接入。"""

    def __init__(self, path: str):
        self.path = path or ""
        self.devices: Dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not self.path or not os.path.isfile(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            for d in (raw.get("devices") if isinstance(raw, dict) else None) or []:
                sn = str(d.get("sn", "")).strip()
                tok = str(d.get("token", "")).strip()
                if sn and tok:
                    self.devices[sn] = {
                        "sn": sn,
                        "name": str(d.get("name", "") or "")[:40],
                        "token": tok,
                        "enabled": bool(d.get("enabled", True)),
                        "created_at": str(d.get("created_at") or _iso_now()),
                    }
        except Exception as e:  # noqa: BLE001 - 损坏的注册表不阻塞服务启动
            log.warning("设备注册表读取失败 %s: %s", self.path, e)

    def ensure_from_config(self, devs: List[dict]) -> None:
        changed = False
        for d in devs or []:
            sn = str(d.get("sn", "")).strip()
            tok = str(d.get("token", "")).strip()
            if not sn or not tok:
                continue
            if sn not in self.devices:
                self.devices[sn] = {"sn": sn, "name": "", "token": tok, "enabled": True,
                                    "created_at": _iso_now()}
                changed = True
        if changed:
            self.save()

    def save(self) -> None:
        if not self.path:
            return
        try:
            d = os.path.dirname(os.path.abspath(self.path))
            os.makedirs(d, exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                json.dump({"version": 1, "devices": list(self.devices.values())}, f,
                          ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)
        except OSError as e:  # noqa: BLE001
            log.warning("设备注册表写入失败 %s: %s", self.path, e)

    def get(self, sn: str) -> Optional[dict]:
        return self.devices.get(sn)

    def add(self, sn: str, name: str = "") -> Tuple[Optional[dict], str, str]:
        if sn in self.devices:
            return None, "", "已存在同 SN 设备"
        token = secrets.token_hex(8)
        ent = {"sn": sn, "name": (name or "").strip()[:40], "token": token, "enabled": True,
               "created_at": _iso_now()}
        self.devices[sn] = ent
        self.save()
        return ent, token, ""

    def rotate(self, sn: str) -> str:
        ent = self.devices.get(sn)
        if ent is None:
            return ""
        ent["token"] = secrets.token_hex(8)
        self.save()
        return ent["token"]

    def set_enabled(self, sn: str, enabled: bool) -> bool:
        ent = self.devices.get(sn)
        if ent is None:
            return False
        ent["enabled"] = bool(enabled)
        self.save()
        return True

    def rename(self, sn: str, name: str) -> bool:
        ent = self.devices.get(sn)
        if ent is None:
            return False
        ent["name"] = (name or "").strip()[:40]
        self.save()
        return True

    def remove(self, sn: str) -> bool:
        if sn not in self.devices:
            return False
        self.devices.pop(sn, None)
        self.save()
        return True


def apply_registry(srv) -> None:
    """把注册表映射成在线鉴权白名单（enabled → devices，disabled → disabled 集合）。"""
    reg = srv.registry
    if reg is None:
        return
    srv.devices = {}
    srv.disabled = set()
    for sn, d in reg.devices.items():
        if d.get("enabled", True):
            srv.devices[sn] = d["token"]
        else:
            srv.disabled.add(sn)


# ----------------------------------------------------------------- 观测数据
def _overview(srv) -> dict:
    ready = [c for c in srv._conns if c.state == "ready" and c.device]
    online: Dict[str, Any] = {c.device: c for c in ready}
    entries: List[dict]
    if srv.registry is not None:
        entries = list(srv.registry.devices.values())
    else:
        entries = [{"sn": sn, "name": "", "enabled": True, "created_at": ""} for sn in srv.devices]
    devs = []
    for d in sorted(entries, key=lambda x: (x.get("created_at") or "", x.get("sn") or "")):
        sn = d["sn"]
        c = online.get(sn)
        meta = srv.dev_meta.get(sn, {})
        devs.append({
            "sn": sn,
            "name": d.get("name", ""),
            "enabled": bool(d.get("enabled", True)),
            "online": c is not None,
            "ip": (c.peer_ip if c is not None else meta.get("last_ip", "")),
            "app": (c.app if c is not None else meta.get("last_app", "")),
            "connected_at": (getattr(c, "connected_at_iso", "") if c is not None else ""),
            "last_seen": meta.get("last_seen", ""),
            "last_result": meta.get("last_result"),
            "diag": meta.get("diag"),
            "diag_ts": meta.get("diag_ts", ""),
            "created_at": d.get("created_at", ""),
        })
    h = srv.health()
    return {
        "ok": True,
        "server": {
            "version": P.SERVER_VERSION,
            "asr": h["asr"],
            "two_pass": h["two_pass"],
            "uptime_s": h["uptime_s"],
            "connected": h["connected"],
            "sessions": h["sessions"],
            "hb_s": srv.hb_s,
            "rx_timeout_s": srv.rx_timeout_s,
            "max_session_s": srv.max_session_s,
            "nlu": h["nlu"],
            "registry": bool(srv.registry is not None),
        },
        "devices": devs,
    }


def _activity(srv, limit: int = 40) -> List[dict]:
    d = (srv.log_cfg or {}).get("dir") or ""
    if not d:
        return []
    path = os.path.join(d, datetime.now().strftime("%Y-%m-%d") + ".jsonl")
    lines: List[str] = []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 96000))
            lines = f.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return []
    out: List[dict] = []
    for ln in reversed(lines):
        try:
            rec = json.loads(ln)
        except Exception:  # noqa: BLE001
            continue
        if rec.get("kind") not in _KEEP_KINDS:
            continue
        out.append(rec)
        if len(out) >= limit:
            break
    return out


# ----------------------------------------------------------------- HTTP 层
class _Req:
    def __init__(self, method: str, route: str, query: dict, headers: dict, body: bytes):
        self.method = method
        self.route = route
        self.query = query
        self.headers = headers
        self.body = body

    def json(self) -> dict:
        if not self.body:
            return {}
        try:
            v = json.loads(self.body.decode("utf-8"))
            return v if isinstance(v, dict) else {}
        except Exception:  # noqa: BLE001
            return {}


async def _send(writer: asyncio.StreamWriter, status: int, ctype: str, body: bytes,
                extra_headers: Optional[dict] = None) -> None:
    reason = {200: "OK", 400: "Bad Request", 401: "Unauthorized", 404: "Not Found",
              405: "Method Not Allowed", 409: "Conflict", 413: "Payload Too Large",
              500: "Internal Server Error"}.get(status, "OK")
    head = [f"HTTP/1.1 {status} {reason}", f"Content-Type: {ctype}",
            f"Content-Length: {len(body)}", "Cache-Control: no-store",
            "Connection: close"]
    for k, v in (extra_headers or {}).items():
        head.append(f"{k}: {v}")
    try:
        writer.write(("\r\n".join(head) + "\r\n\r\n").encode("utf-8") + body)
        await asyncio.wait_for(writer.drain(), timeout=2.0)
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass


async def _send_json(writer, status: int, obj: dict) -> None:
    await _send(writer, status, "application/json; charset=utf-8",
                json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _mutate(srv, method: str, route: str, req: _Req) -> Tuple[int, dict]:
    reg = srv.registry
    if reg is None:
        return 409, {"ok": False, "error": "设备注册表未启用（请在 config.json 打开 admin）"}

    if method == "POST" and route == "/api/devices":
        sn = str(req.json().get("sn", "")).strip()
        name = str(req.json().get("name", "")).strip()
        if not _SN_RE.match(sn):
            return 400, {"ok": False, "error": "SN 需为 2–32 位字母/数字/._-"}
        ent, token, err = reg.add(sn, name)
        if ent is None:
            return 409, {"ok": False, "error": err}
        apply_registry(srv)
        srv.logger.write("admin", action="device_add", device=sn, ip=_peer_hint(req))
        return 200, {"ok": True, "device": ent, "token": token,
                     "hint": "token 仅此一次完整显示，请填入设备设置页"}

    m = re.match(r"^/api/devices/([^/]+)(?:/([a-z]+))?$", route)
    if not m:
        return 404, {"ok": False, "error": "not found"}
    sn = m.group(1)
    action = m.group(2) or ""
    if reg.get(sn) is None:
        return 404, {"ok": False, "error": "设备不存在"}

    if method == "DELETE" and not action:
        reg.remove(sn)
        apply_registry(srv)
        srv.kick(sn, "disabled", "device removed by admin")
        srv.logger.write("admin", action="device_remove", device=sn)
        return 200, {"ok": True}
    if method == "POST" and action == "rename":
        reg.rename(sn, str(req.json().get("name", "")))
        srv.logger.write("admin", action="device_rename", device=sn)
        return 200, {"ok": True, "device": reg.get(sn)}
    if method == "POST" and action == "token":
        token = reg.rotate(sn)
        apply_registry(srv)
        srv.kick(sn, "bad_token", "token rotated by admin")
        srv.logger.write("admin", action="device_rotate", device=sn)
        return 200, {"ok": True, "token": token, "hint": "旧 token 已失效，在线设备已被断开"}
    if method == "POST" and action == "disable":
        reg.set_enabled(sn, False)
        apply_registry(srv)
        srv.kick(sn, "disabled", "disabled by admin")
        srv.logger.write("admin", action="device_disable", device=sn)
        return 200, {"ok": True}
    if method == "POST" and action == "enable":
        reg.set_enabled(sn, True)
        apply_registry(srv)
        srv.logger.write("admin", action="device_enable", device=sn)
        return 200, {"ok": True}
    return 404, {"ok": False, "error": "not found"}


def _peer_hint(req: _Req) -> str:
    return str(req.headers.get("x-forwarded-for", "") or "")[:64]


async def handle_http(srv, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """管理口 HTTP：GET /（页面）、/api/overview、/api/activity、设备增删改（见 README）。"""
    try:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=5.0)
        lines = head.decode("iso-8859-1", "replace").split("\r\n")
        parts = lines[0].split()
        if len(parts) < 2:
            await _send(writer, 400, "text/plain; charset=utf-8", b"bad request")
            return
        method, target = parts[0].upper(), parts[1]
        headers: Dict[str, str] = {}
        for ln in lines[1:]:
            if ":" in ln:
                k, v = ln.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        try:
            clen = int(headers.get("content-length", "0") or 0)
        except ValueError:
            clen = 0
        if clen < 0 or clen > MAX_BODY:
            await _send_json(writer, 413, {"ok": False, "error": "body too large"})
            return
        body = await asyncio.wait_for(reader.readexactly(clen), timeout=5.0) if clen else b""
    except Exception:  # noqa: BLE001
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass
        return

    sp = urlsplit(target)
    route = sp.path or "/"
    req = _Req(method, route, parse_qs(sp.query), headers, body)

    if method in ("GET", "HEAD") and route in ("/", "/index.html"):
        await _send(writer, 200, "text/html; charset=utf-8", PAGE.encode("utf-8"))
        return

    if not route.startswith("/api/"):
        await _send(writer, 404, "text/plain; charset=utf-8", b"not found")
        return

    # 鉴权：常量时间比较口令（口令为空视为未启用 → 一律 401）
    given = headers.get("x-admin-password", "")
    if not srv.admin_password or not hmac.compare_digest(given, srv.admin_password):
        await _send_json(writer, 401, {"ok": False, "error": "口令错误"})
        return

    try:
        if method == "GET" and route == "/api/overview":
            await _send_json(writer, 200, _overview(srv))
            return
        if method == "GET" and route == "/api/activity":
            try:
                limit = max(1, min(100, int((req.query.get("limit") or ["40"])[0])))
            except ValueError:
                limit = 40
            await _send_json(writer, 200, {"ok": True, "items": _activity(srv, limit)})
            return
        if route == "/api/devices" or route.startswith("/api/devices/"):
            code, obj = _mutate(srv, method, route, req)
            await _send_json(writer, code, obj)
            return
        await _send_json(writer, 404, {"ok": False, "error": "not found"})
    except Exception as e:  # noqa: BLE001
        log.exception("admin api error: %s", e)
        await _send_json(writer, 500, {"ok": False, "error": "internal error"})


# ----------------------------------------------------------------- 单页界面
PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>龙猫语音助手 · NAS 管理</title>
<style>
  :root { --bg:#f4f5f7; --card:#fff; --ink:#1f2430; --sub:#6b7280; --line:#e5e7eb; --pri:#2f6fed;
          --ok:#1f9d55; --warn:#b45309; --bad:#c0392b; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--ink);
         font:14px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif; }
  .wrap { max-width:1040px; margin:0 auto; padding:24px 16px 48px; }
  header { display:flex; align-items:center; gap:12px; margin-bottom:18px; }
  header h1 { font-size:18px; font-weight:600; margin:0; }
  .pill { font-size:12px; padding:2px 10px; border-radius:999px; background:#e8f1ff; color:var(--pri); }
  .pill.off { background:#fdecea; color:var(--bad); }
  .card { background:var(--card); border:1px solid var(--line); border-radius:12px; padding:16px 18px;
          margin-bottom:16px; }
  .card h2 { font-size:14px; font-weight:600; margin:0 0 12px; display:flex; justify-content:space-between;
             align-items:center; }
  .muted { color:var(--sub); font-size:12px; }
  .row { display:flex; flex-wrap:wrap; gap:12px; }
  .stat { flex:1 1 150px; background:var(--bg); border-radius:10px; padding:10px 12px; }
  .stat b { display:block; font-size:18px; font-weight:600; }
  input, button { font:inherit; }
  input { border:1px solid var(--line); border-radius:8px; padding:7px 10px; outline:none; background:#fff; }
  input:focus { border-color:var(--pri); }
  button { border:1px solid var(--line); background:#fff; border-radius:8px; padding:6px 12px; cursor:pointer; }
  button:hover { background:#f3f4f6; }
  button.pri { background:var(--pri); border-color:var(--pri); color:#fff; }
  button.pri:hover { background:#245bd0; }
  button.danger { color:var(--bad); }
  button.sm { padding:3px 9px; font-size:12px; border-radius:6px; }
  table { width:100%; border-collapse:collapse; }
  th, td { text-align:left; padding:9px 8px; border-bottom:1px solid var(--line); vertical-align:top; }
  th { font-size:12px; color:var(--sub); font-weight:500; white-space:nowrap; }
  tr:last-child td { border-bottom:none; }
  .mono { font-family:ui-monospace,Consolas,monospace; font-size:12px; }
  .dot { display:inline-block; width:8px; height:8px; border-radius:50%; margin-right:6px; background:#c0c4cc; }
  .dot.on { background:var(--ok); }
  .tag { display:inline-block; font-size:11px; padding:1px 7px; border-radius:6px; background:#eef2ff; color:#3730a3; }
  .tag.off { background:#fdecea; color:var(--bad); }
  .ops { display:flex; flex-wrap:wrap; gap:6px; }
  #login { max-width:360px; margin:60px auto; }
  #login .row { gap:8px; }
  #login input { flex:1; }
  .err { color:var(--bad); font-size:12px; min-height:18px; margin-top:6px; }
  .tokenbox { margin-top:10px; padding:10px 12px; background:#f0fdf4; border:1px solid #bbf7d0;
              border-radius:8px; display:none; }
  .tokenbox code { font-size:13px; word-break:break-all; }
  .acts { max-height:300px; overflow:auto; }
  .act { display:flex; gap:10px; padding:6px 0; border-bottom:1px dashed var(--line); font-size:12px; }
  .act:last-child { border-bottom:none; }
  .act .t { color:var(--sub); white-space:nowrap; font-family:ui-monospace,Consolas,monospace; }
  .act .k { white-space:nowrap; font-weight:500; }
  .hidden { display:none !important; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>龙猫语音助手 · NAS 管理</h1>
    <span id="pill" class="pill">未连接</span>
    <span class="muted" id="updated"></span>
  </header>

  <div id="login" class="card">
    <h2>管理员登录</h2>
    <div class="muted" style="margin-bottom:10px">输入 <span class="mono">config.json</span> 中 <span class="mono">admin.password</span> 设置的口令（仅保存在本标签页）。</div>
    <div class="row">
      <input id="pw" type="password" placeholder="管理口令" autocomplete="off">
      <button id="loginBtn" class="pri">进入</button>
    </div>
    <div class="err" id="loginErr"></div>
  </div>

  <div id="main" class="hidden">
    <div class="card">
      <h2>服务概况 <span class="muted" id="srvSub"></span></h2>
      <div class="row" id="stats"></div>
    </div>

    <div class="card">
      <h2>设备管理 <span class="muted">改动立即生效；被禁用 / 被轮换 token 的在线设备会被立即断开</span></h2>
      <div class="row" style="margin-bottom:12px">
        <input id="newSn" placeholder="设备 SN（如 SN-DEMO-0001）" style="flex:1 1 240px">
        <input id="newName" placeholder="备注名称（可选）" style="flex:1 1 160px">
        <button id="addBtn" class="pri">添加设备</button>
      </div>
      <div class="err" id="formErr"></div>
      <div class="tokenbox" id="tokenBox"></div>
      <div style="overflow:auto">
        <table>
          <thead><tr>
            <th>设备</th><th>状态</th><th>最近结果</th><th>最近在线</th><th style="text-align:right">操作</th>
          </tr></thead>
          <tbody id="devBody"></tbody>
        </table>
      </div>
      <div class="muted" id="emptyTip" style="display:none;padding:12px 0">暂无设备：在上方添加设备，或把 config.json 的 devices 导入注册表。</div>
    </div>

    <div class="card">
      <h2>最近活动 <button id="refBtn" class="sm">刷新</button></h2>
      <div class="acts" id="acts"></div>
    </div>
  </div>
</div>

<script>
var PWKEY = 'lm_adm_pw';
var $ = function (id) { return document.getElementById(id); };
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
  });
}
function fmtUp(sec) {
  sec = Math.floor(sec || 0);
  if (sec < 60) return sec + ' 秒';
  if (sec < 3600) return Math.floor(sec / 60) + ' 分 ' + (sec % 60) + ' 秒';
  return Math.floor(sec / 3600) + ' 时 ' + Math.floor((sec % 3600) / 60) + ' 分';
}
function fmtTime(iso) {
  if (!iso) return '—';
  var s = String(iso).replace('T', ' ');
  var i = s.indexOf('.');
  return i > 0 ? s.slice(0, i) : s.slice(0, 19);
}
function api(path, opts) {
  opts = opts || {};
  var pw = sessionStorage.getItem(PWKEY) || '';
  var h = {'X-Admin-Password': pw};
  if (opts.body) h['Content-Type'] = 'application/json';
  return fetch(path, {method: opts.method || 'GET', headers: h,
    body: opts.body ? JSON.stringify(opts.body) : undefined}).then(function (r) {
    return r.json().then(function (j) {
      if (r.status === 401) { var e = new Error(j.error || 'unauthorized'); e.unauthorized = true; throw e; }
      if (!r.ok) { throw new Error(j.error || ('HTTP ' + r.status)); }
      return j;
    });
  });
}
function showLogin(msg) {
  $('login').classList.remove('hidden');
  $('main').classList.add('hidden');
  $('pill').textContent = '未登录'; $('pill').className = 'pill off';
  $('loginErr').textContent = msg || '';
}
function showMain() {
  $('login').classList.add('hidden');
  $('main').classList.remove('hidden');
}
function renderResult(r) {
  if (!r) return '<span class="muted">—</span>';
  var txt = r.t === 'final' ? ('「' + esc(r.text || '') + '」 → ' + esc(r.cmd || '')) :
            ('「' + esc(r.text || '') + '」 未命中');
  var extra = r.lat ? (' <span class="muted">ep' + esc(r.lat.ep) + ' + asr' + esc(r.lat.asr) + 'ms</span>') : '';
  return txt + extra + '<div class="muted">' + fmtTime(r.ts) + (r.match ? ' · ' + esc(r.match) : '') + '</div>';
}
function render(ov) {
  var s = ov.server;
  $('pill').textContent = '服务在线'; $('pill').className = 'pill';
  $('updated').textContent = '更新于 ' + new Date().toLocaleTimeString();
  $('srvSub').textContent = s.version + ' · ' + s.asr;
  $('stats').innerHTML =
    '<div class="stat"><span class="muted">在线设备</span><b>' + s.connected + ' / ' + ov.devices.length + '</b></div>' +
    '<div class="stat"><span class="muted">活跃会话</span><b>' + s.sessions + '</b></div>' +
    '<div class="stat"><span class="muted">心跳 / 判死</span><b>' + s.hb_s + 's / ' + s.rx_timeout_s + 's</b></div>' +
    '<div class="stat"><span class="muted">运行时长</span><b>' + fmtUp(s.uptime_s) + '</b></div>';
  var rows = '';
  ov.devices.forEach(function (d) {
    var st = d.online ? ('<span class="dot on"></span>在线' + (d.ip ? ' <span class="muted mono">' + esc(d.ip) + '</span>' : ''))
                      : '<span class="dot"></span>离线';
    if (!d.enabled) st += ' <span class="tag off">已禁用</span>';
    if (d.app) st += '<div class="muted">app ' + esc(d.app) + '</div>';
    if (d.diag) {
      var g = d.diag, parts = [];
      if (g.mic_rms_db != null) parts.push('mic ' + esc(g.mic_rms_db) + ' dB');
      if (g.mic_peak_db != null) parts.push('峰值 ' + esc(g.mic_peak_db) + ' dB');
      if (g.dropped != null) parts.push('丢帧 ' + esc(g.dropped));
      if (g.clips != null) parts.push('削波 ' + esc(g.clips));
      if (g.kws_avg_ms != null) parts.push('kws ' + esc(g.kws_avg_ms) + ' ms');
      if (g.kws_util_pct != null) parts.push('util ' + esc(g.kws_util_pct) + '%');
      if (parts.length) st += '<div class="muted">' + parts.join(' · ') + '</div>';
    }
    rows += '<tr>' +
      '<td><div>' + (d.name ? esc(d.name) : '<span class="muted">未命名</span>') + '</div>' +
      '<div class="mono muted">' + esc(d.sn) + '</div></td>' +
      '<td>' + st + '</td>' +
      '<td>' + renderResult(d.last_result) + '</td>' +
      '<td class="muted">' + fmtTime(d.last_seen) + '</td>' +
      '<td><div class="ops" style="justify-content:flex-end">' +
        '<button class="sm" data-act="rename" data-sn="' + esc(d.sn) + '">重命名</button>' +
        '<button class="sm" data-act="token" data-sn="' + esc(d.sn) + '">轮换 Token</button>' +
        (d.enabled ? '<button class="sm" data-act="disable" data-sn="' + esc(d.sn) + '">禁用</button>'
                   : '<button class="sm" data-act="enable" data-sn="' + esc(d.sn) + '">启用</button>') +
        '<button class="sm danger" data-act="remove" data-sn="' + esc(d.sn) + '">删除</button>' +
      '</div></td></tr>';
  });
  $('devBody').innerHTML = rows;
  $('emptyTip').style.display = ov.devices.length ? 'none' : 'block';
}
function renderActs(items) {
  if (!items.length) { $('acts').innerHTML = '<div class="muted">暂无活动（日志目录未配置或今天还没有记录）</div>'; return; }
  var names = {hello:'设备上线', result:'识别结果', ack:'执行回执', close:'连接关闭', err:'错误',
    slow_client:'慢客户端断开', session_start:'会话开始', session_replaced:'会话被顶替',
    bad_state:'协议异常', admin:'管理操作', admin_kick:'管理踢下线', internal:'内部异常'};
  $('acts').innerHTML = items.map(function (r) {
    var d = '';
    if (r.kind === 'result') d = (r.device || '') + ' · ' + (r.t || '') + ' ' + (r.text || '') + (r.cmd ? ' → ' + r.cmd : '') +
      (r.lat ? '（ep' + r.lat.ep + ' asr' + r.lat.asr + '）' : '');
    else if (r.kind === 'admin') d = (r.device || '') + ' · ' + (r.action || '');
    else d = (r.device || r.ip || '') + (r.code ? ' · ' + r.code : '') + (r.why ? ' · ' + r.why : '') +
      (r.reason ? ' · ' + r.reason : '') + (r.action ? ' · ' + r.action : '');
    return '<div class="act"><span class="t">' + fmtTime(r.ts) + '</span><span class="k">' +
      esc(names[r.kind] || r.kind) + '</span><span>' + esc(d) + '</span></div>';
  }).join('');
}
var actCache = [];
function refresh() {
  Promise.all([api('/api/overview'), api('/api/activity?limit=40')]).then(function (res) {
    showMain(); render(res[0]); actCache = res[1].items; renderActs(actCache);
  }).catch(function (e) {
    if (e.unauthorized) showLogin('口令错误或已变更');
    else { $('pill').textContent = '服务不可达'; $('pill').className = 'pill off'; }
  });
}
function showToken(title, token, hint) {
  $('tokenBox').style.display = 'block';
  $('tokenBox').innerHTML = '<b>' + esc(title) + '</b> <code id="tokVal">' + esc(token) + '</code> ' +
    '<button class="sm" id="copyTok">复制</button><div class="muted">' + esc(hint || '') + '</div>';
  $('copyTok').onclick = function () {
    var t = $('tokVal').textContent;
    if (navigator.clipboard) navigator.clipboard.writeText(t);
    $('copyTok').textContent = '已复制';
  };
}
$('addBtn').onclick = function () {
  $('formErr').textContent = '';
  api('/api/devices', {method: 'POST', body: {sn: $('newSn').value.trim(), name: $('newName').value.trim()}})
    .then(function (j) {
      $('newSn').value = ''; $('newName').value = '';
      showToken('已添加 ' + j.device.sn + '，token：', j.token, j.hint);
      refresh();
    }).catch(function (e) { $('formErr').textContent = e.message; });
};
$('devBody').onclick = function (ev) {
  var b = ev.target.closest('button[data-act]'); if (!b) return;
  var sn = b.getAttribute('data-sn'), act = b.getAttribute('data-act');
  if (act === 'rename') {
    var name = window.prompt('设备 ' + sn + ' 的备注名称：');
    if (name === null) return;
    api('/api/devices/' + encodeURIComponent(sn) + '/rename', {method: 'POST', body: {name: name}})
      .then(refresh).catch(function (e) { alert(e.message); });
  } else if (act === 'token') {
    if (!window.confirm('轮换 ' + sn + ' 的 token？旧 token 立即失效，在线设备会被断开。')) return;
    api('/api/devices/' + encodeURIComponent(sn) + '/token', {method: 'POST'})
      .then(function (j) { showToken('新 token（' + sn + '）：', j.token, j.hint); refresh(); })
      .catch(function (e) { alert(e.message); });
  } else if (act === 'remove') {
    if (!window.confirm('删除设备 ' + sn + '？删除后该设备无法连接，需重新添加。')) return;
    api('/api/devices/' + encodeURIComponent(sn), {method: 'DELETE'})
      .then(refresh).catch(function (e) { alert(e.message); });
  } else {
    api('/api/devices/' + encodeURIComponent(sn) + '/' + act, {method: 'POST'})
      .then(refresh).catch(function (e) { alert(e.message); });
  }
};
$('refBtn').onclick = refresh;
$('loginBtn').onclick = function () {
  sessionStorage.setItem(PWKEY, $('pw').value);
  refresh();
};
$('pw').addEventListener('keydown', function (e) { if (e.key === 'Enter') $('loginBtn').click(); });
if (sessionStorage.getItem(PWKEY)) refresh(); else showLogin('');
setInterval(function () { if (sessionStorage.getItem(PWKEY) && !$('main').classList.contains('hidden')) refresh(); }, 2500);
</script>
</body>
</html>
"""
