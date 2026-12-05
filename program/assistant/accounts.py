"""Secrets (map part "accounts"): the desk's own keys, locked to the Windows account with DPAPI.

Kept in <data>\\secrets.dpapi as name -> DPAPI blob; a blob opens only for the same Windows account on this computer.
Names in use: "page password", "claude signin", "link token" (the add-on's link), "door token" (the add-on's own door),
"connector pass" (the Claude app connector), "push keys", "phone address", "addition:<name>".
There is no tool for this part: the tool door has no line to it, so no helper can read a key.
"""
import base64
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import threading

FILE = "secrets.dpapi"
_ENTROPY = b"new-desk/accounts/v1"
_NAME = re.compile(r"^[a-z0-9][a-z0-9 _.:-]{0,79}$")
_UI_FORBIDDEN = 0x1


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data):
    buf = ctypes.create_string_buffer(data, len(data))
    return _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _dpapi(data, protect):
    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    src, _keep = _blob(data)
    ent, _keep2 = _blob(_ENTROPY)
    out = _Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(src), "assistant" if protect else None, ctypes.byref(ent), None, None, _UI_FORBIDDEN,
            ctypes.byref(out))
    if not ok:
        raise OSError(ctypes.GetLastError(), "DPAPI refused")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


class Accounts:
    def __init__(self, desk):
        self.desk = desk
        self._path = os.path.join(desk.data_dir, FILE)
        self._lock = threading.Lock()

    def secret(self, name, keep=None):
        """Hands a stored key to the one part that needs it, by name; with keep, locks that key away instead.
        Takes: name (lower-case words, e.g. "page password", "link token", "addition:<name>"),
        keep (the key to store; "" forgets it).  Gives: the key, or None when none is kept; with keep: {"kept": name}
        (the key itself is never handed back by a keep)."""
        if not isinstance(name, str) or not _NAME.match(name):
            raise ValueError("not a key name")
        with self._lock:
            kept = self._load()
            if keep is None:
                blob = kept.get(name)
                return _dpapi(base64.b64decode(blob), False).decode("utf-8") if blob else None
            if not isinstance(keep, str):
                raise ValueError("a key is text")
            if keep == "":
                kept.pop(name, None)
            else:
                kept[name] = base64.b64encode(_dpapi(keep.encode("utf-8"), True)).decode("ascii")
            self._save(kept)
            self.desk.log.info("secret kept: %s", name)
            return {"kept": name}

    def _load(self):
        try:
            with open(self._path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {}

    def _save(self, kept):
        tmp = self._path + ".new"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(kept, f)
        os.replace(tmp, self._path)
