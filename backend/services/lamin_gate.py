# -*- coding: utf-8 -*-
"""联读门闩 · 光伏层压台（PV02：试排行锁三面同锁读模型接入）。"""
from __future__ import annotations
from typing import Any

from db import connect


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "glasses": conn.execute("SELECT * FROM glass_inbound ORDER BY id DESC LIMIT 8").fetchall(),
        "strings": conn.execute("SELECT * FROM string_layout ORDER BY id DESC LIMIT 8").fetchall(),
        "batches": conn.execute("SELECT * FROM lamin_batch ORDER BY id DESC LIMIT 8").fetchall(),
        "vacuums": conn.execute("SELECT * FROM vacuum_segment ORDER BY id DESC LIMIT 8").fetchall(),
        "cures": conn.execute("SELECT * FROM cure_zone ORDER BY id DESC LIMIT 8").fetchall(),
        "els": conn.execute("SELECT * FROM el_inspect ORDER BY id DESC LIMIT 8").fetchall(),
        "frames": conn.execute("SELECT * FROM frame_pack ORDER BY id DESC LIMIT 8").fetchall(),
        "certs": conn.execute("SELECT * FROM lamin_cert ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })

    # PV02 试排锁：三面同锁的同一读模型（排版列表/层压主屏/真空台/固化/详情卡/对账）
    from services import trial_lock
    trial_view = trial_lock.chain_view(ref)
    red = trial_view["counts"]["red"]
    anchor = next((r for r in trial_view["layout_index"]
                   if r["layout_no"] == trial_lock.TRIAL_ROW_ANCHOR), None)
    anchor_status = anchor["status"] if anchor else "缺失"
    checks.append({
        "title": "trial_row_lock",
        "ok": red == 0,
        "detail": (
            f"试排锁防线：锚点 {trial_lock.TRIAL_ROW_ANCHOR} 当前态={anchor_status}；"
            f"红锁正式边 {red} 条"
            + ("（存在正式层压引用试排排版，已隔离不得进真空/固化正式轨）" if red else "（无偷开正式边）")
        ),
    })

    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "trial": trial_view,
        "chain": trial_view,
        "laminating": {
            "layout_index": trial_view["layout_index"],
            "formal_read_set": trial_view["formal_read_set"],
            "locked_batch_set": trial_view["locked_batch_set"],
            "trial_read_set": trial_view["trial_read_set"],
            "shadow_tickets": trial_view["shadow_tickets"],
            "counts": trial_view["counts"],
        },
        "readiness": {
            "summary_zh": (
                f"联读齐套概览：八表在册；PV02 试排锁锚点 {trial_lock.TRIAL_ROW_ANCHOR}="
                f"{anchor_status}，绿灯正式批 {trial_view['counts']['green']}，"
                f"红锁边 {red}，影子票 {trial_view['counts']['shadow_tickets']}"
            ),
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"] and c["title"] != "trial_row_lock":
            items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})

    # PV02：把试排锁红盘/锚点形态直接顶到闸看板（不只靠前端状态条）
    tv = snap["trial"]
    for row in tv["locked_batch_set"]:
        items.append({
            "kind": "试排锁",
            "level": "red",
            "ref": row.get("layout_no"),
            "code": row.get("lock_code"),
            "text": (f"正式层压批 {row.get('batch_no')} 已在主屏，但排版 "
                     f"{row.get('layout_no')} 仍为试排/非正形态：{row.get('lock_reason')}"),
        })
    for ly in tv["layout_index"]:
        if ly.get("trial"):
            items.append({
                "kind": "试排锚点",
                "level": "amber",
                "ref": ly["layout_no"],
                "code": "PV02_TRIAL_ROW_LOCK",
                "text": (f"串焊排版 {ly['layout_no']} 仍为「试排」，试排徽亮："
                         f"正式层压开批已锁，拒因计数 {ly.get('lock_count', 0)}；"
                         f"需清账抬正后方可开正式层压"),
            })

    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试硫", "试排", "试压", "试灰", "试酸", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    snap = snapshot()
    return {
        "title": '光伏层压台',
        "triage": t,
        "chain": '玻璃到料 → 串焊排版 → 层压批 → 抽真空段 → 固化温区 → EL 检测 → 边框封装 → 出厂层压签',
        "rules": rules_bundle(),
        "trial": snap["trial"],
        "chain_view": snap["chain"],
    }
