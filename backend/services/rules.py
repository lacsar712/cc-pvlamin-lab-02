# -*- coding: utf-8 -*-
"""光伏层压台 · 行业规则册（含 pvlamin-02 试排行锁真门闩谓词）。"""
from __future__ import annotations
from typing import Any

CHAIN = '玻璃到料 → 串焊排版 → 层压批 → 抽真空段 → 固化温区 → EL 检测 → 边框封装 → 出厂层压签'
FORBID = '硫化Tc90/生胎入模/鞣制灰碱/游丝位差/试块标养/F0杀菌/窑火入窑'
PRODUCT = 'cc-pvlamin-lab'

# ---- PV02 试排行锁：串焊排版试排态 → 禁止开正式层压（甲路） ----
PV02_TRIAL_ROW_LOCK = "PV02_TRIAL_ROW_LOCK"        # 排版恰好「试排」
PV02_LAYOUT_NOT_FORMAL = "PV02_LAYOUT_NOT_FORMAL"  # 排版为其它非正状态
PV02_LAYOUT_MISSING = "PV02_LAYOUT_MISSING"        # 正式边引用的排版卡缺失
PV02_DUP_FORMAL_BATCH = "PV02_DUP_FORMAL_BATCH"    # 同一排版正式开批唯一认领冲突

TRIAL_ROW_STATUS = "试排"
FORMAL_LAYOUT_STATUSES = ("正式", "已完成", "已封", "已签发")
FORMAL_BATCH_STATUSES = ("正式", "已完成", "已封", "已签发")
TRIAL_ROW_ANCHOR = "TRIAL-ROW-3"


def trial_row_gate(layout: dict[str, Any] | None,
                   target: dict[str, Any] | None = None) -> dict[str, Any]:
    """串焊排版 → 正式层压 的同一谓词（服务门闩、读分叉、规则册共用）。

    返回 ``{allowed, code, locked, reason}``：
    - 排版卡缺失：PV02_LAYOUT_MISSING（正式边无主，整笔拒）；
    - 排版恰为「试排」：PV02_TRIAL_ROW_LOCK（工单锚点 TRIAL-ROW-3）；
    - 排版为其它非正态（试压/草稿/…）：PV02_LAYOUT_NOT_FORMAL；
    - 已在正式族：放行。
    ``target`` 描述拟写的层压边（预留批号/状态，不改变上游判定）。
    """
    target = target or {}
    if not layout:
        return {
            "allowed": False,
            "code": PV02_LAYOUT_MISSING,
            "locked": True,
            "reason": "串焊排版卡缺失，无法核对试排形态与清账抬正状态，禁止开正式层压",
        }
    no = str(layout.get("layout_no") or "未知排版")
    status = str(layout.get("status") or "")
    if status == TRIAL_ROW_STATUS:
        return {
            "allowed": False,
            "code": PV02_TRIAL_ROW_LOCK,
            "locked": True,
            "reason": (
                f"排版 {no} 仍为「试排」：试排样条尚未清账抬正，禁止开正式层压；"
                f"请先清账核对并将排版抬正为「正式」后再开层压批"
            ),
        }
    if status not in FORMAL_LAYOUT_STATUSES:
        return {
            "allowed": False,
            "code": PV02_LAYOUT_NOT_FORMAL,
            "locked": True,
            "reason": (
                f"排版 {no} 当前态为「{status}」，未清账抬正为「正式」，"
                f"禁止开正式层压"
            ),
        }
    return {
        "allowed": True,
        "code": None,
        "locked": False,
        "reason": f"排版 {no} 已抬正为「{status}」，试排锁解除，可开正式层压",
    }


def pv02_trial_row_lock_rule() -> dict[str, Any]:
    """策略模块对外暴露的 PV02 试排锁规则元数据（policy_bundle/rules_bundle 同键）。"""
    return {
        "key": "pv02_trial_row_lock",
        "title": "试排样条行锁：试排禁开正式层压",
        "anchor_layout_no": TRIAL_ROW_ANCHOR,
        "trial_status": TRIAL_ROW_STATUS,
        "formal_layout_statuses": list(FORMAL_LAYOUT_STATUSES),
        "formal_batch_statuses": list(FORMAL_BATCH_STATUSES),
        "codes": {
            "trial_lock": PV02_TRIAL_ROW_LOCK,
            "layout_not_formal": PV02_LAYOUT_NOT_FORMAL,
            "layout_missing": PV02_LAYOUT_MISSING,
            "dup_formal_batch": PV02_DUP_FORMAL_BATCH,
        },
        "paths": {
            "甲": "POST /api/strings/{id}/open-batch 试排态整笔拒写，主边+血缘账册同写零增",
            "乙": "POST /api/trial/intent 旁路账册+影子票双写；promote 升正后改读正式集并归档",
        },
        "surfaces": ["strings_board", "batches_bench", "vacuum_candidates", "cure_curve", "gate_snapshot"],
    }


def rule_glasses_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """玻璃到料入口规则：状态与邻工序对照。"""
    row = row or {}
    status = str(row.get("status") or '草稿')
    title = '玻璃到料'
    return {
        "step": 1,
        "slug": 'glasses',
        "title": title,
        "table": 'glass_inbound',
        "status": status,
        "default_status": '草稿',
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }

