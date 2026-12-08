window.PV = {
  tokenKey: "pvlamin_token",
  getToken() { try { return sessionStorage.getItem(this.tokenKey) || ""; } catch (_) { return ""; } },
  setToken(token) {
    try {
      if (token) sessionStorage.setItem(this.tokenKey, token);
      else sessionStorage.removeItem(this.tokenKey);
    } catch (_) {}
  },
  headers(extra) {
    const h = Object.assign({}, extra || {});
    const token = this.getToken();
    if (token) h["X-Pvlamin-Token"] = token;
    return h;
  },
  // ---- PV02 结构化业务错误：保留 message，同时透出 code/status/data ----
  me: null,
  canWrite() { return !this.me || this.me.role === "dispatcher"; },
  ApiError: class PVApiError extends Error {
    constructor(message, opts) {
      super(message || "请求失败");
      this.name = "PV.ApiError";
      const o = opts || {};
      this.status = o.status || 0;
      this.code = o.code || "";
      this.data = o.data || {};
    }
    toString() {
      return this.code ? "[" + this.code + "] " + this.message : this.message;
    }
  },
  errText(e) {
    if (!e) return "未知错误";
    if (e && e.code) return "[" + e.code + "] " + (e.message || "");
    return String(e.message || e);
  },
  // ---- HTML 转义（所有后端文本入 DOM 前必经） ----
  esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  },
  // ---- 统一灯契约 green/red/amber/shadow ----
  lampMeta(lamp) {
    const map = {
      green: { cls: "lamp-green", text: "绿灯·正式可流", tone: "ok" },
      red: { cls: "lamp-red", text: "红灯·试排锁检疫", tone: "err" },
      amber: { cls: "lamp-amber", text: "琥珀·练习在制", tone: "warn" },
      shadow: { cls: "lamp-shadow", text: "影子票·旁路", tone: "muted" }
    };
    return map[lamp] || { cls: "lamp-unknown", text: String(lamp || "—"), tone: "muted" };
  },
  lampDot(lamp) {
    const m = this.lampMeta(lamp);
    return '<span class="lamp-dot ' + m.cls + '" title="' + this.esc(m.text) + '"></span>';
  },
  lampChip(item) {
    const lamp = item && item.lamp ? item.lamp : (item && item.green ? "green" : "");
    const m = this.lampMeta(lamp);
    const label = (item && item.lamp_text) ? item.lamp_text : m.text;
    return '<span class="lamp-chip ' + m.cls + '">' + this.lampDot(lamp) +
      '<span>' + this.esc(label) + "</span></span>";
  },
  codeChip(code) {
    if (!code) return "";
    return '<span class="code-chip">' + this.esc(code) + "</span>";
  },
  // 统计瓦片
  statTiles(counts, defs) {
    return '<div class="stat-tiles">' + (defs || []).map(function (d) {
      const v = counts ? (counts[d.key] == null ? 0 : counts[d.key]) : 0;
      return '<div class="stat-tile ' + (d.cls || "") + '"><div class="stat-num">' +
        this.esc(v) + '</div><div class="stat-label">' + this.esc(d.label) + "</div></div>";
    }, this).join("") + "</div>";
  },
  // 通用键值表（对象数组 → 表格），cols: [{k,title,render?}]
  kvTable(rows, cols, emptyText) {
    if (!rows || !rows.length) return '<p class="muted">' + this.esc(emptyText || "暂无数据") + "</p>";
    const head = "<tr>" + cols.map(c => "<th>" + this.esc(c.title || c.k) + "</th>").join("") + "</tr>";
    const body = rows.map(r => "<tr>" + cols.map(c => {
      let v;
      try { v = c.render ? c.render(r) : (r[c.k] == null ? "" : r[c.k]); } catch (_) { v = ""; }
      return "<td>" + (v == null ? "" : v) + "</td>";
    }).join("") + "</tr>").join("");
    return '<div class="table-wrap"><table class="pv-table"><thead>' + head + "</thead><tbody>" + body + "</tbody></table></div>";
  },
  wireChrome() {
    const btn = document.getElementById("btn-logout");
    if (btn && !btn.dataset.bound) {
      btn.dataset.bound = "1";
      btn.onclick = async () => {
        try { await this.post("/api/logout", {}); } catch (_) {}
        this.setToken("");
        location.href = "/login";
      };
    }
  },
  async boot(title) {
    this.wireChrome();
    let me = null;
    try { me = await this.get("/api/me"); } catch (_) { me = null; }
    if (!me || !me.user) { location.href = "/login"; return; }
    this.me = me.user;
    const banner = document.getElementById("session-banner");
    if (banner) banner.textContent = me.user.username + " · " + me.user.role + (title ? " · " + title : "");
    if (me.user.role !== "dispatcher") {
      document.querySelectorAll("[data-write-only]").forEach((el) => {
        el.style.opacity = .5;
        el.querySelectorAll("input,button,select,textarea").forEach(i => i.disabled = true);
      });
    }
    this.renderChainHint();
  },
  renderChainHint() {
    const box = document.getElementById("triage-hint");
    if (!box) return;
    this.get("/api/gate/triage").then((data) => {
      if (!data.items || !data.items.length) {
        box.innerHTML = '<span class="chip ok">当前无阻断提示</span>';
        return;
      }
      box.innerHTML = `<p class="muted">共 ${data.count} 条</p><ul>` +
        data.items.slice(0, 12).map(i => `<li><span class="chip warn">${PV.esc(i.kind)}</span> ${PV.esc(i.ref)} · ${PV.esc(i.text)}</li>`).join("") +
        "</ul>";
    }).catch((e) => { box.textContent = e.message || String(e); });
  },
  renderReadiness(el, readiness) {
    if (!el || !readiness) return;
    el.innerHTML = `<p>${PV.esc(readiness.summary_zh || "")}</p>` + (readiness.checks || []).map(c =>
      `<div class="chip ${c.ok ? "ok" : "warn"}">${PV.esc(c.title)}: ${c.ok ? "可继续" : "阻断"}</div> <span class="muted">${PV.esc(c.detail)}</span><br/>`
    ).join("");
  },
  async get(url) {
    const r = await fetch(url, { credentials: "same-origin", headers: this.headers() });
    if (r.status === 401) { this.setToken(""); location.href = "/login"; throw new Error("未登录"); }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new this.ApiError(data.error || ("HTTP " + r.status), { status: r.status, code: data.code, data });
    return data;
  },
  async post(url, body) {
    const r = await fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: this.headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(body || {})
    });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new this.ApiError(data.error || ("HTTP " + r.status), { status: r.status, code: data.code, data });
    return data;
  },
  async api(method, url, body) {
    if (method === "GET") return this.get(url);
    const data = await this.post(url, body);
    if (data.token) this.setToken(data.token);
    return data;
  },
  renderTable(el, rows, prefer) {
    if (!el) return;
    if (!rows || !rows.length) { el.innerHTML = "<p class=\"muted\">暂无数据</p>"; return; }
    const keys = prefer && prefer.length ? [...new Set([...prefer, ...Object.keys(rows[0])])] : Object.keys(rows[0]);
    el.innerHTML = "<div class='table-wrap'><table><thead><tr>" + keys.map(k => `<th>${PV.esc(k)}</th>`).join("") + "</tr></thead><tbody>" +
      rows.map(r => "<tr>" + keys.map(k => `<td>${PV.esc(r[k] ?? "")}</td>`).join("") + "</tr>").join("") + "</tbody></table></div>";
  },
  flash(msg, err) {
    const bar = document.getElementById("flash-bar");
    const text = msg && msg.message ? (msg.code ? "[" + msg.code + "] " + msg.message : msg.message) : msg;
    if (!bar) { alert(text); return; }
    bar.classList.remove("hidden");
    bar.classList.toggle("err", !!err);
    bar.textContent = String(text);
  }
};
PV.wireChrome();
