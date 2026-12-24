"""SQLite storage and token helpers for LinkUp MVP."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
DB_PATH = DATA / "linkup.db"
SECRET_PATH = DATA / "secret.txt"


def _secret() -> bytes:
    if not SECRET_PATH.exists():
        SECRET_PATH.write_text(secrets.token_hex(32), encoding="utf-8")
    return SECRET_PATH.read_text(encoding="utf-8").strip().encode("utf-8")


SECRET = os.environ.get("LINKUP_SECRET", "").encode("utf-8") or _secret()


def make_token(user_id: int) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"uid": user_id, "iat": int(time.time())}).encode()).decode().rstrip("=")
    sig = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + sig


def parse_token(token: str) -> int | None:
    try:
        payload, sig = token.split(".", 1)
        expected = hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        decoded = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return int(decoded["uid"])
    except Exception:
        return None


class Store:
    def __init__(self, path: Path = DB_PATH):
        self.path = path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._init()

    def _init(self):
        with self.lock:
            self.db.executescript("""
            CREATE TABLE IF NOT EXISTS users(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              phone TEXT UNIQUE NOT NULL,
              name TEXT NOT NULL,
              avatar TEXT NOT NULL DEFAULT '',
              bio TEXT NOT NULL DEFAULT '',
              created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS codes(
              phone TEXT PRIMARY KEY,
              code_hash TEXT NOT NULL,
              expires_at INTEGER NOT NULL,
              last_sent INTEGER NOT NULL,
              attempts INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS friends(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              requester INTEGER NOT NULL,
              addressee INTEGER NOT NULL,
              status TEXT NOT NULL DEFAULT 'pending',
              created_at INTEGER NOT NULL,
              UNIQUE(requester, addressee)
            );
            CREATE TABLE IF NOT EXISTS messages(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              sender INTEGER NOT NULL,
              receiver INTEGER NOT NULL,
              content TEXT NOT NULL,
              msg_type TEXT NOT NULL DEFAULT 'text',
              created_at INTEGER NOT NULL,
              read_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_messages_pair ON messages(sender, receiver, id);
            CREATE TABLE IF NOT EXISTS moments(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id INTEGER NOT NULL,
              content TEXT NOT NULL DEFAULT '',
              image TEXT NOT NULL DEFAULT '',
              created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS moment_likes(
              moment_id INTEGER NOT NULL,
              user_id INTEGER NOT NULL,
              PRIMARY KEY(moment_id, user_id)
            );
            CREATE TABLE IF NOT EXISTS moment_comments(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              moment_id INTEGER NOT NULL,
              user_id INTEGER NOT NULL,
              content TEXT NOT NULL,
              created_at INTEGER NOT NULL
            );
            """)
            self.db.commit()

    @staticmethod
    def _public_user(row) -> dict:
        return {
            "id": row["id"], "phone": row["phone"], "name": row["name"],
            "avatar": row["avatar"], "bio": row["bio"],
        }

    def save_code(self, phone: str, code: str):
        now = int(time.time())
        code_hash = hashlib.sha256((phone + ":" + code + ":" + SECRET.decode()).encode()).hexdigest()
        with self.lock:
            self.db.execute(
                "INSERT INTO codes(phone,code_hash,expires_at,last_sent,attempts) VALUES(?,?,?,?,0) "
                "ON CONFLICT(phone) DO UPDATE SET code_hash=excluded.code_hash,expires_at=excluded.expires_at,last_sent=excluded.last_sent,attempts=0",
                (phone, code_hash, now + 300, now),
            )
            self.db.commit()

    def code_state(self, phone: str):
        with self.lock:
            return self.db.execute("SELECT * FROM codes WHERE phone=?", (phone,)).fetchone()

    def verify_code(self, phone: str, code: str) -> tuple[bool, str]:
        now = int(time.time())
        row = self.code_state(phone)
        if not row:
            return False, "请先获取验证码"
        if row["expires_at"] < now:
            return False, "验证码已过期"
        if row["attempts"] >= 5:
            return False, "尝试次数过多，请重新获取"
        code_hash = hashlib.sha256((phone + ":" + code + ":" + SECRET.decode()).encode()).hexdigest()
        if not hmac.compare_digest(code_hash, row["code_hash"]):
            with self.lock:
                self.db.execute("UPDATE codes SET attempts=attempts+1 WHERE phone=?", (phone,))
                self.db.commit()
            return False, "验证码不正确"
        with self.lock:
            self.db.execute("DELETE FROM codes WHERE phone=?", (phone,))
            self.db.commit()
        return True, ""

    def login_or_register(self, phone: str, name: str = "") -> tuple[dict, bool]:
        with self.lock:
            row = self.db.execute("SELECT * FROM users WHERE phone=?", (phone,)).fetchone()
            created = False
            if not row:
                display = (name.strip() if name else "") or ("用户" + phone[-4:])
                cur = self.db.execute("INSERT INTO users(phone,name,created_at) VALUES(?,?,?)", (phone, display, int(time.time())))
                self.db.commit()
                row = self.db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
                created = True
            return self._public_user(row), created

    def user(self, uid: int):
        with self.lock:
            row = self.db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
            return self._public_user(row) if row else None

    def update_user(self, uid: int, name: str | None = None, bio: str | None = None, avatar: str | None = None):
        fields, vals = [], []
        if name is not None and name.strip():
            fields.append("name=?"); vals.append(name.strip()[:30])
        if bio is not None:
            fields.append("bio=?"); vals.append(bio.strip()[:120])
        if avatar is not None:
            fields.append("avatar=?"); vals.append(avatar[:300])
        if fields:
            vals.append(uid)
            with self.lock:
                self.db.execute("UPDATE users SET " + ",".join(fields) + " WHERE id=?", vals)
                self.db.commit()
        return self.user(uid)

    def search_users(self, uid: int, q: str):
        q = q.strip()
        if not q:
            return []
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM users WHERE id<>? AND (phone LIKE ? OR name LIKE ?) ORDER BY id DESC LIMIT 20",
                (uid, "%" + q + "%", "%" + q + "%"),
            ).fetchall()
            return [self._public_user(r) for r in rows]

    def are_friends(self, a: int, b: int) -> bool:
        with self.lock:
            row = self.db.execute(
                "SELECT 1 FROM friends WHERE status='accepted' AND ((requester=? AND addressee=?) OR (requester=? AND addressee=?))",
                (a, b, b, a),
            ).fetchone()
            return bool(row)

    def friend_ids(self, uid: int) -> list[int]:
        with self.lock:
            rows = self.db.execute(
                "SELECT requester,addressee FROM friends WHERE status='accepted' AND (requester=? OR addressee=?)",
                (uid, uid),
            ).fetchall()
            return [r["addressee"] if r["requester"] == uid else r["requester"] for r in rows]

    def request_friend(self, uid: int, target_id: int | None = None, phone: str = ""):
        target = None
        with self.lock:
            if target_id:
                target = self.db.execute("SELECT * FROM users WHERE id=?", (target_id,)).fetchone()
            elif phone:
                target = self.db.execute("SELECT * FROM users WHERE phone=?", (phone.strip(),)).fetchone()
            if not target:
                return None, "未找到该用户"
            tid = target["id"]
            if tid == uid:
                return None, "不能添加自己"
            existing = self.db.execute(
                "SELECT * FROM friends WHERE (requester=? AND addressee=?) OR (requester=? AND addressee=?)",
                (uid, tid, tid, uid),
            ).fetchone()
            if existing:
                if existing["status"] == "accepted":
                    return None, "你们已经是好友"
                if existing["addressee"] == uid:
                    self.db.execute("UPDATE friends SET status='accepted' WHERE id=?", (existing["id"],))
                    self.db.commit()
                    return {"status": "accepted", "id": existing["id"]}, ""
                return None, "好友申请已发送"
            cur = self.db.execute(
                "INSERT INTO friends(requester,addressee,status,created_at) VALUES(?,?,?,?)",
                (uid, tid, "pending", int(time.time())),
            )
            self.db.commit()
            return {"status": "pending", "id": cur.lastrowid, "user": self._public_user(target)}, ""

    def respond_friend(self, uid: int, request_id: int, accept: bool):
        with self.lock:
            row = self.db.execute("SELECT * FROM friends WHERE id=?", (request_id,)).fetchone()
            if not row or row["addressee"] != uid or row["status"] != "pending":
                return False
            if accept:
                self.db.execute("UPDATE friends SET status='accepted' WHERE id=?", (request_id,))
            else:
                self.db.execute("DELETE FROM friends WHERE id=?", (request_id,))
            self.db.commit()
            return True

    def friends_payload(self, uid: int):
        with self.lock:
            accepted, incoming, outgoing = [], [], []
            rows = self.db.execute(
                "SELECT * FROM friends WHERE requester=? OR addressee=? ORDER BY id DESC", (uid, uid)
            ).fetchall()
            user_cache = {}
            def user_info(uid2):
                if uid2 not in user_cache:
                    r = self.db.execute("SELECT * FROM users WHERE id=?", (uid2,)).fetchone()
                    user_cache[uid2] = self._public_user(r) if r else None
                return user_cache[uid2]
            for r in rows:
                other = r["addressee"] if r["requester"] == uid else r["requester"]
                item = {"id": r["id"], "user": user_info(other), "created_at": r["created_at"]}
                if r["status"] == "accepted":
                    accepted.append(item)
                elif r["addressee"] == uid:
                    incoming.append(item)
                else:
                    outgoing.append(item)
            return {"friends": accepted, "incoming": incoming, "outgoing": outgoing}

    def save_message(self, sender: int, receiver: int, content: str, msg_type: str = "text"):
        now = int(time.time())
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO messages(sender,receiver,content,msg_type,created_at) VALUES(?,?,?,?,?)",
                (sender, receiver, content[:4000], msg_type, now),
            )
            self.db.commit()
            return {"id": cur.lastrowid, "sender": sender, "receiver": receiver, "content": content[:4000],
                    "msg_type": msg_type, "created_at": now, "read_at": None}

    def conversation(self, uid: int, friend_id: int, after_id: int = 0, limit: int = 100):
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM messages WHERE id>? AND ((sender=? AND receiver=?) OR (sender=? AND receiver=?)) ORDER BY id ASC LIMIT ?",
                (after_id, uid, friend_id, friend_id, uid, limit),
            ).fetchall()
            if rows:
                self.db.execute("UPDATE messages SET read_at=? WHERE receiver=? AND sender=? AND read_at IS NULL",
                                (int(time.time()), uid, friend_id))
                self.db.commit()
            return [dict(r) for r in rows]

    def conversation_list(self, uid: int):
        with self.lock:
            return [self._public_user(r) for r in self.db.execute(
                "SELECT * FROM users WHERE id IN (SELECT CASE WHEN sender=? THEN receiver ELSE sender END FROM messages WHERE sender=? OR receiver=?) ORDER BY id DESC",
                (uid, uid, uid),
            ).fetchall()]

    def create_moment(self, uid: int, content: str, image: str = ""):
        now = int(time.time())
        with self.lock:
            cur = self.db.execute("INSERT INTO moments(user_id,content,image,created_at) VALUES(?,?,?,?)",
                                  (uid, content[:2000], image[:300], now))
            self.db.commit()
            return self.moment(cur.lastrowid, uid)

    def moment(self, moment_id: int, viewer: int | None = None):
        with self.lock:
            row = self.db.execute("SELECT * FROM moments WHERE id=?", (moment_id,)).fetchone()
            if not row:
                return None
            author = self.db.execute("SELECT * FROM users WHERE id=?", (row["user_id"],)).fetchone()
            likes = [r["user_id"] for r in self.db.execute("SELECT user_id FROM moment_likes WHERE moment_id=?", (moment_id,)).fetchall()]
            comments = []
            for r in self.db.execute("SELECT c.*, u.name,u.avatar FROM moment_comments c JOIN users u ON u.id=c.user_id WHERE c.moment_id=? ORDER BY c.id ASC", (moment_id,)).fetchall():
                comments.append({"id": r["id"], "user": {"id": r["user_id"], "name": r["name"], "avatar": r["avatar"]},
                                 "content": r["content"], "created_at": r["created_at"]})
            return {"id": row["id"], "user": self._public_user(author), "content": row["content"], "image": row["image"],
                    "created_at": row["created_at"], "likes": likes, "liked": viewer in likes, "comments": comments}

    def moments_feed(self, uid: int):
        ids = [uid] + self.friend_ids(uid)
        marks = ",".join("?" * len(ids))
        with self.lock:
            rows = self.db.execute(f"SELECT id FROM moments WHERE user_id IN ({marks}) ORDER BY id DESC LIMIT 60", ids).fetchall()
            return [self.moment(r["id"], uid) for r in rows]

    def toggle_like(self, uid: int, moment_id: int):
        with self.lock:
            exists = self.db.execute("SELECT 1 FROM moment_likes WHERE moment_id=? AND user_id=?", (moment_id, uid)).fetchone()
            if exists:
                self.db.execute("DELETE FROM moment_likes WHERE moment_id=? AND user_id=?", (moment_id, uid))
            else:
                self.db.execute("INSERT INTO moment_likes(moment_id,user_id) VALUES(?,?)", (moment_id, uid))
            self.db.commit()
            return self.moment(moment_id, uid)

    def add_comment(self, uid: int, moment_id: int, content: str):
        content = content.strip()[:500]
        if not content:
            return None
        with self.lock:
            if not self.db.execute("SELECT 1 FROM moments WHERE id=?", (moment_id,)).fetchone():
                return None
            self.db.execute("INSERT INTO moment_comments(moment_id,user_id,content,created_at) VALUES(?,?,?,?)",
                            (moment_id, uid, content, int(time.time())))
            self.db.commit()
            return self.moment(moment_id, uid)
