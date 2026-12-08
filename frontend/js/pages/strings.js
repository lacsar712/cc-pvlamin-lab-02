/* 光伏层压台 · 串焊排版（PV02 试排锁指挥席） */
(function () {
  const api = "/api/strings";
  const title = "串焊排版";
  const $ = (id) => document.getElementById(id);

  let board = null;
  let currentCardId = null;

  function genNo(prefix) {
    return prefix + "-" + Date.now().toString(36).toUpperCase() +
      "-" + Math.random().toString(36).slice(2, 6).toUpperCase();
  }
  function canWrite() { return PV.canWrite(); }

  // ---------------- PV02 总览板 ----------------
  function renderBoard() {
    if (!board) return;
    const c = board.counts;
    let html = '<div class="pv02-banner ' + (c.anchor_locked ? "err" : "ok") + '">' +
      PV.esc(board.summary_zh) + "</div>";
    html += PV.statTiles(c, [
      { key: "layouts", label: "排版卡", cls: "t-accent" },
      { key: "green", label: "绿灯正式批", cls: "t-green" },
      { key: "red", label: "红锁检疫边", cls: "t-red" },
      { key: "amber", label: "琥珀练习边", cls: "t-amber" },
      { key: "shadow_tickets", label: "乙路影子票", cls: "t-shadow" },
      { key: "rejected_claims", label: "甲路拒单账", cls: "t-red" },
      { key: "archives", label: "只读归档", cls: "t-accent" }
    ]);
    html += '<div class="flow-note"><b>统一灯契约：</b>' +
      Object.keys(board.lamp_contract).map((k) =>
        '<span class="lamp-chip lamp-' + (k === "shadow" ? "shadow" : k) + '">' +
        PV.esc(board.lamp_contract[k]) + "</span>").join(" ") + "</div>";
    $("pv-board").innerHTML = html;
    renderLayoutTable();
  }

  function occDetail(r) {
    const parts = [];
    if (r.formal_batches.length) parts.push("正式 " + r.formal_batches.map(PV.esc).join(", "));
    if (r.locked_batches.length) parts.push("红锁 " + r.locked_batches.map(PV.esc).join(", "));
    if (r.trial_batches.length) parts.push("练习 " + r.trial_batches.map(PV.esc).join(", "));
    if (r.shadow_tickets.length) parts.push("影子 " + r.shadow_tickets.map(PV.esc).join(", "));
    return parts.length ? '<div class="mc-meta" style="margin-top:4px">' + parts.join("<br>") + "</div>" : "";
  }

  function renderLayoutTable() {
    if (!board) return;
    const ro = !canWrite();
    const actBtn = (act, id, label, cls) =>
      '<button type="button" class="btn-sm ' + (cls || "") + '" data-act="' + act +
      '" data-id="' + id + '"' + (ro ? " disabled" : "") + ">" + PV.esc(label) + "</button>";

    let html = '<div class="table-wrap"><table class="pv-table"><thead><tr>' +
      "<th>排版卡</th><th>试排徽 / 状态</th><th>清账进度</th><th>正式开批</th>" +
      "<th>拒因回写</th><th>层压占用 正式/红锁/练习/影子</th><th>处置</th>" +
      "</tr></thead><tbody>";
    for (const r of board.layout_index) {
      const badgeCls = r.trial ? "badge-trial" : (r.formal_openable ? "badge-formal" : "badge-other");
      const pfCls = "pf-" + (r.progress.tone === "green" ? "green" : r.progress.tone === "red" ? "red" : "amber");
      const occ =
        '<span class="lamp-chip lamp-green">' + r.formal_batches.length + "</span> " +
        '<span class="lamp-chip lamp-red">' + r.locked_batches.length + "</span> " +
        '<span class="lamp-chip lamp-amber">' + r.trial_batches.length + "</span> " +
        '<span class="lamp-chip lamp-shadow">' + r.shadow_tickets.length + "</span>";
      const lockCell = r.lock_count > 0
        ? PV.codeChip(r.lock_code || r.code) +
          '<div class="mc-meta">拒开 ' + r.lock_count + " 次" + (r.lock_at ? " · " + PV.esc(r.lock_at) : "") + "</div>"
        : '<span class="muted">' + PV.esc(r.code || "—") + "</span>";
      const openCell = r.formal_openable
        ? '<span class="lamp-chip lamp-green">可开正式</span>'
        : '<span class="lamp-chip lamp-red">' + PV.esc(r.code) + "</span>";
      const rowCls = r.trial ? "row-red" : (r.formal_openable ? "row-green" : "row-amber");
      html += "<tr class=\"" + rowCls + "\">" +
        "<td><b>" + PV.esc(r.layout_no) + "</b>" +
        '<div class="mc-meta">' + PV.esc(r.glass_lot) + " · " + PV.esc(r.cell_count) + " 片</div>" +
        '<div class="mc-meta">' + PV.esc(r.note || "") + "</div></td>" +
        '<td><span class="' + badgeCls + '">' + PV.lampDot(r.badge_tone) + PV.esc(r.badge) + "</span>" +
        '<div class="mc-meta">状态=' + PV.esc(r.status) + "</div></td>" +
        '<td><div class="progress-track"><div class="progress-fill ' + pfCls +
          '" style="width:' + r.progress.pct + '%"></div></div>' +
        '<div class="mc-meta">' + PV.esc(r.progress.label) + "</div></td>" +
        "<td>" + openCell + "</td>" +
        "<td>" + lockCell + "</td>" +
        "<td>" + occ + occDetail(r) + "</td>" +
        '<td><div class="btn-row">' +
          actBtn("card", r.layout_id, "详情/处置", "btn-ghost") +
          actBtn("jia", r.layout_id, "点正式层压", "btn-danger") +
          actBtn("yi", r.layout_id, "沉意图", "btn-shadow") +
          actBtn("promote", r.layout_id, "清账抬正", "btn-green") +
        "</div></td></tr>";
    }
    html += "</tbody></table></div>";
    $("layout-board").innerHTML = html;
  }

  async function loadBoard() {
    board = await PV.get("/api/trial/board");
    renderBoard();
    return board;
  }

  // ---------------- 排版详情卡 ----------------
  function batchZone(title, list, cls, empty) {
    let body;
    if (!list || !list.length) body = '<p class="muted" style="font-size:12px">' + PV.esc(empty || "无") + "</p>";
    else body = list.map((b) =>
      '<div class="mini-card">' +
        '<div class="mc-title">' + PV.lampDot(b.lamp) + PV.esc(b.batch_no) +
        " " + PV.codeChip(b.lock_code) + "</div>" +
        '<div class="mc-meta">状态 ' + PV.esc(b.status) + " · 排版态 " + PV.esc(b.layout_status || "") +
        " · track=" + PV.esc(b.track) + "</div>" +
        (b.lock_reason ? '<div class="mc-meta" style="color:var(--red)">' + PV.esc(b.lock_reason) + "</div>" : "") +
        (b.note ? '<div class="mc-meta">' + PV.esc(b.note) + "</div>" : "") +
      "</div>").join("");
    return '<div class="zone-col ' + cls + '"><h3>' + title + "（" + (list ? list.length : 0) + "）</h3>" + body + "</div>";
  }

  function renderCard(card) {
    const ly = card.layout || card.string || {};
    const badge = card.badge || { badge: ly.status, lit: false, tone: "amber" };
    const prog = (card.coach && card.coach.progress) || { pct: 0, tone: "amber", label: "" };
    const lock = card.lock || { locked: false, allowed: true, code: "", reason: "" };
    const wb = card.writeback || {};
    const ro = !canWrite();
    const dis = ro ? " disabled" : "";
    const pfCls = "pf-" + (prog.tone === "green" ? "green" : prog.tone === "red" ? "red" : "amber");
    const badgeCls = badge.lit && badge.tone === "red" ? "badge-trial"
      : (lock.allowed ? "badge-formal" : "badge-other");

    let archivesHtml = '<p class="muted" style="font-size:12px">暂无归档包（清账抬正后生成只读快照）。</p>';
    if (card.archive && card.archive.length) {
      archivesHtml = card.archive.map((a) =>
        '<details class="mini-card"><summary class="mc-title" style="cursor:pointer">' +
        PV.esc(a.archive_no) + ' <span class="muted">' + PV.esc(a.created_at) + "</span></summary>" +
        '<div class="mc-meta">' + PV.esc(a.reason || "") + "</div>" +
        '<pre class="archive-pkg mono">' + PV.esc(a.package_json || "") + "</pre></details>").join("");
    }

    $("card-title").textContent = ly.layout_no + "（id=" + ly.id + "）";
    $("card-detail").innerHTML =
      '<div class="detail-grid">' +
        '<div>' +
          '<div class="mini-card">' +
            '<div class="mc-title"><span class="' + badgeCls + '">' + PV.lampDot(badge.tone) +
              PV.esc(badge.badge) + "</span> " + PV.codeChip(lock.code) +
              '<span class="muted" style="font-size:12px">' + PV.esc(ly.layout_no) + "</span></div>" +
            '<div class="mc-meta">玻璃批 ' + PV.esc(ly.glass_lot) + " · 片数 " + PV.esc(ly.cell_count) +
              " · 当前状态 <b>" + PV.esc(ly.status) + "</b></div>" +
            '<div class="progress-track"><div class="progress-fill ' + pfCls + '" style="width:' + prog.pct + '%"></div></div>' +
            '<div class="mc-meta">' + PV.esc(prog.label) + "</div>" +
            '<div class="kv-line"><b>备注</b>' + PV.esc(ly.note || "") + "</div>" +
          "</div>" +
          '<div class="' + (lock.locked ? "lock-box" : "lock-box unlocked") + '">' +
            "<b>" + (lock.locked ? "🔒 试排锁生效：禁止开正式层压" : "✅ 门闩放行：可开正式层压") + "</b><br>" +
            '<div class="kv-line"><b>锁码</b>' + PV.esc(lock.code || "—") + "</div>" +
            '<div class="kv-line"><b>拒因</b>' + PV.esc(lock.reason || "无") + "</div>" +
          "</div>" +
          '<div class="mini-card">' +
            '<div class="mc-title">拒因回写（排版主边 lock_* 列）</div>' +
            '<div class="kv-line"><b>lock_code</b>' + PV.esc(wb.lock_code || "—") + "</div>" +
            '<div class="kv-line"><b>lock_reason</b>' + PV.esc(wb.lock_reason || "—") + "</div>" +
            '<div class="kv-line"><b>lock_at</b>' + PV.esc(wb.lock_at || "—") + "</div>" +
            '<div class="kv-line"><b>lock_count</b>' + PV.esc(wb.lock_count || 0) + "（= rejected 血缘账条数）</div>" +
          "</div>" +
        "</div>" +
        '<div>' +
          '<div class="mini-card">' +
            '<div class="mc-title">甲路 · 对试排片点正式层压（单事务双写）</div>' +
            '<form id="jia-form" class="inline-form" data-write-only>' +
              '<label>批号 batch_no<input name="batch_no" value="' + PV.esc(genNo("BATC-UI-" + ly.id)) + '" required' + dis + "></label>" +
              '<label>叠片数 stack_pcs<input name="stack_pcs" type="number" step="0.1" value="3"' + dis + "></label>" +
              '<label>备注<input name="note" value="排版详情卡甲路开批"' + dis + "></label>" +
              '<button class="btn-sm btn-danger" type="submit"' + dis + ">点正式层压</button>" +
            "</form>" +
            '<div id="card-action-msg"></div>' +
            '<div class="btn-row">' +
              '<button class="btn-sm btn-shadow" type="button" id="btn-card-yi"' + dis + ">乙路：沉开批意图（账册+影子票）</button>" +
              '<button class="btn-sm btn-green" type="button" id="btn-card-promote"' + dis + ">清账抬正（转正式+只读归档）</button>" +
            "</div>" +
            '<p class="flow-note">试排态提交甲路：服务端在同一事务内回写拒因、写 rejected 认领边，' +
              "<b>lamin_batch 正式主边零增</b>；并发双开由 GATE_LOCK + BEGIN IMMEDIATE + 部分唯一索引保证只成一路。</p>" +
          "</div>" +
          '<div class="mini-card">' +
            '<div class="mc-title">下游读轨预览（本卡链）</div>' +
            '<div class="kv-line"><b>真空候选</b>' + (card.vacuum && card.vacuum.candidates && card.vacuum.candidates.length
              ? card.vacuum.candidates.map(PV.esc).join(", ") : '<span class="muted">空（真空台不刷假绿）</span>') + "</div>" +
            '<div class="kv-line"><b>固化可预挂</b>' + (card.cure && card.cure.bindable && card.cure.bindable.length
              ? card.cure.bindable.map(PV.esc).join(", ") : '<span class="muted">空（温区不预挂曲线）</span>') + "</div>" +
          "</div>" +
        "</div>" +
      "</div>" +
      '<h3 style="margin:14px 0 4px">层压占用联查（主边 × 排版形态 × 灯契约）</h3>' +
      '<div class="zone-grid">' +
        batchZone("🟢 正式分区（绿灯可流）", card.batch.formal, "z-green", "正式分区不增") +
        batchZone("🔴 红锁检疫（偷开/试排正式边）", card.batch.locked, "z-red", "无红锁边") +
        batchZone("🟡 练习琥珀轨", card.batch.trial, "z-amber", "无练习批") +
        '<div class="zone-col z-shadow"><h3>🟣 乙路影子票（不进正式读轨）（' +
          (card.shadow ? card.shadow.length : 0) + "）</h3>" +
          ((card.shadow || []).length ? card.shadow.map((t) =>
            '<div class="mini-card"><div class="mc-title">' + PV.esc(t.ticket_no) + "</div>" +
            '<div class="mc-meta">意图 ' + PV.esc(t.intent_no) + "<br>欲开批 " + PV.esc(t.batch_no || "—") +
              " · 状态 " + PV.esc(t.state) + "</div></div>").join("")
            : '<p class="muted" style="font-size:12px">无影子票</p>') +
        "</div>" +
      "</div>" +
      '<h3 style="margin:14px 0 4px">试排只读归档包</h3>' + archivesHtml;

    const form = $("jia-form");
    if (form) {
      form.onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const body = {
          batch_no: String(fd.get("batch_no") || "").trim(),
          stack_pcs: Number(fd.get("stack_pcs") || 0),
          note: String(fd.get("note") || ""),
          request_id: "ui-jia-card-" + Date.now()
        };
        await doJia(cardId(), body);
      };
    }
    const yiBtn = $("btn-card-yi");
    if (yiBtn) yiBtn.onclick = () => doYi(cardId(), readCardBatchNo());
    const proBtn = $("btn-card-promote");
    if (proBtn) proBtn.onclick = () => doPromote(cardId());
  }

  function cardId() { return currentCardId; }
  function readCardBatchNo() {
    const input = document.querySelector('#jia-form [name="batch_no"]');
    return input ? String(input.value || "").trim() : "";
  }

  async function openCard(id, scroll) {
    currentCardId = id;
    $("card-title").textContent = "加载 id=" + id + " …";
    try {
      const card = await PV.get("/api/strings/card?id=" + encodeURIComponent(id));
      renderCard(card);
      if (scroll) $("card-section").scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) {
      $("card-detail").innerHTML = '<div class="pv02-banner err">' + PV.esc(PV.errText(e)) + "</div>";
      PV.flash(e, true);
    }
  }

  function cardErrorBox(e) {
    const box = $("card-action-msg");
    const html = '<div class="pv02-banner err" style="margin-top:8px">⛔ ' + PV.esc(PV.errText(e)) + "</div>";
    if (box) box.innerHTML = html;
    else PV.flash(e, true);
  }

  async function reloadAll(keepCard) {
    await loadBoard();
    await refreshGeneric();
    await loadReconcile(true);
    if (keepCard && currentCardId != null) await openCard(currentCardId, false);
  }

  // ---------------- 甲/乙/抬正 动作 ----------------
  async function doJia(id, body) {
    try {
      const r = await PV.post("/api/strings/" + id + "/open-batch", body);
      PV.flash("甲路处置过关：正式层压 " + (r.item && r.item.batch_no) + " 已双写（主边+血缘认领）", false);
    } catch (e) {
      PV.flash(PV.errText(e), true);
      cardErrorBox(e);
    }
    await reloadAll(true);
  }

  async function quickJia(id) {
    const body = {
      batch_no: genNo("BATC-UI-R" + id), stack_pcs: 3,
      note: "列表行「点正式层压」", request_id: "ui-jia-row-" + Date.now()
    };
    await doJia(id, body);
  }

  async function doYi(id, batchNo) {
    const body = {
      layout_id: id,
      batch_no: batchNo || genNo("BATC-SHD-UI-" + id),
      stack_pcs: 3, note: "排版席乙路开批意图（旁路双写）",
      request_id: "ui-yi-" + Date.now()
    };
    try {
      const r = await PV.post("/api/trial/intent", body);
      PV.flash("乙路已沉账：意图 " + (r.intent && r.intent.intent_no) +
        " / 影子票 " + (r.ticket && r.ticket.ticket_no) + "；正式层压批席零改", false);
    } catch (e) {
      PV.flash(PV.errText(e), true);
      cardErrorBox(e);
    }
    await reloadAll(true);
  }

  async function quickYi(id) { await doYi(id, ""); }

  async function doPromote(id) {
    if (!window.confirm("确认清账抬正该排版？\n影子票将转正式层压集合，试排形态打包进只读归档。")) return;
    try {
      const r = await PV.post("/api/trial/promote", { layout_id: id, note: "排版席手动清账抬正" });
      PV.flash("已抬正：转正式批 " + (r.promoted_batches || []).length +
        " 条；归档 " + r.archive_no, false);
    } catch (e) {
      PV.flash(PV.errText(e), true);
      cardErrorBox(e);
    }
    await reloadAll(true);
  }

  async function quickPromote(id) { await doPromote(id); }

  // ---------------- 跨表对账 ----------------
  async function loadReconcile(render) {
    let rep;
    try {
      rep = await PV.get("/api/trial/reconcile");
    } catch (e) {
      $("reconcile-chip").innerHTML = '<span class="chip warn">对账接口不可用</span>';
      return null;
    }
    $("reconcile-chip").innerHTML = rep.ok
      ? '<span class="chip ok">账实同源 · 0 发现</span>'
      : '<span class="chip warn">对账 ' + rep.findings.length + " 项发现</span>";
    if (render !== false) renderReconcile(rep);
    return rep;
  }

  function renderReconcile(rep) {
    if (!rep) return;
    let html = '<div class="pv02-banner ' + (rep.ok ? "ok" : "err") + '">跨表双写联查：' +
      (rep.ok ? "账实同源，全部一致" : "发现 " + rep.findings.length + " 项红/黄发现") +
      "（生成于 " + PV.esc(rep.generated_at) + "；计数 排版 " + rep.counts.layouts +
      " / 批 " + rep.counts.batches + " / 认领 " + rep.counts.claims +
      " / 账册 " + rep.counts.ledger + " / 影子票 " + rep.counts.tickets +
      " / 归档 " + rep.counts.archives + "</div>";
    if (rep.findings && rep.findings.length) {
      html += '<ul class="findings-list">' + rep.findings.map((f) =>
        '<li class="sev-' + (f.severity === "amber" ? "amber" : "red") + '"><b>' + PV.esc(f.code) +
        "</b> [" + PV.esc(f.ref || "") + "] " + PV.esc(f.detail) + "</li>").join("") + "</ul>";
    }
    $("reconcile-out").innerHTML = html;
  }

  // ---------------- 原有通用区块 ----------------
  async function refreshGeneric() {
    const rows = await PV.get(api);
    PV.renderTable($("data-table"), rows.items || [], ["id", "layout_no", "status", "lock_count", "note"]);
    const sum = await PV.get(api + "/summary");
    $("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  function bind() {
    PV.wireChrome();
    $("btn-refresh").onclick = () => reloadAll(currentCardId != null).catch((e) => PV.flash(e, true));
    $("btn-pv-refresh").onclick = () => reloadAll(currentCardId != null).catch((e) => PV.flash(e, true));
    $("btn-reconcile").onclick = () => loadReconcile(true).catch((e) => PV.flash(e, true));

    $("layout-board").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-act]");
      if (!btn || btn.disabled) return;
      const id = Number(btn.dataset.id);
      const act = btn.dataset.act;
      if (act === "card") openCard(id, true).catch((er) => PV.flash(er, true));
      else if (act === "jia") quickJia(id).catch((er) => PV.flash(er, true));
      else if (act === "yi") quickYi(id).catch((er) => PV.flash(er, true));
      else if (act === "promote") quickPromote(id).catch((er) => PV.flash(er, true));
    });

    $("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        if (body.cell_count !== undefined) body.cell_count = Number(body.cell_count);
        await PV.post(api, body);
        PV.flash(title + "已写入", false);
        e.target.reset();
        await reloadAll(currentCardId != null);
      } catch (ex) { PV.flash(ex, true); }
    };

    $("btn-cross").onclick = async () => {
      try {
        const ref = $("cross-ref").value.trim();
        const out = await PV.get("/api/gate/snapshot?ref=" + encodeURIComponent(ref));
        $("cross-out").textContent = JSON.stringify(out, null, 2);
        PV.renderReadiness($("readiness-box"), out.readiness);
      } catch (ex) { PV.flash(ex, true); }
    };
  }

  function start() {
    bind();
    setTimeout(async () => {
      try {
        await PV.boot(title);
        await reloadAll(false);
      } catch (e) { PV.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
