"""Talks to a GL.iNet 4.x router's JSON-RPC API (the same calls its web page makes)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from typing import Any

import aiohttp

from .const import UI_PREFIXES

_LOGGER = logging.getLogger(__name__)

MAC_RE = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")
IP_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
# Calls written in the web UI's scripts, e.g. ("lan","add_static_bind" or "lan.add_static_bind".
_VERB = r"(?:get|set|add|remove|del|delete|update|start|stop|reboot|scan|join|enable|disable|check|clear|reset|apply)[a-z0-9_]*"
CALL_RE = re.compile(r"""["']([a-z][a-z0-9_-]{1,40})["']\s*,\s*["'](""" + _VERB + r""")["']""")
DOT_RE = re.compile(r"""["']([a-z][a-z0-9_-]{1,40})\.(""" + _VERB + r""")["']""")


class GlError(Exception):
    """Generic router failure."""


class GlAuthError(GlError):
    """Wrong username or password."""


def _crypt(alg: int, salt: str, password: str) -> str:
    """Unix crypt of the password, as the router asks for in its challenge."""
    from passlib.hash import md5_crypt, sha256_crypt, sha512_crypt  # blocking import, run in executor

    if alg == 1:
        return md5_crypt.using(salt=salt).hash(password)
    if alg == 5:
        return sha256_crypt.using(salt=salt, rounds=5000).hash(password)
    if alg == 6:
        return sha512_crypt.using(salt=salt, rounds=5000).hash(password)
    raise GlError(f"Router asked for unsupported password algorithm {alg}")


def norm_mac(mac: str) -> str:
    mac = mac.strip().upper().replace("-", ":")
    if not MAC_RE.match(mac):
        raise GlError(f"Bad MAC address: {mac}")
    return mac


