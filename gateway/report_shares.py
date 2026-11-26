"""Read-only WeChat/public report shortlink store with optional TTL and passcode lock."""
import hashlib
import hmac
import html
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Optional

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{12,32}$")
JOB_KEY_RE = re.compile(r"^[a-f0-9]{32}$")
SHARE_COOKIE = "nbppt_share"


class ShareStore:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)

    def _safe_path(self, token: str) -> Path:
        if not TOKEN_RE.fullmatch(token or ""):
            raise ValueError("invalid share token")
        path = self.root / f"{token}.json"
        if path.is_symlink() or not path.resolve().is_relative_to(self.root.resolve()):
            raise ValueError("unsafe share path")
        return path

    @staticmethod
    def _atomic_write(path: Path, data: dict) -> None:
        temp = path.with_suffix(f".{secrets.token_hex(4)}.tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    def _hmac_secret(self) -> bytes:
        env_secret = os.getenv("NBPPT_SHARE_SECRET", "").strip()
        if env_secret:
            return env_secret.encode("utf-8")
        key_file = self.root / ".share_hmac_key"
        if key_file.is_file() and not key_file.is_symlink():
            return key_file.read_bytes()
        raw = secrets.token_bytes(32)
        try:
            fd = os.open(str(key_file), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, raw)
            finally:
                os.close(fd)
            return raw
        except FileExistsError:
            return key_file.read_bytes()

    @staticmethod
    def _hash_passcode(salt: str, passcode: str) -> str:
        return hashlib.sha256(f"{salt}:{passcode}".encode("utf-8")).hexdigest()

    @staticmethod
    def public_view(record: dict) -> dict:
        expires_at = record.get("expires_at")
        revoked = bool(record.get("revoked"))
        expired = bool(expires_at is not None and time.time() > float(expires_at))
        return {
            "token": record["token"],
            "share_url": f"/s/{record['token']}",
            "job_id": record["job_id"],
            "title": record.get("title", "研究报告"),
            "created_at": record["created_at"],
            "expires_at": expires_at,
            "has_passcode": bool(record.get("has_passcode")),
            "revoked": revoked,
            "expired": expired,
            "active": not revoked and not expired,
            "views": int(record.get("views", 0)),
            "last_viewed_at": record.get("last_viewed_at"),
        }

    def create_share(
        self,
        owner: str,
        job_id: str,
        title: str,
        ttl_hours: Optional[int] = 168,
        passcode: str = "",
    ) -> dict:
        if not JOB_KEY_RE.fullmatch(job_id or ""):
            raise ValueError("invalid job_id")
        now = time.time()
        clean_code = (passcode or "").strip()
        salt = secrets.token_hex(8) if clean_code else ""
        code_hash = self._hash_passcode(salt, clean_code) if clean_code else ""
        for _ in range(8):
            token = secrets.token_urlsafe(12)
            path = self._safe_path(token)
            if not path.exists():
                record = {
                    "token": token,
                    "owner": owner,
                    "job_id": job_id,
                    "title": (title or "研究报告")[:180],
                    "created_at": now,
                    "expires_at": None if ttl_hours is None else now + int(ttl_hours) * 3600,
                    "has_passcode": bool(clean_code),
                    "passcode_salt": salt,
                    "passcode_hash": code_hash,
                    "revoked": False,
                    "revoked_at": None,
                    "views": 0,
                    "last_viewed_at": None,
                }
                self._atomic_write(path, record)
                return self.public_view(record)
        raise RuntimeError("failed to allocate unique share token")

    def get_share(self, token: str) -> Optional[dict]:
        try:
            path = self._safe_path(token)
            if not path.is_file():
                return None
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def list_shares(self, owner: str, job_id: Optional[str] = None) -> list[dict]:
        items = []
        for path in self.root.glob("*.json"):
            if path.is_symlink():
                continue
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if rec.get("owner") != owner:
                continue
            if job_id and rec.get("job_id") != job_id:
                continue
            items.append(self.public_view(rec))
        return sorted(items, key=lambda x: x["created_at"], reverse=True)

    def revoke_share(self, token: str, owner: str) -> Optional[dict]:
        rec = self.get_share(token)
        if not rec or rec.get("owner") != owner:
            return None
        rec["revoked"] = True
        rec["revoked_at"] = time.time()
        self._atomic_write(self._safe_path(token), rec)
        return self.public_view(rec)

    @staticmethod
    def is_active(record: Optional[dict]) -> tuple[bool, str]:
        if not record:
            return False, "该分享链接不存在或已被清理"
        if record.get("revoked"):
            return False, "该分享链接已被发布者撤回"
        expires_at = record.get("expires_at")
        if expires_at is not None and time.time() > float(expires_at):
            return False, "该分享链接已超过有效期"
        return True, ""

    def verify_passcode(self, record: dict, passcode: str) -> bool:
        if not record.get("has_passcode"):
            return True
        salt = record.get("passcode_salt", "")
        expected = record.get("passcode_hash", "")
        actual = self._hash_passcode(salt, (passcode or "").strip())
        return bool(expected) and hmac.compare_digest(actual, expected)

    def issue_cookie_value(self, token: str, record: dict) -> str:
        msg = f"{token}:{record.get('passcode_hash', '')}".encode("utf-8")
        return hmac.new(self._hmac_secret(), msg, hashlib.sha256).hexdigest()

    def check_cookie_value(self, token: str, record: dict, value: str) -> bool:
        if not record.get("has_passcode"):
            return True
        if not value:
            return False
        expected = self.issue_cookie_value(token, record)
        return hmac.compare_digest(value, expected)

    def record_view(self, token: str) -> None:
        rec = self.get_share(token)
        if not rec:
            return
        rec["views"] = int(rec.get("views", 0)) + 1
        rec["last_viewed_at"] = time.time()
        try:
            self._atomic_write(self._safe_path(token), rec)
        except (OSError, ValueError):
            pass


def render_passcode_gate_html(token: str, title: str, error: str = "") -> str:
    safe_token = html.escape(token, quote=True)
    safe_title = html.escape(title or "交互研究报告")
    err_html = (
        f'<p class="err" role="alert">{html.escape(error)}</p>'
        if error
        else ""
    )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{safe_title} · 口令验证</title>"
        "<style>"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;"
        "background:#F6F5F1;color:#242522;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif}"
        ".card{width:min(420px,100%);background:#FFFDF9;border:1px solid #D5CFC5;border-top:3px solid #0052D9;"
        "padding:28px 24px;border-radius:8px;box-sizing:border-box}"
        ".eyebrow{font-size:11px;letter-spacing:.08em;color:#68645D;margin:0 0 8px}"
        "h1{font-size:20px;line-height:1.45;margin:0 0 10px}"
        "p.sub{font-size:13px;line-height:1.6;color:#68645D;margin:0 0 18px}"
        "label{display:block;font-size:12px;font-weight:600;margin-bottom:6px}"
        "input{width:100%;box-sizing:border-box;padding:11px 12px;border:1px solid #D5CFC5;border-radius:6px;"
        "font-size:15px;background:#fff}"
        "button{margin-top:14px;width:100%;padding:11px 16px;border:0;border-radius:6px;background:#0052D9;"
        "color:#fff;font-size:14px;font-weight:600;cursor:pointer}"
        ".err{margin:12px 0 0;padding:10px 12px;background:#FEF2F2;border-left:3px solid #C8102E;color:#991B1B;font-size:13px}"
        ".note{margin:16px 0 0;font-size:11px;color:#68645D}"
        "</style></head><body><main class=\"card\">"
        '<p class="eyebrow">NB-PPT · 只读报告分享</p>'
        f"<h1>{safe_title}</h1>"
        '<p class="sub">发布者已为本报告启用只读口令保护。验证后可直接阅读交互图表与原文引证。</p>'
        f'<form method="post" action="/s/{safe_token}/verify">'
        '<label for="passcode">访问口令</label>'
        '<input id="passcode" name="passcode" type="password" autocomplete="one-time-code" placeholder="输入访问口令" required autofocus>'
        '<button type="submit">验证并查看报告</button>'
        "</form>"
        f"{err_html}"
        '<p class="note">本页面仅提供只读浏览，不包含后台编辑或账号操作权限。</p>'
        "</main></body></html>"
    )


def render_gone_html(reason: str) -> str:
    safe_reason = html.escape(reason or "该分享链接已失效")
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>链接不可用 · NB-PPT</title>"
        "<style>"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;padding:20px;"
        "background:#F6F5F1;color:#242522;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif}"
        ".card{width:min(400px,100%);background:#FFFDF9;border:1px solid #D5CFC5;border-top:3px solid #68645D;"
        "padding:28px 24px;border-radius:8px;box-sizing:border-box}"
        "h1{font-size:18px;margin:0 0 10px}p{font-size:13px;line-height:1.7;color:#68645D;margin:0}"
        "</style></head><body><main class=\"card\">"
        f"<h1>无法打开该分享报告</h1><p>{safe_reason}。请联系报告发布者获取最新链接。</p>"
        "</main></body></html>"
    )
