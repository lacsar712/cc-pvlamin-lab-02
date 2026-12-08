# -*- coding: utf-8 -*-
"""PV02 红灯源 DUAL · 争用失败测：同一试排双开正式层压 + 正式链并发单轨。

工单条款：
> 争用失败测同试排双开正式层压。……后到与先手并发开批只成一路。
> 两路并发双请求脚本。试排主边与层压批血缘边跨表双写联查账实同源。

覆盖四层争用语义（与皮革鞣实验室 LT02 acidtwoway、缫丝实验室 SR 双锅争用同构）：
1. 两个独立登录会话在同一 Barrier 后同时对 TRIAL-ROW-3 点正式层压：
   两路都必须 400 + PV02_TRIAL_ROW_LOCK，lamin_batch 零增，排版卡
   lock_count==2，账册两条 rejected（request_id d01-1/d01-2，track=formal）；
   旧代码下两路各自成单（双开挂红）。
2. 已抬正排版遭遇并发双开：进程 RLock + BEGIN IMMEDIATE + 部分唯一索引
   保证恰好一路 200、另一路 409 PV02_DUP_FORMAL_BATCH；主表与 opened 账册各一，
   真空候池对该排版仅一个绿灯。
3. 顺序重复点击同一正式卡：第二单被唯一认领挡下。
4. observer 只读账号写开批口一律 403；乙路并发意图双写只落影子账册、零正式边。

运行（须先见红）：
    /tmp/pvvenv/bin/pytest tests/test_pv02_trial_dual.py -v
"""
from __future__ import annotations

import threading

from pv02_support import (
    CODE_DUP_FORMAL_BATCH,
    CODE_TRIAL_ROW_LOCK,
    OBSERVER_USER,
    TRIAL_ROW_NO,
    TRIAL_STATUS,
)


def _codes(results):
    out = []
    for label, status, data in results:
        if isinstance(data, dict):
            out.append((label, status, data.get("code"), data))
        else:
            out.append((label, status, None, {}))
    return out


def test_d01_same_trial_row_concurrent_double_open_both_rejected(pv02_lab):
    """同试排双开正式层压：双拒、零增、拒因双写回卡、账册两条 rejected。"""
    lab = pv02_lab
    t1 = lab.login_fresh("dispatcher")
    t2 = lab.login_fresh("dispatcher")
    lid = lab.layout_id()
    formal_before = lab.count_batches(TRIAL_ROW_NO)

    results = lab.race_open_batch(lid, [
        {"batch_no": "BATC-D01-1", "stack_pcs": 3.11, "request_id": "d01-1"},
        {"batch_no": "BATC-D01-2", "stack_pcs": 3.12, "request_id": "d01-2"},
    ], tokens=[t1, t2])

    codes = _codes(results)
    assert len(codes) == 2, results
    successes = [c for c in codes if c[1] == 200]
    assert successes == [], f"试排锚点不得有任何一路成单: {codes}"
    for label, status, code, data in codes:
        assert status == 400, (label, status, data)
        assert code == CODE_TRIAL_ROW_LOCK, (label, code, data)
        assert "试排" in str(data.get("error", "")), data

    # 正式层压主边零增（两个并发批号都不得落库）
    assert lab.count_batches(TRIAL_ROW_NO) == formal_before
    assert lab.count_batches(batch_no="BATC-D01-1") == 0
    assert lab.count_batches(batch_no="BATC-D01-2") == 0

    # 试排主边未解，拒因写回计数恰为 2
    row = lab.layout_row()
    assert row["status"] == TRIAL_STATUS
    assert row["lock_code"] == CODE_TRIAL_ROW_LOCK
    assert int(row["lock_count"]) == 2
    assert row["lock_reason"] and "试排" in row["lock_reason"]

    # 批血缘边账册：两条 rejected 与两次写回一一对应（双写对账）
    claims = lab.claim_rows()
    rej = [c for c in claims
           if c.get("outcome") == "rejected" and c.get("layout_no") == TRIAL_ROW_NO]
    assert len(rej) == 2, claims
    assert {c["request_id"] for c in rej} == {"d01-1", "d01-2"}
    assert all(c["track"] == "formal" for c in rej)
    assert {c["batch_no"] for c in rej} == {"BATC-D01-1", "BATC-D01-2"}


