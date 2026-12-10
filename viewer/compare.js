// Compare screen: the open swing beside Rory, same camera view, at one P position at a time.
(function () {
  "use strict";
  // Rory's iron swing is the model for iron swings, his driver swing for everything else
  const MODELS = { iron: "rory-iron", driver: "rory-sim" };
  const isIron = (sw) => /iron|wedge/i.test([sw.title, sw.clip, sw.club].join(" "));
  const modelFor = (sw) => (isIron(sw) ? MODELS.iron : MODELS.driver);
  const YELLOW = "#f5c518";
  const P_ORDER = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "P10"];
  const model = {};            // view -> Rory's result.json, "loading" or "missing"
  let pick = "P4";
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const S = () => window.MotionLab.state;

  function loadModel(name, view) {
    const key = name + "/" + view;
    if (model[key]) return;
    model[key] = "loading";
    fetch("/out/" + key + "/result.json", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null)).catch(() => null)
      .then((d) => { model[key] = d || "missing"; window.MotionLab.render(); });
    window.MotionLab.loadHanded(name).then(() => window.MotionLab.render());
  }

  // ---------- figures ----------
  const RORY_BLUE = "#6fc3ff";
  let mode = "side";             // "side" = two panels, "over" = both golfers on one
  try { if (localStorage.getItem("lab.compare.mode") === "over") mode = "over"; } catch (e) {}

  function prep(canvas) {
    const w = canvas.clientWidth, h = canvas.clientHeight, dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    const c = canvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0);
    c.clearRect(0, 0, w, h);
    // studio floor: a lit patch under the golfer, a horizon line and a few depth lines
    const ground = h * 0.88;
    let g = c.createRadialGradient(w / 2, ground, 10, w / 2, ground, w * 0.55);
    g.addColorStop(0, "rgba(245,197,24,0.07)"); g.addColorStop(1, "rgba(245,197,24,0)");
    c.fillStyle = g; c.fillRect(0, 0, w, h);
    g = c.createLinearGradient(0, ground, 0, h);
    g.addColorStop(0, "#232a1f"); g.addColorStop(1, "#151a13");
    c.fillStyle = g; c.fillRect(0, ground, w, h - ground);
    c.strokeStyle = "rgba(242,240,232,0.16)"; c.lineWidth = 1;
    c.beginPath(); c.moveTo(0, ground + 0.5); c.lineTo(w, ground + 0.5); c.stroke();
    return { c, w, h, ground };
  }
  // how to put one golfer on the canvas: feet on the ground line, centred, a set height tall
  // flip = -1 draws the golfer mirrored left to right (viewing only)
  function fit(r, p, w, h, ground, flip) {
    flip = flip || 1;
    const idx = {}; r.points.names.forEach((n, i) => (idx[n] = i));
    const frameOf = (name) => (r.positions.find((q) => q.p === name) || {}).frame;
    const f1 = frameOf("P1"), f = frameOf(p);
    const a = r.points.xy[f1], now = r.points.xy[f];
    if (!a || !now) return null;
    const g = (xy, n) => xy[idx[n]];
    // camera movement since address, measured off the golf ball, is taken out
    const shift = (r.camera && r.camera.shift_px_at && r.camera.shift_px_at[p]) || [0, 0];
    const feet = ["l_heel", "r_heel", "l_big_toe", "r_big_toe"].map((n) => g(a, n)).filter(Boolean);
    const floorY = Math.max.apply(null, feet.map((q) => q[1]));
    const midX = (g(a, "l_ankle")[0] + g(a, "r_ankle")[0]) / 2;
    const tall = floorY - g(a, "head")[1];
    const s = (h * 0.68) / tall;
    return {
      idx, a, now, st: r.points.state ? r.points.state[f] : null, bones: r.points.bones, size: tall * s,
      X: (q) => w / 2 + flip * (q[0] + shift[0] - midX) * s, Y: (q) => ground + (q[1] + shift[1] - floorY) * s,
      X0: (q) => w / 2 + flip * (q[0] - midX) * s, Y0: (q) => ground + (q[1] - floorY) * s,
      hipX: w / 2 + flip * ((g(a, "l_hip")[0] + g(a, "r_hip")[0]) / 2 - midX) * s,
    };
  }
  function drawFigure(canvas, r, p, color, flip) {
    const { c, w, h, ground } = prep(canvas);
    const F = fit(r, p, w, h, ground, flip);
    if (!F) return;
    // where the hips were at address
    c.save();
    c.strokeStyle = "rgba(242,240,232,0.3)"; c.setLineDash([4, 5]); c.lineWidth = 1;
    c.beginPath(); c.moveTo(F.hipX, h * 0.08); c.lineTo(F.hipX, h - 6); c.stroke();
    c.setLineDash([]);
    c.fillStyle = "rgba(242,240,232,0.55)"; c.font = "500 11px Inter, sans-serif";
    c.fillText("hips at address", F.hipX + 8, h - 10);
    c.restore();
    // address pose, faint, behind
    if (p !== "P1") window.LabFigure.draw(c, F.a, null, F.idx, F.bones, F.X0, F.Y0, { ghost: true, color: "rgba(242,240,232,0.2)", size: F.size });
    window.LabFigure.draw(c, F.now, F.st, F.idx, F.bones, F.X, F.Y, { size: F.size, color });
  }
  // both golfers on one stage, scaled to the same height, feet in the same place
  function drawOverlay(canvas, mine, rory, p, flipMine, flipRory) {
    const { c, w, h, ground } = prep(canvas);
    const A = fit(rory, p, w, h, ground, flipRory), B = fit(mine, p, w, h, ground, flipMine);
    if (A) window.LabFigure.draw(c, A.now, A.st, A.idx, A.bones, A.X, A.Y, { size: A.size, color: RORY_BLUE, dots: false, weight: 0.9 });
    if (B) window.LabFigure.draw(c, B.now, B.st, B.idx, B.bones, B.X, B.Y, { size: B.size });
  }

  // ---------- words ----------
  const fmt = (v, unit) => (v == null ? "—" : unit === "in" ? (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(1) + " in" : Math.round(v) + "°");
  function gapWords(m, d) {
    const big = Math.abs(d), n = m.unit === "in" ? big.toFixed(1) + " in" : Math.round(big) + "°";
    if ((m.unit === "in" && big < 0.25) || (m.unit !== "in" && big < 1.5)) return "about the same";
    const sub = (m.sub || "").toLowerCase(), id = m.id;
    let w;
    if (id.includes("sway")) w = d > 0 ? "more toward the target" : "less toward the target";
    else if (id.includes("lift")) w = d > 0 ? "higher" : "lower";
    else if (id === "shaft_lean") w = d > 0 ? "more forward lean" : "less forward lean";
    else if (id === "lead_wrist") w = d > 0 ? "more bowed" : "more cupped";
    else if (id === "wrist_hinge" || id === "arm_shaft") w = d > 0 ? "less hinge" : "more hinge";
    else if (id.includes("thrust")) w = d > 0 ? "more toward the ball" : "more away from the ball";
    else if (sub.includes("straight")) w = d > 0 ? "straighter" : "more bent";
    else if (id.includes("turn")) w = d > 0 ? "more open" : "more shut";
    else w = d > 0 ? "more" : "less";
    return (m.trust === "Rough" ? "about " : "") + n + " " + w;
  }

  // ---------- screen ----------
  function render() {
    const st = S(), host = $("cmp");
    if (!host || !st.swing) return;
    const view = st.view, mine = st.views[view];
    const MODEL = modelFor(st.swing);
    loadModel(MODEL, view);
    const rory = model[MODEL + "/" + view];
    host.textContent = "";
    const isModel = st.swing.clip === MODEL;
    const head = el("div", "cmp-head");
    const h1 = el("h2", "cmp-title");
    h1.append(el("b", null, isModel ? "Rory" : "Student"), el("span", null, " beside "), el("b", null, "Rory"));
    head.append(h1, el("p", "cmp-note", "Same camera view only. Each swing is shown at its own " + pick + " frame, so " + pick + " lines up with " + pick + ". The grey line and faint figure are where each golfer stood at address."));
    host.append(head);
    if (!rory || rory === "loading") { host.append(el("p", "cmp-wait", "Loading Rory…")); return; }
    if (rory === "missing" || !mine) { host.append(el("p", "cmp-wait", "Rory's swing is not on this computer yet, so there is nothing to compare with.")); return; }

    // P picker
    const bar = el("div", "cmp-ps");
    for (const p of P_ORDER) {
      const b = el("button", "cmp-p" + (p === pick ? " on" : ""), p);
      b.title = (mine.positions.find((q) => q.p === p) || {}).name || p;
      b.addEventListener("click", () => { pick = p; render(); });
      bar.append(b);
    }
    const pname = (mine.positions.find((q) => q.p === pick) || {}).name || "";
    bar.append(el("span", "cmp-pname", pname));
    host.append(bar);

    // side by side, or one on top of the other
    const sw = el("div", "cmp-mode");
    for (const [k, label] of [["side", "Side by side"], ["over", "Overlaid"]]) {
      const bt = el("button", k === mode ? "on" : "", label);
      bt.addEventListener("click", () => { mode = k; try { localStorage.setItem("lab.compare.mode", k); } catch (e) {} render(); });
      sw.append(bt);
    }
    bar.append(sw);

    // Each golfer is drawn as filmed unless flipped. The open swing follows the Mirror switch;
    // Rory is turned to whichever hand the open swing is shown as, so the two line up.
    const ML = window.MotionLab, myHand = ML.handedOf(st.swing.clip), roryHand = ML.handedOf(MODEL);
    const shown = ML.shownHand(), flipMine = st.mirror ? -1 : 1, flipRory = isModel ? flipMine : roryHand === shown ? 1 : -1;
    if (!isModel && myHand !== roryHand) {
      const hb = el("div", "cmp-mode cmp-hand");
      hb.title = "You are " + myHand + "-handed and Rory is " + roryHand + "-handed. One of you is flipped left to right so you line up. Viewing only.";
      for (const hnd of [myHand, roryHand]) {
        const who = hnd === myHand ? "as you swing" : "as Rory swings";
        const bt = el("button", hnd === shown ? "on" : "", "Both " + hnd + "-handed");
        bt.title = "Show both swings " + hnd + "-handed (" + who + ")";
        bt.addEventListener("click", () => ML.setMirror(hnd !== myHand));
        hb.append(bt);
      }
      bar.append(hb);
    }
    const flippedWho = flipMine < 0 && !isModel ? "Your swing is flipped to " + shown + "-handed." : flipRory < 0 ? "Rory is flipped to " + shown + "-handed." : "";
    const viewChip = view === "face-on" ? "FACE ON" : "DOWN THE LINE";
    const myName = st.swing.title || "Student";
    const row = el("div", "cmp-row" + (mode === "over" ? " over" : ""));
    const panels = [];
    if (mode === "over") {
      const col = el("div", "cmp-col");
      const stage = el("div", "cmp-stage");
      const chips = el("div", "chips");
      chips.append(el("span", "chip", viewChip), el("span", "chip p-on", pick));
      const key = el("div", "cmp-key");
      const k1 = el("span", "k mine", myName), k2 = el("span", "k rory", "Rory McIlroy");
      key.append(k1, k2);
      const cv = el("canvas");
      stage.append(cv, chips, key);
      col.append(stage);
      row.append(col);
      if (flippedWho) chips.append(el("span", "chip", flippedWho.toUpperCase().replace(/\.$/, "")));
      panels.push(() => drawOverlay(cv, mine, rory, pick, flipMine, flipRory));
    } else {
      for (const [who, r, meta, color, fl] of [[myName, mine, mine.clip.capture_note, null, flipMine], ["Rory McIlroy", rory, "Model · " + (rory.clip.capture_note || ""), isModel ? null : RORY_BLUE, flipRory]]) {
        const col = el("div", "cmp-col");
        const top = el("div", "cmp-who");
        top.append(el("b", null, who), el("span", null, meta || ""));
        const stage = el("div", "cmp-stage");
        const chips = el("div", "chips");
        chips.append(el("span", "chip", viewChip), el("span", "chip p-on", pick));
        const cv = el("canvas");
        stage.append(cv, chips);
        col.append(top, stage);
        row.append(col);
        if (fl < 0) chips.append(el("span", "chip", "FLIPPED"));
        panels.push(() => drawFigure(cv, r, pick, color, fl));
      }
    }
    host.append(row);

    // measurement cards, biggest difference marked
    const cards = el("div", "cmp-cards");
    const scale = (m) => (m.unit === "in" ? 1.5 : 8);     // a gap this big counts as one "step" of difference
    const pairs = [];
    for (const m of mine.measurements) {
      const o = rory.measurements.find((x) => x.id === m.id);
      if (o) pairs.push([m, o]);
    }
    const rows = pairs.map(([m, o]) => {
      const a = m.at[pick], b = o.at[pick];
      const d = a == null || b == null ? null : a - b;
      return { m, o, a, b, d, weight: d == null || m.trust === "Rough" ? 0 : Math.abs(d) / scale(m) };
    });
    const top = rows.reduce((x, y) => (y.weight > (x ? x.weight : 0.5) ? y : x), null);
    for (const q of rows) {
      const card = el("div", "cmp-card" + (q === top ? " big" : ""));
      const t = el("div", "cmp-card-t");
      t.append(el("span", null, q.m.label + (q.m.trust === "Rough" ? " ≈" : "")), el("span", "trust " + q.m.trust.toLowerCase(), "● " + q.m.trust));
      const v = el("div", "cmp-card-v");
      v.append(el("b", null, fmt(q.a, q.m.unit)), el("span", null, "Rory " + fmt(q.b, q.m.unit)));
      card.append(t, v);
      // both golfers on one scale: the whole range either of them covers from P1 to P10
      if (q.a != null && q.b != null) {
        const all = P_ORDER.map((p) => q.m.at[p]).concat(P_ORDER.map((p) => q.o.at[p])).filter((x) => x != null);
        let lo = Math.min.apply(null, all), hi = Math.max.apply(null, all);
        if (hi - lo < scale(q.m)) { const mid = (lo + hi) / 2; lo = mid - scale(q.m) / 2; hi = mid + scale(q.m) / 2; }
        const at = (x) => 3 + ((x - lo) / (hi - lo)) * 94;
        const track = el("div", "cmp-bar");
        const gap = el("i", "gap"); gap.style.left = Math.min(at(q.a), at(q.b)) + "%"; gap.style.width = Math.abs(at(q.a) - at(q.b)) + "%";
        const rt = el("i", "r"); rt.style.left = at(q.b) + "%";
        const mt = el("i", "m"); mt.style.left = at(q.a) + "%";
        track.append(gap, rt, mt);
        card.append(track);
      }
      card.append(el("div", "cmp-card-d", q.d == null ? "not measured" : gapWords(q.m, q.d)));
      card.title = q.m.sub + (q.m.why ? " · " + q.m.why : "") + "\nYellow dot: this swing. Blue mark: Rory. The scale is the range the two cover from P1 to P10.";
      cards.append(card);
    }
    host.append(cards);

    // the whole swing at a glance: how far from Rory at every position
    if (!isModel && pairs.length) {
      const sec = el("div", "cmp-heat-wrap");
      const hh = el("div", "cmp-heat-h");
      hh.append(el("h3", null, "Difference from Rory, P1 to P10"), el("span", null, "Brighter means a bigger gap. Click a position to see it above."));
      const tb = el("table", "cmp-heat");
      const hr = tb.createTHead().insertRow();
      hr.append(el("th", "lead", ""));
      for (const p of P_ORDER) {
        const th = el("th", p === pick ? "on" : "", p);
        th.addEventListener("click", () => { pick = p; render(); });
        hr.append(th);
      }
      const body = tb.createTBody();
      for (const [m, o] of pairs) {
        const tr = body.insertRow();
        const name = el("td", "name", m.label + (m.trust === "Rough" ? " ≈" : ""));
        name.append(el("span", "u", m.unit === "in" ? " in" : " °"));
        tr.append(name);
        if (m.trust === "Rough") tr.classList.add("rough");
        for (const p of P_ORDER) {
          const a = m.at[p], b = o.at[p], d = a == null || b == null ? null : a - b;
          const td = el("td", "c" + (p === pick ? " on" : ""));
          if (d == null) { td.textContent = "—"; td.classList.add("na"); }
          else {
            const k = Math.min(1, Math.abs(d) / (scale(m) * 2.5));
            const inner = el("span", null, (d > 0 ? "+" : d < 0 ? "−" : "") + (m.unit === "in" ? Math.abs(d).toFixed(1) : Math.round(Math.abs(d))));
            inner.style.background = "rgba(245,197,24," + (k < 0.08 ? 0 : (0.1 + 0.75 * k) * (m.trust === "Rough" ? 0.55 : 1)).toFixed(3) + ")";
            if (k > 0.55 && m.trust !== "Rough") inner.classList.add("hot");
            td.append(inner);
            td.title = m.label + " at " + p + ": " + gapWords(m, d) + (/about the same/.test(gapWords(m, d)) ? " as Rory" : " than Rory");
          }
          td.addEventListener("click", () => { pick = p; render(); });
          tr.append(td);
        }
      }
      sec.append(hh, tb);
      host.append(sec);
    }
    const notes = [];
    if (!isModel && MODEL === MODELS.driver) notes.push("Rory is hitting a driver here.");
    if (!isModel && MODEL === MODELS.iron) notes.push("Rory is hitting an iron too. His face on and down the line videos are two different swings.");
    if (/not yet checked|rough guess/i.test(rory.markers_source || "")) notes.push("Rory's P positions on this swing were set from the frames and are not checked yet.");
    if (/not yet checked|rough guess/i.test(mine.markers_source || "")) notes.push("Some of this swing's P positions are still rough guesses, so its numbers can shift once they are checked.");
    if (flippedWho) notes.push(flippedWho + " Flipping is for viewing only; the numbers are each golfer's own.");
    notes.push("Inches are from each golfer's own address. Camera movement is taken out using the golf ball.");
    host.append(el("p", "cmp-foot", notes.join(" ")));
    for (const drawIt of panels) drawIt();
  }

  window.addEventListener("keydown", (e) => {
    if (!window.MotionLab || S().tab !== "compare" || e.metaKey || e.ctrlKey || e.altKey) return;
    let i = P_ORDER.indexOf(pick);
    if (/^Digit[0-9]$/.test(e.code)) i = e.code === "Digit0" ? 9 : +e.code.slice(5) - 1;
    else if (e.key === "ArrowRight") i = Math.min(9, i + 1);
    else if (e.key === "ArrowLeft") i = Math.max(0, i - 1);
    else return;
    e.preventDefault(); e.stopImmediatePropagation();
    pick = P_ORDER[i]; render();
  }, true);
  window.addEventListener("resize", () => { if (window.MotionLab && S().tab === "data") render(); });
  window.Compare = {
    modelName() { const st = S(); return st.swing ? modelFor(st.swing) : null; },
    render, setP: (p) => { pick = p; render(); }, setMode: (m) => { mode = m; render(); },
    // Rory's swing with the same club in this view, or null until it has loaded
    model(view) {
      const st = S(); if (!st.swing) return null;
      const name = modelFor(st.swing); loadModel(name, view);
      const d = model[name + "/" + view];
      return d && d !== "loading" && d !== "missing" ? d : null;
    },
  };
})();
