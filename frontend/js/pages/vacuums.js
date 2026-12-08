/* 光伏层压台 · 抽真空段（PV02 真空待测栏：反假绿） */
(function () {
  const api = "/api/vacuums";
  const title = "抽真空段";
  const $ = (id) => document.getElementById(id);

  function candidateRow(b, isGreen) {
    const fill = isGreen && PV.canWrite()
      ? '<button type="button" class="btn-sm btn-green" data-fill-batch="' + PV.esc(b.batch_no) +
        '" data-layout="' + PV.esc(b.layout_no) + '">登记抽真空</button>'
      : "";
    return "<tr class=\"" + (isGreen ? "row-green" : (b.lamp === "red" ? "row-red" : "row-amber")) + "\">" +
      "<td>" + PV.lampDot(b.lamp) + "<b>" + PV.esc(b.batch_no) + "</b>" + PV.codeChip(b.lock_code) + "</td>" +
      "<td>" + PV.esc(b.layout_no) + "</td>" +
      "<td>" + PV.esc(b.status) + " / 排版态 " + PV.esc(b.layout_status || "—") + "</td>" +
      "<td>" + (b.vac_no ? PV.esc(b.vac_no) + (b.has_vacuum ? "（已登记）" : "") : '<span class="muted">未登记</span>') + "</td>" +
      "<td>" + PV.esc(b.lock_reason || b.lamp_text || "") + "</td>" +
      "<td><div class=\"btn-row\">" + fill + "</div></td>" +
    "</tr>";
  }

  function poolTable(rows, isGreen) {
    if (!rows || !rows.length) {
      return '<p class="muted" style="font-size:12.5px">' +
        (isGreen ? "绿灯候选集合为空：试排未抬正、正式分区不增，真空台无单可压。" : "无") + "</p>";
    }
    return '<div class="table-wrap"><table class="pv-table"><thead><tr>' +
      "<th>批次（灯）</th><th>排版</th><th>批态/排版态</th><th>真空段</th><th>锁因/灯语</th><th>操作</th>" +
      "</tr></thead><tbody>" +
      rows.map((b) => candidateRow(b, isGreen)).join("") +
      "</tbody></table></div>";
  }

  async function loadPool() {
    const pool = await PV.get("/api/vacuums/candidates");
    const c = pool.counts;
    $("pool-counts").innerHTML =
      '<span class="lamp-chip lamp-green">可抽真空 ' + c.green + "</span> " +
      '<span class="lamp-chip lamp-red">红锁拦截 ' + c.red + "</span> " +
      '<span class="lamp-chip lamp-amber">琥珀练习 ' + c.amber + "</span> " +
      '<span class="chip">阻断合计 ' + c.blocked + "</span>";

    let banner;
    if (c.red > 0) {
      banner = '<div class="pv02-banner err">🚨 真空队列对账拦截 ' + c.red +
        " 条试排红锁层压边（如偷开的正式批）——它们<b>没有</b>被刷成可抽真空假绿：" +
        "候选栏只含正式排版×正式批的绿灯集合 " + c.green + " 条；红边写入真空单会被服务端 400 拒写。</div>";
    } else if (c.green === 0) {
      banner = '<div class="pv02-banner warn">⚠️ 当前没有任何绿灯可压批次：TRIAL-ROW-3 仍处试排，真空待测栏为空（这是处置过关的正确态）。</div>';
    } else {
      banner = '<div class="pv02-banner ok">✅ 真空待测栏 ' + c.green +
        " 条候选全部为正式链绿灯；红/琥珀 " + c.blocked + " 条已隔离，无假绿。</div>";
    }
    $("pool-banner").innerHTML = banner;

    $("vacuum-pool").innerHTML =
      '<div class="zone-col z-green" style="margin-bottom:12px"><h3>🟢 可抽真空候选（formal 读轨）</h3>' +
        poolTable(pool.candidates, true) + "</div>" +
      '<div class="zone-grid">' +
        '<div class="zone-col z-red"><h3>🔴 红锁拦截（试排形态的正式边 · 禁止假绿）</h3>' +
          poolTable(pool.red, false) + "</div>" +
        '<div class="zone-col z-amber"><h3>🟡 琥珀练习轨（非正批 · 不作可压清单）</h3>' +
          poolTable(pool.amber, false) + "</div>" +
      "</div>";
  }

  async function refresh() {
    const rows = await PV.get(api);
    PV.renderTable($("data-table"), rows.items || [], ["id", "vac_no", "batch_no", "mbar", "status", "note"]);
    const sum = await PV.get(api + "/summary");
    $("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  async function reloadAll() {
    await loadPool();
    await refresh();
  }

  function fillVacuumForm(batchNo, layoutNo) {
    const form = $("action-form");
    form.elements["batch_no"].value = batchNo;
    form.elements["vac_no"].value = "VAC-UI-" + Date.now().toString(36).toUpperCase();
    form.elements["mbar"].value = "80";
    form.elements["status"].value = "待开";
    form.elements["note"].value = "真空台候选栏一键登记（" + layoutNo + " 绿灯链）";
    form.scrollIntoView({ behavior: "smooth", block: "center" });
    PV.flash("已按绿灯候选 " + batchNo + " 填单，确认后提交（红锁批服务端会拒）", false);
  }

  function bind() {
    PV.wireChrome();
    $("btn-refresh").onclick = () => reloadAll().catch((e) => PV.flash(e, true));
    $("btn-pool-refresh").onclick = () => loadPool().catch((e) => PV.flash(e, true));
    $("vacuum-pool").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-fill-batch]");
      if (!btn || btn.disabled) return;
      fillVacuumForm(btn.dataset.fillBatch, btn.dataset.layout || "");
    });
    $("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        if (body.mbar !== undefined) body.mbar = Number(body.mbar);
        const r = await PV.post(api, body);
        PV.flash(title + "已登记：" + (r.item && r.item.vac_no) + " → " + (r.item && r.item.batch_no), false);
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
