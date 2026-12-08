/* 光伏层压台 · 固化温区（PV02 曲线预挂读轨） */
(function () {
  const api = "/api/cures";
  const title = "固化温区";
  const $ = (id) => document.getElementById(id);

  function curveSteps(tpl) {
    if (!tpl || !tpl.length) return '<span class="muted">无曲线模板</span>';
    return '<div class="curve-steps">' + tpl.map((p, i) =>
      '<span class="curve-step">' + PV.esc(p.phase) + " " + PV.esc(p.hold_c) +
      "℃ / " + PV.esc(p.minutes) + "min</span>" +
      (i < tpl.length - 1 ? '<span class="curve-arrow">→</span>' : "")).join("") + "</div>";
  }

  function preboundCard(b) {
    return '<div class="mini-card">' +
      '<div class="mc-title">' + PV.lampDot("green") + "<b>" + PV.esc(b.batch_no) + "</b>" +
      ' <span class="muted">' + PV.esc(b.layout_no) + "</span></div>" +
      curveSteps(b.curve_template) +
      '<div class="mc-meta">已挂温区记录 ' + (b.zones ? b.zones.length : 0) + " 条；" +
        (b.zones && b.zones.length ? b.zones.map((z) => PV.esc(z.zone_no) + "@" + PV.esc(z.hold_c) + "℃").join(", ") : "尚未建档") + "</div>" +
      (PV.canWrite() ? '<div class="btn-row"><button type="button" class="btn-sm btn-green" data-fill-cure="' +
        PV.esc(b.batch_no) + '" data-layout="' + PV.esc(b.layout_no) + '">登记温区并挂曲线</button></div>' : "") +
    "</div>";
  }

  function blockedCard(b) {
    return '<div class="mini-card">' +
      '<div class="mc-title">' + PV.lampDot(b.lamp || "red") + PV.esc(b.batch_no) +
      " " + PV.codeChip(b.lock_code) + "</div>" +
      '<div class="mc-meta">排版 ' + PV.esc(b.layout_no) + " · " + PV.esc(b.lamp_text || "") + "</div>" +
      '<div class="mc-meta" style="color:var(--red)">曲线不预挂：' + PV.esc(b.lock_reason || "试排锁") + "</div>" +
    "</div>";
  }

  async function loadCurve() {
    const view = await PV.get("/api/cures/curve");
    const c = view.counts;
    $("curve-counts").innerHTML =
      '<span class="lamp-chip lamp-green">可预挂 ' + c.prebound + "</span> " +
      '<span class="lamp-chip lamp-red">红锁不挂 ' + c.blocked + "</span>";

    const banner = c.blocked > 0
      ? '<div class="pv02-banner err">⛔ 固化温区未对 ' + c.blocked +
        " 条红锁试排层压边预挂任何曲线；强行 POST /api/cures 会被门闩 400 拒绝。</div>"
      : (c.prebound === 0
        ? '<div class="pv02-banner warn">⚠️ 无绿灯正式链：固化温区曲线预挂集合为空（试排未抬正，不预挂曲线）。</div>'
        : '<div class="pv02-banner ok">✅ ' + c.prebound + " 条绿灯正式批已按默认工艺曲线（预热 120℃/8min → 层压固化 152℃/12min → 冷却 60℃/6min）预挂。</div>");

    $("curve-board").innerHTML = banner +
      '<div class="zone-grid">' +
        '<div class="zone-col z-green"><h3>🟢 曲线预挂（bindable）</h3>' +
          (view.prebound.length ? view.prebound.map(preboundCard).join("")
            : '<p class="muted" style="font-size:12px">空：试排锚点未抬正，温区不预挂曲线</p>') +
        "</div>" +
        '<div class="zone-col z-red"><h3>🔴 红锁禁挂（blocked）</h3>' +
          (view.blocked.length ? view.blocked.map(blockedCard).join("")
            : '<p class="muted" style="font-size:12px">无红锁边</p>') +
        "</div>" +
      "</div>" +
      '<details class="mini-card"><summary class="mc-title" style="cursor:pointer">默认曲线模板 JSON</summary>' +
      '<pre class="archive-pkg mono">' + PV.esc(JSON.stringify(view.default_curve, null, 2)) + "</pre></details>";
  }

  async function refresh() {
    const rows = await PV.get(api);
    PV.renderTable($("data-table"), rows.items || [], ["id", "zone_no", "batch_no", "hold_c", "status", "note"]);
    const sum = await PV.get(api + "/summary");
    $("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  async function reloadAll() { await loadCurve(); await refresh(); }

  function fillCureForm(batchNo) {
    const form = $("action-form");
    form.elements["batch_no"].value = batchNo;
    form.elements["zone_no"].value = "ZONE-UI-" + Date.now().toString(36).toUpperCase();
    form.elements["hold_c"].value = "152";
    form.elements["status"].value = "升温中";
    form.elements["note"].value = "固化温区曲线预挂登记（绿灯正式链）";
    form.scrollIntoView({ behavior: "smooth", block: "center" });
    PV.flash("已按曲线模板填单（" + batchNo + " / 152℃），提交受服务端试排锁校验", false);
  }

  function bind() {
    PV.wireChrome();
    $("btn-refresh").onclick = () => reloadAll().catch((e) => PV.flash(e, true));
    $("btn-curve-refresh").onclick = () => loadCurve().catch((e) => PV.flash(e, true));
    $("curve-board").addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-fill-cure]");
      if (!btn || btn.disabled) return;
      fillCureForm(btn.dataset.fillCure);
    });
    $("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        if (body.hold_c !== undefined) body.hold_c = Number(body.hold_c);
        const r = await PV.post(api, body);
        PV.flash(title + "已写入：" + (r.item && r.item.zone_no) + " → " + (r.item && r.item.batch_no), false);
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