def test_d02_formal_layout_concurrent_double_open_exactly_one_order(pv02_lab):
    """升正排版并发双抢：原子认领 → 恰好一路成单，另一路 409 冲突，账实各一。"""
    lab = pv02_lab
    lid = lab.make_formal_layout("LAYOUT-D02", "GLAS-D02")
    t1 = lab.login_fresh("dispatcher")
    t2 = lab.login_fresh("dispatcher")

    results = lab.race_open_batch(lid, [
        {"batch_no": "BATC-D02-R1", "stack_pcs": 3.05, "request_id": "d02-1"},
        {"batch_no": "BATC-D02-R2", "stack_pcs": 3.06, "request_id": "d02-2"},
    ], tokens=[t1, t2])

    codes = _codes(results)
    ok = [c for c in codes if c[1] == 200]
    blocked = [c for c in codes if c[1] in (400, 409)]
    assert len(ok) == 1, f"必须恰好一路成单: {codes}"
    assert len(blocked) == 1, f"后到一路必须冲突: {codes}"
    assert blocked[0][2] == CODE_DUP_FORMAL_BATCH, blocked
    assert sorted(status for _l, status, _d in results) == [200, 409], results

    # 层压主表仅一条正式批（胜出批号二选一）
    rows = lab.batch_rows("LAYOUT-D02")
    assert len(rows) == 1, rows
    assert rows[0]["batch_no"] in {"BATC-D02-R1", "BATC-D02-R2"}
    assert rows[0]["status"] == "正式"

    # 血缘账册 opened 仅一条且 batch_id 能回连主表（跨表双写账实同源）
    opened = [c for c in lab.claim_rows()
              if c.get("outcome") == "opened" and c.get("layout_no") == "LAYOUT-D02"]
    assert len(opened) == 1, lab.claim_rows()
    assert opened[0]["batch_id"] is not None
    linked = lab.batch_rows("LAYOUT-D02")
    assert int(opened[0]["batch_id"]) == int(linked[0]["id"])

    # 真空候池对该排版也只有一个绿灯（争用红不得污染下游读轨）
    from services import vacuums_svc
    green = [c for c in vacuums_svc.candidate_pool()["candidates"]
             if c["layout_no"] == "LAYOUT-D02"]
    assert len(green) == 1, green


def test_d03_sequential_repeat_open_on_formal_at_most_one(pv02_lab):
    """顺序重复点击同一正式排版开批钮：第二单被唯一认领挡下。"""
    lab = pv02_lab
    lab.login("dispatcher")
    lid = lab.make_formal_layout("LAYOUT-D03", "GLAS-D03")

    st1, d1 = lab.open_batch_card(lid, {
        "batch_no": "BATC-D03-1", "stack_pcs": 3.1, "request_id": "d03-1",
    })
    assert st1 == 200, (st1, d1)
    st2, d2 = lab.open_batch_card(lid, {
        "batch_no": "BATC-D03-2", "stack_pcs": 3.2, "request_id": "d03-2",
    })
    assert st2 in (400, 409), (st2, d2)
    assert d2.get("code") == CODE_DUP_FORMAL_BATCH, d2
    assert lab.count_batches("LAYOUT-D03") == 1
    opened = [c for c in lab.claim_rows()
              if c.get("outcome") == "opened" and c.get("layout_no") == "LAYOUT-D03"]
    assert len(opened) == 1


def test_d04_observer_readonly_session_cannot_open_formal_batch(pv02_lab):
    """只读账号 observer 对开批口与意图口一律 403（权限闸独立于试排锁）。"""
    lab = pv02_lab
    obs = lab.login_fresh(OBSERVER_USER, "pvlamin")
    lid = lab.layout_id()

    st, data = lab.open_batch_card(lid, {
        "batch_no": "BATC-D04-OBS", "request_id": "d04",
    }, token=obs)
    assert st == 403, (st, data)
    assert lab.count_batches(TRIAL_ROW_NO) == 0

    st, data = lab.post_intent({
        "layout_id": lid, "batch_no": "BATC-D04-SHD", "request_id": "d04-i",
    }, token=obs)
    assert st == 403, (st, data)
    assert len(lab.ledger_rows()) == 0
    assert len(lab.shadow_rows()) == 0


def test_d05_concurrent_intents_double_write_shadow_only(pv02_lab):
    """乙路并发双请求：两条意图各双写账册/影子票，但正式层压主边始终零增。"""
    lab = pv02_lab
    t1 = lab.login_fresh("dispatcher")
    t2 = lab.login_fresh("dispatcher")
    lid = lab.layout_id()

    results = lab.race_intent([
        {"layout_id": lid, "batch_no": "BATC-D05-S1", "request_id": "d05-1"},
        {"layout_id": lid, "batch_no": "BATC-D05-S2", "request_id": "d05-2"},
    ], tokens=[t1, t2])

    codes = _codes(results)
    assert all(st == 200 for _l, st, _c, _d in codes), results
    assert lab.count_batches(TRIAL_ROW_NO) == 0
    assert lab.count_batches(batch_no="BATC-D05-S1") == 0
    assert lab.count_batches(batch_no="BATC-D05-S2") == 0

    ledger = lab.ledger_rows()
    shadows = lab.shadow_rows()
    assert len(ledger) == 2 and len(shadows) == 2
    assert {r["request_id"] for r in ledger} == {"d05-1", "d05-2"}
    assert {r["request_id"] for r in shadows} == {"d05-1", "d05-2"}
    # 每张影子票与账册 intent_no 一一同源
    led_by_req = {r["request_id"]: r for r in ledger}
    for t in shadows:
        assert t["intent_no"] == led_by_req[t["request_id"]]["intent_no"]
        assert t["track"] == "shadow"
