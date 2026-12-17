"""Per-account protected storage; Windows uses current-user DPAPI."""

import ctypes
import hashlib
import json
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .errors import PlanError


def atomic_write(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(value)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _dpapi(data, decrypt=False):
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    target = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    crypt.CryptProtectData.argtypes = [ctypes.POINTER(Blob), ctypes.c_wchar_p, ctypes.c_void_p,
                                      ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    crypt.CryptUnprotectData.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    if decrypt:
        ok = crypt.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target))
    else:
        ok = crypt.CryptProtectData(ctypes.byref(source), "iTEST ChatGPT account", None, None, None, 1, ctypes.byref(target))
    if not ok:
        raise PlanError("无法访问当前 Windows 用户的授权存储，请使用完成授权的同一个系统账号。", "storage_error")
    try:
        return ctypes.string_at(target.pbData, target.cbData)
    finally:
        kernel.LocalFree(target.pbData)


class CredentialStore:
    def __init__(self, root=None):
        self.root = Path(root or os.environ.get("ITEST_CHATGPT_HOME") or Path(__file__).resolve().parents[1] / "data" / "chatgpt")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._mutex = threading.RLock()
        self._depth = threading.local()

    @contextmanager
    def locked(self):
        # One lock covers read / refresh / replacement, including across processes.
        with self._mutex:
            depth = getattr(self._depth, "value", 0)
            self._depth.value = depth + 1
            if depth:
                try:
                    yield
                finally:
                    self._depth.value -= 1
                return
            lockfile = self.root / "session.lock"
            try:
                with open(lockfile, "a+b") as handle:
                    if handle.seek(0, 2) == 0:
                        handle.write(b"0")
                        handle.flush()
                    handle.seek(0)
                    if os.name == "nt":
                        import msvcrt
                        deadline = time.monotonic() + 20
                        while True:
                            try:
                                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                                break
                            except OSError:
                                if time.monotonic() > deadline:
                                    raise PlanError("另一个进程正在更新 ChatGPT 授权，请稍后重试。", "session_busy")
                                time.sleep(0.1)
                    else:
                        import fcntl
                        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
                    try:
                        yield
                    finally:
                        if os.name == "nt":
                            handle.seek(0)
                            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            finally:
                self._depth.value = 0

    @property
    def host_id(self):
        with self.locked():
            path = self.root / "host.json"
            if not path.exists():
                atomic_write(path, json.dumps({"host_id": "urn:uuid:" + str(uuid.uuid4())}).encode())
            return json.loads(path.read_text(encoding="utf-8"))["host_id"]

    def _path(self, profile_id):
        if not isinstance(profile_id, str) or not re.fullmatch(r"[a-f0-9]{24}", profile_id):
            raise PlanError("ChatGPT 账号标识无效，请在连接窗口重新选择。", "invalid_profile")
        return self.root / (profile_id + ".credentials")

    def load(self, profile_id):
        try:
            blob = self._path(profile_id).read_bytes()
            if blob.startswith(b"DPAPI1\n") and os.name == "nt":
                blob = _dpapi(blob[7:], decrypt=True)
            elif blob.startswith(b"PRIVATE1\n") and os.name != "nt":
                blob = blob[9:]
            else:
                raise ValueError("unsupported storage")
            return json.loads(blob)
        except (OSError, ValueError, KeyError):
            raise PlanError("找不到可用的 ChatGPT 授权，请在连接窗口登录。", "login_required") from None

    def save(self, record):
        with self.locked():
            profile_id = hashlib.sha256((record["issuer"] + "|" + record["subject"] + "|" + record["client_id"]).encode()).hexdigest()[:24]
            record = dict(record, profile_id=profile_id)
            blob = json.dumps(record, ensure_ascii=False).encode("utf-8")
            blob = b"DPAPI1\n" + _dpapi(blob) if os.name == "nt" else b"PRIVATE1\n" + blob
            atomic_write(self._path(profile_id), blob)
            index = {p["profile_id"]: p for p in self.profiles()}
            index[profile_id] = {
                "profile_id": profile_id, "email": record.get("email", ""),
                "client_id": record["client_id"], "signed_in": bool(record.get("access_token")),
                "plan_enabled": "chatgpt.tokens.use.direct" in record.get("scopes", []) and bool(record.get("access_token")),
            }
            atomic_write(self.root / "accounts.json", json.dumps(list(index.values()), ensure_ascii=False, indent=2).encode("utf-8"))
            return record

    def profiles(self):
        try:
            return json.loads((self.root / "accounts.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