def rule_glasses_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """玻璃到料阻断文案（基线占位，出题时钉死真门闩）。"""
    info = rule_glasses_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("玻璃到料仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("玻璃到料失败档禁止签发类写口")
    return out

def rule_strings_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """串焊排版入口规则：状态与邻工序对照。"""
    row = row or {}
    status = str(row.get("status") or '试排')
    title = '串焊排版'
    return {
        "step": 2,
        "slug": 'strings',
        "title": title,
        "table": 'string_layout',
        "status": status,
        "default_status": '试排',
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }

def rule_strings_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """串焊排版阻断文案：PV02 起钉死试排行锁。"""
    info = rule_strings_entry(row)
    out = []
    gate = trial_row_gate(row or {"layout_no": "串焊排版", "status": info["status"]})
    if gate["locked"] and info["status"] == TRIAL_ROW_STATUS:
        out.append(gate["reason"])
    elif info["status"] in {"草稿", "试硫", "试压", "试灰", "试酸"}:
        out.append("串焊排版仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("串焊排版失败档禁止签发类写口")
    return out

def rule_batches_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """层压批入口规则：状态与邻工序对照。"""
    row = row or {}
    status = str(row.get("status") or '试压')
    title = '层压批'
    return {
        "step": 3,
        "slug": 'batches',
        "title": title,
        "table": 'lamin_batch',
        "status": status,
        "default_status": '试压',
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }

def rule_batches_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """层压批阻断文案（基线占位，出题时钉死真门闩）。"""
    info = rule_batches_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("层压批仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("层压批失败档禁止签发类写口")
    return out

def rule_vacuums_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """抽真空段入口规则：状态与邻工序对照。"""
    row = row or {}
    status = str(row.get("status") or '待开')
    title = '抽真空段'
    return {
        "step": 4,
        "slug": 'vacuums',
        "title": title,
        "table": 'vacuum_segment',
        "status": status,
        "default_status": '待开',
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }

def rule_vacuums_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """抽真空段阻断文案（基线占位，出题时钉死真门闩）。"""
    info = rule_vacuums_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("抽真空段仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("抽真空段失败档禁止签发类写口")
    return out

def rule_cures_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """固化温区入口规则：状态与邻工序对照。"""
    row = row or {}
    status = str(row.get("status") or '升温中')
    title = '固化温区'
    return {
        "step": 5,
        "slug": 'cures',
        "title": title,
        "table": 'cure_zone',
        "status": status,
        "default_status": '升温中',
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }

def rule_cures_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """固化温区阻断文案（基线占位，出题时钉死真门闩）。"""
    info = rule_cures_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("固化温区仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("固化温区失败档禁止签发类写口")
    return out

def rule_els_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """EL检测入口规则：状态与邻工序对照。"""
    row = row or {}
    status = str(row.get("status") or '待测')
    title = 'EL检测'
    return {
        "step": 6,
        "slug": 'els',
        "title": title,
        "table": 'el_inspect',
        "status": status,
        "default_status": '待测',
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }

def rule_els_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """EL检测阻断文案（基线占位，出题时钉死真门闩）。"""
    info = rule_els_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("EL检测仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("EL检测失败档禁止签发类写口")
    return out

def rule_frames_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """边框封装入口规则：状态与邻工序对照。"""
    row = row or {}
    status = str(row.get("status") or '未封')
    title = '边框封装'
    return {
        "step": 7,
        "slug": 'frames',
        "title": title,
        "table": 'frame_pack',
        "status": status,
        "default_status": '未封',
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }

def rule_frames_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """边框封装阻断文案（基线占位，出题时钉死真门闩）。"""
    info = rule_frames_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("边框封装仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("边框封装失败档禁止签发类写口")
    return out

def rule_certs_entry(row: dict[str, Any] | None = None) -> dict[str, Any]:
    """出厂层压签入口规则：状态与邻工序对照。"""
    row = row or {}
    status = str(row.get("status") or '草稿')
    title = '出厂层压签'
    return {
        "step": 8,
        "slug": 'certs',
        "title": title,
        "table": 'lamin_cert',
        "status": status,
        "default_status": '草稿',
        "hint": f"{title}当前态={status}；主链={CHAIN}",
    }

def rule_certs_blockers(row: dict[str, Any] | None = None) -> list[str]:
    """出厂层压签阻断文案（基线占位，出题时钉死真门闩）。"""
    info = rule_certs_entry(row)
    out = []
    if info["status"] in {"草稿", "试硫", "试排", "试压", "试灰", "试酸"}:
        out.append("出厂层压签仍为试/草稿档，下游正式写口应拒")
    if info["status"] in {"失败"}:
        out.append("出厂层压签失败档禁止签发类写口")
    return out

def all_rule_entries() -> list[dict[str, Any]]:
    return [
        rule_glasses_entry(),
        rule_strings_entry(),
        rule_batches_entry(),
        rule_vacuums_entry(),
        rule_cures_entry(),
        rule_els_entry(),
        rule_frames_entry(),
        rule_certs_entry(),
    ]


def rules_bundle() -> dict[str, Any]:
    return {
        "product": PRODUCT,
        "chain": CHAIN,
        "forbid": FORBID,
        "entries": all_rule_entries(),
        "pv02_trial_row_lock": pv02_trial_row_lock_rule(),
    }
