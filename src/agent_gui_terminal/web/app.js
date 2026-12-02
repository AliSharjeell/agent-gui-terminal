(() => {
  const grid = document.getElementById("grid");
  const emptyEl = document.getElementById("empty");
  const countsEl = document.getElementById("counts");
  const hostStatsEl = document.getElementById("host-stats");
  const modal = document.getElementById("modal");
  const modalTitle = document.getElementById("modal-title");
  const modalFrame = document.getElementById("modal-frame");
  const modalRaw = document.getElementById("modal-raw");
  const btnMode = document.getElementById("btn-mode");

  const urlParams = new URLSearchParams(window.location.search);
  const explicitMode = urlParams.get("mode");
  const initialMode = explicitMode === "snap" ? "snap" : "vnc";
  const isHdSnap = urlParams.get("hd") === "1";
  const initialFilter = ["all", "active", "human"].includes(urlParams.get("filter"))
    ? urlParams.get("filter")
    : "all";

  function snapSrc(name) {
    const q = isHdSnap ? "fmt=png" : "fmt=jpg&max_width=768&quality=70";
    return `/api/guis/${encodeURIComponent(name)}/screenshot?${q}&t=${Date.now()}`;
  }

  const state = {
    guis: new Map(),
    filter: initialFilter,
    mode: initialMode, // "vnc" (interactive noVNC) or "snap" (ultra-low-CPU snapshot polling)
    snapIntervalMs: 900,
    snapTimer: null,
    resources: null,
  };

  function renderHostStats(res) {
    if (!hostStatsEl || !res || !res.mem_total_mb) return;
    state.resources = res;
    hostStatsEl.textContent = `${res.mem_available_mb}/${res.mem_total_mb}M free · load ${res.load_1m}`;
    hostStatsEl.style.color =
      res.pressure === "critical"
        ? "#f87171"
        : res.pressure === "elevated"
        ? "#fbbf24"
        : "";
    // On low-RAM servers (<=2.2 GB), auto-default to low-CPU snapshot mode unless ?mode=vnc was explicitly requested
    if (res.profile === "low_ram" && !explicitMode && state.mode === "vnc") {
      state.mode = "snap";
      state.snapIntervalMs = 2500;
      btnMode.textContent = "mode: snap (lite)";
      for (const tile of Array.from(grid.children)) {
        const gui = state.guis.get(tile.dataset.name);
        if (gui) mountMedia(tile, gui);
      }
      syncSnapLoop();
    }
  }
  btnMode.textContent = `mode: ${state.mode}`;
  if (state.mode === "snap") {
    syncSnapLoop();
  }

  function filteredGuis() {
    const arr = Array.from(state.guis.values()).sort(
      (a, b) => (a.is_master ? 0 : 1) - (b.is_master ? 0 : 1) || a.display_num - b.display_num
    );
    if (state.filter === "active") {
      return arr.filter((g) => g.lease || g.status === "busy" || g.status === "needs_human");
    }
    if (state.filter === "human") {
      return arr.filter((g) => g.status === "needs_human");
    }
    return arr;
  }

  function updateCounts() {
    const all = Array.from(state.guis.values());
    const active = all.filter((g) => g.lease || g.status === "busy" || g.status === "needs_human").length;
    countsEl.textContent = `${active} active · ${all.length} total`;
  }

  function tileMetaText(gui) {
    const owner = gui.lease ? gui.lease.agent_id : gui.is_master ? "master" : "free";
    const action = gui.lease?.last_action || gui.active_app || "";
    return action ? `${owner} · ${action}` : owner;
  }

  function createTile(gui) {
    const el = document.createElement("div");
    el.className = "tile";
    el.dataset.name = gui.name;
    el.innerHTML = `
      <div class="screen-wrap">
        <div class="media-slot" style="width:100%;height:100%"></div>
        <div class="cursor-layer">
          <div class="agent-cursor"></div>
        </div>
      </div>
      <div class="human-banner" style="display:none">
        <span class="human-reason"></span>
        <button class="amber btn-resume">hand back</button>
      </div>
      <div class="bar">
        <div class="bar-left">
          <span class="dot"></span>
          <span class="name"></span>
          <span class="sub"></span>
        </div>
        <div class="bar-right tile-actions">
          <button class="btn-expand">expand</button>
          <button class="btn-stop">stop</button>
        </div>
      </div>
    `;

    el.querySelector(".btn-expand").addEventListener("click", () => openModal(gui.name));
    el.querySelector(".btn-stop").addEventListener("click", async () => {
      await fetch(`/api/guis/${encodeURIComponent(gui.name)}?force=true`, { method: "DELETE" });
    });
    el.querySelector(".btn-resume").addEventListener("click", async () => {
      await fetch(`/api/guis/${encodeURIComponent(gui.name)}/resume`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
    });

    mountMedia(el, gui);
    patchTile(el, gui);
    return el;
  }

  function mountMedia(el, gui) {
    const slot = el.querySelector(".media-slot");
    slot.innerHTML = "";
    if (state.mode === "vnc") {
      const iframe = document.createElement("iframe");
      const sep = gui.novnc_url.includes("?") ? "&" : "?";
      iframe.src = `${gui.novnc_url}${sep}_ts=${Math.floor(gui.created_at || Date.now())}`;
      iframe.allow = "clipboard-read; clipboard-write";
      slot.appendChild(iframe);
    } else {
      const img = document.createElement("img");
      img.className = "live-shot";
      img.src = snapSrc(gui.name);
      img.addEventListener("click", () => openModal(gui.name));
      slot.appendChild(img);
    }
  }

  function patchTile(el, gui) {
    el.classList.toggle("needs-human", gui.status === "needs_human");
    const dot = el.querySelector(".dot");
    dot.className = `dot ${gui.status}`;
    el.querySelector(".name").textContent = `${gui.name} ${gui.display}`;
    el.querySelector(".sub").textContent = tileMetaText(gui);

    const banner = el.querySelector(".human-banner");
    if (gui.status === "needs_human" && gui.human_request) {
      banner.style.display = "flex";
      el.querySelector(".human-reason").textContent = `human needed: ${gui.human_request.reason}`;
    } else {
      banner.style.display = "none";
    }
  }

  function spawnTrail(layer, x0, y0, cx, cy, x1, y1, color) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.style.cssText =
      "position:absolute;inset:0;width:100%;height:100%;pointer-events:none;overflow:visible;";
    const path = document.createElementNS(ns, "path");
    path.setAttribute(
      "d",
      `M ${x0.toFixed(1)} ${y0.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${x1.toFixed(1)} ${y1.toFixed(1)}`
    );
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", color);
    path.setAttribute("stroke-width", "2");
    path.setAttribute("stroke-linecap", "round");
    path.setAttribute("stroke-dasharray", "6 6");
    path.style.transition = "opacity 420ms ease-out";
    path.style.opacity = "0.75";
    svg.appendChild(path);
    layer.appendChild(svg);
    requestAnimationFrame(() => {
      path.style.opacity = "0";
    });
    setTimeout(() => svg.remove(), 460);
  }

  function applyCursor(name, x, y, event, clickSeq) {
    const gui = state.guis.get(name);
    const tile = grid.querySelector(`.tile[data-name="${CSS.escape(name)}"]`);
    if (!gui || !tile) return;

    const wrap = tile.querySelector(".screen-wrap");
    const layer = tile.querySelector(".cursor-layer");
    const cursorEl = tile.querySelector(".agent-cursor");
    const rect = wrap.getBoundingClientRect();
    if (!rect.width || !rect.height) return;

    const px = Math.max(0, Math.min(rect.width, (x / Math.max(1, gui.width)) * rect.width));
    const py = Math.max(0, Math.min(rect.height, (y / Math.max(1, gui.height)) * rect.height));
    const prevX = typeof cursorEl._x === "number" ? cursorEl._x : px;
    const prevY = typeof cursorEl._y === "number" ? cursorEl._y : py;
    const dx = px - prevX;
    const dy = py - prevY;
    const dist = Math.hypot(dx, dy);

    cursorEl._x = px;
    cursorEl._y = py;
    cursorEl.classList.add("visible");

    const accent =
      event === "scroll"
        ? "#6366f1"
        : event === "type" || event === "fill"
          ? "#10b981"
          : event === "key"
            ? "#a78bfa"
            : "#38bdf8";

    if (dist > 6) {
      const midX = (prevX + px) / 2;
      const midY = (prevY + py) / 2;
      const arc = Math.min(48, dist * 0.16) * (dx >= 0 ? -1 : 1);
      const cx = midX + (-dy / dist) * arc;
      const cy = midY + (dx / dist) * arc;
      spawnTrail(layer, prevX, prevY, cx, cy, px, py, accent);
      const startTime = performance.now();
      const duration = Math.max(140, Math.min(360, 110 + dist * 0.4));
      const token = (cursorEl._moveToken = (cursorEl._moveToken || 0) + 1);
      const step = (now) => {
        if (cursorEl._moveToken !== token) return;
        const rawT = Math.min(1, (now - startTime) / duration);
        const t = 1 - Math.pow(1 - rawT, 3);
        const inv = 1 - t;
        const curX = inv * inv * prevX + 2 * inv * t * cx + t * t * px;
        const curY = inv * inv * prevY + 2 * inv * t * cy + t * t * py;
        const tilt = Math.max(-10, Math.min(10, (dx / Math.max(80, dist)) * 10)) * (1 - rawT);
        cursorEl.style.transform = `translate3d(${curX.toFixed(1)}px, ${curY.toFixed(1)}px, 0) rotate(${tilt.toFixed(1)}deg)`;
        if (rawT < 1) requestAnimationFrame(step);
        else cursorEl.style.transform = `translate3d(${px.toFixed(1)}px, ${py.toFixed(1)}px, 0)`;
      };
      requestAnimationFrame(step);
    } else {
      cursorEl.style.transform = `translate3d(${px.toFixed(1)}px, ${py.toFixed(1)}px, 0)`;
    }

    clearTimeout(cursorEl._hideTimer);
    cursorEl._hideTimer = setTimeout(() => cursorEl.classList.remove("visible"), 4500);

    if (event === "click" || event === "right_click" || event === "double_click") {
      const spawn = () => {
        const ripple = document.createElement("div");
        ripple.className = "click-ripple";
        ripple.style.left = `${px.toFixed(1)}px`;
        ripple.style.top = `${py.toFixed(1)}px`;
        layer.appendChild(ripple);
        setTimeout(() => ripple.remove(), 460);
      };
      spawn();
      if (event === "double_click") setTimeout(spawn, 150);
    }
  }

  function reconcile() {
    updateCounts();
    const list = filteredGuis();
    const wanted = new Set(list.map((g) => g.name));

    for (const child of Array.from(grid.children)) {
      if (!wanted.has(child.dataset.name)) {
        child.remove();
      }
    }

    for (const gui of list) {
      let tile = grid.querySelector(`.tile[data-name="${CSS.escape(gui.name)}"]`);
      if (!tile) {
        tile = createTile(gui);
        grid.appendChild(tile);
      } else {
        patchTile(tile, gui);
      }
    }

    emptyEl.style.display = list.length ? "none" : "block";
  }

  function openModal(name) {
    const gui = state.guis.get(name);
    if (!gui) return;
    modalTitle.textContent = `${gui.name} (${gui.display}) · ${tileMetaText(gui)}`;
    modalFrame.src = gui.novnc_url;
    modalRaw.href = gui.novnc_url;
    modal.classList.add("open");
  }

  function closeModal() {
    modal.classList.remove("open");
    modalFrame.src = "about:blank";
  }

  document.getElementById("modal-close").addEventListener("click", closeModal);
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && modal.classList.contains("open")) closeModal();
  });

  document.querySelectorAll(".filters button").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".filters button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.filter = btn.dataset.filter;
      reconcile();
    });
  });

  btnMode.addEventListener("click", () => {
    state.mode = state.mode === "vnc" ? "snap" : "vnc";
    btnMode.textContent = `mode: ${state.mode}`;
    for (const tile of Array.from(grid.children)) {
      const gui = state.guis.get(tile.dataset.name);
      if (gui) mountMedia(tile, gui);
    }
    syncSnapLoop();
  });

  function syncSnapLoop() {
    clearInterval(state.snapTimer);
    if (state.mode !== "snap") return;
    state.snapTimer = setInterval(() => {
      for (const tile of Array.from(grid.children)) {
        const img = tile.querySelector("img.live-shot");
        if (img) {
          const name = tile.dataset.name;
          img.src = snapSrc(name);
        }
      }
    }, state.snapIntervalMs);
  }

  document.getElementById("btn-master").addEventListener("click", async () => {
    await fetch("/api/guis", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: "master", is_master: true, from_master: false }),
    });
  });

  document.getElementById("btn-new").addEventListener("click", async () => {
    await fetch("/api/guis", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ from_master: true }),
    });
  });

  function connectSSE() {
    const es = new EventSource("/api/events");
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "snapshot") {
          state.guis.clear();
          for (const g of msg.guis || []) state.guis.set(g.name, g);
          reconcile();
        } else if (msg.session) {
          state.guis.set(msg.session.name, msg.session);
          reconcile();
        } else if (msg.type === "session_stopped" && msg.name) {
          state.guis.delete(msg.name);
          reconcile();
        } else if (msg.type === "cursor" && msg.name) {
          applyCursor(msg.name, msg.x, msg.y, msg.event, msg.click_seq);
        }
      } catch (_) {}
    };
    es.onerror = () => {
      es.close();
      setTimeout(connectSSE, 2000);
    };
  }

  async function boot() {
    try {
      const res = await fetch("/api/guis");
      const data = await res.json();
      state.guis.clear();
      for (const g of data.guis || []) state.guis.set(g.name, g);
      if (data.resources) renderHostStats(data.resources);
      reconcile();
      for (const g of data.guis || []) {
        if (g.cursor && (g.cursor.x > 0 || g.cursor.y > 0)) {
          applyCursor(g.name, g.cursor.x, g.cursor.y, g.cursor.last_event, g.cursor.click_seq);
        }
      }
    } catch (_) {}
    if (urlParams.get("sse") !== "0") {
      connectSSE();
    }
  }

  boot();
})();
