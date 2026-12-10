"""Optional local session state. Never store login credentials in Git or CI caches."""
import hashlib
import json
import logging
import os
from pathlib import Path
import tempfile
import time


class CookieState:
    def __init__(self, path, cookies):
        self.path = Path(path).expanduser() if path else None
        self.cookies = cookies
        self.seed = hashlib.sha256(
            json.dumps(cookies, sort_keys=True).encode("utf-8")
        ).hexdigest()
        self.expiries = {}
        self.saved = False

    def load(self):
        if not self.path:
            return
        try:
            if self.path.is_symlink():
                raise OSError("symlink not allowed")
            if os.name == "posix" and self.path.stat().st_mode & 0o077:
                raise OSError("insecure permissions")
            state = json.loads(self.path.read_text(encoding="utf-8"))
            if state["seed"] != self.seed:
                return  # a new manually supplied login takes precedence
            saved = state["cookies"]
            expiries = state["expiries"]
            if not isinstance(saved, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in saved.items()
            ) or not isinstance(expiries, dict) or not saved.get("wr_skey"):
                raise ValueError("invalid cookie state")
            if any(not isinstance(v, (int, float)) for v in expiries.values()):
                raise ValueError("invalid expiry")
            if any(v <= time.time() for v in expiries.values()):
                logging.warning("本地 Cookie 状态已到期；请检查登录状态。")
                return
            self.cookies.clear()
            self.cookies.update(saved)
            self.expiries = expiries
            logging.info("已加载本地 Cookie 状态。")
            return True
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError):
            logging.warning("无法读取本地 Cookie 状态，使用初始配置。")

    def accept_renewal(self, response):
        # Accept only a successful, non-redirected response with a new valid key.
        if not 200 <= response.status_code < 300:
            return False
        updates = {}
        expiries = {}
        for cookie in response.cookies:
            if cookie.domain.lstrip(".").lower() not in ("weread.qq.com", "qq.com"):
                continue
            if cookie.is_expired() or not cookie.value:
                continue
            if cookie.path != "/":
                continue
            updates[cookie.name] = cookie.value
            if cookie.expires is not None:
                expiries[cookie.name] = cookie.expires
        if not updates.get("wr_skey"):
            return False
        self.cookies.update(updates)
        for name in updates:
            self.expiries.pop(name, None)
        self.expiries.update(expiries)
        self.save()
        return True

    def save(self):
        self.saved = False
        if not self.path:
            return
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, delete=False
            ) as f:
                tmp = f.name
                json.dump({"seed": self.seed, "cookies": self.cookies,
                           "expiries": self.expiries}, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            tmp = None
            self.saved = True
        except OSError:
            logging.warning("无法保存本地 Cookie 状态，当前进程仍可使用。")
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def invalidate(self):
        if self.path:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                logging.warning("无法删除失效 Cookie 状态，请手动删除。")
