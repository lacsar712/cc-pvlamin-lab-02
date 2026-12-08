/* 光伏层压台 · EL检测（PV02 同锁联读条：EL 面同样读统一链视图） */
(function () {
  const api = "/api/els";
  const title = "EL检测";
  const $ = (id) => document.getElementById(id);

  async function loadStrip() {
    const v = await PV.get("/api/trial/lineage");
    const c = v.counts;
    const anchor = v.layout_index.find((r) => r.layout_no === v.anchor_layout_no) || null;
    const anchorHtml = anchor
      ? '<div class="mini-card">' +
          '<div class="mc-title">' + PV.lampDot(anchor.badge_tone) +
            '<span class="' + (anchor.trial ? "badge-trial" : anchor.formal_openable ? "badge-formal" : "badge-other") + '">' +
            PV.esc(anchor.badge) + "</span> " + PV.esc(anchor.layout_no) + "</div>" +
          '<div class="mc-meta">状态 ' + PV.esc(anchor.status) + " · " + PV.esc(anchor.progress.label) +
            " · 拒开回写 " + anchor.lock_count + " 次 " + PV.codeChip(anchor.code) + "</div>" +
          '<div class="progress-track"><div class="progress-fill pf-' +
            (anchor.progress.tone === "green" ? "green" : anchor.progress.tone === "red" ? "red" : "amber") +
            '" style="width:' + anchor.progress.pct + '%"></div></div>' +
        "</div>"
      : '<div class="pv02-banner err">锚点排版 ' + PV.esc(v.anchor_layout_no) + " 缺失</div>";

    const reds = v.locked_batch_set || [];
    const redHtml = reds.length
      ? '<div class="pv02-banner err">EL 检测同锁：' + reds.length + " 条红锁试排正式边不得流入 EL 判定挂签；" +
        reds.map((b) => PV.esc(b.batch_no)).join("、") + "</div>"
      : '<div class="pv02-banner ok">EL 读轨同锁：无红锁试排边混入；绿灯正式批 ' + c.green + " 条可流转 EL。</div>";

    $("el-trial-strip").innerHTML =
      PV.statTiles(c, [
        { key: "anchor_locked", label: "锚点试排锁定", cls: c.anchor_locked ? "t-red" : "t-green" },
        { key: "green", label: "绿灯正式批", cls: "t-green" },
        { key: "red", label: "红锁检疫边", cls: "t-red" },
        { key: "amber", label: "琥珀练习边", cls: "t-amber" },
        { key: "shadow_tickets", label: "影子票", cls: "t-shadow" }
      ]).replace(/<div class="stat-num">true<\/div>/, '<div class="stat-num">是</div>').replace(/<div class="stat-num">false<\/div>/, '<div class="stat-num">否</div>')
      + '<div class="detail-grid" style="margin-top:8px">' + anchorHtml +
        '<div class="mini-card"><div class="mc-title">五面同锁说明</div>' +
        '<div class="mc-meta">串焊排版列表/详情、层压批主屏、真空待测栏、固化温区曲线、EL 检测条' +
        "全部消费 <code>/api/trial/lineage</code> 同一读模型；甲路拒写与乙路影子双写由同一事务引擎记账。" +
        '<div class="btn-row"><a class="btn-sm btn-ghost" href="/strings.html">前往串焊排版处置 →</a></div></div>' +
      "</div>" + redHtml;
  }

  async function refresh() {
    const rows = await PV.get(api);
    PV.renderTable($("data-table"), rows.items || [], ["id", "el_no", "batch_no", "dark_pct", "status", "note"]);
    const sum = await PV.get(api + "/summary");
    $("summary-box").textContent = JSON.stringify(sum, null, 2);
  }

  async function reloadAll() { await loadStrip(); await refresh(); }

  function bind() {
    PV.wireChrome();
    $("btn-refresh").onclick = () => reloadAll().catch((e) => PV.flash(e, true));
    $("btn-el-trial-refresh").onclick = () => loadStrip().catch((e) => PV.flash(e, true));
    $("action-form").onsubmit = async (e) => {
      e.preventDefault();
      try {
        const fd = new FormData(e.target);
        const body = {};
        fd.forEach((v, k) => { body[k] = v; });
        if (body.dark_pct !== undefined) body.dark_pct = Number(body.dark_pct);
        await PV.post(api, body);
        PV.flash(title + "已写入", false);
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
