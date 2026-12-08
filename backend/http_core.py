# -*- coding: utf-8 -*-
"""Framework-agnostic handlers; adapters translate Request/Response."""
from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
import os

from auth import ensure_users, login, user_of
from db import ensure_db
from seed import seed_data
from session_util import COOKIE, TOKEN_HDR, current_user, require_login, require_write
from services.policy import policy_bundle
from services import GATE_MOD

FRONTEND = Path(os.environ.get("LAB_FRONTEND") or str(Path(__file__).resolve().parents[1] / "frontend"))


def boot() -> None:
    ensure_users()
    ensure_db()
    seed_data()


def json_bytes(data, status: int = 200):
    return status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"


def html_bytes(name: str):
    path = FRONTEND / name
    if not path.is_file():
        return 404, b"not found", "text/plain"
    return 200, path.read_text(encoding="utf-8").encode("utf-8"), "text/html; charset=utf-8"


def static_bytes(rel: str):
    base = FRONTEND.resolve()
    fp = (FRONTEND / rel).resolve()
    if not str(fp).startswith(str(base)) or not fp.is_file():
        return 404, b"not found", "text/plain"
    ctype = "application/octet-stream"
    if fp.suffix == ".css":
        ctype = "text/css; charset=utf-8"
    elif fp.suffix == ".js":
        ctype = "application/javascript; charset=utf-8"
    return 200, fp.read_bytes(), ctype


def _unauthorized():
    return json_bytes({"error": "未登录"}, 401) + (None, None, None)


def _forbidden(exc: PermissionError):
    return json_bytes({"error": str(exc)}, 403) + (None, None, None)


def _value_error_response(e: ValueError):
    """结构化业务错误：PV02 锁错带 code/lock/http_status，其余维持 400。"""
    payload: dict = {"error": str(e)}
    code = getattr(e, "code", None)
    if code:
        payload["code"] = code
        payload["lock"] = bool(getattr(e, "lock", True))
    status = int(getattr(e, "http_status", 400) or 400)
    return json_bytes(payload, status) + (None, None, None)


