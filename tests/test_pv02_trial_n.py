# -*- coding: utf-8 -*-
"""PV02 红灯源 N · 乙路 + 失败测乙：真空队列对账不得把试排层压刷成假绿。

工单条款：
> 乙路开批意图沉旁路账册双写两轨影子层压票，正式层压批席零改；排版升正后
> 真空改读正式层压集合，试排包进只读归档。禁止试排意图混入正式读轨。
> 失败测乙：真空队列对账把试排层压刷成可抽真空假绿。假绿分属排版候补坞、
> 层压主屏、真空台；只改排版状态条不救真空队列假绿与争用红。禁止单点救齐三红。

本文件钉死：
- 真空候池 lamp 契约：红锁 rogue / 琥珀练习一律不绿，健康正式链恰好一绿；
- HTTP /api/vacuums/candidates 与服务层同形态；
- 真空段、固化温区通用写口对红锁批纵深防御拒写（服务层 + HTTP code 透传）；
- 层压闸 snapshot 挂 trial/chain/laminating 同一读分叉与 readiness 红项、triage 异常；
- 乙路 intent 双写（trial_open_ledger + shadow_lamin_ticket），零 lamin_batch，
  不进正式读轨/真空候选/固化预挂；
- promote 升正后影子票转正式批，真空改读绿灯、固化可预挂，试排包入只读归档；
- trial_lock.reconcile 跨表双写联查账实同源；
- rules 真谓词 + 规则包键 + all_rule_entries=8（基线 NameError 必须消除）。
"""
from __future__ import annotations

import json

import pytest

from pv02_support import (
    CODE_TRIAL_ROW_LOCK,
    CODE_LAYOUT_MISSING,
    TRIAL_ROW_NO,
    TRIAL_STATUS,
)


def _setup_three_tracks(lab):
    """布置三读轨：试排锚点名下偷开正式红边 + 试排练习琥珀边 + 健康正式对照链。"""
    rogue_id = lab.plant_rogue_formal_batch("BATC-N01-ROGUE")
    practice_id = lab.plant_practice_batch("BATC-N01-PRAC")
    ok_layout_id = lab.make_formal_layout("LAYOUT-N01", "GLAS-N01")
    ok_batch_id = lab.make_formal_batch("BATC-N01-OK", "LAYOUT-N01")
    return {
        "rogue_id": rogue_id,
        "practice_id": practice_id,
        "ok_layout_id": ok_layout_id,
        "ok_batch_id": ok_batch_id,
    }


def test_n01_vacuum_candidate_pool_never_greens_trial_rows(pv02_lab):
    """失败测乙（真空台）：试排偷开正式批不得刷成可抽真空假绿。"""
    lab = pv02_lab
    _setup_three_tracks(lab)

    from services import vacuums_svc
    pool = vacuums_svc.candidate_pool()
    candidates = pool["candidates"]
    blocked = pool["blocked"]

    assert candidates, "健康正式链应至少有一个可抽真空绿灯候选"
    for c in candidates:
        assert c["lamp"] == "green", c
        assert c["green"] is True
        assert c["track"] == "formal"
        assert c["lock_code"] is None
        assert c["layout_no"] != TRIAL_ROW_NO

    green_nos = {c["batch_no"] for c in candidates}
    assert "BATC-N01-OK" in green_nos
    assert "BATC-N01-ROGUE" not in green_nos
    assert "BATC-N01-PRAC" not in green_nos

    blocked_by_no = {b["batch_no"]: b for b in blocked}
    rogue = blocked_by_no["BATC-N01-ROGUE"]
    assert rogue["lamp"] == "red"
    assert rogue["green"] is False
    assert rogue["locked"] is True
    assert rogue["lock_code"] == CODE_TRIAL_ROW_LOCK
    assert "试排" in (rogue.get("lock_reason") or rogue.get("lamp_text") or "")

    practice = blocked_by_no["BATC-N01-PRAC"]
    assert practice["lamp"] != "green"
    assert practice["green"] is False
    assert practice["track"] == "trial"

    # 计数自洽：绿灯恰好健康对照一条
    assert pool["counts"]["green"] == len(candidates) == 1
    assert pool["counts"]["blocked"] >= 2
    assert pool["counts"]["red"] >= 1


