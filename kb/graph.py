"""Microsoft Graph for personal OneDrive: delegated sign-in (device code) and the few calls the sync needs.

Security
- The app registration's client id comes from .env (MS_CLIENT_ID). There is no client secret (public client).
- The token cache holds a refresh token that can read and write this OneDrive. It is stored outside the repo
  (onedrive.token_cache, default ~/.kb/msal_cache.json) with owner-only permissions, never in data/, logs or Git.
- Only two kinds of write exist: PATCH of a file's `description` (KB metadata). Nothing is uploaded, moved,
  renamed or deleted in OneDrive.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from urllib.parse import quote

import msal
import requests

from .config import SETTINGS

GRAPH = "https://graph.microsoft.com/v1.0"


def cfg() -> dict:
    """Sign-in settings for the active remote mode (onedrive: personal account; sharepoint: org tenant)."""
    from .config import remote_mode
    mode = remote_mode()
    r = SETTINGS.get("remote", {}) or {}
    if mode == "sharepoint":
        sp = SETTINGS.get("sharepoint", {}) or {}
        return {"authority": f"https://login.microsoftonline.com/{sp.get('tenant', 'organizations')}",
                "scopes": sp.get("scopes", ["Sites.ReadWrite.All", "User.Read"]), "token_cache": r.get("token_cache")}
    od = SETTINGS.get("onedrive", {}) or {}
    return {"authority": od.get("authority", "https://login.microsoftonline.com/consumers"),
            "scopes": od.get("scopes", ["Files.ReadWrite", "User.Read"]), "token_cache": r.get("token_cache")}


def client_id() -> str:
    return os.environ.get("MS_CLIENT_ID", "").strip()


class NotSignedIn(RuntimeError):
    pass


class Auth:
    def __init__(self):
        self.cache_path = Path(os.path.expanduser(cfg().get("token_cache") or "~/.kb/msal_cache.json"))
        self.cache = msal.SerializableTokenCache()
        if self.cache_path.exists():
            self.cache.deserialize(self.cache_path.read_text())
        self.app = (msal.PublicClientApplication(client_id(), authority=cfg().get("authority", "https://login.microsoftonline.com/consumers"),
                                                 token_cache=self.cache) if client_id() else None)
        self.lock = threading.Lock()
        self.flow: dict | None = None      # pending device-code sign-in (code shown in the UI)
        self.flow_error: str | None = None

    @property
    def scopes(self) -> list[str]:
        return cfg().get("scopes", ["Files.ReadWrite", "User.Read"])

    def _save(self) -> None:
        if self.cache.has_state_changed:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            os.chmod(self.cache_path.parent, 0o700)
            tmp = self.cache_path.with_suffix(".tmp")
            tmp.write_text(self.cache.serialize())
            os.chmod(tmp, 0o600)
            tmp.replace(self.cache_path)
            self.cache.has_state_changed = False

    def account(self) -> dict | None:
        if not self.app:
            return None
        accts = self.app.get_accounts()
        return accts[0] if accts else None

    def token(self) -> str | None:
        a = self.account()
        if not a:
            return None
        with self.lock:
            r = self.app.acquire_token_silent(self.scopes, account=a)
            self._save()
        return r.get("access_token") if r else None

    def start_device_flow(self) -> dict:
        if not self.app:
            raise RuntimeError("MS_CLIENT_ID is not set in .env")
        flow = self.app.initiate_device_flow(scopes=self.scopes)
        if "user_code" not in flow:
            raise RuntimeError(flow.get("error_description") or "could not start sign-in")
        self.flow, self.flow_error = flow, None

        def wait():
            r = self.app.acquire_token_by_device_flow(flow)   # blocks until the user finishes or the code expires
            with self.lock:
                self._save()
            if "access_token" not in r:
                self.flow_error = r.get("error_description", "sign-in did not complete")
            self.flow = None

        threading.Thread(target=wait, daemon=True).start()
        return self.pending()

    def pending(self) -> dict | None:
        f = self.flow
        return {"user_code": f["user_code"], "verification_uri": f["verification_uri"],
                "expires_at": f.get("expires_at")} if f else None

    def sign_out(self) -> None:
        if self.app:
            for a in self.app.get_accounts():
                self.app.remove_account(a)
            with self.lock:
                self._save()


AUTH: Auth | None = None


def auth() -> Auth:
    global AUTH
    if AUTH is None:
        AUTH = Auth()
    return AUTH


class Graph:
    """Thin Graph client with Retry-After / backoff on 429 and 5xx."""

    def __init__(self, a: Auth | None = None, max_tries: int = 6):
        self.auth = a or auth()
        self.s = requests.Session()
        self.max_tries = max_tries

    def _req(self, method: str, url: str, **kw) -> requests.Response:
        url = url if url.startswith("http") else GRAPH + url
        headers = kw.pop("headers", {})
        r = None
        for attempt in range(self.max_tries):
            tok = self.auth.token()
            if not tok:
                raise NotSignedIn("not signed in to OneDrive")
            r = self.s.request(method, url, headers={"Authorization": f"Bearer {tok}", **headers}, timeout=60, **kw)
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(min(float(r.headers.get("Retry-After", 2 ** attempt)), 60))
                continue
            if r.status_code == 401 and attempt == 0:
                continue
            r.raise_for_status()
            return r
        r.raise_for_status()
        return r

    # -- generic calls (the OneDrive / SharePoint backends build the URLs)
    def me(self) -> dict:
        return self._req("GET", "/me", params={"$select": "displayName,userPrincipalName"}).json()

    def get_json(self, url: str, params: dict | None = None) -> dict:
        return self._req("GET", url, params=params).json()

    def post_json(self, url: str, body: dict) -> dict:
        return self._req("POST", url, json=body).json()

    def download(self, url: str, dest: Path) -> None:
        r = self._req("GET", url, stream=True)
        tmp = dest.with_name(dest.name + ".kbpart")
        tmp.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "wb") as fh:
            for chunk in r.iter_content(1 << 16):
                fh.write(chunk)
        tmp.replace(dest)

    def batch_patch(self, updates: dict[str, tuple[str, dict]]) -> dict[str, dict]:
        """PATCH many resources via $batch (20 per request), retrying throttled ones.
        updates = {key: (url, body)}. Returns {key: {status, body}}."""
        out: dict[str, dict] = {}
        todo = list(updates.items())
        for attempt in range(self.max_tries):
            retry = []
            for i in range(0, len(todo), 20):
                part = todo[i:i + 20]
                reqs = [{"id": str(n), "method": "PATCH", "url": url, "headers": {"Content-Type": "application/json"}, "body": body}
                        for n, (_k, (url, body)) in enumerate(part)]
                res = self._req("POST", "/$batch", json={"requests": reqs}).json()
                wait = 0.0
                for resp in res.get("responses", []):
                    k, ub = part[int(resp["id"])]
                    if resp.get("status") in (429, 503, 504):
                        retry.append((k, ub))
                        wait = max(wait, float((resp.get("headers") or {}).get("Retry-After", 2 ** attempt)))
                    else:
                        out[k] = {"status": resp.get("status"), "body": resp.get("body") or {}}
                if wait:
                    time.sleep(min(wait, 60))
            if not retry:
                break
            todo = retry
        return out
