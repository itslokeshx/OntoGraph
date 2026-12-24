(() => {
  "use strict";

  let csrfToken = "";
  let stateData = null;
  let pollTimer = null;

  const $ = (id) => document.getElementById(id);

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (k === "class") node.className = v;
        else if (k === "text") node.textContent = v;
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
        else if (v !== null && v !== undefined) node.setAttribute(k, String(v));
      }
    }
    for (const ch of children) {
      if (ch === null || ch === undefined) continue;
      node.appendChild(typeof ch === "string" ? document.createTextNode(ch) : ch);
    }
    return node;
  }

  function showToast(msg) {
    const t = $("toast");
    t.textContent = msg;
    t.classList.remove("hidden");
    window.clearTimeout(t._hide);
    t._hide = window.setTimeout(() => t.classList.add("hidden"), 3600);
  }

  function askConfirm(title, body) {
    return new Promise((resolve) => {
      const dlg = $("confirm-dialog");
      $("confirm-title").textContent = title;
      $("confirm-body").textContent = body;
      const onOk = () => { cleanup(); dlg.close(); resolve(true); };
      const onCancel = () => { cleanup(); dlg.close(); resolve(false); };
      const cleanup = () => {
        $("confirm-ok").removeEventListener("click", onOk);
        $("confirm-cancel").removeEventListener("click", onCancel);
      };
      $("confirm-ok").addEventListener("click", onOk);
      $("confirm-cancel").addEventListener("click", onCancel);
      dlg.showModal();
    });
  }

  function showInfo(title, text) {
    $("info-title").textContent = title;
    $("info-body").textContent = text;
    $("info-dialog").showModal();
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem("ontograph-ui-theme", theme);
    $("theme-toggle").textContent = theme === "dark" ? "Light" : "Dark";
  }

  function initTheme() {
    const saved = localStorage.getItem("ontograph-ui-theme");
    if (saved === "light" || saved === "dark") applyTheme(saved);
    else applyTheme("dark");
  }

  function initHeaderScroll() {
    const bar = $("topbar");
    if (!bar) return;
    const sync = () => {
      bar.classList.toggle("is-scrolled", window.scrollY > 12);
    };
    sync();
    window.addEventListener("scroll", sync, { passive: true });
  }

  function initBackdrop() {
    const canvas = $("og-bg-canvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d", { alpha: false });
    if (!ctx) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    let reduced = mq.matches;
    const nodes = Array.from({ length: 20 }, (_, i) => ({
      bx: 0.1 + ((i * 0.6180339887) % 1) * 0.8,
      by: 0.1 + ((i * 0.3819660113 + 0.15) % 1) * 0.8,
      p: i * 0.85,
      sig: i % 7 === 0,
    }));
    let w = 1280;
    let h = 800;
    let mx = 0.5;
    let my = 0.5;
    let curMx = 0.5;
    let curMy = 0.5;

    window.addEventListener("pointermove", (e) => {
      mx = e.clientX / Math.max(1, w);
      my = e.clientY / Math.max(1, h);
    }, { passive: true });

    const draw = (now) => {
      const dark = document.documentElement.getAttribute("data-theme") !== "light";
      const t = reduced ? 0 : now * 0.00032;
      curMx += (mx - curMx) * 0.08;
      curMy += (my - curMy) * 0.08;
      const sx = (curMx - 0.5) * w * 0.08;
      const sy = (curMy - 0.5) * h * 0.06;

      ctx.fillStyle = dark ? "#04060d" : "#f5f6fa";
      ctx.fillRect(0, 0, w, h);

      const g0 = ctx.createRadialGradient(w * 0.55 + sx, h * 0.44 + sy, 0, w * 0.55 + sx, h * 0.44 + sy, Math.max(w, h) * 0.72);
      g0.addColorStop(0, dark ? "rgba(30, 92, 230, 0.34)" : "rgba(51, 98, 230, 0.14)");
      g0.addColorStop(0.45, dark ? "rgba(12, 34, 92, 0.28)" : "rgba(51, 98, 230, 0.06)");
      g0.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = g0;
      ctx.fillRect(0, 0, w, h);

      const g1 = ctx.createRadialGradient(w * 0.62 + sx * 1.4, h * 0.48 + sy * 1.2 + Math.sin(t) * 24, 0, w * 0.62 + sx * 1.4, h * 0.48 + sy * 1.2, Math.max(w, h) * 0.36);
      g1.addColorStop(0, dark ? "rgba(255, 109, 63, 0.32)" : "rgba(224, 83, 39, 0.14)");
      g1.addColorStop(0.32, dark ? "rgba(110, 178, 255, 0.22)" : "rgba(51, 98, 230, 0.08)");
      g1.addColorStop(0.68, dark ? "rgba(76, 224, 179, 0.08)" : "rgba(36, 94, 59, 0.03)");
      g1.addColorStop(1, "rgba(0, 0, 0, 0)");
      ctx.fillStyle = g1;
      ctx.fillRect(0, 0, w, h);

      const pts = nodes.map((n) => ({
        x: (n.bx + Math.sin(t + n.p) * 0.025) * w + sx * 0.35,
        y: (n.by + Math.cos(t * 0.8 + n.p) * 0.02) * h + sy * 0.35,
        sig: n.sig,
      }));
      ctx.lineWidth = 1;
      const md = Math.min(w, h) * 0.24;
      for (let i = 0; i < pts.length; i++) {
        for (let j = i + 1; j < pts.length; j++) {
          const dx = pts[i].x - pts[j].x;
          const dy = pts[i].y - pts[j].y;
          const dist = Math.hypot(dx, dy);
          if (dist < md) {
            const a = (1 - dist / md) * (dark ? 0.1 : 0.06);
            ctx.strokeStyle = pts[i].sig || pts[j].sig
              ? `rgba(255, 140, 102, ${a.toFixed(3)})`
              : `rgba(134, 197, 255, ${a.toFixed(3)})`;
            ctx.beginPath();
            ctx.moveTo(pts[i].x, pts[i].y);
            ctx.lineTo(pts[j].x, pts[j].y);
            ctx.stroke();
          }
        }
      }
    };

    const resize = () => {
      w = Math.max(320, window.innerWidth);
      h = Math.max(400, window.innerHeight);
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      canvas.width = Math.floor(w * dpr);
      canvas.height = Math.floor(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      draw(performance.now());
    };

    resize();
    window.addEventListener("resize", resize, { passive: true });
    mq.addEventListener("change", () => {
      reduced = mq.matches;
      draw(performance.now());
    });

    let last = 0;
    const step = (now) => {
      if (!document.hidden && !reduced && now - last >= 40) {
        last = now;
        draw(now);
      }
      window.requestAnimationFrame(step);
    };
    if (!reduced) window.requestAnimationFrame(step);
  }

  async function api(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (csrfToken && options.method && options.method !== "GET") {
      headers["X-OntoGraph-CSRF"] = csrfToken;
    }
    const res = await fetch(path, {
      credentials: "same-origin",
      ...options,
      headers,
    });
    const data = await res.json().catch(() => ({ ok: false, error: `HTTP ${res.status}` }));
    if (!res.ok) {
      const err = new Error(data.error || `Request failed (${res.status})`);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function badgeClass(state) {
    if (state === "READY" || state === "configured" || state === "VERIFIED") return "badge badge-ok";
    if (["DISCOVERING", "INDEXING", "FINALIZING", "UPDATING", "PAUSED", "STALE", "PARTIALLY VERIFIED"].includes(state)) {
      return "badge badge-warn";
    }
    if (state === "FAILED" || state === "invalid_config") return "badge badge-err";
    return "badge";
  }

  function fmtBytes(b) {
    if (b === null || b === undefined) return "Unavailable";
    if (b < 1024) return `${b} B`;
    if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KiB`;
    return `${(b / (1024 * 1024)).toFixed(1)} MiB`;
  }

  function switchView(viewName) {
    document.querySelectorAll(".view").forEach((s) => s.classList.add("hidden"));
    document.querySelectorAll(".nav-tab").forEach((b) => {
      const active = b.getAttribute("data-view") === viewName;
      b.classList.toggle("is-active", active);
      b.setAttribute("aria-selected", active ? "true" : "false");
    });
    const target = $(`view-${viewName}`);
    if (target) target.classList.remove("hidden");
  }

  function switchStep(num) {
    document.querySelectorAll(".step-panel").forEach((p) => p.classList.add("hidden"));
    document.querySelectorAll(".step-btn").forEach((b) => {
      b.classList.toggle("is-current", b.getAttribute("data-step") === String(num));
    });
    const target = $(`step-${num}`);
    if (target) target.classList.remove("hidden");
  }

  async function repoAction(path, action, extra = {}) {
    try {
      await api("/api/repositories/action", {
        method: "POST",
        body: JSON.stringify({ path, action, ...extra }),
      });
      showToast(`Requested ${action} for ${path.split("/").pop()}`);
      await refreshOverview();
    } catch (e) {
      showToast(e.message);
    }
  }

  function renderRepoCard(repo, compact = false) {
    const lc = repo.lifecycle || {};
    const disc = lc.files_discovered || 0;
    const proc = lc.files_processed || 0;
    const pct = disc > 0 ? Math.min(100, Math.round((proc / disc) * 100)) : (repo.ready ? 100 : 0);
    const etaTxt = lc.eta_qualified && lc.eta_ms ? `ETA ~${(lc.eta_ms / 1000).toFixed(1)}s` : "ETA unavailable";
    const meta = el(
      "div",
      { class: "repo-meta" },
      el("span", { text: `Gen ${repo.generation || 0}` }),
      el("span", { text: `Freshness: ${repo.freshness}` }),
      el("span", { text: `Files: ${repo.searchable_count} indexed / ${repo.partial_count} partial` }),
      el("span", { text: `Cache: ${fmtBytes(repo.disk_bytes)}` }),
      el("span", { text: lc.writer_active ? `${proc}/${disc} (${etaTxt})` : (repo.last_reconcile ? `Synced ${repo.last_reconcile}` : "Not yet synced") }),
    );
    const actions = el("div", { class: "repo-actions" });
    if (["DISCOVERING", "INDEXING", "FINALIZING", "UPDATING"].includes(lc.state)) {
      actions.appendChild(el("button", { type: "button", class: "btn btn-sm", text: "Pause", onclick: () => repoAction(repo.path, "pause") }));
      actions.appendChild(el("button", { type: "button", class: "btn btn-sm", text: "Cancel", onclick: () => repoAction(repo.path, "cancel") }));
    } else if (lc.state === "PAUSED") {
      actions.appendChild(el("button", { type: "button", class: "btn btn-sm btn-primary", text: "Resume", onclick: () => repoAction(repo.path, "resume") }));
    } else {
      actions.appendChild(el("button", { type: "button", class: "btn btn-sm btn-primary", text: repo.ready ? "Reindex" : "Start index", onclick: () => repoAction(repo.path, "reindex") }));
      if (repo.ready && !compact) {
        actions.appendChild(el("button", {
          type: "button",
          class: "btn btn-sm",
          text: "Force reindex",
          onclick: async () => {
            if (await askConfirm("Force full reindex?", `Rebuild the local index for ${repo.name}? Your source code is never modified.`)) {
              repoAction(repo.path, "reindex", { force: true });
            }
          },
        }));
      }
    }
    if (!compact) {
      actions.appendChild(el("button", {
        type: "button",
        class: "btn btn-sm",
        text: "Exclusions",
        onclick: () => showInfo(`Exclusions — ${repo.name}`, JSON.stringify(repo.exclusions, null, 2)),
      }));
      actions.appendChild(el("button", {
        type: "button",
        class: "btn btn-sm",
        text: "Diagnostics",
        onclick: async () => {
          try {
            const d = await api(`/api/diagnostics?workspace=${encodeURIComponent(repo.path)}`);
            showInfo(`Diagnostics — ${repo.name}`, JSON.stringify(d, null, 2));
          } catch (e) { showToast(e.message); }
        },
      }));
      actions.appendChild(el("button", {
        type: "button",
        class: "btn btn-sm btn-danger-outline",
        text: "Remove",
        onclick: async () => {
          if (await askConfirm("Remove authorized repository?", `Remove ${repo.name} from this UI? Your source files and existing index cache will NOT be deleted.`)) {
            await api("/api/repositories", { method: "DELETE", body: JSON.stringify({ path: repo.path }) });
            showToast(`Removed ${repo.name} from authorized list`);
            await refreshOverview();
          }
        },
      }));
    }
    const track = el("progress", {
      class: "progress-bar",
      max: "100",
      value: String(pct),
      "aria-label": `Index progress ${pct}%`,
    });
    return el("article", { class: "repo-card" },
      el("div", { class: "repo-top" },
        el("div", null,
          el("h3", { class: "repo-title", text: repo.name }),
          el("p", { class: "repo-path", text: repo.path })),
        el("span", { class: badgeClass(lc.state), text: lc.state })),
      track,
      meta,
      actions);
  }

  function renderOverview(data) {
    $("version-badge").textContent = `v${data.version}`;
    const pill = $("global-health");
    pill.classList.remove("is-ok", "is-warn", "is-err");
    if (data.environment.ok && data.runtime.mcp_installed) {
      pill.classList.add("is-ok");
      $("global-health-text").textContent = "Healthy · Local only";
    } else if (!data.runtime.mcp_installed) {
      pill.classList.add("is-err");
      $("global-health-text").textContent = "MCP extra missing";
    } else {
      pill.classList.add("is-warn");
      $("global-health-text").textContent = "Check runtime";
    }
    $("m-ranker").textContent = data.active_ranker_policy;
    $("m-repos").textContent = String(data.repositories.length);
    const connCount = data.clients.filter((c) => c.configuration_state === "configured").length;
    $("m-clients").textContent = `${connCount} configured (live status unknown) / ${data.clients.length}`;
    const rss = data.resources.rss_mib !== null ? `${data.resources.rss_mib} MiB` : "Unavailable";
    const free = data.resources.free_disk_mib !== null ? `${data.resources.free_disk_mib} MiB free` : "Unavailable";
    $("m-resources").textContent = `${rss} · ${free}`;

    const reposBox = $("repos-list");
    reposBox.innerHTML = "";
    if (!data.repositories.length) {
      reposBox.appendChild(el("div", { class: "panel muted" },
        "No repositories authorized yet. Add a project folder above or open the Setup tab."));
    } else {
      data.repositories.forEach((r) => reposBox.appendChild(renderRepoCard(r, false)));
    }

    const rTbody = $("rankers-tbody");
    rTbody.innerHTML = "";
    for (const rk of ["light_c1", "lgb_tuned", "compact_gnn"]) {
      const info = data.runtime.rankers[rk];
      const bundleLabel = rk === "light_c1" ? "n/a" : (info.bundle_verified ? "verified" : (info.bundle_present ? "invalid" : "missing"));
      rTbody.appendChild(el("tr", null,
        el("td", { class: "mono", text: rk }),
        el("td", { text: info.runtime_installed ? "yes" : "no" }),
        el("td", { text: bundleLabel }),
        el("td", { text: info.loaded ? "yes" : "no" }),
        el("td", { text: info.active ? "yes" : "no" })));
    }

    const cPanel = $("clients-summary");
    cPanel.innerHTML = "";
    data.clients.slice(0, 7).forEach((c) => {
      cPanel.appendChild(el("div", { class: "list-row" },
        el("span", null, el("strong", { text: c.name }), " ", el("span", { class: "muted small", text: `(${c.verification_status})` })),
        el("span", { class: badgeClass(c.configuration_state), text: c.configuration_state })));
    });

    const ePanel = $("recent-errors");
    ePanel.innerHTML = "";
    if (!data.recent_errors.length) {
      ePanel.appendChild(el("div", { class: "list-row muted", text: "No recent errors recorded in this session." }));
    } else {
      data.recent_errors.forEach((er) => {
        ePanel.appendChild(el("div", { class: "list-row" },
          el("span", { class: "mono text-err", text: er.area }),
          el("span", { class: "small", text: er.message })));
      });
    }
  }

  function renderSetup(data) {
    const s1 = $("step1-details");
    s1.innerHTML = "";
    const plat = data.runtime.platform;
    [
      ["OS / Arch", `${plat.os_name}/${plat.arch}`],
      ["Python", plat.python_version],
      ["MCP SDK", data.runtime.mcp_installed ? "installed" : "missing"],
      ["Executable", data.environment.executable || "not found on PATH"],
      ["LightGBM", data.runtime.optional_packages.lightgbm ? "installed" : "not installed"],
      ["CPU PyTorch", data.runtime.optional_packages.torch ? "installed" : "not installed"],
    ].forEach(([k, v]) => {
      s1.appendChild(el("div", { class: "kv-item" },
        el("div", { class: "kv-key", text: k }),
        el("div", { class: "kv-val", text: v })));
    });

    const selClient = $("setup-client");
    const prevC = selClient.value;
    selClient.innerHTML = "";
    data.clients.forEach((c) => {
      const opt = el("option", { value: c.id, text: `${c.name} — ${c.configuration_state}` });
      selClient.appendChild(opt);
    });
    if (prevC) selClient.value = prevC;

    const selWs = $("setup-workspace");
    const prevW = selWs.value;
    selWs.innerHTML = "";
    data.repositories.forEach((r) => selWs.appendChild(el("option", { value: r.path, text: r.path })));
    if (prevW) selWs.value = prevW;

    const s3 = $("step3-repos");
    s3.innerHTML = "";
    data.repositories.forEach((r) => {
      s3.appendChild(el("div", { class: "panel list-row" },
        el("span", { class: "mono", text: r.path }),
        el("span", { class: badgeClass(r.lifecycle.state), text: r.lifecycle.state })));
    });

    const s4 = $("step4-repos");
    s4.innerHTML = "";
    if (!data.repositories.length) {
      s4.appendChild(el("p", { class: "muted", text: "Authorize a repository in Step 3 first." }));
    } else {
      data.repositories.forEach((r) => s4.appendChild(renderRepoCard(r, true)));
    }
  }

  function renderTroubleshooting(data) {
    const box = $("troubleshooting-list");
    box.innerHTML = "";
    if (!data.troubleshooting.length) {
      box.appendChild(el("div", { class: "panel muted", text: "Everything looks healthy. No action needed." }));
      return;
    }
    data.troubleshooting.forEach((item) => {
      const sevClass = item.severity === "error" ? "badge badge-err" : (item.severity === "warn" ? "badge badge-warn" : "badge");
      box.appendChild(el("article", { class: "panel" },
        el("div", { class: "repo-top" },
          el("h3", { class: "repo-title", text: item.title }),
          el("span", { class: sevClass, text: item.severity })),
        el("p", { class: "muted", text: item.summary }),
        el("details", null,
          el("summary", { text: "Show technical details" }),
          el("pre", { class: "mono code-scroll", text: item.detail }))));
    });
  }

  async function refreshOverview() {
    const data = await api("/api/overview");
    stateData = data;
    renderOverview(data);
    renderSetup(data);
    renderTroubleshooting(data);
    const anyActive = data.repositories.some((r) => ["DISCOVERING", "INDEXING", "FINALIZING", "UPDATING"].includes(r.lifecycle.state));
    window.clearTimeout(pollTimer);
    if (anyActive) pollTimer = window.setTimeout(refreshOverview, 1500);
  }

  async function exchangeToken(tok) {
    const res = await fetch("/api/auth/session", {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-OntoGraph-Token": tok, "Content-Type": "application/json" },
      body: "{}",
    });
    if (!res.ok) throw new Error("Invalid session token.");
    const data = await res.json();
    csrfToken = data.csrf_token;
    $("auth-gate").classList.add("hidden");
    await refreshOverview();
  }

  async function boot() {
    initTheme();
    initHeaderScroll();
    initBackdrop();
    document.querySelectorAll(".nav-tab").forEach((b) =>
      b.addEventListener("click", () => switchView(b.getAttribute("data-view"))));
    document.querySelectorAll("[data-goto-step]").forEach((b) =>
      b.addEventListener("click", () => switchStep(b.getAttribute("data-goto-step"))));
    document.querySelectorAll(".step-btn").forEach((b) =>
      b.addEventListener("click", () => switchStep(b.getAttribute("data-step"))));
    document.querySelectorAll("[data-view-jump]").forEach((b) =>
      b.addEventListener("click", () => switchView(b.getAttribute("data-view-jump"))));

    $("theme-toggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      applyTheme(cur);
    });
    $("refresh-btn").addEventListener("click", () => refreshOverview().catch((e) => showToast(e.message)));
    $("info-close").addEventListener("click", () => $("info-dialog").close());

    const bindAddForm = (formId, inputId) => {
      $(formId).addEventListener("submit", async (ev) => {
        ev.preventDefault();
        const val = $(inputId).value.trim();
        if (!val) return;
        try {
          await api("/api/repositories", { method: "POST", body: JSON.stringify({ path: val }) });
          $(inputId).value = "";
          showToast("Repository authorized");
          await refreshOverview();
        } catch (e) { showToast(e.message); }
      });
    };
    bindAddForm("add-repo-form", "add-repo-input");
    bindAddForm("step3-add-form", "step3-repo-input");

    $("preview-config-btn").addEventListener("click", async () => {
      try {
        const ws = $("setup-workspace").value;
        if (!ws) { showToast("Authorize a repository in Step 3 first."); return; }
        const data = await api("/api/clients/preview", {
          method: "POST",
          body: JSON.stringify({
            client: $("setup-client").value,
            workspace: ws,
            mode: $("setup-mode").value,
            dynamic: $("setup-dynamic").checked,
          }),
        });
        $("config-preview-target").textContent = `Target: ${data.target}`;
        $("config-preview-content").textContent = data.diff || data.snippet;
        $("config-preview-box").classList.remove("hidden");
      } catch (e) { showToast(e.message); }
    });

    $("apply-config-btn").addEventListener("click", async () => {
      const ws = $("setup-workspace").value;
      const cid = $("setup-client").value;
      if (!ws) { showToast("Authorize a repository in Step 3 first."); return; }
      if (!(await askConfirm("Update editor configuration?", `Merge OntoGraph into ${cid}'s config file? Unrelated entries and JSONC comments are preserved with a backup outside your repo.`))) return;
      try {
        const data = await api("/api/clients/apply", {
          method: "POST",
          body: JSON.stringify({ client: cid, workspace: ws, mode: $("setup-mode").value, dynamic: $("setup-dynamic").checked }),
        });
        showToast(`${data.action}: ${data.reason}`);
        await refreshOverview();
      } catch (e) { showToast(e.message); }
    });

    $("disconnect-config-btn").addEventListener("click", async () => {
      const ws = $("setup-workspace").value;
      const cid = $("setup-client").value;
      if (!ws) { showToast("Authorize a repository in Step 3 first."); return; }
      if (!(await askConfirm("Disconnect editor?", `Remove only OntoGraph's entry from ${cid}?`))) return;
      try {
        const data = await api("/api/clients/apply", {
          method: "POST",
          body: JSON.stringify({ client: cid, workspace: ws, disconnect: true }),
        });
        showToast(`${data.action}: ${data.reason}`);
        await refreshOverview();
      } catch (e) { showToast(e.message); }
    });

    $("run-handshake-btn").addEventListener("click", async () => {
      const ws = $("setup-workspace").value || (stateData && stateData.repositories[0] && stateData.repositories[0].path);
      if (!ws) { showToast("Authorize a repository first."); return; }
      const box = $("handshake-result");
      box.classList.remove("hidden");
      box.textContent = "Running local STDIO handshake…";
      try {
        const data = await api("/api/handshake", { method: "POST", body: JSON.stringify({ workspace: ws }) });
        box.textContent = data.ok
          ? `Ready: verified ${data.handshake.tools_count} tools (${data.handshake.elapsed_ms} ms).`
          : `Handshake failed: ${data.handshake.message || data.handshake.error || "index not ready"}`;
      } catch (e) { box.textContent = `Handshake failed: ${e.message}`; }
    });

    $("manual-token-form").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try {
        await exchangeToken($("manual-token-input").value.trim());
      } catch (e) {
        $("auth-error").textContent = e.message;
        $("auth-error").classList.remove("hidden");
      }
    });

    const hashMatch = window.location.hash.match(/token=([^&]+)/);
    if (hashMatch) {
      const tok = decodeURIComponent(hashMatch[1]);
      window.history.replaceState(null, "", window.location.pathname);
      try {
        await exchangeToken(tok);
        return;
      } catch (_e) {
        $("auth-gate").classList.remove("hidden");
        return;
      }
    }
    $("auth-gate").classList.remove("hidden");
  }

  document.addEventListener("DOMContentLoaded", boot);
})();