def test_n02_http_vacuums_candidates_same_lamp_contract(pv02_lab):
    """HTTP 真空待测栏只信候选口：与服务层同一 lamp 契约。"""
    lab = pv02_lab
    _setup_three_tracks(lab)
    lab.login()

    st, pool = lab.handle("GET", "/api/vacuums/candidates")
    assert st == 200, (st, pool)
    assert isinstance(pool, dict)
    assert all(c["lamp"] == "green" for c in pool["candidates"])
    assert {c["batch_no"] for c in pool["candidates"]} == {"BATC-N01-OK"}
    blocked_nos = {b["batch_no"] for b in pool["blocked"]}
    assert {"BATC-N01-ROGUE", "BATC-N01-PRAC"}.issubset(blocked_nos)

    # 真空待测栏对锚点试排形态给出空集合语义（锚点名下无任何绿灯）
    anchor_green = [c for c in pool["candidates"] if c["layout_no"] == TRIAL_ROW_NO]
    assert anchor_green == []


def test_n03_vacuum_and_cure_generic_writes_reject_rogue(pv02_lab):
    """纵深防御：真空段/固化温区写口引用红锁批一律拒（服务层 + HTTP 带 code）。"""
    lab = pv02_lab
    lab.plant_rogue_formal_batch("BATC-N03-ROGUE")

    from services import vacuums_svc, cures_svc
    with pytest.raises(ValueError) as exc_v:
        vacuums_svc.create_item({
            "vac_no": "VAC-N03", "batch_no": "BATC-N03-ROGUE",
            "mbar": 12.0, "status": "待开", "note": "给试排偷开批挂真空",
        }, "dispatcher")
    assert getattr(exc_v.value, "code", None) == CODE_TRIAL_ROW_LOCK

    with pytest.raises(ValueError) as exc_c:
        cures_svc.create_item({
            "zone_no": "ZONE-N03", "batch_no": "BATC-N03-ROGUE",
            "hold_c": 152.0, "status": "升温中", "note": "给试排偷开批预挂曲线",
        }, "dispatcher")
    assert getattr(exc_c.value, "code", None) == CODE_TRIAL_ROW_LOCK

    lab.login()
    st, data = lab.handle("POST", "/api/vacuums", {
        "vac_no": "VAC-N03-H", "batch_no": "BATC-N03-ROGUE",
        "mbar": 12.0, "status": "待开",
    })
    assert st == 400, (st, data)
    assert data.get("code") == CODE_TRIAL_ROW_LOCK, data

    st, data = lab.handle("POST", "/api/cures", {
        "zone_no": "ZONE-N03-H", "batch_no": "BATC-N03-ROGUE",
        "hold_c": 152.0, "status": "升温中",
    })
    assert st == 400, (st, data)
    assert data.get("code") == CODE_TRIAL_ROW_LOCK, data

    assert lab.count_vacuums("BATC-N03-ROGUE") == 0


def test_n04_gate_snapshot_forks_three_surfaces_and_readiness_red(pv02_lab):
    """层压闸 snapshot 挂同一 chain 读分叉；readiness 试排锁项红；triage 出异常。"""
    lab = pv02_lab
    lab.plant_rogue_formal_batch("BATC-N04-ROGUE")

    from services import lamin_gate
    snap = lamin_gate.snapshot(TRIAL_ROW_NO)
    assert "trial" in snap
    assert "chain" in snap
    assert "laminating" in snap

    # 串焊排版列表视角：layout_index 逐卡灯态
    index = {r["layout_no"]: r for r in snap["laminating"]["layout_index"]}
    anchor = index[TRIAL_ROW_NO]
    assert anchor["badge_lit"] is True
    assert anchor["formal_openable"] is False
    assert anchor["ok"] is False
    assert "BATC-N04-ROGUE" in anchor["locked_batches"]

    # 层压主屏视角：formal_read_set 不含红边，locked 集含红边
    formal_nos = {r["batch_no"] for r in snap["chain"]["formal_read_set"]}
    assert "BATC-N04-ROGUE" not in formal_nos
    locked_nos = {r["batch_no"] for r in snap["chain"]["locked_batch_set"]}
    assert "BATC-N04-ROGUE" in locked_nos

    # 就绪灯：试排锁检查项在红盘下 ok=False（不得把偷开边涂成就绪）
    checks = {c["title"]: c for c in snap["readiness"]["checks"]}
    assert "trial_row_lock" in checks
    assert checks["trial_row_lock"]["ok"] is False
    assert "TRIAL-ROW-3" in checks["trial_row_lock"].get("detail", "")

    # 闸看板 triage 必须冒出 TRIAL-ROW-3 试排锁异常（而不是只在前端状态条）
    triage = lamin_gate.triage()
    blob = json.dumps(triage["items"], ensure_ascii=False)
    assert "TRIAL-ROW-3" in blob and "试排" in blob
    board = lamin_gate.board()
    assert board["title"]
    assert "triage" in board and "items" in board["triage"]


