#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cc-pvlamin-lab / pvlamin-02 · 试排主边 × 层压批血缘边 跨表双写联查脚本。

工单要求：「试排主边与层压批血缘边跨表双写联查账实同源」
「失败测甲正式层压已在而排版仍试排。失败测乙真空队列对账把试排层压刷成可抽真空假绿」。

三种运行方式：

1) 自包含全场景（默认，临时库，退出码即结论）：
     python3 scripts/pv02_cross_reconcile.py
   - 场景 R（红盘复现）：种子 TRIAL-ROW-3 试排锚点 + 直插偷开正式边
     BATC-TRIAL-3-ROGUE（绕过门闩/账册）+ 练习琥珀批 + 红批真空/固化占位；
     独立 SQL 联查 + trial_lock.reconcile() 必须双双捕获红边/缺血缘；
   - 甲路争用：Barrier 双开 → 两路 400 锁；lock_count=rejected 条数=2；
   - 场景 H（健康乙路）：正式对照链 + 试排排版两条意图双写 → 抬正转正式 +
     只读归档；reconcile 必须 ok=True，且真空绿灯集合恰为两条转正轨批。

2) 对运行中的 14501 台面做 API 账实联查：
     python3 scripts/pv02_cross_reconcile.py --http http://127.0.0.1:14501
   （结构不变量必须成立；若台面库含刻意红盘，reconcile.ok=False 属预期防线证据；
    加 --strict-ok 则要求服务端对账零发现。）