def handle(method: str, path: str, body: dict | None, cookies: dict, headers: dict, path_params: dict | None = None):
    """Return (status, body_bytes, content_type, set_cookie|None, del_cookie|None, redirect|None)."""
    class R:
        pass
    req = R()
    req.cookies = cookies or {}
    req.headers = headers or {}
    req.json_body = body or {}
    req.query = {}
    if "?" in path:
        path, qs = path.split("?", 1)
        for part in qs.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                req.query[k] = v

    path_params = path_params or {}

    def _user():
        return current_user(req)

    if method == "GET" and path == "/login":
        st, b, ct = html_bytes("login.html")
        return st, b, ct, None, None, None
    if method == "GET" and path in ("/", ""):
        if not _user():
            return 302, b"", "text/plain", None, None, "/login"
        # first page
        from services import FIRST_PAGE
        st, b, ct = html_bytes(f"{FIRST_PAGE}.html")
        return st, b, ct, None, None, None
    if method == "GET" and path.endswith(".html"):
        if not _user():
            return 302, b"", "text/plain", None, None, "/login"
        st, b, ct = html_bytes(path.lstrip("/"))
        return st, b, ct, None, None, None
    if method == "GET" and path.startswith("/static/"):
        st, b, ct = static_bytes(path[len("/static/"):])
        return st, b, ct, None, None, None

    if method == "POST" and path == "/api/login":
        token = login(str((body or {}).get("username") or ""), str((body or {}).get("password") or ""))
        if not token:
            return json_bytes({"error": "用户名或密码错误"}, 401) + (None, None, None)
        st, b, ct = json_bytes({"ok": True, "user": user_of(token), "token": token})
        return st, b, ct, (COOKIE, token), None, None
    if method == "POST" and path == "/api/logout":
        st, b, ct = json_bytes({"ok": True})
        return st, b, ct, None, COOKIE, None
    if method == "GET" and path == "/api/me":
        try:
            u = require_login(req)
        except PermissionError:
            return _unauthorized()
        return json_bytes({"user": u}) + (None, None, None)
    if method == "GET" and path == "/api/policy":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        return json_bytes(policy_bundle()) + (None, None, None)

    gate = import_module(f"services.{GATE_MOD}")
    if method == "GET" and path.startswith("/api/gate/snapshot"):
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        return json_bytes(gate.snapshot(req.query.get("ref") or req.query.get("batch_no") or "")) + (None, None, None)
    if method == "GET" and path == "/api/gate/triage":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        return json_bytes(gate.triage()) + (None, None, None)
    if method == "GET" and path == "/api/gate/board":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        return json_bytes(gate.board()) + (None, None, None)

    # ===== PV02 试排行锁：三面同锁读轨 + 甲/乙两路写口 =====
    from services import trial_lock

    if method == "GET" and path == "/api/trial/board":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        return json_bytes(trial_lock.trial_board()) + (None, None, None)
    if method == "GET" and path == "/api/trial/lineage":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        ref = req.query.get("ref") or ""
        return json_bytes(trial_lock.chain_view(ref)) + (None, None, None)
    if method == "GET" and path == "/api/trial/reconcile":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        return json_bytes(trial_lock.reconcile()) + (None, None, None)
    if method == "GET" and path == "/api/trial/archive":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        return json_bytes(trial_lock.list_archive()) + (None, None, None)
    if method == "POST" and path == "/api/trial/intent":
        try:
            u = require_write(req)
        except PermissionError as e:
            return _forbidden(e)
        try:
            data = trial_lock.record_intent(payload=body or {}, actor=u["username"])
        except ValueError as e:
            return _value_error_response(e)
        return json_bytes(data) + (None, None, None)
    if method == "POST" and path == "/api/trial/promote":
        try:
            u = require_write(req)
        except PermissionError as e:
            return _forbidden(e)
        try:
            data = trial_lock.promote_layout(payload=body or {}, actor=u["username"])
        except ValueError as e:
            return _value_error_response(e)
        return json_bytes(data) + (None, None, None)

    if method == "GET" and path == "/api/strings/card":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        from services import strings_svc
        try:
            card_id = int(req.query.get("id") or req.query.get("layout_id") or 0)
        except (TypeError, ValueError):
            return json_bytes({"error": "bad id"}, 400) + (None, None, None)
        try:
            return json_bytes(strings_svc.card_detail(card_id)) + (None, None, None)
        except ValueError as e:
            return _value_error_response(e)
    if method == "POST" and path.startswith("/api/strings/") and path.endswith("/open-batch"):
        try:
            u = require_write(req)
        except PermissionError as e:
            return _forbidden(e)
        parts = path.strip("/").split("/")
        # api / strings / {id} / open-batch
        try:
            item_id = int(parts[2])
        except Exception:
            return json_bytes({"error": "bad id"}, 400) + (None, None, None)
        from services import strings_svc
        try:
            item = strings_svc.open_formal_batch(item_id, body or {}, u["username"])
        except ValueError as e:
            return _value_error_response(e)
        return json_bytes({"item": item}) + (None, None, None)

    if method == "GET" and path == "/api/batches/bench":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        from services import batches_svc
        return json_bytes(batches_svc.bench()) + (None, None, None)
    if method == "GET" and path == "/api/vacuums/candidates":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        from services import vacuums_svc
        return json_bytes(vacuums_svc.candidate_pool()) + (None, None, None)
    if method == "GET" and path == "/api/cures/curve":
        try:
            require_login(req)
        except PermissionError:
            return _unauthorized()
        from services import cures_svc
        return json_bytes(cures_svc.curve_view()) + (None, None, None)

    from services import API_MAP
    for slug, modname in API_MAP.items():
        base = f"/api/{slug}"
        if path == base and method == "GET":
            try:
                require_login(req)
            except PermissionError:
                return _unauthorized()
            svc = import_module(f"services.{modname}")
            return json_bytes({"items": svc.list_items()}) + (None, None, None)
        if path == base + "/summary" and method == "GET":
            try:
                require_login(req)
            except PermissionError:
                return _unauthorized()
            svc = import_module(f"services.{modname}")
            return json_bytes(svc.summarize()) + (None, None, None)
        if path == base and method == "POST":
            try:
                u = require_write(req)
            except PermissionError as e:
                return _forbidden(e)
            svc = import_module(f"services.{modname}")
            try:
                item = svc.create_item(body or {}, u["username"])
            except ValueError as e:
                return _value_error_response(e)
            return json_bytes({"item": item}) + (None, None, None)
        if path.startswith(base + "/") and path.endswith("/status") and method == "POST":
            try:
                u = require_write(req)
            except PermissionError as e:
                return _forbidden(e)
            parts = path.strip("/").split("/")
            # api/{slug}/{id}/status
            try:
                item_id = int(parts[2])
            except Exception:
                return json_bytes({"error": "bad id"}, 400) + (None, None, None)
            svc = import_module(f"services.{modname}")
            try:
                item = svc.update_status(item_id, str((body or {}).get("status") or ""), u["username"])
            except ValueError as e:
                return _value_error_response(e)
            return json_bytes({"item": item}) + (None, None, None)

    return 404, b"not found", "text/plain", None, None, None
