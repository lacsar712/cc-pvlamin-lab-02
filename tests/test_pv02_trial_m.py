# -*- coding: utf-8 -*-
"""PV02 红灯源 M · 甲路：试排态整笔拒写正式层压主边与批血缘边，同写零增。

工单验收条款（排版席视角）：
> 排版席对试排片点正式层压：试排徽不亮则层压批席正式分区不增，真空台集合空，
> 固化温区不预挂曲线。处置过关——正式层压不涨、试排拒因写在排版详情、试排未抬、
> 后到与先手并发开批只成一路。

本文件钉死甲路（同步/服务层/HTTP）：
1. TRIAL-ROW-3 试排徽常亮，chain_view 锚点行 badge_lit=True、formal_openable=False；
2. 服务层 open_formal_batch 对试排整笔抛 PV02_TRIAL_ROW_LOCK（含“试排”），
   lamin_batch 正式主边零增，试排状态不被改写；通用 batches 写口同闩；
3. 已存在的偷开正式边（红盘夹具）被读分叉隔离进 locked_batch_set / bench.locked；
4. HTTP POST /api/strings/{id}/open-batch → 400 + code，拒因/计数/时间写回排版卡，
   lamin_open_claim 留一条 rejected（带 request_id、track=formal）；
5. 排版详情卡 /api/strings/card 同形态渲染锁与占用；
6. 对照：已抬正排版的正式开批成功且唯一认领，重复点击被 PV02_DUP_FORMAL_BATCH 挡下。

运行（须先见红）：
    /tmp/pvvenv/bin/pytest tests/test_pv02_trial_m.py -v
"""
from __future__ import annotations

import json

import pytest

from pv02_support import (
    CODE_DUP_FORMAL_BATCH,
    CODE_TRIAL_ROW_LOCK,
    TRIAL_ROW_NO,
    TRIAL_STATUS,
)


def test_m01_trial_row_3_badge_self_check(pv02_lab):
    """锚点自检：TRIAL-ROW-3 试排徽亮、不可正式开批、进度未抬正。"""
    lab = pv02_lab
    from services import trial_lock

    view = trial_lock.chain_view()
    assert isinstance(view, dict)
    index = {r["layout_no"]: r for r in view["layout_index"]}
    assert TRIAL_ROW_NO in index, view["layout_index"]
    anchor = index[TRIAL_ROW_NO]

    assert anchor["status"] == TRIAL_STATUS
    assert anchor["trial"] is True
    assert anchor["badge_lit"] is True
    assert "试排" in str(anchor["badge"])
    assert anchor["formal_openable"] is False
    assert anchor["ok"] is False
    assert "试排" in anchor["reason"]
    assert ("抬正" in anchor["reason"] or "清账" in anchor["reason"])
    assert int(anchor["progress"]["pct"]) < 100
    assert anchor["progress"]["tone"] in {"red", "amber"}


def test_m02_service_open_formal_batch_whole_tx_rejected_zero_growth(pv02_lab):
    """甲路服务层：试排态整笔拒写——抛结构化锁错，正式主边零增，试排未抬。"""
    lab = pv02_lab
    lid = lab.layout_id()
    before = lab.count_batches(TRIAL_ROW_NO)

    from services import trial_lock
    with pytest.raises(ValueError) as exc:
        trial_lock.open_formal_batch(
            layout_id=lid,
            payload={"batch_no": "BATC-M02", "stack_pcs": 3.0},
            actor="dispatcher", request_id="m02-svc",
        )
    err = exc.value
    assert getattr(err, "code", None) == CODE_TRIAL_ROW_LOCK, err
    assert getattr(err, "http_status", 400) == 400
    assert "试排" in str(err)

    # 正式层压主边零增（按排版与按批号双查）
    assert lab.count_batches(TRIAL_ROW_NO) == before
    assert lab.count_batches(batch_no="BATC-M02") == 0
    # 试排主边未被动作改写
    assert lab.layout_row()[ "status"] == TRIAL_STATUS

    # 通用层压写口（旧的直写路径）对试排 × 正式同样必须被门闩挡下
    from services import batches_svc
    with pytest.raises(ValueError) as exc2:
        batches_svc.create_item({
            "batch_no": "BATC-M02-GEN", "layout_no": TRIAL_ROW_NO,
            "stack_pcs": 2.0, "status": "正式", "note": "绕过卡口试写",
        }, "dispatcher")
    assert getattr(exc2.value, "code", None) == CODE_TRIAL_ROW_LOCK
    assert lab.count_batches(batch_no="BATC-M02-GEN") == 0