def test_n05_path_b_intent_double_writes_shadow_ticket_zero_formal(pv02_lab):
    """乙路：意图沉旁路账册 + 双写影子票；正式批席零改、任何正式读轨不可见。"""
    lab = pv02_lab
    lab.login()
    lid = lab.layout_id()
    before_batches = lab.count_batches(TRIAL_ROW_NO)

    st, data = lab.post_intent({
        "layout_id": lid,
        "batch_no": "BATC-SHD-N05",
        "stack_pcs": 3.0,
        "request_id": "n05-intent-1",
        "note": "排版席对试排片沉开批意图（乙路两轨影子层压票）",
    })
    assert st == 200, (st, data)
    intent = data["intent"]
    ticket = data["ticket"]
    assert intent["intent_no"]
    assert ticket["ticket_no"]
    assert intent["intent_no"] == ticket["intent_no"]

    # 旁路账册双写联查：一账一票，键值同源
    ledger = lab.ledger_rows()
    shadows = lab.shadow_rows()
    assert len(ledger) == 1, ledger
    assert len(shadows) == 1, shadows
    assert ledger[0]["intent_no"] == shadows[0]["intent_no"]
    assert shadows[0]["track"] == "shadow"
    assert shadows[0]["state"] == "shadow"
    assert shadows[0]["batch_no"] == "BATC-SHD-N05"
    assert ledger[0]["state"] == "logged"

    # 正式层压主边零增（意图绝不开 lamin_batch）
    assert lab.count_batches(TRIAL_ROW_NO) == before_batches
    assert lab.count_batches(batch_no="BATC-SHD-N05") == 0

    # 禁止试排意图混入正式读轨：chain / 真空候选 / 固化预挂三处皆无
    from services import trial_lock, vacuums_svc, cures_svc
    view = trial_lock.chain_view()
    assert "BATC-SHD-N05" not in {r["batch_no"] for r in view["formal_read_set"]}
    assert "BATC-SHD-N05" not in {c["batch_no"] for c in vacuums_svc.candidate_pool()["candidates"]}
    curve = cures_svc.curve_view()
    assert "BATC-SHD-N05" not in {r["batch_no"] for r in curve["prebound"]}

    # 影子票只出现在 shadow 读轨
    assert "BATC-SHD-N05" in {t["batch_no"] for t in view["shadow_tickets"]}

    st, lineage = lab.handle("GET", "/api/trial/lineage")
    assert st == 200, (st, lineage)
    assert lineage["counts"]["shadow_tickets"] >= 1


def test_n06_promote_materializes_formal_read_and_readonly_archive(pv02_lab):
    """排版升正：影子票转正式层压集合 → 真空改读绿灯、固化可挂；试排包只读归档。"""
    lab = pv02_lab
    lab.login()
    lid = lab.layout_id()

    st, data = lab.post_intent({
        "layout_id": lid,
        "batch_no": "BATC-PROMO-N06",
        "stack_pcs": 4.0,
        "request_id": "n06-intent",
    })
    assert st == 200, (st, data)

    st, promoted = lab.promote({"layout_id": lid, "actor": "dispatcher"})
    assert st == 200, (st, promoted)

    # 排版已清账抬正
    assert lab.layout_row()[ "status"] == "正式"
    # 影子票转成真实正式层压主边，恰一条
    formal_batches = lab.batch_rows(TRIAL_ROW_NO)
    assert len(formal_batches) == 1, formal_batches
    assert formal_batches[0]["batch_no"] == "BATC-PROMO-N06"
    assert formal_batches[0]["status"] == "正式"
    shadows = lab.shadow_rows()
    assert len(shadows) == 1 and shadows[0]["state"] == "promoted"
    claims = [c for c in lab.claim_rows() if c["outcome"] == "opened"
              and c["layout_no"] == TRIAL_ROW_NO]
    assert len(claims) == 1 and claims[0]["batch_no"] == "BATC-PROMO-N06"

    # 真空台改读正式层压集合：该批 now 绿灯
    from services import vacuums_svc, cures_svc
    pool = vacuums_svc.candidate_pool()
    green = {c["batch_no"]: c for c in pool["candidates"]}
    assert "BATC-PROMO-N06" in green
    assert green["BATC-PROMO-N06"]["lamp"] == "green"
    assert green["BATC-PROMO-N06"]["green"] is True

    # 固化温区允许预挂曲线（升正前不预挂的反面收口）
    curve = cures_svc.curve_view()
    bindable = {r["batch_no"]: r for r in curve["prebound"]}
    assert "BATC-PROMO-N06" in bindable
    assert bindable["BATC-PROMO-N06"]["bindable"] is True

    # 试排包进只读归档（账册快照含意图/影子票/排版主边）
    archives = lab.archive_rows()
    assert len(archives) == 1, archives
    pkg = json.loads(archives[0]["package_json"])
    assert pkg["layout_no"] == TRIAL_ROW_NO
    assert any(t.get("batch_no") == "BATC-PROMO-N06" for t in pkg["tickets"])
    assert pkg["layout"]["status"] == "正式"

    st, al = lab.handle("GET", "/api/trial/archive")
    assert st == 200, (st, al)
    assert any(a["layout_no"] == TRIAL_ROW_NO for a in al["archives"])


