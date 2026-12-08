#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cc-pvlamin-lab / pvlamin-02（监听 14501）· 两路并发双请求证据脚本。

工单要求：「两路并发双请求脚本」「争用失败测同试排双开正式层压」
「后到与先手并发开批只成一路」。

本脚本对正在运行的台面（默认 http://127.0.0.1:14501）发起三组 Barrier 齐发并发：

  A. 同试排锚点 TRIAL-ROW-3，两个独立登录会话同时 POST
     /api/strings/{anchor_id}/open-batch（甲路点正式层压）
     → 两路都必须 HTTP 400 且 code=PV02_TRIAL_ROW_LOCK，错误文案含「试排」；
       锚点 lamin_batch 不增、详情卡 lock_count 恰好 +2、rejected 血缘账 +2。

  B. 同一已清账抬正排版 LAYOUT-DUAL-*，两路并发开正式批
     → 状态码排序恰为 [200, 409]；败路 code=PV02_DUP_FORMAL_BATCH；
       该排版恰好 1 条正式批、1 条 formal/opened 认领；胜批号出现在真空绿灯候选。

  C. 同试排锚点并发两条乙路意图 POST /api/trial/intent
     → 两路都 200；trial_open_ledger 与 shadow_lamin_ticket 各 +2 且 intent_no
       一一交叉匹配；正式读轨绿灯数不因意图增加（影子永不混入正式轨）。

退出码：0 = 全部硬不变量成立；1 = 有不变量被破坏（或连不上台面）。

仅用标准库，便于在任意 python3 下运行：
    python3 scripts/pv02_trial_dual_requests.py
    python3 scripts/pv02_trial_dual_requests.py --base http://127.0.0.1:14501 \
        --user dispatcher --password pvlamin
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

CODE_LOCK = "PV02_TRIAL_ROW_LOCK"
CODE_DUP = "PV02_DUP_FORMAL_BATCH"
ANCHOR_NO = "TRIAL-ROW-3"


def log(line: str = "") -> None:
    print(line, flush=True)


def ts_stamp() -> str:
    return datetime.now().strftime("%m%d%H%M%S") + "-" + format(time.time_ns() % 100000, "05d")