def test_m03_rogue_formal_edge_quarantined_in_read_fork(pv02_lab):
    """失败测甲现场：正式层压已在而排版仍试排 → 读分叉把脏边钉进红锁集。"""
    lab = pv02_lab
    rogue_id = lab.plant_rogue_formal_batch("BATC-M03-ROGUE")
    assert rogue_id > 0

    from services import trial_lock, batches_svc

    view = trial_lock.chain_view()
    formal_nos = {r["batch_no"] for r in view["formal_read_set"]}
    locked = {r["batch_no"]: r for r in view["locked_batch_set"]}

    assert "BATC-M03-ROGUE" not in formal_nos
    assert "BATC-M03-ROGUE" in locked
    row = locked["BATC-M03-ROGUE"]
    assert row["lamp"] == "red"
    assert row["green"] is False
    assert row["locked"] is True
    assert row["lock_code"] == CODE_TRIAL_ROW_LOCK
    assert "试排" in row["lock_reason"]
    assert row["layout_no"] == TRIAL_ROW_NO

    # 层压批席 bench 三分区同形态
    bench = batches_svc.bench()
    assert all(b["batch_no"] != "BATC-M03-ROGUE" for b in bench["formal"])
    locked_bench = {b["batch_no"]: b for b in bench["locked"]}
    assert "BATC-M03-ROGUE" in locked_bench
    assert locked_bench["BATC-M03-ROGUE"]["lamp"] == "red"
    assert bench["counts"]["locked"] >= 1
    assert bench["counts"]["formal"] == len(bench["formal"])


def test_m04_http_open_batch_400_with_writeback_and_rejected_claim(pv02_lab):
    """HTTP 卡口：400+code+中文拒因；拒因写回排版详情；账册留 rejected 血缘边。"""
    lab = pv02_lab
    lab.login()
    lid = lab.layout_id()

    st, data = lab.open_batch_card(lid, {
        "batch_no": "BATC-M04", "stack_pcs": 3.0, "request_id": "m04-1",
    })
    assert st == 400, (st, data)
    assert data.get("code") == CODE_TRIAL_ROW_LOCK, data
    assert "试排" in str(data.get("error", ""))

    # 拒因写在排版详情（lock_* 回写），试排未抬
    card_row = lab.layout_row()
    assert card_row["status"] == TRIAL_STATUS
    assert card_row["lock_code"] == CODE_TRIAL_ROW_LOCK
    assert int(card_row["lock_count"]) == 1
    assert card_row["lock_reason"] and "试排" in card_row["lock_reason"]
    assert card_row["lock_at"]  # 拒因时间戳

    # 批血缘边账册：一条 rejected，与写回一一对应
    claims = lab.claim_rows()
    rej = [c for c in claims
           if c.get("outcome") == "rejected" and c.get("layout_no") == TRIAL_ROW_NO]
    assert len(rej) == 1, claims
    assert rej[0]["request_id"] == "m04-1"
    assert rej[0]["track"] == "formal"
    assert rej[0]["code"] == CODE_TRIAL_ROW_LOCK
    assert rej[0]["batch_no"] == "BATC-M04"

    # 正式主边零增
    assert lab.count_batches(TRIAL_ROW_NO) == 0
    assert lab.count_batches(batch_no="BATC-M04") == 0


def test_m05_string_card_endpoint_renders_lock_occupancy(pv02_lab):
    """排版详情卡 /api/strings/card：锁态 + 层压占用（红锁批可见、正式集为空）。"""
    lab = pv02_lab
    lab.login()
    lab.plant_rogue_formal_batch("BATC-M05-ROGUE")
    lab.open_batch_card(lab.layout_id(), {
        "batch_no": "BATC-M05-TRY", "request_id": "m05-card",
    })

    st, card = lab.handle("GET", f"/api/strings/card?id={lab.layout_id()}")
    assert st == 200, (st, card)
    assert card["layout"]["layout_no"] == TRIAL_ROW_NO
    assert card["layout"]["status"] == TRIAL_STATUS
    assert card["lock"]["locked"] is True
    assert card["lock"]["code"] == CODE_TRIAL_ROW_LOCK
    assert card["writeback"]["lock_count"] >= 1
    locked_nos = {b["batch_no"] for b in card["batch"]["locked"]}
    assert "BATC-M05-ROGUE" in locked_nos
    assert card["batch"]["formal"] == []
    # 必须可 JSON 序列化（前端直接消费）
    assert json.dumps(card, ensure_ascii=False)


def test_m06_formal_layout_control_chain_single_claim(pv02_lab):
    """对照链：已抬正排版开正式层压成功；同卡顺序再开被唯一认领挡成一路。"""
    lab = pv02_lab
    lab.login()
    lid = lab.make_formal_layout("LAYOUT-M06", "GLAS-M06")

    st, data = lab.open_batch_card(lid, {
        "batch_no": "BATC-M06-OK", "stack_pcs": 4.0, "request_id": "m06-1",
    })
    assert st == 200, (st, data)
    assert data["item"]["batch_no"] == "BATC-M06-OK"
    assert data["item"]["status"] == "正式"
    assert lab.count_batches("LAYOUT-M06") == 1

    opened = [c for c in lab.claim_rows()
              if c.get("outcome") == "opened" and c.get("layout_no") == "LAYOUT-M06"]
    assert len(opened) == 1
    assert opened[0]["batch_id"] is not None
    assert opened[0]["batch_no"] == "BATC-M06-OK"

    # 后到顺序点击：唯一认领 → 冲突，主表仍只有一条
    st2, d2 = lab.open_batch_card(lid, {
        "batch_no": "BATC-M06-DUP", "stack_pcs": 4.1, "request_id": "m06-2",
    })
    assert st2 in (400, 409), (st2, d2)
    assert d2.get("code") == CODE_DUP_FORMAL_BATCH, d2
    assert lab.count_batches("LAYOUT-M06") == 1
    assert lab.count_batches(batch_no="BATC-M06-DUP") == 0