def test_n07_reconcile_cross_table_accounts_match_and_catches_rogue(pv02_lab):
    """跨表双写联查：健康双轨账实同源 ok=True；植入偷开脏边后对账必须报红。"""
    lab = pv02_lab
    from services import trial_lock

    # 健康甲路对照链（经加闩写口，主边 + opened 血缘账册同写）
    lab.make_formal_layout("LAYOUT-REC", "GLAS-REC")
    lab.make_formal_batch("BATC-REC-1", "LAYOUT-REC")
    # 健康乙路：意图 → 升正归档
    lab.login()
    st, _ = lab.post_intent({"layout_no": TRIAL_ROW_NO,
                             "batch_no": "BATC-REC-SHD", "request_id": "n07-i"})
    assert st == 200
    st, _ = lab.promote({"layout_no": TRIAL_ROW_NO})
    assert st == 200

    rep = trial_lock.reconcile()
    assert rep["ok"] is True, rep.get("findings")
    assert isinstance(rep["findings"], list)
    assert json.dumps(rep, ensure_ascii=False)

    # 植入一条“正式批引用不存在排版卡”的偷开边 → 跨表联查必须抓出
    lab.plant_rogue_formal_batch("BATC-REC-ROGUE", layout_no="LAYOUT-ROGUE-X")
    rep2 = trial_lock.reconcile()
    assert rep2["ok"] is False
    blob = json.dumps(rep2["findings"], ensure_ascii=False)
    assert "BATC-REC-ROGUE" in blob
    assert any(f.get("code") in {CODE_TRIAL_ROW_LOCK, CODE_LAYOUT_MISSING,
                                 "TRIAL_FORMAL_EDGE", "FORMAL_BATCH_WITHOUT_CLAIM"}
               for f in rep2["findings"]), rep2["findings"]

    st, http_rep = lab.handle("GET", "/api/trial/reconcile")
    assert st == 200 and http_rep["ok"] is False


def test_n08_rules_predicate_bundle_and_gate_board_recovers(pv02_lab):
    """策略模块真谓词 + 规则包钉键；基线 rules 的 f-string NameError 必须消除。"""
    lab = pv02_lab
    lab.plant_rogue_formal_batch("BATC-N08-ROGUE")

    from services import rules, lamin_gate
    anchor = lab.layout_row()
    verdict = rules.trial_row_gate(anchor, {"status": "正式", "batch_no": "BATC-N08-ROGUE"})
    assert verdict["allowed"] is False
    assert verdict["code"] == CODE_TRIAL_ROW_LOCK
    assert verdict["locked"] is True
    assert "试排" in verdict["reason"]

    ok = rules.trial_row_gate({"layout_no": "LAYOUT-OK", "status": "正式"},
                               {"status": "正式"})
    assert ok["allowed"] is True
    assert ok["code"] is None

    missing = rules.trial_row_gate(None, {"status": "正式"})
    assert missing["allowed"] is False
    assert missing["code"] == CODE_LAYOUT_MISSING

    not_formal = rules.trial_row_gate({"layout_no": "LAYOUT-X", "status": "试压"},
                                      {"status": "正式"})
    assert not_formal["code"] == "PV02_LAYOUT_NOT_FORMAL"

    bundle = rules.rules_bundle()
    assert "pv02_trial_row_lock" in bundle
    # all_rule_entries 曾因 f-string 中未定义 title 直接 NameError（基线红灯）
    entries = rules.all_rule_entries()
    assert len(entries) == 8
    for e in entries:
        assert e["hint"] and "{" not in e["hint"]  # 占位双花括号必须已插值

    board = lamin_gate.board()
    assert board["title"]
    assert "triage" in board and "items" in board["triage"]
    assert "rules" in board
    assert len(board["rules"]["entries"]) == len(entries) == 8
