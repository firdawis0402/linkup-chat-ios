"""LinkUp MVP server: HTTP API, SQLite, SMS adapter, WebSocket chat/calls/games."""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import socket
import struct
import threading
import time
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from store import DATA, ROOT, SECRET, Store, make_token, parse_token

WEB = ROOT / "web"
UPLOADS = DATA / "uploads"
UPLOADS.mkdir(exist_ok=True)
STORE = Store()
PORT = int(os.environ.get("PORT", "8787"))
SMS_PROVIDER = os.environ.get("SMS_PROVIDER", "dev").lower()
ICE_SERVERS = [x.strip() for x in os.environ.get("LINKUP_ICE_SERVERS", "stun:stun.l.google.com:19302").split(",") if x.strip()]
CONNECTIONS: dict[int, set[socket.socket]] = {}
CONN_LOCK = threading.RLock()
ROOMS: dict[str, dict] = {}
ROOM_LOCK = threading.RLock()
WIN_LINES = [(0,1,2),(3,4,5),(6,7,8),(0,3,6),(1,4,7),(2,5,8),(0,4,8),(2,4,6)]
PHONE_RE = re.compile(r"^\+?[0-9]{6,15}$")


# ----------------------------- WebSocket helpers ---------------------------

def ws_send(sock: socket.socket, text: str):
    data = text.encode("utf-8")
    n = len(data)
    header = bytearray([0x81])
    if n < 126:
        header.append(n)
    elif n < 65536:
        header.append(126); header.extend(struct.pack(">H", n))
    else:
        header.append(127); header.extend(struct.pack(">Q", n))
    sock.sendall(bytes(header) + data)


