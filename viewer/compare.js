// Compare screen: the open swing beside any comparison swing, same camera view, at one P position at a time.
(function () {
  "use strict";
  // Rory's iron swing is the default model for iron swings, his driver swing for everything else
  const MODELS = { iron: "rory-iron", driver: "rory-sim" };
  const isIron = (sw) => /iron|wedge/i.test([sw.title, sw.clip, sw.club].join(" "));
  const modelFor = (sw) => (isIron(sw) ? MODELS.iron : MODELS.driver);
  const YELLOW = "#f5c518";
  const P_ORDER = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "P10"];
  const VIEW_NAME = { "face-on": "face on", "down-the-line": "down the line" };
  const model = {};            // clip/view -> result.json, "loading" or "missing"
  let pick = "P4";
  let fallbackClip = null;     // only used if MotionLab.setCompareClip isn't available yet
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const S = () => window.MotionLab.state;
  const isPt = (q) => !!(q && typeof q[0] === "number" && typeof q[1] === "number" && isFinite(q[0]) && isFinite(q[1]));

  function swingsList() {
    const ML = window.MotionLab;
    return (ML && ML.getSwings && ML.getSwings()) || [];
  }

  function selectedClip() {
    const ML = window.MotionLab, st = S();
    if (!st || !st.swing) return null;
    if (ML && ML.getCompareClip) {
      const c = ML.getCompareClip();
      if (c) return c;
    }
    return fallbackClip || modelFor(st.swing);
  }

  function modelTitle(clip) {
    const target = clip || selectedClip();
    if (!target) return "Rory McIlroy";
    const s = swingsList().find((x) => x.clip === target);
    if (s) return s.title || [s.person, s.name].filter(Boolean).join(" · ") || target;
    const st = S();
    const loaded = st && model[target + "/" + st.view];
    if (loaded && loaded !== "loading" && loaded !== "missing" && loaded.clip && loaded.clip.title) return loaded.clip.title;
    if (/^rory-iron$/i.test(target)) return "Rory McIlroy · Iron";
    if (/^rory-sim$/i.test(target)) return "Rory McIlroy · Driver";
    if (/^rory-/i.test(target)) return "Rory McIlroy";
    return target;
  }

  function shortLabel(clip) {
    const target = clip || selectedClip();
    if (!target) return "Model";
    const list = swingsList();
    const s = list.find((x) => x.clip === target);
    const st = S();
    const mine = st && st.swing ? list.find((x) => x.clip === st.swing.clip) : null;
    if (s) {
      if (mine && s.person && mine.person && s.person.toLowerCase() === mine.person.toLowerCase()) {
        return s.name || s.title || target;
      }
      if (s.person) return s.person.split(" ")[0];
      return s.name || s.title || target;
    }
    if (/^rory-/i.test(target)) return "Rory";
    return target;
  }

  function loadModel(name, view) {
    if (!name || !view) return;
    const key = name + "/" + view;
    if (model[key]) return;
    model[key] = "loading";
    fetch("/out/" + key + "/result.json", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null)).catch(() => null)
      .then((d) => { model[key] = d || "missing"; window.MotionLab.render(); });
    if (window.MotionLab && window.MotionLab.loadHanded) {
      window.MotionLab.loadHanded(name).then(() => window.MotionLab.render());
    }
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
    if (!r || !r.points || !Array.isArray(r.points.names) || !Array.isArray(r.points.xy)) return null;
    const idx = {}; r.points.names.forEach((n, i) => (idx[n] = i));
    const frameOf = (name) => (r.positions.find((q) => q.p === name) || {}).frame;
    const f1 = frameOf("P1"), f = frameOf(p);
    const a = f1 != null ? r.points.xy[f1] : null, now = f != null ? r.points.xy[f] : null;
    if (!a || !now) return null;
    const g = (xy, n) => { const i = idx[n]; const pt = i != null ? xy[i] : null; return isPt(pt) ? pt : null; };
    const validPts = a.filter(isPt);
    if (!validPts.length) return null;
    // camera movement since address, measured off the golf ball, is taken out
    const shift = (r.camera && r.camera.shift_px_at && r.camera.shift_px_at[p]) || [0, 0];
    const feet = ["l_heel", "r_heel", "l_big_toe", "r_big_toe"].map((n) => g(a, n)).filter(Boolean);
    const ankles = ["l_ankle", "r_ankle"].map((n) => g(a, n)).filter(Boolean);
    const hips = ["l_hip", "r_hip"].map((n) => g(a, n)).filter(Boolean);
    const floorPts = feet.length ? feet : (ankles.length ? ankles : validPts);
    const floorY = Math.max.apply(null, floorPts.map((q) => q[1]));
    const centerPts = ankles.length ? ankles : (feet.length ? feet : (hips.length ? hips : validPts));
    const midX = centerPts.reduce((sum, q) => sum + q[0], 0) / centerPts.length;
    const topPt = g(a, "head") || g(a, "neck");
    const topY = topPt ? topPt[1] : Math.min.apply(null, validPts.map((q) => q[1]));
    const tall = floorY - topY;
    if (!isFinite(tall) || tall <= 1) return null;
    const s = (h * 0.68) / tall;
    const hipCenter = hips.length ? hips.reduce((sum, q) => sum + q[0], 0) / hips.length : (g(a, "hip") ? g(a, "hip")[0] : null);
    return {
      idx, a, now, st: r.points.state ? r.points.state[f] : null, bones: r.points.bones, size: tall * s,
      X: (q) => w / 2 + flip * (q[0] + shift[0] - midX) * s, Y: (q) => ground + (q[1] + shift[1] - floorY) * s,
      X0: (q) => w / 2 + flip * (q[0] - midX) * s, Y0: (q) => ground + (q[1] - floorY) * s,
      hipX: hipCenter != null ? w / 2 + flip * (hipCenter - midX) * s : null,
    };
  }
  function drawFigure(canvas, r, p, color, flip) {
    const { c, w, h, ground } = prep(canvas);
    const F = fit(r, p, w, h, ground, flip);
    if (!F) return;
    // where the hips were at address
    if (F.hipX != null && isFinite(F.hipX)) {
      c.save();
      c.strokeStyle = "rgba(242,240,232,0.3)"; c.setLineDash([4, 5]); c.lineWidth = 1;
      c.beginPath(); c.moveTo(F.hipX, h * 0.08); c.lineTo(F.hipX, h - 6); c.stroke();
      c.setLineDash([]);
      c.fillStyle = "rgba(242,240,232,0.55)"; c.font = "500 11px Inter, sans-serif";
      c.fillText("hips at address", F.hipX + 8, h - 10);
      c.restore();
    }
    // address pose, faint, behind
    if (p !== "P1") window.LabFigure.draw(c, F.a, null, F.idx, F.bones, F.X0, F.Y0, { ghost: true, color: "rgba(242,240,232,0.2)", size: F.size });
    window.LabFigure.draw(c, F.now, F.st, F.idx, F.bones, F.X, F.Y, { size: F.size, color });
  }
  // both golfers on one stage, scaled to the same height, feet in the same place
  function drawOverlay(canvas, mine, other, p, flipMine, flipOther) {
    const { c, w, h, ground } = prep(canvas);
    const A = fit(other, p, w, h, ground, flipOther), B = fit(mine, p, w, h, ground, flipMine);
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

  function buildPicker(curClip, myClip, view) {
    const wrap = el("label", "cmp-pick-wrap");
    wrap.append(el("span", null, "Compare with"));
    const sel = el("select", "cmp-pick");
    sel.setAttribute("aria-label", "Choose a swing to compare with");
    const list = swingsList().filter((s) => s.ready);
    const mine = list.find((s) => s.clip === myClip);
    const addOpt = (parent, s) => {
      const hasView = !Array.isArray(s.views) || !s.views.length || s.views.includes(view);
      const label = (s.title || [s.person, s.name].filter(Boolean).join(" · ") || s.clip)
        + (s.clip === myClip ? " (this swing)" : "")
        + (!hasView ? " — no " + (VIEW_NAME[view] || view) : "");
      const o = el("option", null, label);
      o.value = s.clip;
      if (!hasView && s.clip !== curClip) o.disabled = true;
      parent.append(o);
    };
    if (list.length) {
      const samePerson = mine && mine.person
        ? list.filter((s) => s.person && s.person.toLowerCase() === mine.person.toLowerCase() && s.clip !== myClip)
        : [];
      const sameIds = new Set(samePerson.map((s) => s.clip));
      const models = list.filter((s) => s.kind === "model" && !sameIds.has(s.clip));
      const students = list.filter((s) => s.kind !== "model" && !sameIds.has(s.clip));
      const addGroup = (label, items) => {
        if (!items.length) return;
        const g = el("optgroup"); g.label = label;
        for (const s of items) addOpt(g, s);
        sel.append(g);
      };
      if (mine && mine.person && samePerson.length) addGroup(mine.person + "'s other swings", samePerson);
      addGroup("Models", models);
      addGroup("Students", students);
      if (curClip && !list.some((s) => s.clip === curClip)) {
        const o = el("option", null, modelTitle(curClip));
        o.value = curClip;
        sel.prepend(o);
      }
    } else if (curClip) {
      const o = el("option", null, modelTitle(curClip));
      o.value = curClip;
      sel.append(o);
    }
    if (curClip) sel.value = curClip;
    sel.addEventListener("change", () => {
      const next = sel.value;
      const ML = window.MotionLab;
      if (ML && ML.setCompareClip) ML.setCompareClip(next);
      else { fallbackClip = next; render(); }
    });
    wrap.append(sel);
    return wrap;
  }

  // ---------- screen ----------
  function render() {
    const st = S(), host = $("cmp");
    if (!host || !st.swing) return;
    const view = st.view, mine = st.views[view];
    const MODEL = selectedClip();
    const otherTitle = modelTitle(MODEL);
    const otherShort = shortLabel(MODEL);
    const isSame = st.swing.clip === MODEL;
    if (!isSame) loadModel(MODEL, view);
    const other = isSame ? mine : model[MODEL + "/" + view];
    host.textContent = "";
    const myName = st.swing.title || "Student";

    const head = el("div", "cmp-head");
    const headL = el("div", "cmp-head-l");
    const h1 = el("h2", "cmp-title");
    h1.append(el("b", null, myName), el("span", null, " beside "), el("b", null, otherTitle));
    headL.append(h1, buildPicker(MODEL, st.swing.clip, view));
    head.append(headL, el("p", "cmp-note", "Same camera view only. Each swing is shown at its own " + pick + " frame, so " + pick + " lines up with " + pick + ". The grey line and faint figure are where each golfer stood at address."));
    host.append(head);

    if (!mine) { host.append(el("p", "cmp-wait", "This swing does not have a " + (VIEW_NAME[view] || view) + " view.")); return; }
    if (!other || other === "loading") { host.append(el("p", "cmp-wait", "Loading " + otherTitle + "…")); return; }
    if (other === "missing") { host.append(el("p", "cmp-wait", otherTitle + " does not have a " + (VIEW_NAME[view] || view) + " view to compare with. Pick another swing above or switch views.")); return; }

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
    // the comparison swing is turned to whichever hand the open swing is shown as, so the two line up.
    const ML = window.MotionLab, myHand = ML.handedOf(st.swing.clip), otherHand = ML.handedOf(MODEL);
    const shown = ML.shownHand(), flipMine = st.mirror ? -1 : 1, flipOther = isSame ? flipMine : otherHand === shown ? 1 : -1;
    if (!isSame && myHand !== otherHand) {
      const hb = el("div", "cmp-mode cmp-hand");
      hb.title = "This swing is " + myHand + "-handed and " + otherTitle + " is " + otherHand + "-handed. One is flipped left to right so they line up. Viewing only.";
      for (const hnd of [myHand, otherHand]) {
        const who = hnd === myHand ? "as this swing" : "as " + otherShort;
        const bt = el("button", hnd === shown ? "on" : "", "Both " + hnd + "-handed");
        bt.title = "Show both swings " + hnd + "-handed (" + who + ")";
        bt.addEventListener("click", () => ML.setMirror(hnd !== myHand));
        hb.append(bt);
      }
      bar.append(hb);
    }
    const flippedWho = flipMine < 0 && !isSame ? "This swing is flipped to " + shown + "-handed."
      : flipOther < 0 && !isSame ? otherTitle + " is flipped to " + shown + "-handed."
      : flipMine < 0 && isSame ? "Flipped to " + shown + "-handed." : "";
    const viewChip = view === "face-on" ? "FACE ON" : "DOWN THE LINE";
    const row = el("div", "cmp-row" + (mode === "over" ? " over" : ""));
    const panels = [];
    const otherMetaObj = swingsList().find((x) => x.clip === MODEL);
    const otherPrefix = otherMetaObj && otherMetaObj.kind === "model" ? "Model · " : (!otherMetaObj && /^rory-/i.test(MODEL) ? "Model · " : "");
    if (mode === "over") {
      const col = el("div", "cmp-col");
      const stage = el("div", "cmp-stage");
      const chips = el("div", "chips");
      chips.append(el("span", "chip", viewChip), el("span", "chip p-on", pick));
      const key = el("div", "cmp-key");
      const k1 = el("span", "k mine", myName), k2 = el("span", "k rory", otherTitle);
      key.append(k1, k2);
      const cv = el("canvas");
      stage.append(cv, chips, key);
      col.append(stage);
      row.append(col);
      if (flippedWho) chips.append(el("span", "chip", flippedWho.toUpperCase().replace(/\.$/, "")));
      panels.push(() => drawOverlay(cv, mine, other, pick, flipMine, flipOther));
    } else {
      for (const [who, r, meta, color, fl] of [
        [myName, mine, mine.clip.capture_note, null, flipMine],
        [otherTitle, other, otherPrefix + (other.clip.capture_note || ""), isSame ? null : RORY_BLUE, flipOther],
      ]) {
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
      const o = other.measurements.find((x) => x.id === m.id);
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
      v.append(el("b", null, fmt(q.a, q.m.unit)), el("span", null, otherShort + " " + fmt(q.b, q.m.unit)));
      card.append(t, v);
      // both golfers on one scale: the whole range either of them covers from P1 to P10
      if (q.a != null && q.b != null) {
        const all = P_ORDER.map((p) => q.m.at[p]).concat(P_ORDER.map((p) => q.o.at[p])).filter((x) => x != null);
        if (all.length) {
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
      }
      card.append(el("div", "cmp-card-d", q.d == null ? "not measured" : gapWords(q.m, q.d)));
      card.title = q.m.sub + (q.m.why ? " · " + q.m.why : "") + "\nYellow dot: this swing. Blue mark: " + otherTitle + ". The scale is the range the two cover from P1 to P10.";
      cards.append(card);
    }
    host.append(cards);

    // the whole swing at a glance: how far from the comparison swing at every position
    if (!isSame && pairs.length) {
      const sec = el("div", "cmp-heat-wrap");
      const hh = el("div", "cmp-heat-h");
      hh.append(el("h3", null, "Difference from " + otherTitle + ", P1 to P10"), el("span", null, "Brighter means a bigger gap. Click a position to see it above."));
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
            const gw = gapWords(m, d);
            td.title = m.label + " at " + p + ": " + gw + (/about the same/.test(gw) ? " as " : " than ") + otherTitle;
          }
          td.addEventListener("click", () => { pick = p; render(); });
          tr.append(td);
        }
      }
      sec.append(hh, tb);
      host.append(sec);
    }
    const notes = [];
    if (!isSame && MODEL === MODELS.driver) notes.push("Comparing against " + otherTitle + " (driver).");
    if (!isSame && MODEL === MODELS.iron) notes.push("Comparing against " + otherTitle + ". His face on and down the line videos are two different swings.");
    if (!isSame && /not yet checked|rough guess/i.test(other.markers_source || "")) notes.push(otherTitle + "'s P positions on this swing were set from the frames and are not checked yet.");
    if (/not yet checked|rough guess/i.test(mine.markers_source || "")) notes.push("Some of this swing's P positions are still rough guesses, so its numbers can shift once they are checked.");
    if (flippedWho) notes.push(flippedWho + " Flipping is for viewing only; the numbers are each golfer's own.");
    notes.push("Inches are from each golfer's own address. Camera movement is taken out using the golf ball.");
    host.append(el("p", "cmp-foot", notes.join(" ")));
    for (const drawIt of panels) drawIt();
  }

  window.addEventListener("keydown", (e) => {
    if (!window.MotionLab || S().tab !== "data" || e.metaKey || e.ctrlKey || e.altKey) return;
    if (document.querySelector("dialog[open]")) return;
    const tag = (e.target && e.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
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
    modelName() { return selectedClip(); },
    modelTitle() { return modelTitle(selectedClip()); },
    render, setP: (p) => { pick = p; render(); }, setMode: (m) => { mode = m; render(); },
    // Comparison swing in this view, or null until it has loaded
    model(view) {
      const name = selectedClip(); if (!name) return null;
      const st = S();
      if (st && st.swing && name === st.swing.clip) return null;
      loadModel(name, view);
      const d = model[name + "/" + view];
      return d && d !== "loading" && d !== "missing" ? d : null;
    },
  };
})();
