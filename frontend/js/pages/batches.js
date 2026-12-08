/* 光伏层压台 · 层压批（PV02 三分区主屏） */
(function () {
  const api = "/api/batches";
  const title = "层压批";
  const $ = (id) => document.getElementById(id);

  function batchMini(b) {
    return '<div class="mini-card">' +
      '<div class="mc-title">' + PV.lampDot(b.lamp) + PV.esc(b.batch_no) +
      " " + PV.codeChip(b.lock_code) + "</div>" +
      '<div class="mc-meta">排版 ' + PV.esc(b.layout_no) + " · 叠片 " + PV.esc(b.stack_pcs) +
      " · 批态 " + PV.esc(b.status) + " · 排版态 " + PV.esc(b.layout_status || "—") + "</div>" +
      '<div class="mc-meta">' + PV.esc(b.lamp_text || "") + "</div>" +
      (b.lock_reason ? '<div class="mc-meta" style="color:var(--red)">' + PV.esc(b.lock_reason) + "</div>" : "") +
      (b.note ? '<div class="mc-meta">' + PV.esc(b.note) + "</div>" : "") +
    "</div>";
  }

  function zoneCol(cls, head, list, empty) {
    return '<div class="zone-col ' + cls + '"><h3>' + head + "（" + (list ? list.length : 0) + "）</h3>" +
      ((list && list.length) ? list.map(batchMini).join("") : '<p class="muted" style="font-size:12px">' + PV.esc(empty) + "</p>") +
      "</div>";
  }

  async function loadBench() {
    const bench = await PV.get("/api/batches/bench");
    const c = bench.counts;
    $("bench-counts").innerHTML =
      '<span class="lamp-chip lamp-green">正式 ' + c.formal + "</span> " +
      '<span class="lamp-chip lamp-red">红锁 ' + c.locked + "</span> " +
      '<span class="lamp-chip lamp-amber">练习 ' + c.trial + "</span>";
    let banner = "";
    if (c.locked > 0) {
      banner = '<div class="pv02-banner err">⛔ 层压主列表存在 ' + c.locked +
        " 条「正式层压边 × 试排/非正排版」红锁检疫边：它们不得进入可签发挂钩/可压清单，" +
        "真空候选栏与固化曲线已同步隔离（三面同锁，非单点状态条）。</div>";
    } else {
      banner = '<div class="pv02-banner ok">✅ 正式分区全部挂在已清账抬正的排版上；无红锁检疫边。</div>';
    }
    $("bench-board").innerHTML = banner +
      '<div class="zone-grid">' +
        zoneCol("z-green", "🟢 正式分区（可签发挂钩）", bench.formal, "正式分区零增：试排态未放行任何正式批") +
        zoneCol("z-red", "🔴 红锁检疫分区（试排偷开正式边）", bench.locked, "无红锁边") +
        zoneCol("z-amber", "🟡 练习琥珀分区（非正批）", bench.trial, "无练习批") +
      "</div>";
  }

  async function refresh() {
    const rows = await PV.get(api);
    PV.renderTable($("data-table"), rows.items || [], ["id", "batch_no", "layout_no", "status", "track", "note"]);
    const sum = await PV.get(api + "/summary");
    $("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  async function reloadAll() {
    await loadBench();
    await refresh();
  }

  function bind() {
    PV.wireChrome();
    $("btn-refresh").onclick = () => reloadAll().catch((e) => PV.flash(e, true));
    $("btn-bench-refresh").onclick = () => loadBench().catch((e) => PV.flash(e, true));
    $("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        if (body.stack_pcs !== undefined) body.stack_pcs = Number(body.stack_pcs);
        // 正式族状态经服务端试排锁事务；试排态会收到 400 + PV02_TRIAL_ROW_LOCK
        const r = await PV.post(api, body);
        PV.flash(title + "已写入：" + (r.item && r.item.batch_no), false);
        e.target.reset();
        await reloadAll();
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
      try { await PV.boot(title); await reloadAll(); }
      catch (e) { PV.flash(e, true); }
    }, 50);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