def ws_read(sock: socket.socket) -> str | None:
    def exact(n):
        out = b""
        while len(out) < n:
            part = sock.recv(n - len(out))
            if not part:
                raise EOFError
            out += part
        return out
    while True:
        b1, b2 = exact(2)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack(">H", exact(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", exact(8))[0]
        if n > 2 * 1024 * 1024:
            raise EOFError
        mask = exact(4) if masked else None
        payload = exact(n)
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        if opcode == 8:
            return None
        if opcode == 9:
            # pong
            try: sock.sendall(b"\x8a" + bytes([len(payload)]) + payload)
            except Exception: pass
            continue
        if opcode == 10:
            continue
        if opcode == 1:
            return payload.decode("utf-8", "replace")


def send_user(uid: int, event: dict):
    text = json.dumps(event, ensure_ascii=False)
    with CONN_LOCK:
        sockets = list(CONNECTIONS.get(uid, set()))
    for s in sockets:
        try: ws_send(s, text)
        except Exception:
            with CONN_LOCK:
                CONNECTIONS.get(uid, set()).discard(s)


def online_ids() -> list[int]:
    with CONN_LOCK:
        return [uid for uid, ss in CONNECTIONS.items() if ss]


def broadcast_presence(uid: int, online: bool):
    for fid in STORE.friend_ids(uid):
        send_user(fid, {"type": "presence:update", "user_id": uid, "online": online})


# ---------------------------------- SMS ------------------------------------

def send_sms(phone: str, code: str):
    text = "【LinkUp】你的验证码是 " + code + "，5 分钟内有效。请勿泄露给他人。"
    if SMS_PROVIDER == "dev":
        print("[DEV SMS]", phone, code, flush=True)
        return
    if SMS_PROVIDER == "webhook":
        url = os.environ["SMS_WEBHOOK_URL"]
        token = os.environ.get("SMS_WEBHOOK_TOKEN", "")
        body = json.dumps({"phone": phone, "code": code, "text": text}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", **({"Authorization": "Bearer " + token} if token else {})})
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status >= 300: raise RuntimeError("SMS webhook failed")
        return
    if SMS_PROVIDER == "twilio":
        sid = os.environ["TWILIO_ACCOUNT_SID"]; token = os.environ["TWILIO_AUTH_TOKEN"]
        sender = os.environ["TWILIO_FROM_NUMBER"]
        form = urllib.parse.urlencode({"To": phone, "From": sender, "Body": text}).encode()
        auth = base64.b64encode((sid + ":" + token).encode()).decode()
        req = urllib.request.Request(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json", data=form,
                                     headers={"Authorization": "Basic " + auth, "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            if resp.status >= 300: raise RuntimeError("Twilio SMS failed")
        return
    raise RuntimeError("不支持的 SMS_PROVIDER：" + SMS_PROVIDER)


# ------------------------------ Game server --------------------------------

def game_state(room):
    return {"invite_id": room["invite_id"], "game": room["game"], "players": room["players"],
            "board": room["board"], "turn": room["turn"], "status": room["status"], "winner": room.get("winner")}


def handle_ws_event(uid: int, event: dict):
    typ = event.get("type", "")
    p = event.get("payload") or {}
    if typ == "message:send":
        to = int(p.get("to") or 0)
        content = str(p.get("content") or "").strip()[:4000]
        if not content or not STORE.are_friends(uid, to): return
        msg = STORE.save_message(uid, to, content)
        msg["client_id"] = p.get("client_id", "")
        send_user(uid, {"type": "message:new", "payload": msg})
        send_user(to, {"type": "message:new", "payload": msg})
    elif typ == "typing":
        to = int(p.get("to") or 0)
        if STORE.are_friends(uid, to):
            send_user(to, {"type": "typing", "payload": {"from": uid, "typing": bool(p.get("typing"))}})
    elif typ in ("call:invite", "call:answer", "call:ice", "call:end", "call:reject"):
        to = int(p.get("to") or 0)
        if STORE.are_friends(uid, to):
            q = dict(p); q["from"] = uid
            send_user(to, {"type": typ, "payload": q})
    elif typ == "game:invite":
        to = int(p.get("to") or 0)
        if not STORE.are_friends(uid, to): return
        invite_id = str(p.get("invite_id") or secrets.token_hex(8))
        with ROOM_LOCK:
            ROOMS[invite_id] = {"invite_id": invite_id, "game": "tictactoe", "players": [uid, to],
                                "board": [""] * 9, "turn": uid, "status": "pending", "winner": None}
        send_user(to, {"type": "game:invite", "payload": {"invite_id": invite_id, "from": uid, "game": "tictactoe"}})
        send_user(uid, {"type": "game:waiting", "payload": {"invite_id": invite_id, "to": to}})
    elif typ == "game:decline":
        invite_id = str(p.get("invite_id") or "")
        with ROOM_LOCK:
            room = ROOMS.get(invite_id)
            if room and uid in room["players"] and room["status"] == "pending":
                ROOMS.pop(invite_id, None)
                for pid in room["players"]: send_user(pid, {"type": "game:declined", "payload": {"invite_id": invite_id}})
    elif typ == "game:accept":
        invite_id = str(p.get("invite_id") or "")
        with ROOM_LOCK:
            room = ROOMS.get(invite_id)
            if not room or uid != room["players"][1] or room["status"] != "pending": return
            room["status"] = "active"; room["turn"] = room["players"][0]
            state = game_state(room)
        for pid in room["players"]: send_user(pid, {"type": "game:start", "payload": state})
    elif typ == "game:move":
        invite_id = str(p.get("invite_id") or ""); idx = int(p.get("index", -1))
        with ROOM_LOCK:
            room = ROOMS.get(invite_id)
            if not room or room["status"] != "active" or uid != room["turn"] or idx < 0 or idx > 8 or room["board"][idx]:
                return
            room["board"][idx] = "X" if uid == room["players"][0] else "O"
            winner = None
            for a, b, c in WIN_LINES:
                if room["board"][a] and room["board"][a] == room["board"][b] == room["board"][c]:
                    winner = room["board"][a]; break
            if winner:
                room["status"] = "finished"; room["winner"] = winner
            elif all(room["board"]):
                room["status"] = "finished"; room["winner"] = "draw"
            else:
                room["turn"] = room["players"][1] if uid == room["players"][0] else room["players"][0]
            state = game_state(room)
        for pid in room["players"]: send_user(pid, {"type": "game:update", "payload": state})


# ------------------------------- HTTP server -------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "LinkUp/1.0"

    def log_message(self, fmt, *args):
        print("[HTTP]", self.address_string(), fmt % args, flush=True)

    def cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")

    def send_json(self, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status); self.cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw))); self.end_headers()
        self.wfile.write(raw)

    def body_json(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > 8 * 1024 * 1024: raise ValueError
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return None

    def auth(self):
        h = self.headers.get("Authorization", "")
        uid = parse_token(h[7:]) if h.startswith("Bearer ") else None
        if not uid: self.send_json({"ok": False, "error": "请先登录"}, 401)
        return uid

    def do_OPTIONS(self):
        self.send_response(204); self.cors(); self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path); path = parsed.path; q = urllib.parse.parse_qs(parsed.query)
        if path == "/ws":
            return self.websocket(q)
        if path.startswith("/api/"):
            return self.api_get(path, q)
        if path.startswith("/uploads/"):
            return self.static_file(UPLOADS, path[len("/uploads/"):])
        rel = "index.html" if path == "/" else path.lstrip("/")
        return self.static_file(WEB, rel)

    def static_file(self, base: Path, rel: str):
        target = (base / rel).resolve()
        if not str(target).startswith(str(base.resolve())) or not target.is_file():
            self.send_error(404); return
        raw = target.read_bytes(); ctype = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self.send_response(200); self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text/") or ctype.endswith("javascript") else ""))
        self.send_header("Cache-Control", "no-cache"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

    def api_get(self, path, q):
        if path == "/api/health": return self.send_json({"ok": True, "time": int(time.time())})
        if path == "/api/config":
            ice = []
            for item in ICE_SERVERS:
                if item.startswith("turn:") or item.startswith("turns:"):
                    parts = item.split("|")
                    ice.append({"urls": parts[0], "username": parts[1] if len(parts) > 1 else "", "credential": parts[2] if len(parts) > 2 else ""})
                else: ice.append({"urls": item})
            return self.send_json({"ok": True, "appName": "LinkUp", "devMode": SMS_PROVIDER == "dev", "iceServers": ice, "online": len(online_ids())})
        uid = self.auth()
        if not uid: return
        if path == "/api/me": return self.send_json({"ok": True, "user": STORE.user(uid)})
        if path == "/api/users/search":
            return self.send_json({"ok": True, "users": STORE.search_users(uid, (q.get("q") or [""])[0])})
        if path == "/api/friends": return self.send_json({"ok": True, **STORE.friends_payload(uid)})
        if path == "/api/conversations":
            users = STORE.conversation_list(uid)
            return self.send_json({"ok": True, "users": users})
        m = re.match(r"^/api/messages/(\d+)$", path)
        if m:
            fid = int(m.group(1))
            if not STORE.are_friends(uid, fid): return self.send_json({"ok": False, "error": "只能查看好友消息"}, 403)
            after = int((q.get("after") or ["0"])[0])
            return self.send_json({"ok": True, "messages": STORE.conversation(uid, fid, after)})
        if path == "/api/moments": return self.send_json({"ok": True, "moments": STORE.moments_feed(uid), "online": online_ids()})
        return self.send_json({"ok": False, "error": "接口不存在"}, 404)

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        body = self.body_json()
        if body is None: return self.send_json({"ok": False, "error": "请求格式错误"}, 400)
        if path == "/api/auth/send-code":
            phone = str(body.get("phone") or "").strip()
            if not PHONE_RE.match(phone): return self.send_json({"ok": False, "error": "请输入正确的手机号"}, 400)
            state = STORE.code_state(phone)
            if state and int(time.time()) - state["last_sent"] < 60:
                return self.send_json({"ok": False, "error": "发送过于频繁，请 60 秒后再试"}, 429)
            code = f"{secrets.randbelow(1000000):06d}"
            try: send_sms(phone, code)
            except Exception as exc:
                print("SMS_ERROR", exc, flush=True)
                return self.send_json({"ok": False, "error": "短信服务发送失败，请稍后重试"}, 502)
            STORE.save_code(phone, code)
            out = {"ok": True, "message": "验证码已发送", "expires_in": 300}
            if SMS_PROVIDER == "dev": out["dev_code"] = code
            return self.send_json(out)
        if path == "/api/auth/verify":
            phone = str(body.get("phone") or "").strip(); code = str(body.get("code") or "").strip()
            ok, err = STORE.verify_code(phone, code)
            if not ok: return self.send_json({"ok": False, "error": err}, 400)
            user, created = STORE.login_or_register(phone, str(body.get("name") or ""))
            return self.send_json({"ok": True, "token": make_token(user["id"]), "user": user, "created": created})
        uid = self.auth()
        if not uid: return
        if path == "/api/upload":
            data = str(body.get("data_url") or "")
            m = re.match(r"^data:image/(png|jpeg|jpg|webp);base64,(.+)$", data, re.S)
            if not m: return self.send_json({"ok": False, "error": "只支持 PNG/JPG/WebP 图片"}, 400)
            try: raw = base64.b64decode(m.group(2), validate=True)
            except Exception: return self.send_json({"ok": False, "error": "图片数据无效"}, 400)
            if len(raw) > 2 * 1024 * 1024: return self.send_json({"ok": False, "error": "图片不能超过 2MB"}, 413)
            ext = "jpg" if m.group(1) in ("jpeg", "jpg") else m.group(1)
            name = uuid.uuid4().hex + "." + ext; (UPLOADS / name).write_bytes(raw)
            return self.send_json({"ok": True, "url": "/uploads/" + name})
        if path == "/api/friends/request":
            data, err = STORE.request_friend(uid, body.get("user_id"), str(body.get("phone") or ""))
            return self.send_json({"ok": bool(data), "data": data, "error": err}, 200 if data else 400)
        if path == "/api/friends/respond":
            ok = STORE.respond_friend(uid, int(body.get("request_id") or 0), bool(body.get("accept")))
            return self.send_json({"ok": ok, "error": "" if ok else "申请不存在"}, 200 if ok else 404)
        m = re.match(r"^/api/messages/(\d+)$", path)
        if m:
            fid = int(m.group(1)); content = str(body.get("content") or "").strip()[:4000]
            if not content or not STORE.are_friends(uid, fid): return self.send_json({"ok": False, "error": "无法发送"}, 400)
            msg = STORE.save_message(uid, fid, content)
            send_user(uid, {"type": "message:new", "payload": msg}); send_user(fid, {"type": "message:new", "payload": msg})
            return self.send_json({"ok": True, "message": msg})
        if path == "/api/moments":
            content = str(body.get("content") or "").strip(); image = str(body.get("image") or "").strip()
            if not content and not image: return self.send_json({"ok": False, "error": "内容不能为空"}, 400)
            if image and not image.startswith("/uploads/"): return self.send_json({"ok": False, "error": "图片地址无效"}, 400)
            return self.send_json({"ok": True, "moment": STORE.create_moment(uid, content, image)})
        m = re.match(r"^/api/moments/(\d+)/like$", path)
        if m:
            moment = STORE.toggle_like(uid, int(m.group(1)))
            return self.send_json({"ok": bool(moment), "moment": moment}, 200 if moment else 404)
        m = re.match(r"^/api/moments/(\d+)/comments$", path)
        if m:
            moment = STORE.add_comment(uid, int(m.group(1)), str(body.get("content") or ""))
            return self.send_json({"ok": bool(moment), "moment": moment}, 200 if moment else 400)
        return self.send_json({"ok": False, "error": "接口不存在"}, 404)

    def do_PUT(self):
        path = urllib.parse.urlparse(self.path).path; body = self.body_json()
        uid = self.auth()
        if not uid: return
        if path == "/api/me" and body is not None:
            avatar = body.get("avatar") if "avatar" in body else None
            if avatar and not str(avatar).startswith("/uploads/"): return self.send_json({"ok": False, "error": "头像地址无效"}, 400)
            return self.send_json({"ok": True, "user": STORE.update_user(uid, body.get("name"), body.get("bio"), avatar)})
        return self.send_json({"ok": False, "error": "接口不存在"}, 404)

    # ----------------------------- WebSocket -----------------------------
    def websocket(self, q):
        token = (q.get("token") or [""])[0]; uid = parse_token(token)
        if not uid or "websocket" not in self.headers.get("Upgrade", "").lower():
            self.send_error(400, "WebSocket upgrade or token required"); return
        key = self.headers.get("Sec-WebSocket-Key", "")
        accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()).decode()
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket"); self.send_header("Connection", "Upgrade"); self.send_header("Sec-WebSocket-Accept", accept); self.end_headers()
        sock = self.connection
        with CONN_LOCK:
            first = not CONNECTIONS.get(uid)
            CONNECTIONS.setdefault(uid, set()).add(sock)
        if first: broadcast_presence(uid, True)
        ws_send(sock, json.dumps({"type": "hello", "payload": {"user_id": uid, "online": online_ids()}}, ensure_ascii=False))
        try:
            while True:
                text = ws_read(sock)
                if text is None: break
                try:
                    event = json.loads(text)
                    handle_ws_event(uid, event)
                except Exception as exc:
                    print("WS_EVENT_ERROR", uid, exc, flush=True)
        except Exception:
            pass
        finally:
            with CONN_LOCK:
                CONNECTIONS.get(uid, set()).discard(sock)
                offline = not CONNECTIONS.get(uid)
            if offline: broadcast_presence(uid, False)
            self.close_connection = True


if __name__ == "__main__":
    print(f"LinkUp MVP server http://0.0.0.0:{PORT}  SMS_PROVIDER={SMS_PROVIDER}", flush=True)
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