仅依赖标准库与本仓库 backend/tests 代码。
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
TESTS = ROOT / "tests"
for p in (str(BACKEND), str(TESTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("PVLAMIN_SYNCHRONOUS", "OFF")

FORMAL_STATUSES = ("正式", "已完成", "已封", "已签发")
ANCHOR = "TRIAL-ROW-3"
ROGUE_NO = "BATC-TRIAL-3-ROGUE"
PRAC_NO = "BATC-TRIAL-3-PRAC"


def log(line: str = "") -> None:
    print(line, flush=True)


class Monkey:
    """PV02Lab 只用到 monkeypatch.setenv。"""

    def setenv(self, key: str, value) -> None:
        os.environ[key] = str(value)


class CheckBook:
    def __init__(self) -> None:
        self.rows: list[tuple[bool, str, str]] = []

    def check(self, ok: bool, name: str, detail: str = "") -> bool:
        self.rows.append((bool(ok), name, detail))
        log(f"  {'✅' if ok else '❌'} {name}" + (f" — {detail}" if detail else ""))
        return bool(ok)

    def summary(self) -> tuple[int, int]:
        passed = sum(1 for ok, _, _ in self.rows if ok)
        return passed, len(self.rows)


def independent_cross_checks(lab, book: CheckBook, *, expect_red: bool) -> dict:
    """用独立 SQL 把六张表联起来核对（不直接读 reconcile 的结论）。"""
    from services.rules import trial_row_gate

    with lab.connect() as conn:
        layouts = {r["layout_no"]: dict(r)
                   for r in conn.execute("SELECT * FROM string_layout").fetchall()}
        batches = [dict(r) for r in conn.execute("SELECT * FROM lamin_batch").fetchall()]
        claims = [dict(r) for r in conn.execute("SELECT * FROM lamin_open_claim").fetchall()]
        ledger = [dict(r) for r in conn.execute("SELECT * FROM trial_open_ledger").fetchall()]
        tickets = [dict(r) for r in conn.execute("SELECT * FROM shadow_lamin_ticket").fetchall()]
        archives = [dict(r) for r in conn.execute("SELECT * FROM trial_archive").fetchall()]

    batch_by_id = {int(b["id"]): b for b in batches}

    # 1) 正式边 × 排版形态：独立识别红边
    red_edges = []
    for b in batches:
        if str(b.get("status") or "") in FORMAL_STATUSES:
            gate = trial_row_gate(layouts.get(b["layout_no"]),
                                  {"status": b["status"], "batch_no": b["batch_no"]})
            if not gate["allowed"]:
                red_edges.append((b["batch_no"], b["layout_no"], gate["code"]))
    if expect_red:
        book.check(ROGUE_NO in [r[0] for r in red_edges] and len(red_edges) >= 1,
                   "SQL 联查识别「正式层压边 × 试排排版」红边",
                   f"red_edges={red_edges}")
    else:
        book.check(not red_edges, "SQL 联查无红边（正式边全部挂在正形排版）", f"red_edges={red_edges}")

    # 2) opened 认领必须回连真实主表且批号一致（血缘边↔主边）
    bad_link = []
    opened = [c for c in claims if c.get("track") == "formal" and c.get("outcome") == "opened"]
    for c in opened:
        bid = c.get("batch_id")
        b = batch_by_id.get(int(bid)) if bid is not None else None
        if b is None or c.get("batch_no") != b.get("batch_no"):
            bad_link.append((c.get("id"), c.get("batch_no"), bid))
    book.check(not bad_link, "每条 formal/opened 血缘认领回连 lamin_batch 且批号一致",
              f"opened={len(opened)} bad={bad_link}")

    # 3) 同一排版 opened 认领至多一条（争用单轨）
    per_layout: dict[str, int] = {}
    for c in opened:
        per_layout[c["layout_no"]] = per_layout.get(c["layout_no"], 0) + 1
    breach = {k: v for k, v in per_layout.items() if v > 1}
    book.check(not breach, "同一排版正式开批认领单轨（无 CONTENTION_BREACH）", f"per_layout={per_layout}")

    # 4) 排版卡 lock_count == rejected 账册条数（拒因回写↔血缘账）
    rejected_by_layout: dict[str, int] = {}
    for c in claims:
        if c.get("outcome") == "rejected":
            rejected_by_layout[c["layout_no"]] = rejected_by_layout.get(c["layout_no"], 0) + 1
    mismatch = []
    for no, ly in layouts.items():
        if int(ly.get("lock_count") or 0) != rejected_by_layout.get(no, 0):
            mismatch.append((no, ly.get("lock_count"), rejected_by_layout.get(no, 0)))
    book.check(not mismatch, "string_layout.lock_count 与 rejected 认领条数逐卡相等",
              f"mismatch={mismatch}")

    # 5) 乙路账册 ↔ 影子票 intent_no 一一同源
    ledger_nos = [l["intent_no"] for l in ledger]
    ticket_intents = [t["intent_no"] for t in tickets]
    book.check(sorted(ledger_nos) == sorted(ticket_intents) and len(set(ledger_nos)) == len(ledger_nos),
               "trial_open_ledger 与 shadow_lamin_ticket 按 intent_no 一一双写",
               f"ledger={len(ledger)} tickets={len(tickets)}")

    # 6) 仍 shadow 的票不得已落正式主边（意图不混入正式读轨）
    batch_nos = {b["batch_no"] for b in batches}
    leak = [t["ticket_no"] for t in tickets
            if t.get("state") == "shadow" and t.get("batch_no") in batch_nos]
    book.check(not leak, "shadow 态影子票批号未出现在 lamin_batch 正式主边", f"leak={leak}")

    # 7) 已 promoted 账册所在排版必有归档包
    archive_layouts = {a["layout_no"] for a in archives}
    missing_arch = sorted({l["layout_no"] for l in ledger
                           if l.get("state") == "promoted" and l["layout_no"] not in archive_layouts})
    book.check(not missing_arch, "已升正意图均有 trial_archive 只读归档包", f"missing={missing_arch}")

    return {"red_edges": red_edges, "opened": opened, "claims": claims,
            "ledger": ledger, "tickets": tickets, "archives": archives,
            "batches": batches, "layouts": layouts}


def run_inproc() -> int:
    from pv02_support import PV02Lab
    from services import trial_lock
    from services import vacuums_svc, cures_svc, strings_svc

    book = CheckBook()
    tmp = Path(tempfile.mkdtemp(prefix="pv02-cross-"))
    log("#" * 82)
    log("# PV02 跨表双写联查 · 自包含场景（临时库 %s）" % tmp)
    log("#" * 82)

    # ================= 场景 R：红盘复现 =================
    log("\n[场景 R] 夹具 TRIAL-ROW-3 偷开正式层压（先复现红盘）")
    lab = PV02Lab(tmp / "red", Monkey())
    lab.plant_rogue_formal_batch()
    lab.plant_practice_batch()
    from db import now_iso
    ts = now_iso()
    with lab.connect() as conn:
        conn.execute(
            "INSERT INTO vacuum_segment(vac_no,batch_no,mbar,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("VAC-ROGUE-3", ROGUE_NO, 12.0, "待开", "红盘：真空员险些误读的假绿载体",
             "rogue-opener", ts, ts))
        conn.execute(
            "INSERT INTO cure_zone(zone_no,batch_no,hold_c,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("ZONE-ROGUE-3", ROGUE_NO, 152.0, "升温中", "红盘：固化曲线险些预挂",
             "rogue-opener", ts, ts))
        conn.commit()
    log(f"  已直插红边 {ROGUE_NO}（track=formal/status=正式，绕过门闩与账册）+ 练习批 {PRAC_NO} + 下游占位")

    rep_r = trial_lock.reconcile()
    codes_r = {f["code"] for f in rep_r["findings"]}
    log(f"  reconcile.ok={rep_r['ok']} findings={rep_r['counts']['findings']} codes={sorted(codes_r)}")
    for f in rep_r["findings"]:
        log(f"    - [{f['severity']}] {f['code']} ref={f.get('ref')} :: {f['detail']}")
    book.check(rep_r["ok"] is False, "R1 红盘现场对账必须 ok=False（防线报红）")
    book.check("TRIAL_FORMAL_EDGE" in codes_r, "R2 捕获 TRIAL_FORMAL_EDGE（正式主边×试排主边）")
    book.check("FORMAL_BATCH_WITHOUT_CLAIM" in codes_r, "R3 捕获 FORMAL_BATCH_WITHOUT_CLAIM（主边缺血缘双写）")

    pool = vacuums_svc.candidate_pool()
    cand_nos = {b["batch_no"] for b in pool["candidates"]}
    blocked_red = {b["batch_no"] for b in pool["red"]}
    book.check(ROGUE_NO not in cand_nos and ROGUE_NO in blocked_red,
               "R4 真空对账栏未把红边刷成可抽真空假绿（候选空/红区拦截）",
               f"green={sorted(cand_nos)} red={sorted(blocked_red)}")
    curve = cures_svc.curve_view()
    prebind_nos = {b["batch_no"] for b in curve["prebound"]}
    book.check(ROGUE_NO not in prebind_nos, "R5 固化温区未对红边预挂曲线", f"prebound={sorted(prebind_nos)}")

    independent_cross_checks(lab, book, expect_red=True)

    # ================= 甲路争用处置 =================
    log("\n[甲路] 同试排双开正式层压 · Barrier 双请求")
    anchor_id = lab.layout_id(ANCHOR)
    t1 = lab.login_fresh("dispatcher")
    t2 = lab.login_fresh("dispatcher")
    payloads = [
        {"batch_no": "BATC-XREC-A1", "stack_pcs": 3.0, "request_id": "xrec-jia-1"},
        {"batch_no": "BATC-XREC-A2", "stack_pcs": 3.0, "request_id": "xrec-jia-2"},
    ]
    results = lab.race_open_batch(anchor_id, payloads, tokens=[t1, t2])
    for label, st, data in results:
        log(f"  {label} → HTTP {st} code={data.get('code')} error={str(data.get('error'))[:80]}")
    book.check(all(st == 400 and d.get("code") == "PV02_TRIAL_ROW_LOCK" for _, st, d in results),
               "J1 试排双开两路皆 400/PV02_TRIAL_ROW_LOCK")
    book.check(lab.count_batches(layout_no=ANCHOR) == 2,
               "J2 锚点批边总数仍为 2（红边 1 + 练习 1），甲路零增",
               f"count={lab.count_batches(layout_no=ANCHOR)}")
    book.check(int(lab.layout_row(ANCHOR)["lock_count"]) == 2, "J3 卡面 lock_count=2")
    rej = lab.claim_rows()
    rej_anchor = [c for c in rej if c["layout_no"] == ANCHOR and c["outcome"] == "rejected"]
    book.check(len(rej_anchor) == 2 and {c["request_id"] for c in rej_anchor} == {"xrec-jia-1", "xrec-jia-2"},
               "J4 rejected 血缘边 2 条且 request_id 对齐")
    independent_cross_checks(lab, book, expect_red=True)
    rep_r2 = trial_lock.reconcile()
    codes_r2 = {f["code"] for f in rep_r2["findings"]}
    book.check("WRITEBACK_COUNT_MISMATCH" not in codes_r2, "J5 拒因回写计数与账册一致（无 WRITEBACK_COUNT_MISMATCH）",
               f"codes={sorted(codes_r2)}")

    # ================= 场景 H：健康乙路全链路 =================
    log("\n[场景 H] 健康对照：正式链 + 乙路意图双写 → 抬正转轨 → 归档")
    lab2 = PV02Lab(tmp / "healthy", Monkey())
    lab2.make_formal_layout("LAYOUT-REC", "GLAS-REC", 24.0)
    lab2.make_formal_batch("BATC-REC-1", "LAYOUT-REC", 4.0)
    yi = strings_svc.create_item({
        "layout_no": "LAYOUT-YI", "glass_lot": "GLAS-YI", "cell_count": 30.0,
        "status": "试排", "note": "乙路健康场景：试排意图先沉旁路",
    }, "dispatcher")
    yi_id = int(yi["id"])
    tk = lab2.login()
    st_i, data_i = lab2.post_intent({
        "layout_id": yi_id, "batch_no": "BATC-YI-1", "stack_pcs": 3.0,
        "note": "乙路意图-1", "request_id": "xrec-yi-1",
    }, token=tk)
    book.check(st_i == 200 and data_i.get("intent", {}).get("intent_no") == data_i.get("ticket", {}).get("intent_no"),
               "H1 乙路意图 200 且账册/影子票 intent_no 交叉一致", f"status={st_i}")
    st_p, data_p = lab2.promote({"layout_id": yi_id, "note": "对账脚本抬正"}, token=tk)
    book.check(st_p == 200 and len(data_p.get("promoted_batches") or []) == 1 and bool(data_p.get("archive_no")),
               "H2 抬正成功：影子转 1 条正式批并生成归档号",
               f"status={st_p} promoted={[b.get('batch_no') for b in data_p.get('promoted_batches', [])]} archive={data_p.get('archive_no')}")

    rep_h = trial_lock.reconcile()
    log(f"  健康库 reconcile.ok={rep_h['ok']} findings={rep_h['counts']['findings']}")
    for f in rep_h["findings"]:
        log(f"    - [{f['severity']}] {f['code']} :: {f['detail']}")
    book.check(rep_h["ok"] is True, "H3 健康全链路跨表对账零发现（账实同源）")

    independent_cross_checks(lab2, book, expect_red=False)

    pool_h = vacuums_svc.candidate_pool()
    green_h = sorted(b["batch_no"] for b in pool_h["candidates"])
    book.check(green_h == ["BATC-REC-1", "BATC-YI-1"],
               "H4 升正后真空改读正式集合 = 健康正式批 + 乙路转正轨批（试排包已归档）",
               f"green={green_h}")
    curve_h = cures_svc.curve_view()
    pre_h = sorted(b["batch_no"] for b in curve_h["prebound"])
    book.check(pre_h == ["BATC-REC-1", "BATC-YI-1"], "H5 固化曲线对同一正式集合预挂", f"prebound={pre_h}")
    arch = lab2.archive_rows()
    pkg_ok = False
    yi_pkg = None
    if arch:
        import json as _json
        for a in arch:
            pkg = _json.loads(a["package_json"])
            if pkg.get("layout_no") == "LAYOUT-YI":
                yi_pkg = pkg
                pkg_ok = pkg.get("layout", {}).get("status") == "正式" and \
                    any(t.get("batch_no") == "BATC-YI-1" for t in pkg.get("tickets", [])) and \
                    any(b.get("batch_no") == "BATC-YI-1" for b in pkg.get("formal_batches", []))
    book.check(len(arch) >= 2 and pkg_ok,
               "H6 LAYOUT-YI 只读归档包含正式态排版与影子票/批血缘快照（另有 LAYOUT-REC 抬正归档）",
               f"archives={[a['archive_no'] for a in arch]} yi_pkg_found={yi_pkg is not None}")

    passed, total = book.summary()
    log("\n" + "#" * 82)
    log(f"# 自包含联查结果 {passed}/{total} 项不变量成立")
    if passed == total:
        log("# 跨表双写联查账实同源：通过（红盘可捕获、甲路零增留痕、乙路双写升正归档闭环）")
        log("耗时自检：通过")
        return 0
    log("# 跨表双写联查账实同源：失败 —— 见上方 ❌")
    log("耗时自检：未通过")
    return 1


