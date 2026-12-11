// Graphs: pick any measurements and plot them together, against swing time or against each other.
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const COLORS = ["#f5c518", "#4fb3ff", "#ff6b5e", "#6fdc8c", "#c792ea", "#ff9f43", "#5ee0d0", "#f78fb3"];
  const P_ORDER = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "P10"];
  const VIEW_NAME = { "face-on": "Face on", "down-the-line": "Down the line" };
  const U = []; for (let u = 1; u <= 10.0001; u += 0.02) U.push(Math.round(u * 100) / 100);
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const sv = (tag, attrs, text) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (text != null) e.textContent = text; return e; };
  const S = () => window.MotionLab.state;

  let st = { sel: ["face-on:chest_turn", "face-on:pelvis_sway"], x: "time", rory: false, open: true };
  try { const saved = JSON.parse(localStorage.getItem("lab.graphs") || "null"); if (saved && Array.isArray(saved.sel)) st = Object.assign(st, saved); } catch (e) {}
  const save = () => { try { localStorage.setItem("lab.graphs", JSON.stringify(st)); } catch (e) {} };

  // Comparison swing (follows the Compare tab selection), loaded only when asked for
  const model = { clip: null, views: {}, state: "idle" };
  function swingsList() {
    const ML = window.MotionLab;
    return (ML && ML.getSwings && ML.getSwings()) || [];
  }
  function compareClip() {
    const ML = window.MotionLab, sw = S().swing;
    if (!sw) return null;
    if (ML && ML.getCompareClip) {
      const c = ML.getCompareClip();
      if (c) return c;
    }
    if (window.Compare && window.Compare.modelName) {
      const c = window.Compare.modelName();
      if (c) return c;
    }
    return /iron|wedge/i.test([sw.title, sw.clip, sw.club].join(" ")) ? "rory-iron" : "rory-sim";
  }
  function compareFullTitle(clip) {
    if (!clip) return "Model";
    const s = swingsList().find((x) => x.clip === clip);
    if (s) return s.title || [s.person, s.name].filter(Boolean).join(" · ") || clip;
    if (window.Compare && window.Compare.modelTitle && window.Compare.modelName && window.Compare.modelName() === clip) {
      return window.Compare.modelTitle();
    }
    if (/^rory-/i.test(clip)) return "Rory McIlroy";
    return clip;
  }
  function compareShortName(clip) {
    if (!clip) return "Model";
    const list = swingsList();
    const s = list.find((x) => x.clip === clip);
    const sw = S().swing;
    const mine = sw ? list.find((x) => x.clip === sw.clip) : null;
    let label = "";
    if (s) {
      if (mine && s.person && mine.person && s.person.toLowerCase() === mine.person.toLowerCase()) {
        label = s.name || s.title || clip;
      } else {
        label = s.person ? s.person.split(" ")[0] : (s.name || s.title || clip);
      }
    } else if (/^rory-/i.test(clip)) {
      label = "Rory";
    } else {
      label = clip;
    }
    return label.length > 18 ? label.slice(0, 17) + "…" : label;
  }
  function loadModel(clip) {
    if (!clip) return;
    if (model.clip === clip && model.state !== "idle") return;
    model.clip = clip; model.state = "loading"; model.views = {};
    const reqClip = clip;
    Promise.all(Object.keys(VIEW_NAME).map((v) => fetch("/out/" + reqClip + "/" + v + "/result.json", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null)).catch(() => null).then((d) => { if (d && model.clip === reqClip) model.views[v] = d; })))
      .then(() => { if (model.clip === reqClip) { model.state = "ready"; sync(); } });
  }

  // every swing is put on the same clock: 1 at P1 up to 10 at P10, so two videos or two golfers line up
  function sample(result, id) {
    const m = result && result.measurements.find((q) => q.id === id);
    if (!m) return null;
    const fr = P_ORDER.map((p) => (result.positions.find((q) => q.p === p) || {}).frame);
    if (fr.some((f) => f == null)) return null;
    const vals = U.map((u) => {
      const i = Math.min(8, Math.floor(u) - 1), t = u - 1 - i, f = fr[i] + t * (fr[i + 1] - fr[i]);
      const a = Math.floor(f), b = Math.min(m.series.length - 1, a + 1), va = m.series[a], vb = m.series[b];
      if (va == null || vb == null) return va == null ? (f - a > 0.5 ? vb : null) : va;
      return va + (f - a) * (vb - va);
    });
    return { m, vals };
  }
  function allVars() {
    const out = [];
    for (const v of Object.keys(VIEW_NAME)) {
      const r = S().views[v];
      if (r) for (const m of r.measurements) out.push({ key: v + ":" + m.id, view: v, m });
    }
    return out;
  }
  function nice(lo, hi, n) {
    if (!isFinite(lo) || !isFinite(hi)) { lo = 0; hi = 1; }
    if (!(hi > lo)) { lo -= 1; hi += 1; }
    const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
    const raw = (hi - lo) / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map((k) => k * mag).find((s) => s >= raw) || mag || 1;
    const a = Math.floor(lo / step) * step, b = Math.ceil(hi / step) * step, ticks = [];
    for (let t = a; t <= b + step * 0.001; t += step) ticks.push(Math.round(t / step) * step);
    return { lo: a, hi: b, ticks, dec: Math.max(0, Math.min(3, (String(Number(step.toPrecision(3))).split(".")[1] || "").length)) };
  }
  const unitWord = (u) => (u === "in" ? "inches" : "degrees");
  const fmt = (v, u) => (v == null ? "—" : (u === "in" ? v.toFixed(1) + " in" : Math.round(v) + "°"));

  const frames = (r) => P_ORDER.map((p) => (r.positions.find((q) => q.p === p) || {}).frame);
  function uOfFrame() {
    const r = S().views[S().view]; if (!r) return null;
    const fr = frames(r), f = S().frame; if (fr.some((x) => x == null)) return null;
    if (f <= fr[0]) return 1; if (f >= fr[9]) return 10;
    for (let i = 0; i < 9; i++) if (f <= fr[i + 1]) return i + 1 + (f - fr[i]) / Math.max(1, fr[i + 1] - fr[i]);
    return 10;
  }
  function frameOfU(u) {
    const fr = frames(S().views[S().view]); const i = Math.min(8, Math.floor(u) - 1);
    return Math.round(fr[i] + (u - 1 - i) * (fr[i + 1] - fr[i]));
  }
  const colorOf = (key) => { const i = st.sel.indexOf(key); return i < 0 ? null : COLORS[i]; };
  function toggle(key) {
    if (st.sel.includes(key)) st.sel = st.sel.filter((k) => k !== key);
    else if (st.sel.length < COLORS.length) st.sel.push(key);
    st.open = true; save(); window.MotionLab.render();
  }

  let sig = "", live = null;   // live = how to move the "you are here" marker without redrawing
  function sync() {
    const host = $("gdock");
    if (!host || !S().swing) return;
    const cmpClip = compareClip();
    const cmpLabel = cmpClip ? compareShortName(cmpClip) : "";
    const now = [S().swing.clip, cmpClip || "", cmpLabel, st.sel.join(","), st.x, st.rory, st.open, model.state, model.clip, host.clientWidth, window.innerHeight, graphH(),
      Object.keys(VIEW_NAME).map((v) => (S().views[v] ? frames(S().views[v]).join(".") : "")).join("|")].join("~");
    if (now !== sig) { sig = now; render(); }
    if (live) live(uOfFrame());
  }

  function render() {
    const host = $("gdock");
    if (!host || !S().swing) return;
    live = null;
    const vars = allVars();
    st.sel = st.sel.filter((k) => vars.some((v) => v.key === k));
    if (st.x !== "time" && !vars.some((v) => v.key === st.x)) st.x = "time";
    const cmpClip = compareClip();
    const canCmp = !!(cmpClip && cmpClip !== S().swing.clip);
    const cmpLabel = canCmp ? compareShortName(cmpClip) : "";
    const cmpTitle = canCmp ? compareFullTitle(cmpClip) : "";
    if (st.rory && canCmp && st.open) loadModel(cmpClip);
    const cmpReady = st.rory && canCmp && model.state === "ready" && model.clip === cmpClip;
    host.textContent = "";
    host.classList.toggle("shut", !st.open);

    const series = st.sel.map((k, i) => {
      const [v, id] = k.split(":");
      const mine = sample(S().views[v], id);
      const other = cmpReady ? sample(model.views[v], id) : null;
      return mine && { key: k, view: v, color: COLORS[i], m: mine.m, vals: mine.vals, rory: other && other.vals };
    }).filter(Boolean);
    const units = []; for (const s of series) if (!units.includes(s.m.unit)) units.push(s.m.unit);

    const bar = el("div", "gr-bar");
    bar.append(el("span", "kicker", "GRAPH"));
    const legend = el("div", "gr-legend");
    for (const s of series) {
      const it = el("button", "gr-leg"); it.title = "Take " + s.m.label + " off the graph";
      const dot = el("i"); dot.style.background = s.color;
      it.append(dot, el("b", null, s.m.label), el("span", null, (s.view === "face-on" ? "FO" : "DTL") + (units.length > 1 ? " · " + (units.indexOf(s.m.unit) === 0 ? "left" : "right") : "")), el("em", null, "×"));
      it.addEventListener("click", () => toggle(s.key));
      legend.append(it);
    }
    if (!series.length) legend.append(el("span", "gr-hint", "Click any measurement on the right to graph it. Switch between Face on and Down the line to mix both."));
    bar.append(legend);
    if (st.open && series.length) {
      const xl = el("label", "gr-ctl"); xl.append(el("span", null, "Across the bottom"));
      const xs = el("select");
      const o0 = el("option", null, "Swing time, P1 to P10"); o0.value = "time"; xs.append(o0);
      for (const q of vars) { const o = el("option", null, q.m.label + " (" + VIEW_NAME[q.view].toLowerCase() + ")"); o.value = q.key; xs.append(o); }
      xs.value = st.x; xs.addEventListener("change", () => { st.x = xs.value; save(); sync(); });
      xl.append(xs); bar.append(xl);
      if (canCmp) {
        const rl = el("label", "gr-ctl gr-check"); const rc = el("input"); rc.type = "checkbox"; rc.checked = st.rory;
        rc.addEventListener("change", () => { st.rory = rc.checked; save(); sync(); });
        rl.append(rc, el("span", null, "Compare: " + cmpLabel));
        rl.title = "Lay " + cmpTitle + " over the graph, dashed (change comparison swing on the Data tab)";
        bar.append(rl);
      }
      const clr = el("button", "pill", "Clear"); clr.addEventListener("click", () => { st.sel = []; st.x = "time"; save(); window.MotionLab.render(); });
      bar.append(clr);
    }
    const hide = el("button", "pill", st.open ? "Hide graph" : "Show graph");
    hide.addEventListener("click", () => { st.open = !st.open; save(); window.MotionLab.render(); });
    bar.append(hide);
    host.append(bar);
    if (!st.open || !series.length) return;
    const wrap = el("div", "gr-wrap");
    host.append(wrap);
    draw(wrap, series, units, cmpReady, cmpLabel);
  }

  // graph height: what was dragged to (window.LabLayout.graphH), or a share of the window
  function graphH() { const L = window.LabLayout; return Math.round(L && L.graphH ? L.graphH : Math.max(170, Math.min(260, window.innerHeight * 0.26))); }
  function draw(wrap, series, units, cmpReady, cmpLabel) {
    const W = Math.max(520, wrap.clientWidth - 8), H = graphH();
    const two = units.length > 1, L = 58, R = two ? 58 : 20, T = st.x === "time" ? 26 : 12, B = st.x === "time" ? 28 : 40;
    const svg = sv("svg", { viewBox: "0 0 " + W + " " + H, width: W, height: H, class: "gr-svg" });
    const xy = st.x !== "time";
    let xvals = null, xm = null, xr = null;
    if (xy) {
      const [v, id] = st.x.split(":"); const sx = sample(S().views[v], id);
      if (!sx) { st.x = "time"; return render(); }
      xvals = sx.vals; xm = sx.m;
      if (cmpReady) { const r = sample(model.views[v], id); xr = r && r.vals; }
    }
    // scales: one per unit, left then right
    const ax = {};
    units.slice(0, 2).forEach((u, i) => {
      const vs = [];
      for (const s of series) if (s.m.unit === u) for (const arr of [s.vals, s.rory]) if (arr) for (const v of arr) if (v != null && isFinite(v)) vs.push(v);
      const lo = vs.length ? Math.min.apply(null, vs) : 0;
      const hi = vs.length ? Math.max.apply(null, vs) : 1;
      const n = nice(lo, hi, 6);
      ax[u] = Object.assign(n, { side: i, y: (v) => T + (H - T - B) * (1 - (v - n.lo) / (n.hi - n.lo)) });
    });
    let X, xt;
    if (xy) {
      const vs = xvals.concat(xr || []).filter((v) => v != null && isFinite(v));
      const xlo = vs.length ? Math.min.apply(null, vs) : 0;
      const xhi = vs.length ? Math.max.apply(null, vs) : 1;
      xt = nice(xlo, xhi, 8);
      X = (v) => L + (W - L - R) * ((v - xt.lo) / (xt.hi - xt.lo));
    } else X = (u) => L + (W - L - R) * ((u - 1) / 9);

    // the three parts of the swing, tinted and named
    if (!xy) {
      for (const [a, b, cls, name] of [[1, 4, "back", "BACKSWING"], [4, 7, "down", "DOWNSWING"], [7, 10, "through", "FOLLOW-THROUGH"]]) {
        svg.append(sv("rect", { x: X(a), y: T, width: X(b) - X(a), height: H - T - B, class: "gr-phase " + cls }));
        svg.append(sv("text", { x: X(a) + 8, y: T - 9, class: "gr-phase-l " + cls }, name));
      }
    }
    // grid and axes
    const first = ax[units[0]];
    for (const t of first.ticks) svg.append(sv("line", { x1: L, x2: W - R, y1: first.y(t), y2: first.y(t), class: t === 0 ? "gr-zero" : "gr-grid" }));
    units.slice(0, 2).forEach((u) => {
      const a = ax[u];
      for (const t of a.ticks) svg.append(sv("text", { x: a.side ? W - R + 8 : L - 8, y: a.y(t) + 4, class: "gr-tick", "text-anchor": a.side ? "start" : "end" }, t.toFixed(a.dec) + (u === "in" ? "" : "°")));
      svg.append(sv("text", { x: a.side ? W - 14 : 14, y: T + (H - T - B) / 2, class: "gr-axis", "text-anchor": "middle", transform: "rotate(" + (a.side ? 90 : -90) + " " + (a.side ? W - 14 : 14) + " " + (T + (H - T - B) / 2) + ")" }, unitWord(u)));
      if (a.side && a.lo < 0 && a.hi > 0) svg.append(sv("line", { x1: L, x2: W - R, y1: a.y(0), y2: a.y(0), class: "gr-zero2" }));
    });
    if (xy) {
      for (const t of xt.ticks) {
        svg.append(sv("line", { x1: X(t), x2: X(t), y1: T, y2: H - B, class: t === 0 ? "gr-zero" : "gr-grid" }));
        svg.append(sv("text", { x: X(t), y: H - B + 18, class: "gr-tick", "text-anchor": "middle" }, t.toFixed(xt.dec) + (xm.unit === "in" ? "" : "°")));
      }
      svg.append(sv("text", { x: L + (W - L - R) / 2, y: H - 6, class: "gr-axis", "text-anchor": "middle" }, xm.label + ", " + unitWord(xm.unit)));
    } else {
      P_ORDER.forEach((p, i) => {
        svg.append(sv("line", { x1: X(i + 1), x2: X(i + 1), y1: T, y2: H - B, class: p === "P7" ? "gr-pline hit" : "gr-pline" }));
        svg.append(sv("text", { x: X(i + 1), y: H - B + 18, class: "gr-tick" + (p === "P7" ? " hit" : ""), "text-anchor": "middle" }, p));
      });
    }

    // lines
    const path = (xs, ys, Y) => {
      let d = "", pen = false;
      for (let i = 0; i < ys.length; i++) {
        const xv = xs ? xs[i] : U[i];
        if (ys[i] == null || xv == null) { pen = false; continue; }
        d += (pen ? "L" : "M") + X(xv).toFixed(1) + " " + Y(ys[i]).toFixed(1); pen = true;
      }
      return d;
    };
    for (const s of series) {
      const Y = ax[s.m.unit] ? ax[s.m.unit].y : null; if (!Y) continue;
      if (s.rory) svg.append(sv("path", { d: path(xy ? (xr || null) : null, s.rory, Y), class: "gr-line rory", stroke: s.color }));
      if (xy && series.length === 1) {
        // one line: colour the backswing, downswing and follow-through apart
        [[0, 150, "#4fb3ff"], [150, 300, "#ff6b5e"], [300, 450, "#8a8c84"]].forEach(([a, b, c]) =>
          svg.append(sv("path", { d: path(xvals.slice(a, b + 1), s.vals.slice(a, b + 1), Y), class: "gr-line", stroke: c })));
      } else {
        if (!xy && series.length === 1) {
          const defs = sv("defs", {}), lg = sv("linearGradient", { id: "grArea", x1: 0, x2: 0, y1: 0, y2: 1 });
          lg.append(sv("stop", { offset: 0, "stop-color": s.color, "stop-opacity": 0.28 }), sv("stop", { offset: 1, "stop-color": s.color, "stop-opacity": 0 }));
          defs.append(lg); svg.append(defs);
          const a = ax[s.m.unit], base = Y(a.lo <= 0 && a.hi >= 0 ? 0 : a.lo);
          let d = "", start = null, last = null;
          const close = () => { if (start != null) d += "L" + X(last).toFixed(1) + " " + base.toFixed(1) + "Z"; start = null; };
          U.forEach((u, i) => {
            const v = s.vals[i];
            if (v == null) return close();
            d += (start == null ? "M" + X(u).toFixed(1) + " " + base.toFixed(1) + "L" : "L") + X(u).toFixed(1) + " " + Y(v).toFixed(1);
            if (start == null) start = u; last = u;
          });
          close();
          svg.append(sv("path", { d, fill: "url(#grArea)", stroke: "none" }));
        }
        svg.append(sv("path", { d: path(xvals, s.vals, Y), class: "gr-line", stroke: s.color }));
      }
      if (xy) P_ORDER.forEach((p, i) => {
        const k = U.indexOf(i + 1), xv = xvals[k], yv = s.vals[k];
        if (xv == null || yv == null) return;
        svg.append(sv("circle", { cx: X(xv), cy: Y(yv), r: 9, fill: "#101110", stroke: series.length === 1 ? "#e9e9e2" : s.color, "stroke-width": 2 }));
        svg.append(sv("text", { x: X(xv), y: Y(yv) + 3.5, class: "gr-pdot", "text-anchor": "middle" }, String(i + 1)));
      });
    }

    // "you are here": follows the video
    const tip = el("div", "gr-tip"); tip.hidden = true;
    if (!xy) {
      const here = sv("line", { y1: T, y2: H - B, class: "gr-here" }); svg.append(here);
      const hd = series.map((s) => { const c = sv("circle", { r: 5, fill: s.color, stroke: "#101110", "stroke-width": 2 }); svg.append(c); return c; });
      // a small tag beside each dot with the value right now
      const tags = series.map((s) => {
        const g = sv("g", { class: "gr-tag" }), r = sv("rect", { height: 18, rx: 5, y: -9, stroke: s.color }), t = sv("text", { x: 7, y: 4, fill: s.color });
        g.append(r, t); svg.append(g); return { g, r, t };
      });
      live = (u) => {
        if (u == null) return;
        const k = Math.round((u - 1) / 0.02);
        here.setAttribute("x1", X(u)); here.setAttribute("x2", X(u));
        const spots = [];
        series.forEach((s, i) => {
          const v = s.vals[k], Y = ax[s.m.unit] && ax[s.m.unit].y;
          if (v == null || !Y) { hd[i].setAttribute("visibility", "hidden"); tags[i].g.setAttribute("visibility", "hidden"); }
          else {
            hd[i].setAttribute("cx", X(u)); hd[i].setAttribute("cy", Y(v)); hd[i].setAttribute("visibility", "visible");
            const txt = fmt(v, s.m.unit), wd = txt.length * 6.7 + 14;
            tags[i].t.textContent = txt; tags[i].r.setAttribute("width", wd);
            spots.push({ i, y: Y(v), wd });
          }
        });
        // keep the tags from sitting on top of each other
        spots.sort((a, b) => a.y - b.y);
        for (let j = 1; j < spots.length; j++) if (spots[j].y - spots[j - 1].y < 20) spots[j].y = spots[j - 1].y + 20;
        const over = spots.length ? spots[spots.length - 1].y - (H - B - 10) : 0;
        for (const sp of spots) {
          const yy = Math.max(T + 10, sp.y - Math.max(0, over));
          const left = X(u) + 10 + sp.wd > W - R;
          tags[sp.i].g.setAttribute("transform", "translate(" + (left ? X(u) - 10 - sp.wd : X(u) + 10) + " " + yy + ")");
          tags[sp.i].g.setAttribute("visibility", "visible");
        }
      };
      // click or drag on the graph moves the video
      const uAt = (e) => { const box = svg.getBoundingClientRect(), px = (e.clientX - box.left) * (W / box.width); return Math.min(10, Math.max(1, 1 + (9 * (px - L)) / (W - L - R))); };
      let drag = false;
      svg.addEventListener("pointerdown", (e) => { drag = true; svg.setPointerCapture(e.pointerId); window.MotionLab.setFrame(frameOfU(uAt(e))); });
      svg.addEventListener("pointerup", () => { drag = false; });
      svg.addEventListener("pointermove", (e) => {
        const u = uAt(e), k = Math.round((u - 1) / 0.02);
        if (drag) window.MotionLab.setFrame(frameOfU(u));
        tip.textContent = "";
        const near = Math.round(u), exact = Math.abs(u - near) < 0.06;
        tip.append(el("b", null, exact ? "P" + near : "between P" + Math.floor(u) + " and P" + Math.min(10, Math.floor(u) + 1)));
        series.forEach((s) => {
          const row = el("div"); const d = el("i"); d.style.background = s.color;
          row.append(d, el("span", null, s.m.label + "  " + fmt(s.vals[k], s.m.unit) + (s.rory ? "   " + cmpLabel + " " + fmt(s.rory[k], s.m.unit) : "")));
          tip.append(row);
        });
        tip.hidden = false;
        const wb = wrap.getBoundingClientRect(); let lx = e.clientX - wb.left + 16; if (lx + 250 > wb.width) lx = e.clientX - wb.left - 250;
        tip.style.left = lx + "px"; tip.style.top = Math.max(4, Math.min(wb.height - 30 - 20 * series.length, e.clientY - wb.top - 20)) + "px";
      });
      svg.addEventListener("pointerleave", () => { tip.hidden = true; });
      svg.style.cursor = "ew-resize";
    } else {
      const hd = series.map((s) => { const c = sv("circle", { r: 6, fill: "#f5c518", stroke: "#101110", "stroke-width": 2 }); svg.append(c); return c; });
      live = (u) => {
        if (u == null) return;
        const k = Math.round((u - 1) / 0.02), xv = xvals[k];
        series.forEach((s, i) => {
          const v = s.vals[k], Y = ax[s.m.unit] && ax[s.m.unit].y;
          if (v == null || xv == null || !Y) hd[i].setAttribute("visibility", "hidden");
          else { hd[i].setAttribute("cx", X(xv)); hd[i].setAttribute("cy", Y(v)); hd[i].setAttribute("visibility", "visible"); }
        });
      };
    }
    wrap.append(svg, tip);
  }

  window.Graphs = { sync, toggle, colorOf, state: () => st, set: (o) => { Object.assign(st, o); save(); window.MotionLab.render(); } };
})();
