# -*- coding: utf-8 -*-
"""PV02 试排行锁 · 两面三轨联读引擎（cc-pvlamin-lab / pvlamin-02）。

业务语义（工单）：
- 甲路：排版仍是「试排」时，对该排版开正式层压的写请求在**一个事务**内整笔拒写：
  ``lamin_batch`` 正式主边零增、``lamin_open_claim`` 写一条 rejected 血缘边、
  ``string_layout`` 回写 lock_code/lock_reason/lock_at/lock_count。
- 乙路：开批意图进入旁路账册 ``trial_open_ledger`` 与影子票
  ``shadow_lamin_ticket`` 双写（track='shadow'），**绝不写 lamin_batch**、
  绝不进正式读轨；排版清账抬正后 promote 把影子票转成真实正式批，
  真空/固化改读正式集合，并把试排包快照进只读 ``trial_archive``。
- 三面同锁：``chain_view`` 用 layout_no 把 lamin_batch 与 string_layout 联查，
  统一灯契约 green/red/amber，供排版候补坞、层压主屏、真空待测栏、固化曲线、
  层压闸快照、排版详情卡、跨表对账共用同一读模型（禁止单点救齐三红）。
- 争用：进程内 ``GATE_LOCK``（RLock）+ ``BEGIN IMMEDIATE`` +
  部分唯一索引 ``ux_lamin_claim_formal_open`` 三重串行化，保证同排版正式开批
  并发只成一路。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from typing import Any

from db import audit, connect, now_iso
from services.rules import (
    FORMAL_BATCH_STATUSES,
    FORMAL_LAYOUT_STATUSES,
    PV02_DUP_FORMAL_BATCH,
    PV02_LAYOUT_MISSING,
    PV02_TRIAL_ROW_LOCK,
    TRIAL_ROW_ANCHOR,
    TRIAL_ROW_STATUS,
    trial_row_gate,
)

# 读轨名
TRACK_FORMAL = "formal"
TRACK_LOCKED = "locked"
TRACK_TRIAL = "trial"
TRACK_SHADOW = "shadow"

LAMP_GREEN = "green"
LAMP_RED = "red"
LAMP_AMBER = "amber"

# 固化温区默认曲线模板（仅对绿灯正式链预挂）
DEFAULT_CURE_CURVE = [
    {"phase": "预热", "hold_c": 120.0, "minutes": 8},
    {"phase": "层压固化", "hold_c": 152.0, "minutes": 12},
    {"phase": "冷却", "hold_c": 60.0, "minutes": 6},
]

# 进程内关键区锁（waitress threads=8 同进程争用由此串行；
# 跨进程/多实例再由 BEGIN IMMEDIATE + 部分唯一索引兜底）。
GATE_LOCK = threading.RLock()


class TrialLockError(ValueError):
    """试排锁结构化错误：HTTP 层据此返回 code/lock 与状态码。"""

    def __init__(self, message: str, code: str = PV02_TRIAL_ROW_LOCK,
                 lock: bool = True, http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.lock = lock
        self.http_status = http_status


class DuplicateFormalBatch(TrialLockError):
    """同一排版正式开批的唯一认领冲突（后到一路）。"""

    def __init__(self, message: str, code: str = PV02_DUP_FORMAL_BATCH) -> None:
        super().__init__(message, code=code, lock=False, http_status=409)


# ----------------------------------------------------------------------
# 基础读取 / 灯契约
# ----------------------------------------------------------------------
def _compact_ts() -> str:
    return now_iso().replace("-", "").replace(":", "").replace("+", "P").split(".")[0]


def _get_layout(conn: sqlite3.Connection, layout_id: int | None = None,
                layout_no: str | None = None) -> sqlite3.Row | None:
    if layout_id is not None:
        return conn.execute(
            "SELECT * FROM string_layout WHERE id=?", (int(layout_id),)
        ).fetchone()
    if layout_no:
        return conn.execute(
            "SELECT * FROM string_layout WHERE layout_no=? ORDER BY id DESC LIMIT 1",
            (layout_no,),
        ).fetchone()
    return None


def _layout_map(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """layout_no -> 最新排版卡 dict（同名取最大 id）。"""
    out: dict[str, dict[str, Any]] = {}
    for r in conn.execute("SELECT * FROM string_layout ORDER BY id ASC").fetchall():
        d = dict(r)
        out[d["layout_no"]] = d
    return out


def classify_batch(batch: dict[str, Any],
                   layout: dict[str, Any] | None) -> dict[str, Any]:
    """对一条 lamin_batch 边给出统一灯契约（不抛错，读模型用）。"""
    bstatus = str(batch.get("status") or "")
    formal_edge = bstatus in FORMAL_BATCH_STATUSES
    gate = trial_row_gate(layout, {"status": bstatus,
                                   "batch_no": batch.get("batch_no")})
    if formal_edge and not gate["allowed"]:
        return {
            "lamp": LAMP_RED,
            "green": False,
            "locked": True,
            "lock_code": gate["code"],
            "lock_reason": gate["reason"],
            "lamp_text": "试排锁红：正式层压边引用未清账抬正的排版",
            "track": TRACK_LOCKED,
            "gate": gate,
        }
    if formal_edge and gate["allowed"]:
        return {
            "lamp": LAMP_GREEN,
            "green": True,
            "locked": False,
            "lock_code": None,
            "lock_reason": None,
            "lamp_text": "正式链绿灯：可进真空待测、可预挂固化曲线",
            "track": TRACK_FORMAL,
            "gate": gate,
        }
    return {
        "lamp": LAMP_AMBER,
        "green": False,
        "locked": False,
        "lock_code": None,
        "lock_reason": None,
        "lamp_text": f"非正层压态「{bstatus}」：练习/在制琥珀轨，不得作正式可压清单",
        "track": TRACK_TRIAL,
        "gate": gate,
    }


def _batch_view(batch: sqlite3.Row | dict[str, Any],
                layout_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
    b = dict(batch)
    layout = layout_map.get(b.get("layout_no"))
    view = {**b, **classify_batch(b, layout)}
    view["layout_status"] = (layout or {}).get("status")
    return view


def _vacuum_map(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for r in conn.execute("SELECT * FROM vacuum_segment ORDER BY id").fetchall():
        d = dict(r)
        out.setdefault(d["batch_no"], []).append(d)
    return out


def _safe_rows(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    try:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()]
    except sqlite3.Error:
        return []


def _progress_for(status: str, lock_count: int = 0) -> dict[str, Any]:
    if status in FORMAL_LAYOUT_STATUSES:
        return {"pct": 100, "tone": LAMP_GREEN, "label": "已清账抬正"}
    if status == TRIAL_ROW_STATUS:
        return {"pct": 12, "tone": LAMP_RED,
                "label": f"试排未抬正（拒开 {lock_count} 次）" if lock_count else "试排未抬正"}
    return {"pct": 40, "tone": LAMP_AMBER, "label": f"当前态「{status}」待抬正"}


def _badge_for(status: str) -> dict[str, Any]:
    if status == TRIAL_ROW_STATUS:
        return {"badge": "试排徽", "lit": True, "tone": LAMP_RED}
    if status in FORMAL_LAYOUT_STATUSES:
        return {"badge": "正式徽", "lit": False, "tone": LAMP_GREEN}
    return {"badge": f"{status}徽", "lit": False, "tone": LAMP_AMBER}


# ----------------------------------------------------------------------
# 统一读模型：chain_view（三面同锁的唯一真相）
# ----------------------------------------------------------------------
def chain_view(ref: str = "") -> dict[str, Any]:
    """联查串焊排版主边 × 层压批血缘边，产出三读轨 + 排版索引 + 旁路账册。"""
    with connect() as conn:
        layouts = [dict(r) for r in conn.execute(
            "SELECT * FROM string_layout ORDER BY id ASC").fetchall()]
        batches = [dict(r) for r in conn.execute(
            "SELECT * FROM lamin_batch ORDER BY id ASC").fetchall()]
        layout_map = {d["layout_no"]: d for d in layouts}
        batch_views = [_batch_view(b, layout_map) for b in batches]

        formal_set = [v for v in batch_views if v["track"] == TRACK_FORMAL]
        locked_set = [v for v in batch_views if v["track"] == TRACK_LOCKED]
        trial_set = [v for v in batch_views if v["track"] == TRACK_TRIAL]

        claims = _safe_rows(conn, "lamin_open_claim")
        ledger = _safe_rows(conn, "trial_open_ledger")
        tickets = _safe_rows(conn, "shadow_lamin_ticket")
        archives = _safe_rows(conn, "trial_archive")

        # 排版索引（串焊排版列表/详情共用）
        layout_index: list[dict[str, Any]] = []
        for ly in layouts:
            no = ly["layout_no"]
            gate = trial_row_gate(ly, {})
            badge = _badge_for(str(ly.get("status") or ""))
            ly_batches = [v for v in batch_views if v.get("layout_no") == no]
            ly_formal = [v["batch_no"] for v in ly_batches if v["track"] == TRACK_FORMAL]
            ly_locked = [v["batch_no"] for v in ly_batches if v["track"] == TRACK_LOCKED]
            ly_trial = [v["batch_no"] for v in ly_batches if v["track"] == TRACK_TRIAL]
            ly_tickets = [t["ticket_no"] for t in tickets if t.get("layout_no") == no]
            lock_count = int(ly.get("lock_count") or 0)
            layout_index.append({
                "layout_id": ly["id"],
                "layout_no": no,
                "glass_lot": ly.get("glass_lot"),
                "cell_count": ly.get("cell_count"),
                "status": ly.get("status"),
                "note": ly.get("note"),
                "trial": str(ly.get("status") or "") == TRIAL_ROW_STATUS,
                "badge": badge["badge"],
                "badge_lit": badge["lit"],
                "badge_tone": badge["tone"],
                "formal_openable": gate["allowed"],
                "ok": gate["allowed"],
                "code": gate["code"],
                "reason": gate["reason"],
                "lock_code": ly.get("lock_code"),
                "lock_reason": ly.get("lock_reason"),
                "lock_at": ly.get("lock_at"),
                "lock_count": lock_count,
                "progress": _progress_for(str(ly.get("status") or ""), lock_count),
                "formal_batches": ly_formal,
                "locked_batches": ly_locked,
                "trial_batches": ly_trial,
                "shadow_tickets": ly_tickets,
            })

    counts = {
        "layouts": len(layouts),
        "batches": len(batches),
        "formal": len(formal_set),
        "green": len(formal_set),
        "locked": len(locked_set),
        "red": len(locked_set),
        "trial": len(trial_set),
        "amber": len(trial_set),
        "claims": len(claims),
        "opened_claims": sum(1 for c in claims if c.get("outcome") == "opened"),
        "rejected_claims": sum(1 for c in claims if c.get("outcome") == "rejected"),
        "intents": len(ledger),
        "ledger": len(ledger),
        "shadow_tickets": len(tickets),
        "archives": len(archives),
        "anchor_locked": any(
            r["layout_no"] == TRIAL_ROW_ANCHOR and r["status"] == TRIAL_ROW_STATUS
            for r in layout_index
        ),
    }
    return {
        "title": "PV02 试排行锁联读视图",
        "product": "cc-pvlamin-lab",
        "instance": "pvlamin-02",
        "ref": ref or "",
        "anchor_layout_no": TRIAL_ROW_ANCHOR,
        "layout_index": layout_index,
        "formal_read_set": formal_set,
        "locked_batch_set": locked_set,
        "trial_read_set": trial_set,
        "claims": claims,
        "intents": ledger,
        "ledger": ledger,
        "shadow_tickets": tickets,
        "archive": archives,
        "archives": archives,
        "counts": counts,
        "lamp_contract": {
            "green": "formal 排版 × formal 层压批",
            "red": "formal 层压批 × 试排/非正/缺失排版（检疫隔离）",
            "amber": "非正状态层压批（练习轨）",
            "shadow": "乙路影子票（旁路，不进任何正式读轨）",
        },
    }


def trial_board() -> dict[str, Any]:
    view = chain_view()
    red = view["counts"]["red"]
    anchor = next((r for r in view["layout_index"]
                   if r["layout_no"] == TRIAL_ROW_ANCHOR), None)
    view["summary_zh"] = (
        f"PV02 试排锁联读板：锚点 {TRIAL_ROW_ANCHOR} 态="
        f"{anchor['status'] if anchor else '缺失'}；"
        f"正式绿灯批 {view['counts']['green']}，红锁检疫边 {red}，"
        f"琥珀练习边 {view['counts']['amber']}，影子票 {view['counts']['shadow_tickets']}。"
    )
    return view


# ----------------------------------------------------------------------
# 层压批席 / 真空台 / 固化温区 读轨
# ----------------------------------------------------------------------
def batches_bench() -> dict[str, Any]:
    """层压批席主屏：正式分区 / 红锁检疫分区 / 练习琥珀分区。"""
    view = chain_view()
    return {
        "title": "层压批席 · 试排锁三分区",
        "formal": view["formal_read_set"],
        "locked": view["locked_batch_set"],
        "trial": view["trial_read_set"],
        "counts": {
            "formal": view["counts"]["formal"],
            "locked": view["counts"]["locked"],
            "trial": view["counts"]["trial"],
            "green": view["counts"]["green"],
            "red": view["counts"]["red"],
            "amber": view["counts"]["amber"],
        },
    }


def vacuum_candidate_pool() -> dict[str, Any]:
    """真空待测对账栏：绿灯候选只来自正式读集；红/琥珀全部进 blocked。"""
    view = chain_view()
    with connect() as conn:
        vmap = _vacuum_map(conn)

    candidates: list[dict[str, Any]] = []
    for b in view["formal_read_set"]:
        row = dict(b)
        vacs = vmap.get(b["batch_no"], [])
        row["candidate"] = True
        row["vacuum_track"] = TRACK_FORMAL
        row["has_vacuum"] = bool(vacs)
        row["vacuum_segments"] = vacs
        row["vac_no"] = vacs[0]["vac_no"] if vacs else None
        candidates.append(row)

    blocked: list[dict[str, Any]] = []
    for b in view["locked_batch_set"] + view["trial_read_set"]:
        row = dict(b)
        vacs = vmap.get(b["batch_no"], [])
        row["candidate"] = False
        row["has_vacuum"] = bool(vacs)
        row["vacuum_segments"] = vacs
        blocked.append(row)

    red = [b for b in blocked if b["lamp"] == LAMP_RED]
    amber = [b for b in blocked if b["lamp"] == LAMP_AMBER]
    return {
        "title": "真空台 · 可抽真空候选对账",
        "candidates": candidates,
        "blocked": blocked,
        "red": red,
        "amber": amber,
        "counts": {
            "green": len(candidates),
            "candidates": len(candidates),
            "blocked": len(blocked),
            "red": len(red),
            "amber": len(amber),
        },
    }


def cure_curve_view() -> dict[str, Any]:
    """固化温区曲线挂载：仅绿灯正式链可预挂曲线；红锁批禁止预挂。"""
    view = chain_view()
    with connect() as conn:
        zones = _safe_rows(conn, "cure_zone")
    zone_map: dict[str, list[dict[str, Any]]] = {}
    for z in zones:
        zone_map.setdefault(z["batch_no"], []).append(z)

    prebound: list[dict[str, Any]] = []
    curve_index: list[dict[str, Any]] = []
    for b in view["formal_read_set"]:
        row = dict(b)
        row["bindable"] = True
        row["curve_template"] = DEFAULT_CURE_CURVE
        row["zones"] = zone_map.get(b["batch_no"], [])
        prebound.append(row)
        curve_index.append(row)
    for b in view["locked_batch_set"]:
        row = dict(b)
        row["bindable"] = False
        row["curve_template"] = None
        row["zones"] = zone_map.get(b["batch_no"], [])
        curve_index.append(row)
    for b in view["trial_read_set"]:
        row = dict(b)
        row["bindable"] = False
        row["curve_template"] = None
        row["zones"] = zone_map.get(b["batch_no"], [])
        curve_index.append(row)

    return {
        "title": "固化温区 · 曲线预挂读轨",
        "prebound": prebound,
        "curve_index": curve_index,
        "blocked": [dict(b, bindable=False) for b in view["locked_batch_set"]],
        "default_curve": DEFAULT_CURE_CURVE,
        "counts": {
            "prebound": len(prebound),
            "bindable": len(prebound),
            "blocked": len(view["locked_batch_set"]),
        },
    }


def card_detail(layout_id: int) -> dict[str, Any]:
    """串焊排版详情卡：徽/进度/锁态/拒因回写/层压占用/真空固化可读集合。"""
    with connect() as conn:
        layout = _get_layout(conn, layout_id=int(layout_id))
        if layout is None:
            raise TrialLockError(
                f"串焊排版卡 id={layout_id} 不存在", code=PV02_LAYOUT_MISSING)
        layout_d = dict(layout)
        batches = [dict(r) for r in conn.execute(
            "SELECT * FROM lamin_batch WHERE layout_no=? ORDER BY id",
            (layout_d["layout_no"],)).fetchall()]
        tickets = [dict(r) for r in conn.execute(
            "SELECT * FROM shadow_lamin_ticket WHERE layout_no=? ORDER BY id",
            (layout_d["layout_no"],)).fetchall()]
        archives = [dict(r) for r in conn.execute(
            "SELECT * FROM trial_archive WHERE layout_no=? ORDER BY id",
            (layout_d["layout_no"],)).fetchall()]

    layout_map = {layout_d["layout_no"]: layout_d}
    views = [_batch_view(b, layout_map) for b in batches]
    formal = [v for v in views if v["track"] == TRACK_FORMAL]
    locked = [v for v in views if v["track"] == TRACK_LOCKED]
    trial = [v for v in views if v["track"] == TRACK_TRIAL]
    gate = trial_row_gate(layout_d, {})
    badge = _badge_for(str(layout_d.get("status") or ""))
    lock_count = int(layout_d.get("lock_count") or 0)
    return {
        "layout": layout_d,
        "string": layout_d,
        "badge": badge,
        "coach": {
            "badge_lit": badge["lit"],
            "badge": badge["badge"],
            "progress": _progress_for(str(layout_d.get("status") or ""), lock_count),
        },
        "lock": {
            "locked": gate["locked"],
            "allowed": gate["allowed"],
            "code": gate["code"],
            "reason": gate["reason"],
        },
        "writeback": {
            "lock_code": layout_d.get("lock_code"),
            "lock_reason": layout_d.get("lock_reason"),
            "lock_at": layout_d.get("lock_at"),
            "lock_count": lock_count,
        },
        "batch": {"formal": formal, "locked": locked, "trial": trial},
        "occupancy": {"formal": formal, "locked": locked, "trial": trial},
        "vacuum": {"candidates": [v["batch_no"] for v in formal]},
        "cure": {"bindable": [v["batch_no"] for v in formal]},
        "shadow": tickets,
        "shadow_tickets": tickets,
        "archive": archives,
    }


def assert_downstream_batch(batch_no: str, step: str = "下游工序",
                            actor: str = "system") -> dict[str, Any]:
    """真空/固化/EL 等下游写口的纵深防御：红锁批一律拒写。

    引用批尚不存在时保持旧的自由引用行为（种子里存在跨表占位引用），
    只对“已建档且被判定红锁”的边硬拦。
    """
    if not batch_no:
        raise TrialLockError(f"{step}写口缺少 batch_no", code=PV02_LAYOUT_MISSING)
    with connect() as conn:
        batch_row = conn.execute(
            "SELECT * FROM lamin_batch WHERE batch_no=? ORDER BY id DESC LIMIT 1",
            (batch_no,)).fetchone()
        if batch_row is None:
            return {"allowed": True, "known": False, "batch_no": batch_no}
        batch = dict(batch_row)
        layout = _layout_map(conn).get(batch.get("layout_no"))
    view = classify_batch(batch, layout)
    if view["lamp"] == LAMP_RED:
        raise TrialLockError(
            f"{step}写口拒绝：{view['lock_reason']}（批次 {batch_no}）",
            code=view["lock_code"] or PV02_TRIAL_ROW_LOCK)
    return {"allowed": True, "known": True, "view": view}


# ----------------------------------------------------------------------
# 甲路：正式开批（事务内门闩 + 主边 + 血缘账册双写）
# ----------------------------------------------------------------------
def _insert_claim(conn: sqlite3.Connection, *, request_id: str | None, track: str,
                   outcome: str, layout_id: int | None, layout_no: str,
                   batch_id: int | None, batch_no: str | None,
                   code: str | None, reason: str | None, actor: str,
                   ts: str) -> int:
    cur = conn.execute(
        "INSERT INTO lamin_open_claim(request_id,track,outcome,layout_id,layout_no,"
        "batch_id,batch_no,code,reason,actor,created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (request_id, track, outcome, layout_id, layout_no, batch_id, batch_no,
         code, reason, actor, ts),
    )
    return int(cur.lastrowid)


def open_formal_batch(*, layout_id: int | None = None,
                      layout_no: str | None = None,
                      payload: dict[str, Any] | None = None,
                      actor: str = "dispatcher",
                      request_id: str | None = None,
                      edge_status: str | None = None) -> dict[str, Any]:
    """对排版卡开正式层压批（甲路唯一正式写口）。

    试排/非正/缺卡 → 同事务回写拒因 + rejected 账册，然后抛 TrialLockError；
    已正式且无 opened 认领 → 插 lamin_batch + opened 认领（双写）；
    已有 opened 认领/正式边 → conflict（409 PV02_DUP_FORMAL_BATCH）。
    """
    payload = payload or {}
    layout_id = layout_id if layout_id is not None else payload.get("layout_id")
    layout_no = layout_no or payload.get("layout_no")
    request_id = request_id or payload.get("request_id")
    batch_no = str(payload.get("batch_no") or "").strip()
    if not batch_no:
        raise TrialLockError("开正式层压缺少批号 batch_no",
                             code=PV02_LAYOUT_MISSING)
    try:
        stack_pcs = float(payload.get("stack_pcs") or 0)
    except (TypeError, ValueError):
        stack_pcs = 0.0
    note = str(payload.get("note") or "")
    status = str(edge_status or payload.get("status") or FORMAL_BATCH_STATUSES[0])
    if status not in FORMAL_BATCH_STATUSES:
        status = FORMAL_BATCH_STATUSES[0]

    with GATE_LOCK:
        conn = connect()
        batch_id = None
        try:
            conn.execute("BEGIN IMMEDIATE")
            ts = now_iso()
            layout = _get_layout(conn, layout_id=layout_id, layout_no=layout_no)
            gate = trial_row_gate(dict(layout) if layout else None,
                                  {"status": status, "batch_no": batch_no})
            resolved_no = layout["layout_no"] if layout else (layout_no or "未知排版")
            resolved_id = int(layout["id"]) if layout else None

            if not gate["allowed"]:
                # —— 甲路拒写：拒因回写排版主边（同事务） ——
                if layout is not None:
                    conn.execute(
                        "UPDATE string_layout SET lock_code=?, lock_reason=?, lock_at=?, "
                        "lock_count=COALESCE(lock_count,0)+1, updated_at=? WHERE id=?",
                        (gate["code"], gate["reason"], ts, ts, layout["id"]),
                    )
                # —— 批血缘边账册：rejected（lamin_batch 零写入） ——
                _insert_claim(
                    conn, request_id=request_id, track=TRACK_FORMAL, outcome="rejected",
                    layout_id=resolved_id, layout_no=resolved_no, batch_id=None,
                    batch_no=batch_no, code=gate["code"], reason=gate["reason"],
                    actor=actor, ts=ts,
                )
                conn.commit()
                try:
                    audit("string_layout", resolved_id or 0, "trial_lock_reject",
                          f"PV02 试排锁拒开正式层压 batch={batch_no}：{gate['reason']}",
                          actor)
                except Exception:  # noqa: BLE001 - 审计不改变拒写结局
                    pass
                raise TrialLockError(gate["reason"], code=gate["code"])

            # —— 已抬正：唯一认领检查（账册 opened） ——
            opened = conn.execute(
                "SELECT * FROM lamin_open_claim WHERE layout_no=? "
                "AND track='formal' AND outcome='opened' ORDER BY id DESC LIMIT 1",
                (resolved_no,)).fetchone()
            existing_formal = conn.execute(
                "SELECT * FROM lamin_batch WHERE layout_no=? AND status IN (?,?,?,?) "
                "ORDER BY id DESC LIMIT 1",
                (resolved_no, *FORMAL_BATCH_STATUSES),
            ).fetchone()
            if opened is not None or existing_formal is not None:
                owner = (opened["batch_no"] if opened is not None
                         else existing_formal["batch_no"])
                reason = (f"排版 {resolved_no} 已有正式层压批 {owner}，"
                          f"开批认领单轨：后到请求 {batch_no} 冲突，只成一路")
                _insert_claim(
                    conn, request_id=request_id, track=TRACK_FORMAL, outcome="conflict",
                    layout_id=resolved_id, layout_no=resolved_no,
                    batch_id=(int(opened["batch_id"]) if opened is not None and opened["batch_id"]
                              else (int(existing_formal["id"]) if existing_formal is not None else None)),
                    batch_no=owner, code=PV02_DUP_FORMAL_BATCH, reason=reason,
                    actor=actor, ts=ts,
                )
                conn.commit()
                try:
                    audit("lamin_open_claim", 0, "dup_formal_conflict",
                          f"排版 {resolved_no} 并发/重复开批冲突：{batch_no} vs {owner}",
                          actor)
                except Exception:  # noqa: BLE001
                    pass
                raise DuplicateFormalBatch(reason)

            # —— 双写：正式层压主边 + opened 血缘账册（同一事务） ——
            cur = conn.execute(
                "INSERT INTO lamin_batch(batch_no,layout_no,stack_pcs,status,note,actor,"
                "created_at,updated_at,track) VALUES (?,?,?,?,?,?,?,?,?)",
                (batch_no, resolved_no, stack_pcs, status, note, actor, ts, ts,
                 TRACK_FORMAL),
            )
            batch_id = int(cur.lastrowid)
            _insert_claim(
                conn, request_id=request_id, track=TRACK_FORMAL, outcome="opened",
                layout_id=resolved_id, layout_no=resolved_no, batch_id=batch_id,
                batch_no=batch_no, code=None,
                reason=f"排版 {resolved_no} 已抬正，正式开批认领（甲路单轨）",
                actor=actor, ts=ts,
            )
            conn.commit()
            row = conn.execute("SELECT * FROM lamin_batch WHERE id=?",
                               (batch_id,)).fetchone()
            result = dict(row) if row else {"id": batch_id, "batch_no": batch_no}
        except sqlite3.IntegrityError as e:
            try:
                conn.rollback()
            except sqlite3.Error:
                pass
            raise DuplicateFormalBatch(
                f"排版 {resolved_no if 'resolved_no' in dir() else layout_no} "
                f"正式开批唯一认领冲突（数据库索引兜底）：{e}") from e
        finally:
            conn.close()

    try:
        audit("lamin_batch", batch_id or 0, "create_formal",
              f"排版 {result.get('layout_no')} 正式开批 {result.get('batch_no')}", actor)
    except Exception:  # noqa: BLE001
        pass
    return result


# ----------------------------------------------------------------------
# 乙路：开批意图旁路双写 + 升正转轨 + 只读归档
# ----------------------------------------------------------------------
def record_intent(*, layout_id: int | None = None, layout_no: str | None = None,
                  payload: dict[str, Any] | None = None,
                  actor: str = "dispatcher",
                  request_id: str | None = None) -> dict[str, Any]:
    """乙路：开批意图沉 ``trial_open_ledger`` + ``shadow_lamin_ticket`` 双写。

    不写 lamin_batch；影子票 track='shadow'，任何正式读轨都不收录。
    """
    payload = payload or {}
    layout_id = layout_id if layout_id is not None else payload.get("layout_id")
    layout_no = layout_no or payload.get("layout_no")
    request_id = request_id or payload.get("request_id")
    wanted_batch = str(payload.get("batch_no") or "").strip() or None
    try:
        stack_pcs = float(payload.get("stack_pcs") or 0)
    except (TypeError, ValueError):
        stack_pcs = 0.0

    with GATE_LOCK:
        conn = connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            ts = now_iso()
            layout = _get_layout(conn, layout_id=layout_id, layout_no=layout_no)
            if layout is None:
                conn.rollback()
                raise TrialLockError(
                    f"乙路意图无法落账：串焊排版卡缺失（id={layout_id} no={layout_no}）",
                    code=PV02_LAYOUT_MISSING)
            resolved_no = layout["layout_no"]
            resolved_id = int(layout["id"])
            stamp = _compact_ts()
            intent_no = f"INT-{resolved_no}-{stamp}-{uuid.uuid4().hex[:6]}"
            ticket_no = f"SHD-{resolved_no}-{uuid.uuid4().hex[:8]}"

            cur = conn.execute(
                "INSERT INTO trial_open_ledger(intent_no,request_id,layout_id,layout_no,"
                "want_batch_no,stack_pcs,payload_json,state,actor,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (intent_no, request_id, resolved_id, resolved_no, wanted_batch, stack_pcs,
                 json.dumps(payload, ensure_ascii=False), "logged", actor, ts, ts),
            )
            ledger_id = int(cur.lastrowid)
            cur_t = conn.execute(
                "INSERT INTO shadow_lamin_ticket(ticket_no,intent_no,ledger_id,layout_no,"
                "batch_no,stack_pcs,track,state,promoted_batch_id,actor,request_id,"
                "created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ticket_no, intent_no, ledger_id, resolved_no, wanted_batch, stack_pcs,
                 TRACK_SHADOW, "shadow", None, actor, request_id, ts, ts),
            )
            ticket_id = int(cur_t.lastrowid)
            _insert_claim(
                conn, request_id=request_id, track=TRACK_SHADOW, outcome="logged",
                layout_id=resolved_id, layout_no=resolved_no, batch_id=None,
                batch_no=wanted_batch, code=None,
                reason=f"乙路开批意图旁路双写：{intent_no} / {ticket_no}（影子票，非正式边）",
                actor=actor, ts=ts,
            )
            conn.commit()
            intent_row = conn.execute("SELECT * FROM trial_open_ledger WHERE id=?",
                                      (ledger_id,)).fetchone()
            ticket_row = conn.execute("SELECT * FROM shadow_lamin_ticket WHERE id=?",
                                      (ticket_id,)).fetchone()
            intent = dict(intent_row)
            ticket = dict(ticket_row)
        finally:
            conn.close()

    try:
        audit("trial_open_ledger", intent.get("id") or 0, "intent_shadow_double_write",
              f"乙路开批意图双写 {intent_no} → 影子票 {ticket_no}（排版 {resolved_no}）",
              actor)
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "intent": intent, "ticket": ticket}


def promote_layout(*, layout_id: int | None = None, layout_no: str | None = None,
                   actor: str = "dispatcher", note: str = "",
                   payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """排版清账抬正：影子票转正式层压集合；试排包快照进只读归档。"""
    payload = payload or {}
    layout_id = layout_id if layout_id is not None else payload.get("layout_id")
    layout_no = layout_no or payload.get("layout_no")
    actor = actor or payload.get("actor") or "dispatcher"

    promoted_batches: list[dict[str, Any]] = []
    archive: dict[str, Any] | None = None
    with GATE_LOCK:
        conn = connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            ts = now_iso()
            layout = _get_layout(conn, layout_id=layout_id, layout_no=layout_no)
            if layout is None:
                conn.rollback()
                raise TrialLockError(
                    f"抬正失败：串焊排版卡缺失（id={layout_id} no={layout_no}）",
                    code=PV02_LAYOUT_MISSING)
            layout_d = dict(layout)
            no = layout_d["layout_no"]
            prior_status = str(layout_d.get("status") or "")

            # 1) 排版主边抬正（拒因历史列保留作审计轨迹，灯态按新状态重算）
            conn.execute(
                "UPDATE string_layout SET status=?, updated_at=? WHERE id=?",
                (FORMAL_BATCH_STATUSES[0], ts, layout_d["id"]),
            )

            # 2) 影子票 → 正式层压主边（单轨认领；已存在正式边则收养/回连）
            tickets = [dict(r) for r in conn.execute(
                "SELECT * FROM shadow_lamin_ticket WHERE layout_no=? AND state='shadow' "
                "ORDER BY id", (no,)).fetchall()]
            for t in tickets:
                opened = conn.execute(
                    "SELECT * FROM lamin_open_claim WHERE layout_no=? "
                    "AND track='formal' AND outcome='opened' ORDER BY id DESC LIMIT 1",
                    (no,)).fetchone()
                formal = conn.execute(
                    "SELECT * FROM lamin_batch WHERE layout_no=? AND status IN (?,?,?,?) "
                    "ORDER BY id DESC LIMIT 1", (no, *FORMAL_BATCH_STATUSES),
                ).fetchone()
                target_no = t.get("batch_no") or f"BATC-SHD-{t['id']}"
                if opened is not None:
                    batch_id = int(opened["batch_id"]) if opened["batch_id"] else None
                    if batch_id is None and formal is not None:
                        batch_id = int(formal["id"])
                elif formal is not None:
                    # 收养既有偷开/存量正式边：补 opened 血缘认领，账实同源
                    batch_id = int(formal["id"])
                    _insert_claim(
                        conn, request_id=t.get("request_id"), track=TRACK_FORMAL,
                        outcome="opened", layout_id=layout_d["id"], layout_no=no,
                        batch_id=batch_id, batch_no=formal["batch_no"], code=None,
                        reason=f"排版抬正，收养既有正式层压边 {formal['batch_no']} 并补血缘认领",
                        actor=actor, ts=ts)
                    target_no = formal["batch_no"]
                    promoted_batches.append(dict(formal))
                else:
                    cur = conn.execute(
                        "INSERT INTO lamin_batch(batch_no,layout_no,stack_pcs,status,note,"
                        "actor,created_at,updated_at,track) VALUES (?,?,?,?,?,?,?,?,?)",
                        (target_no, no, float(t.get("stack_pcs") or 0),
                         FORMAL_BATCH_STATUSES[0],
                         f"乙路影子票 {t['ticket_no']} 升正转正式层压", actor, ts, ts,
                         TRACK_FORMAL),
                    )
                    batch_id = int(cur.lastrowid)
                    _insert_claim(
                        conn, request_id=t.get("request_id") or f"promote-{t['intent_no']}",
                        track=TRACK_FORMAL, outcome="opened", layout_id=layout_d["id"],
                        layout_no=no, batch_id=batch_id, batch_no=target_no, code=None,
                        reason="排版清账抬正，乙路影子票转正式层压（单轨认领）",
                        actor=actor, ts=ts)
                    brow = conn.execute("SELECT * FROM lamin_batch WHERE id=?",
                                        (batch_id,)).fetchone()
                    promoted_batches.append(dict(brow))

                conn.execute(
                    "UPDATE shadow_lamin_ticket SET state='promoted', "
                    "promoted_batch_id=?, updated_at=? WHERE id=?",
                    (batch_id, ts, t["id"]))
                conn.execute(
                    "UPDATE trial_open_ledger SET state='promoted', updated_at=? "
                    "WHERE intent_no=?", (ts, t["intent_no"]))

            # 3) 试排包只读归档快照
            fresh_layout = dict(conn.execute(
                "SELECT * FROM string_layout WHERE id=?", (layout_d["id"],)).fetchone())
            pkg_intents = [dict(r) for r in conn.execute(
                "SELECT * FROM trial_open_ledger WHERE layout_no=? ORDER BY id", (no,))]
            pkg_tickets = [dict(r) for r in conn.execute(
                "SELECT * FROM shadow_lamin_ticket WHERE layout_no=? ORDER BY id", (no,))]
            pkg_batches = [dict(r) for r in conn.execute(
                "SELECT * FROM lamin_batch WHERE layout_no=? ORDER BY id", (no,))]
            package = {
                "layout_no": no,
                "archived_at": ts,
                "prior_status": prior_status,
                "layout": fresh_layout,
                "lock_history": {
                    "lock_code": fresh_layout.get("lock_code"),
                    "lock_reason": fresh_layout.get("lock_reason"),
                    "lock_at": fresh_layout.get("lock_at"),
                    "lock_count": int(fresh_layout.get("lock_count") or 0),
                },
                "intents": pkg_intents,
                "tickets": pkg_tickets,
                "formal_batches": pkg_batches,
                "note": note or "排版清账抬正，试排形态打包归档（只读）",
            }
            archive_no = f"ARCH-{no}-{_compact_ts()}-{uuid.uuid4().hex[:6]}"
            cur_a = conn.execute(
                "INSERT INTO trial_archive(archive_no,layout_no,package_json,reason,actor,"
                "created_at) VALUES (?,?,?,?,?,?)",
                (archive_no, no, json.dumps(package, ensure_ascii=False),
                 f"排版 {no} 清账抬正（{prior_status}→正式），试排包进只读归档",
                 actor, ts),
            )
            archive_id = int(cur_a.lastrowid)
            archive = dict(conn.execute(
                "SELECT * FROM trial_archive WHERE id=?", (archive_id,)).fetchone())
            conn.commit()
            layout_out = fresh_layout
        finally:
            conn.close()

    try:
        audit("string_layout", layout_out.get("id") or 0, "promote_formal",
              f"排版 {no} 清账抬正；转正式批 {len(promoted_batches)} 条；归档 {archive['archive_no'] if archive else ''}",
              actor)
    except Exception:  # noqa: BLE001
        pass
    return {
        "ok": True,
        "layout": layout_out,
        "promoted_batches": promoted_batches,
        "archive": archive,
        "archive_no": archive.get("archive_no") if archive else None,
    }


def list_archive() -> dict[str, Any]:
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM trial_archive ORDER BY id DESC").fetchall()]
    return {"archives": rows, "count": len(rows)}


# ----------------------------------------------------------------------
# 跨表双写联查对账（账实同源）
# ----------------------------------------------------------------------
def reconcile() -> dict[str, Any]:
    """联查试排主边 / 层压主边 / 认领账册 / 意图账册 / 影子票 / 归档。

    返回 ``{ok, findings, counts, generated_at}``；任何不一致都进 findings，
    ``ok`` 仅在零发现时为 True。红盘场景（偷开正式边）必然 ok=False。
    """
    findings: list[dict[str, Any]] = []

    def add(code: str, detail: str, *, severity: str = "red", ref: str = "",
            **extra: Any) -> None:
        findings.append({"code": code, "severity": severity, "ref": ref,
                         "detail": detail, **extra})

    with connect() as conn:
        layouts = [dict(r) for r in conn.execute("SELECT * FROM string_layout").fetchall()]
        batches = [dict(r) for r in conn.execute("SELECT * FROM lamin_batch").fetchall()]
        layout_map = {d["layout_no"]: d for d in layouts}
        claims = _safe_rows(conn, "lamin_open_claim")
        ledger = _safe_rows(conn, "trial_open_ledger")
        tickets = _safe_rows(conn, "shadow_lamin_ticket")
        archives = _safe_rows(conn, "trial_archive")

    # 1) 正式层压边 × 排版形态：试排/非正/缺卡 → 红边（工单核心红）
    for b in batches:
        if str(b.get("status") or "") in FORMAL_BATCH_STATUSES:
            gate = trial_row_gate(layout_map.get(b.get("layout_no")),
                                  {"status": b["status"], "batch_no": b["batch_no"]})
            if not gate["allowed"]:
                add("TRIAL_FORMAL_EDGE",
                    f"正式层压边 {b['batch_no']} 引用排版 {b.get('layout_no')} 的非正形态：{gate['reason']}",
                    ref=b["batch_no"], batch_no=b["batch_no"],
                    layout_no=b.get("layout_no"), lock_code=gate["code"])

    # 2) opened 认领必须回连真实主表行
    batch_by_id = {int(b["id"]): b for b in batches}
    opened_claims = [c for c in claims if c.get("track") == TRACK_FORMAL
                     and c.get("outcome") == "opened"]
    for c in opened_claims:
        bid = c.get("batch_id")
        if bid is None or int(bid) not in batch_by_id:
            add("CLAIM_OPENED_WITHOUT_BATCH",
                f"开批认领 #{c.get('id')}（{c.get('layout_no')}/{c.get('batch_no')}）"
                f"找不到对应 lamin_batch 主边（batch_id={bid}）",
                ref=str(c.get("id")))
        elif c.get("batch_no") and batch_by_id[int(bid)].get("batch_no") != c.get("batch_no"):
            add("CLAIM_BATCH_NO_MISMATCH",
                f"认领 #{c.get('id')} 批号 {c.get('batch_no')} 与主表 "
                f"{batch_by_id[int(bid)].get('batch_no')} 不一致",
                ref=str(c.get("id")))

    # 3) 每条正式层压主边应有 opened 血缘认领（双写账实同源；覆盖偷开脏边）
    claimed_batch_ids = {int(c["batch_id"]) for c in opened_claims
                         if c.get("batch_id") is not None}
    for b in batches:
        if str(b.get("status") or "") in FORMAL_BATCH_STATUSES and int(b["id"]) not in claimed_batch_ids:
            add("FORMAL_BATCH_WITHOUT_CLAIM",
                f"正式层压主边 {b['batch_no']}（排版 {b.get('layout_no')}）"
                f"缺少 lamin_open_claim opened 血缘账册（主边/血缘边未双写）",
                ref=b["batch_no"], batch_no=b["batch_no"],
                layout_no=b.get("layout_no"))

    # 4) 争用 breached：同一排版 opened 认领多于一条
    opened_by_layout: dict[str, int] = {}
    for c in opened_claims:
        opened_by_layout[c["layout_no"]] = opened_by_layout.get(c["layout_no"], 0) + 1
    for no, n in opened_by_layout.items():
        if n > 1:
            add("CONTENTION_BREACH",
                f"排版 {no} 存在 {n} 条 formal/opened 认领，违反单轨",
                ref=no, severity="red")

    # 5) 排版卡拒因计数 ↔ rejected 账册条数
    rejected_by_layout: dict[str, int] = {}
    for c in claims:
        if c.get("outcome") == "rejected":
            rejected_by_layout[c["layout_no"]] = rejected_by_layout.get(c["layout_no"], 0) + 1
    for ly in layouts:
        wc = int(ly.get("lock_count") or 0)
        rc = rejected_by_layout.get(ly["layout_no"], 0)
        if wc != rc:
            add("WRITEBACK_COUNT_MISMATCH",
                f"排版 {ly['layout_no']} 卡面 lock_count={wc} 与 rejected 账册 {rc} 条不一致",
                ref=ly["layout_no"], severity="amber")

    # 6) 乙路账册 ↔ 影子票一一同源
    ledger_by_no = {l["intent_no"]: l for l in ledger}
    ticket_intents: dict[str, list[dict[str, Any]]] = {}
    for t in tickets:
        ticket_intents.setdefault(t["intent_no"], []).append(t)
        if t["intent_no"] not in ledger_by_no:
            add("TICKET_MISSING_LEDGER",
                f"影子票 {t['ticket_no']} 的意图号 {t['intent_no']} 在旁路账册缺失",
                ref=t["ticket_no"])
    for l in ledger:
        if l["intent_no"] not in ticket_intents:
            add("LEDGER_MISSING_TICKET",
                f"意图账册 {l['intent_no']}（排版 {l.get('layout_no')}）缺少影子票双写",
                ref=l["intent_no"])

    # 7) 仍处 shadow 的影子票不得已在正式主表落边（意图不混入正式轨）
    batch_nos = {b["batch_no"] for b in batches}
    for t in tickets:
        if t.get("state") == "shadow" and t.get("batch_no") in batch_nos:
            add("SHADOW_LEAK_INTO_FORMAL",
                f"影子票 {t['ticket_no']}（{t.get('batch_no')}）仍为 shadow 态，"
                f"但其批号已出现在 lamin_batch 正式主边",
                ref=t["ticket_no"])

    # 8) 已升正的意图应有只读归档包
    archive_layouts = {a["layout_no"] for a in archives}
    for l in ledger:
        if l.get("state") == "promoted" and l.get("layout_no") not in archive_layouts:
            add("ARCHIVE_MISSING_FOR_PROMOTED",
                f"意图 {l['intent_no']} 已升正，但排版 {l.get('layout_no')} 缺 trial_archive 归档包",
                ref=l["intent_no"], severity="amber")

    return {
        "ok": len(findings) == 0,
        "findings": findings,
        "counts": {
            "layouts": len(layouts),
            "batches": len(batches),
            "claims": len(claims),
            "opened_claims": len(opened_claims),
            "ledger": len(ledger),
            "tickets": len(tickets),
            "archives": len(archives),
            "findings": len(findings),
        },
        "generated_at": now_iso(),
    }