class GlAdmin:
    """One router."""

    def __init__(self, session: aiohttp.ClientSession, host: str, username: str, password: str) -> None:
        self._session = session
        self._base = host if host.startswith("http") else f"http://{host}"
        self._username = username
        self._password = password
        self._sid: str | None = None
        self._lock = asyncio.Lock()

    async def _post(self, method: str, params: Any) -> dict:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        try:
            async with self._session.post(
                f"{self._base}/rpc", json=body, timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise GlError(f"Could not reach the router: {err}") from err
        if not isinstance(data, dict):
            raise GlError(f"Unexpected reply: {data}")
        return data

    async def _login(self) -> None:
        res = await self._post("challenge", {"username": self._username})
        if "result" not in res:
            raise GlError(f"Challenge failed: {res.get('error')}")
        ch = res["result"]
        loop = asyncio.get_running_loop()
        cipher = await loop.run_in_executor(None, _crypt, ch["alg"], ch["salt"], self._password)
        data = f"{self._username}:{cipher}:{ch['nonce']}".encode()
        method = ch.get("hash-method", "md5")
        if method not in ("md5", "sha256", "sha512"):
            raise GlError(f"Router asked for unsupported hash {method}")
        hsh = hashlib.new(method, data).hexdigest()
        res = await self._post("login", {"username": self._username, "hash": hsh})
        sid = (res.get("result") or {}).get("sid")
        if not sid:
            raise GlAuthError(f"Login rejected: {res.get('error')}")
        self._sid = sid

    async def async_call(self, module: str, method: str, args: dict | None = None) -> Any:
        """Call module.method. Signs in (again) when the session is missing or expired."""
        async with self._lock:
            for attempt in (1, 2):
                if self._sid is None:
                    await self._login()
                params: list = [self._sid, module, method]
                if args is not None:
                    params.append(args)
                res = await self._post("call", params)
                if "result" in res:
                    return res["result"]
                err = res.get("error") or {}
                code = err.get("code")
                if code in (-1, -32000) and attempt == 1:  # session expired
                    self._sid = None
                    continue
                raise GlError(f"{module}.{method} failed: code {code} {err.get('message', '')}".strip())
        raise GlError(f"{module}.{method} failed after signing in again")

    async def async_test(self) -> None:
        await self.async_call("clients", "get_list", {})

    # ---- clients ----
    async def async_clients(self, online_only: bool) -> list[dict]:
        res = await self.async_call("clients", "get_list", {})
        rows = []
        for c in res.get("clients", []):
            if online_only and not c.get("online"):
                continue
            rows.append(
                {
                    "name": c.get("name"),
                    "ip": c.get("ip"),
                    "mac": c.get("mac"),
                    "band": c.get("iface"),
                    "online": c.get("online"),
                    "blocked": c.get("blocked"),
                }
            )
        return rows

    # ---- reservations ----
    async def async_reservations(self) -> list[dict]:
        res = await self.async_call("lan", "get_static_bind_list", {})
        return res.get("static_bind_list", [])

    async def async_add_reservations(self, devices: list[dict], dry_run: bool) -> list[dict]:
        """Add one at a time; after each, re-read the table to confirm. Stops at the first problem."""
        results = []
        for dev in devices:
            mac = norm_mac(dev["mac"])
            ip = dev["ip"].strip()
            if not IP_RE.match(ip):
                raise GlError(f"Bad IP address: {ip}")
            payload = {"mac": mac, "ip": ip, "name": dev.get("name", "")}
            payload.update(dev.get("extra") or {})
            if dry_run:
                results.append({"mac": mac, "would_send": ["lan", "add_static_bind", payload]})
                continue
            reply = await self.async_call("lan", "add_static_bind", payload)
            table = await self.async_reservations()
            found = [r for r in table if str(r.get("mac", "")).upper() == mac]
            ok = bool(found) and str(found[0].get("ip")) == ip
            results.append({"mac": mac, "ip": ip, "reply": reply, "in_table": found, "ok": ok})
            if not ok:
                break
        return results

    async def async_remove_reservations(self, macs: list[str], dry_run: bool) -> list[dict]:
        results = []
        for raw in macs:
            mac = norm_mac(raw)
            payload = {"mac": mac, "mode": 0}
            if dry_run:
                results.append({"mac": mac, "would_send": ["lan", "remove_static_bind", payload]})
                continue
            reply = await self.async_call("lan", "remove_static_bind", payload)
            table = await self.async_reservations()
            gone = not any(str(r.get("mac", "")).upper() == mac for r in table)
            results.append({"mac": mac, "reply": reply, "ok": gone})
            if not gone:
                break
        return results

    # ---- settings backup (read-only: LuCI's "Generate archive") ----
    async def _fetch_backup(self, base: str, sid: str) -> bytes | None:
        async with self._session.post(
            f"{base}/cgi-bin/cgi-backup",
            data={"sessionid": sid},
            timeout=aiohttp.ClientTimeout(total=60),
        ) as resp:
            data = await resp.read()
        # A real archive is gzip (starts 1f 8b); anything else is an error page.
        return data if resp.status == 200 and data[:2] == b"\x1f\x8b" else None

    async def _ubus_login(self, base: str) -> str | None:
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "call",
            "params": [
                "00000000000000000000000000000000",
                "session",
                "login",
                {"username": self._username, "password": self._password},
            ],
        }
        async with self._session.post(
            f"{base}/ubus", json=body, timeout=aiohttp.ClientTimeout(total=15)
        ) as resp:
            data = await resp.json(content_type=None)
        res = data.get("result") if isinstance(data, dict) else None
        if isinstance(res, list) and len(res) > 1 and isinstance(res[1], dict):
            return res[1].get("ubus_rpc_session")
        return None

    async def async_backup_config(self) -> dict:
        """Download the router's settings archive. Never restores or changes anything."""
        if self._sid is None:
            await self.async_call("clients", "get_list", {})
        host = self._base.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
        tried: list[str] = []
        for base in (self._base, f"http://{host}:8080"):
            for how in ("gl_session", "ubus_login"):
                label = f"{base} {how}"
                try:
                    sid = self._sid if how == "gl_session" else await self._ubus_login(base)
                    if not sid:
                        tried.append(f"{label}: no session")
                        continue
                    data = await self._fetch_backup(base, sid)
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
                    tried.append(f"{label}: {type(err).__name__}")
                    continue
                if data:
                    return {"data": data, "source": label, "tried": tried}
                tried.append(f"{label}: not an archive")
        return {"tried": tried}

    # ---- the web UI's own scripts (read-only), to learn method names and payloads ----
    async def async_ui_source(self, path: str, find: str | None, context: int) -> dict:
        if not (path == "/" or path.startswith(UI_PREFIXES)) or ".." in path:
            raise GlError(f"Path must be / or start with one of {UI_PREFIXES}")
        if self._sid is None:
            await self.async_call("clients", "get_list", {})
        try:
            async with self._session.get(
                f"{self._base}{path}",
                cookies={"Admin-Token": self._sid or ""},
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                status = resp.status
                text = await resp.text(errors="replace")
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise GlError(f"Could not read {path}: {err}") from err
        calls = sorted(
            {f"{m}.{f}" for m, f in CALL_RE.findall(text)} | {f"{m}.{f}" for m, f in DOT_RE.findall(text)}
        )
        out: dict[str, Any] = {"path": path, "status": status, "bytes": len(text), "calls": calls}
        if find:
            snippets = []
            start = 0
            while len(snippets) < 20:
                i = text.find(find, start)
                if i < 0:
                    break
                snippets.append(text[max(0, i - context) : i + len(find) + context])
                start = i + len(find)
            out["matches"] = snippets
        return out