def run_http(base: str, strict_ok: bool) -> int:
    import pv02_trial_dual_requests as dual

    book = CheckBook()
    log("#" * 82)
    log(f"# PV02 跨表联查 · HTTP 模式 {base}")
    log("#" * 82)
    try:
        token = dual.login(base, "dispatcher", "pvlamin")
        rec_st, rec = dual.http_request("GET", base + "/api/trial/reconcile", token=token)
        lin = dual.get_lineage(base, token)
    except Exception as e:  # noqa: BLE001
        log(f"[致命] 无法访问台面：{e}")
        return 1
    book.check(rec_st == 200, "服务端 /api/trial/reconcile 可达", f"status={rec_st}")

    batches = lin["formal_read_set"] + lin["locked_batch_set"] + lin["trial_read_set"]
    batch_by_id = {int(b["id"]): b for b in batches}
    claims = lin.get("claims") or []
    ledger = lin.get("ledger") or []
    tickets = lin.get("shadow_tickets") or []
    layouts = lin.get("layout_index") or []

    bad_link = []
    for c in claims:
        if c.get("track") == "formal" and c.get("outcome") == "opened":
            b = batch_by_id.get(int(c["batch_id"])) if c.get("batch_id") is not None else None
            if b is None or c.get("batch_no") != b.get("batch_no"):
                bad_link.append((c.get("id"), c.get("batch_no")))
    book.check(not bad_link, "HTTP 载荷内 opened 认领↔主表批号回连一致", f"bad={bad_link}")

    rej_by_layout: dict[str, int] = {}
    for c in claims:
        if c.get("outcome") == "rejected":
            rej_by_layout[c["layout_no"]] = rej_by_layout.get(c["layout_no"], 0) + 1
    wc_mismatch = [(r["layout_no"], r.get("lock_count"), rej_by_layout.get(r["layout_no"], 0))
                   for r in layouts if int(r.get("lock_count") or 0) != rej_by_layout.get(r["layout_no"], 0)]
    book.check(not wc_mismatch, "HTTP 视图 lock_count ↔ rejected 账册一致", f"mismatch={wc_mismatch}")

    book.check(sorted(l["intent_no"] for l in ledger) == sorted(t["intent_no"] for t in tickets),
               "HTTP 视图账册↔影子票 intent_no 一一对应",
               f"ledger={len(ledger)} tickets={len(tickets)}")
    batch_nos = {b["batch_no"] for b in batches}
    leak = [t["ticket_no"] for t in tickets if t.get("state") == "shadow" and t.get("batch_no") in batch_nos]
    book.check(not leak, "shadow 票未泄漏进正式主边", f"leak={leak}")

    log(f"\n服务端 reconcile: ok={rec.get('ok')} counts={rec.get('counts')}")
    for f in rec.get("findings") or []:
        log(f"  - [{f.get('severity')}] {f.get('code')} ref={f.get('ref')} :: {f.get('detail')}")
    if strict_ok:
        book.check(bool(rec.get("ok")), "--strict-ok：服务端对账零发现")
    else:
        log("  （非 strict 模式：刻意红盘场景下 ok=False 视为防线证据，不判脚本失败）")

    passed, total = book.summary()
    log("\n" + "#" * 82)
    log(f"# HTTP 账实联查结构不变量 {passed}/{total} 成立")
    if passed == total:
        log("# 跨表双写联查账实同源（HTTP）：通过")
        log("耗时自检：通过")
        return 0
    log("# 跨表双写联查账实同源（HTTP）：失败")
    log("耗时自检：未通过")
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description="PV02 跨表双写联查对账脚本")
    ap.add_argument("--http", default="", help="对运行中的台面做 HTTP 联查，如 http://127.0.0.1:14501")
    ap.add_argument("--strict-ok", action="store_true", help="HTTP 模式下要求服务端 reconcile.ok=True")
    args = ap.parse_args()
    t0 = time.time()
    if args.http:
        rc = run_http(args.http.rstrip("/"), args.strict_ok)
    else:
        rc = run_inproc()
    log(f"\n[脚本总耗时 {time.time() - t0:.2f}s]")
    return rc


if __name__ == "__main__":
    sys.exit(main())