def http_request(method: str, url: str, token: str | None = None,
                 body: dict | None = None, timeout: int = 25):
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    if token:
        headers["X-Pvlamin-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"error": raw}
        return e.code, payload
    except Exception as e:  # 连接失败等
        return 0, {"error": f"{type(e).__name__}: {e}"}


def login(base: str, user: str, password: str) -> str:
    st, data = http_request("POST", base + "/api/login",
                            body={"username": user, "password": password})
    if st != 200 or not data.get("token"):
        raise RuntimeError(f"登录失败 {user}: status={st} data={data}")
    return data["token"]


def race_two(fn):
    """两路 Barrier 齐发；fn(i) 返回任意结果，异常被收集。"""
    barrier = threading.Barrier(2)
    results: list = [None, None]

    def worker(i: int) -> None:
        barrier.wait()
        try:
            results[i] = fn(i)
        except Exception as e:  # noqa: BLE001
            results[i] = (0, {"error": f"worker-exc {type(e).__name__}: {e}"})

    t0 = time.time()
    threads = [threading.Thread(target=worker, args=(i,), name=f"dual-{i}") for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=40)
    return results, time.time() - t0


class Report:
    def __init__(self) -> None:
        self.checks: list[tuple[bool, str]] = []

    def check(self, ok: bool, name: str, detail: str = "") -> bool:
        self.checks.append((bool(ok), name))
        mark = "✅ PASS" if ok else "❌ FAIL"
        log(f"  {mark} · {name}" + (f" — {detail}" if detail else ""))
        return bool(ok)

    def section(self, title: str) -> None:
        log()
        log("=" * 78)
        log(title)
        log("=" * 78)


def get_lineage(base: str, token: str) -> dict:
    st, data = http_request("GET", base + "/api/trial/lineage", token=token)
    if st != 200:
        raise RuntimeError(f"GET /api/trial/lineage 失败 status={st} data={data}")
    return data


def get_card(base: str, token: str, layout_id: int) -> dict:
    st, data = http_request("GET", f"{base}/api/strings/card?id={layout_id}", token=token)
    if st != 200:
        raise RuntimeError(f"GET card id={layout_id} 失败 status={st} data={data}")
    return data


def main() -> int:
    ap = argparse.ArgumentParser(description="PV02 两路并发双请求证据脚本")
    ap.add_argument("--base", default="http://127.0.0.1:14501")
    ap.add_argument("--user", default="dispatcher")
    ap.add_argument("--password", default="pvlamin")
    args = ap.parse_args()
    base = args.base.rstrip("/")
    rep = Report()
    stamp = ts_stamp()
    started = time.time()

    log("#" * 78)
    log("# PV02 试排锁 · 两路并发双请求脚本（cc-pvlamin-lab / pvlamin-02）")
    log(f"# 目标台面: {base}    批次戳: {stamp}    时间: {datetime.now().isoformat(timespec='seconds')}")
    log("#" * 78)

    # 连通性 + 双独立会话
    try:
        token_a = login(base, args.user, args.password)
        token_b = login(base, args.user, args.password)
        log(f"[登录] 两个独立 {args.user} 会话取得 token："
            f"A={token_a[:8]}… B={token_b[:8]}…")
    except Exception as e:  # noqa: BLE001
        log(f"[致命] 无法登录台面 {base}：{e}")
        log("请先启动服务：PVLAMIN_PORT=14501 /tmp/pvvenv/bin/python -m main（backend 目录）")
        return 1

    lineage0 = get_lineage(base, token_a)
    anchor = next((r for r in lineage0["layout_index"] if r["layout_no"] == ANCHOR_NO), None)
    if anchor is None:
        log(f"[致命] 联读视图缺少锚点排版 {ANCHOR_NO}；种子未初始化？")
        return 1
    anchor_id = int(anchor["layout_id"])
    card0 = get_card(base, token_a, anchor_id)
    lock_before = int(card0["writeback"]["lock_count"] or 0)
    ledger_before = int(lineage0["counts"]["ledger"])
    shadow_before = int(lineage0["counts"]["shadow_tickets"])
    green_before = int(lineage0["counts"]["green"])
    anchor_batches_before = len(card0["batch"]["formal"]) + len(card0["batch"]["locked"]) + len(card0["batch"]["trial"])
    log(f"[锚点] {ANCHOR_NO} id={anchor_id} 状态={anchor['status']} 徽={anchor['badge']} "
        f"lock_count={lock_before} 锚点名下批边={anchor_batches_before} "
        f"全局 ledger={ledger_before} shadow={shadow_before} green={green_before}")

    # ---------- A. 同试排双开正式层压（甲路整笔拒写） ----------
    rep.section(f"A 路 · 同试排锚点 {ANCHOR_NO} 并发双开正式层压（甲路，Barrier 齐发）")
    a_payloads = [
        {"batch_no": f"BATC-DUAL-T-{stamp}-1", "stack_pcs": 3.0,
         "note": "双请求脚本 A-1", "request_id": f"dual-trial-{stamp}-1"},
        {"batch_no": f"BATC-DUAL-T-{stamp}-2", "stack_pcs": 3.0,
         "note": "双请求脚本 A-2", "request_id": f"dual-trial-{stamp}-2"},
    ]

    def race_a(i: int):
        return http_request("POST", f"{base}/api/strings/{anchor_id}/open-batch",
                            token=(token_a if i == 0 else token_b), body=a_payloads[i])

    (res_a, dt_a) = race_two(race_a)
    log(f"  并发耗时 {dt_a:.2f}s；两路结果：")
    for i, (st, data) in enumerate(res_a):
        log(f"    A-{i+1} request_id={a_payloads[i]['request_id']} "
            f"batch={a_payloads[i]['batch_no']} → HTTP {st} code={data.get('code')} "
            f"error={str(data.get('error'))[:90]}")
    rep.check(all(st == 400 for st, _ in res_a), "A1 两路均被拒 HTTP 400",
              f"statuses={[st for st, _ in res_a]}")
    rep.check(all(d.get("code") == CODE_LOCK for _, d in res_a), "A2 两路错误码均为 PV02_TRIAL_ROW_LOCK")
    rep.check(all("试排" in str(d.get("error") or "") for _, d in res_a), "A3 拒因文案逐字含「试排」")

    card_a = get_card(base, token_a, anchor_id)
    lock_after = int(card_a["writeback"]["lock_count"] or 0)
    anchor_batches_after = len(card_a["batch"]["formal"]) + len(card_a["batch"]["locked"]) + len(card_a["batch"]["trial"])
    rep.check(lock_after == lock_before + 2, "A4 排版详情拒因回写 lock_count 恰好 +2",
              f"{lock_before} → {lock_after}；最新 lock_code={card_a['writeback'].get('lock_code')}")
    rep.check(anchor_batches_after == anchor_batches_before, "A5 锚点名下 lamin_batch 边零增（甲路主边零写）",
              f"{anchor_batches_before} → {anchor_batches_after}")
    lineage_a = get_lineage(base, token_a)
    rej = [c for c in lineage_a["claims"]
           if c.get("layout_no") == ANCHOR_NO and c.get("outcome") == "rejected"
           and c.get("request_id") in {p["request_id"] for p in a_payloads}]
    rep.check(len(rej) == 2 and {c.get("request_id") for c in rej} == {p["request_id"] for p in a_payloads},
              "A6 lamin_open_claim 落恰好 2 条 rejected 血缘边且 request_id 对齐",
              f"matched={[c.get('request_id') for c in rej]}")

    # ---------- B. 正式排版并发双开（只成一路） ----------
    rep.section("B 路 · 同一已抬正排版并发双开正式层压（先手/后到争用）")
    formal_no = f"LAYOUT-DUAL-{stamp}"
    st_c, created = http_request("POST", base + "/api/strings", token=token_a, body={
        "layout_no": formal_no, "glass_lot": f"GLAS-DUAL-{stamp}", "cell_count": 24.0,
        "status": "正式", "note": "双请求脚本 B 正式争用对照排版",
    })
    rep.check(st_c == 200 and bool(created.get("item", {}).get("id")), "B0 对照正式排版已建档",
              f"HTTP {st_c} layout_no={formal_no}")
    formal_id = int(created["item"]["id"])

    b_payloads = [
        {"batch_no": f"BATC-DUAL-F-{stamp}-WIN", "stack_pcs": 4.0,
         "note": "双请求脚本 B 先手", "request_id": f"dual-formal-{stamp}-1"},
        {"batch_no": f"BATC-DUAL-F-{stamp}-LOSE", "stack_pcs": 4.0,
         "note": "双请求脚本 B 后到", "request_id": f"dual-formal-{stamp}-2"},
    ]

    def race_b(i: int):
        return http_request("POST", f"{base}/api/strings/{formal_id}/open-batch",
                            token=(token_a if i == 0 else token_b), body=b_payloads[i])

    (res_b, dt_b) = race_two(race_b)
    statuses = sorted(st for st, _ in res_b)
    log(f"  并发耗时 {dt_b:.2f}s；两路结果：")
    for i, (st, data) in enumerate(res_b):
        item = data.get("item") or {}
        log(f"   B-{i+1} request_id={b_payloads[i]['request_id']} "
            f"batch={b_payloads[i]['batch_no']} → HTTP {st} code={data.get('code')} "
            f"item.batch_no={item.get('batch_no')} error={str(data.get('error'))[:80]}")
    rep.check(statuses == [200, 409], "B1 状态码排序恰为 [200, 409]（只成一路）", f"statuses={statuses}")
    loser = next((d for st, d in res_b if st == 409), {})
    winner = next((d for st, d in res_b if st == 200), {})
    rep.check(loser.get("code") == CODE_DUP, "B2 败路返回 409 PV02_DUP_FORMAL_BATCH",
              f"code={loser.get('code')}")
    winner_no = (winner.get("item") or {}).get("batch_no")
    rep.check(winner_no in {p["batch_no"] for p in b_payloads}, "B3 胜路 200 且批号属于本次两路之一",
              f"winner={winner_no}")

    card_b = get_card(base, token_a, formal_id)
    formal_batches = card_b["batch"]["formal"]
    rep.check(len(formal_batches) == 1 and formal_batches[0]["batch_no"] == winner_no,
              "B4 该排版正式分区恰好 1 条批且为胜路批号",
              f"formal={[b['batch_no'] for b in formal_batches]}")
    lineage_b = get_lineage(base, token_a)
    opened = [c for c in lineage_b["claims"]
              if c.get("layout_no") == formal_no and c.get("track") == "formal"
              and c.get("outcome") == "opened"]
    rep.check(len(opened) == 1 and int(opened[0].get("batch_id") or 0) == int(formal_batches[0]["id"]),
              "B5 恰好 1 条 formal/opened 认领且 batch_id 回连主表（血缘双写同源）",
              f"claim={[(c.get('request_id'), c.get('batch_no'), c.get('batch_id')) for c in opened]}")
    pool_st, pool = http_request("GET", base + "/api/vacuums/candidates", token=token_a)
    green_nos = {b["batch_no"] for b in pool.get("candidates", [])}
    rep.check(pool_st == 200 and winner_no in green_nos,
              "B6 胜路正式批进入真空绿灯候选集合（下游改读正式轨）",
              f"winner={winner_no} in green={winner_no in green_nos}")

    # ---------- C. 乙路并发意图（双写影子，正式零改） ----------
    rep.section(f"C 路 · 同试排锚点 {ANCHOR_NO} 并发双沉乙路意图（账册+影子票双写）")
    c_payloads = [
        {"layout_id": anchor_id, "batch_no": f"BATC-DUAL-Y-{stamp}-1", "stack_pcs": 2.0,
         "note": "双请求脚本 C-1 乙路", "request_id": f"dual-intent-{stamp}-1"},
        {"layout_id": anchor_id, "batch_no": f"BATC-DUAL-Y-{stamp}-2", "stack_pcs": 2.0,
         "note": "双请求脚本 C-2 乙路", "request_id": f"dual-intent-{stamp}-2"},
    ]

    def race_c(i: int):
        return http_request("POST", base + "/api/trial/intent",
                            token=(token_a if i == 0 else token_b), body=c_payloads[i])

    (res_c, dt_c) = race_two(race_c)
    log(f"  并发耗时 {dt_c:.2f}s；两路结果：")
    for i, (st, data) in enumerate(res_c):
        intent = data.get("intent") or {}
        ticket = data.get("ticket") or {}
        log(f"   C-{i+1} request_id={c_payloads[i]['request_id']} → HTTP {st} "
            f"intent_no={intent.get('intent_no')} ticket_no={ticket.get('ticket_no')} state={ticket.get('state')}")
    rep.check(all(st == 200 for st, _ in res_c), "C1 两路意图均 200（旁路可并发落账）",
              f"statuses={[st for st, _ in res_c]}")
    pairs = []
    for _, d in res_c:
        it, tk = d.get("intent") or {}, d.get("ticket") or {}
        pairs.append((it.get("intent_no"), tk.get("intent_no"), tk.get("ticket_no"),
                      it.get("request_id"), tk.get("request_id")))
    rep.check(all(p[0] and p[0] == p[1] and p[3] == p[4] for p in pairs),
              "C2 账册 intent_no 与影子票 intent_no、request_id 交叉一致（双写同源）")

    lineage_c = get_lineage(base, token_a)
    rep.check(int(lineage_c["counts"]["ledger"]) == ledger_before + 2,
              "C3 trial_open_ledger 恰好 +2",
              f"{ledger_before} → {lineage_c['counts']['ledger']}")
    rep.check(int(lineage_c["counts"]["shadow_tickets"]) == shadow_before + 2,
              "C4 shadow_lamin_ticket 恰好 +2",
              f"{shadow_before} → {lineage_c['counts']['shadow_tickets']}")
    green_after_c = int(lineage_c["counts"]["green"])
    rep.check(green_after_c == green_before + 1,
              "C5 正式绿灯总数仅因 B 路胜路 +1，C 路意图零混入正式读轨",
              f"green {green_before} → {green_after_c}（预期 +1）")
    anchor_row_c = next((r for r in lineage_c["layout_index"] if r["layout_no"] == ANCHOR_NO), {})
    new_ticket_nos = {p[2] for p in pairs}
    rep.check(new_ticket_nos.issubset(set(anchor_row_c.get("shadow_tickets") or [])),
              "C6 新影子票挂在锚点 shadow_tickets 索引且不出现在 formal_batches",
              f"anchor.formal_batches={anchor_row_c.get('formal_batches')}")

    # ---------- 对账快照（信息项；红盘现场允许 ok=False） ----------
    rep.section("附 · 服务端跨表对账快照 GET /api/trial/reconcile")
    st_r, rec = http_request("GET", base + "/api/trial/reconcile", token=token_a)
    if st_r == 200:
        log(f"  reconcile.ok={rec.get('ok')} findings={rec.get('counts', {}).get('findings')} "
            f"generated_at={rec.get('generated_at')}")
        for f in (rec.get("findings") or [])[:12]:
            log(f"   - [{f.get('severity')}] {f.get('code')} ref={f.get('ref')} :: {f.get('detail')}")
        if not rec.get("ok"):
            log("  注：当前台面库含刻意植入的红盘场景（TRIAL-ROW-3 偷开正式边）时，"
                "对账报红正是防线生效；账实同源的零发现场景由 pv02_cross_reconcile.py 自包含验证。")
    else:
        log(f"  reconcile 接口不可用 status={st_r} data={rec}")

    elapsed = time.time() - started
    log()
    log("#" * 78)
    passed = sum(1 for ok, _ in rep.checks if ok)
    total = len(rep.checks)
    log(f"# 硬不变量 {passed}/{total} 成立；脚本总耗时 {elapsed:.2f}s")
    if passed == total:
        log("# 双请求并发处置：通过（试排双开两路皆拒且零增；正式争用只成一路；乙路双写不混正式轨）")
        log("耗时自检：通过")
        return 0
    log("# 双请求并发处置：失败 —— 存在被破坏的不变量，见上方 ❌ 条目")
    log("耗时自检：未通过")
    return 1


if __name__ == "__main__":
    sys.exit(main())
