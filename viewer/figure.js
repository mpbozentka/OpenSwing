// One way to draw the tracked body, shared by the video overlay and the Compare screen:
// a glowing line skeleton with a shaded trunk, sized from the golfer's height on screen.
(function () {
  "use strict";
  const YELLOW = "#f5c518", FILLED = "#ff8a1f";
  const JOINTS = ["l_shoulder", "r_shoulder", "l_elbow", "r_elbow", "l_wrist", "r_wrist",
    "l_hip", "r_hip", "l_knee", "r_knee", "l_ankle", "r_ankle"];
  const BIG = { l_shoulder: 1, r_shoulder: 1, l_hip: 1, r_hip: 1 };
  const isNum = (v) => typeof v === "number" && isFinite(v);
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  function rgba(hex, a) {
    const alpha = isNum(a) ? clamp(a, 0, 1) : 1;
    if (typeof hex !== "string") return "rgba(245,197,24," + alpha + ")";
    const s = hex.trim();
    let m = /^#([0-9a-f]{6})$/i.exec(s);
    if (m) {
      const n = parseInt(m[1], 16);
      return "rgba(" + (n >> 16) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + alpha + ")";
    }
    m = /^#([0-9a-f]{3})$/i.exec(s);
    if (m) {
      const h = m[1];
      return "rgba(" + parseInt(h[0] + h[0], 16) + "," + parseInt(h[1] + h[1], 16) + "," + parseInt(h[2] + h[2], 16) + "," + alpha + ")";
    }
    m = /^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)/i.exec(s);
    if (m) return "rgba(" + Math.round(+m[1]) + "," + Math.round(+m[2]) + "," + Math.round(+m[3]) + "," + alpha + ")";
    return "rgba(245,197,24," + alpha + ")";
  }

  // xy: one frame of points, st: their states (1 = filled in, 2 = lost) or null,
  // idx: name -> index, X/Y: point -> screen, o.size: golfer's height in screen pixels.
  // o.ghost draws a thin, flat figure (the address pose behind the live one).
  function draw(c, xy, st, idx, bones, X, Y, o) {
    o = o || {};
    if (!c || !xy || !idx || !Array.isArray(bones)) return;
    const color = o.color || YELLOW, ghost = !!o.ghost;
    const ok = (n) => {
      const i = idx[n];
      if (i == null) return false;
      const pt = xy[i];
      if (!pt || !isNum(pt[0]) || !isNum(pt[1]) || (st && st[i] === 2)) return false;
      return isNum(X(pt)) && isNum(Y(pt));
    };
    const P = (n) => [X(xy[idx[n]]), Y(xy[idx[n]])];
    const filled = (n) => !!(st && st[idx[n]] === 1);
    const sz = isNum(o.size) && o.size > 0 ? o.size : 420;
    const wt = isNum(o.weight) && o.weight > 0 ? o.weight : 1;
    const w = clamp(sz * 0.0085, 2, 6.5) * wt;

    const bonesPath = () => {
      c.beginPath();
      for (const [a, b] of bones) {
        if (a === "head" || b === "head" || !ok(a) || !ok(b)) continue;
        const p = P(a), q = P(b);
        c.moveTo(p[0], p[1]); c.lineTo(q[0], q[1]);
      }
    };
    let head = null;
    if (ok("head") && ok("neck")) {
      const h = P("head"), n = P("neck"), d = Math.hypot(n[0] - h[0], n[1] - h[1]) || 1;
      const rad = Math.max(d * 0.4, 4), ux = (n[0] - h[0]) / d, uy = (n[1] - h[1]) / d;
      head = { cx: h[0] + ux * rad, cy: h[1] + uy * rad, rad, nx: n[0], ny: n[1], ux, uy };
    }
    const headPath = () => {
      c.beginPath();
      c.arc(head.cx, head.cy, head.rad, 0, Math.PI * 2);
      c.moveTo(head.cx + head.ux * head.rad, head.cy + head.uy * head.rad);
      c.lineTo(head.nx, head.ny);
    };

    c.save();
    c.lineCap = c.lineJoin = "round";
    if (ghost) {
      c.strokeStyle = color; c.lineWidth = Math.max(1.5, w * 0.55);
      bonesPath(); c.stroke();
      if (head) { headPath(); c.stroke(); }
      c.restore();
      return;
    }

    // trunk: shoulders to hips, lightly filled so the turn reads at a glance
    if (ok("l_shoulder") && ok("r_shoulder") && ok("l_hip") && ok("r_hip")) {
      const a = P("l_shoulder"), b = P("r_shoulder"), d = P("r_hip"), e = P("l_hip");
      const y0 = Math.min(a[1], b[1]), y1 = Math.max(d[1], e[1]);
      const g = c.createLinearGradient(0, y0, 0, y1 === y0 ? y0 + 1 : y1);
      g.addColorStop(0, rgba(color, 0.2)); g.addColorStop(1, rgba(color, 0.06));
      c.fillStyle = g;
      c.beginPath(); c.moveTo(a[0], a[1]); c.lineTo(b[0], b[1]); c.lineTo(d[0], d[1]); c.lineTo(e[0], e[1]); c.closePath(); c.fill();
    }
    // dark edge so the lines hold up on bright grass and sky
    c.strokeStyle = "rgba(8,9,7,0.62)"; c.lineWidth = w + 3;
    bonesPath(); c.stroke();
    if (head) { headPath(); c.stroke(); }
    // the lines, with a soft glow
    c.shadowColor = rgba(color, 0.75); c.shadowBlur = w * 2.4;
    c.strokeStyle = color; c.lineWidth = w;
    bonesPath(); c.stroke();
    if (head) {
      c.fillStyle = rgba(color, 0.06);
      c.beginPath(); c.arc(head.cx, head.cy, head.rad, 0, Math.PI * 2); c.fill();
      c.strokeStyle = filled("head") || filled("neck") ? FILLED : color;
      headPath(); c.stroke();
    }
    c.shadowBlur = 0;
    // bright core
    c.strokeStyle = "rgba(255,255,255,0.5)"; c.lineWidth = Math.max(1, w * 0.28);
    bonesPath(); c.stroke();

    if (o.dots !== false) for (const n of JOINTS) {
      if (!ok(n)) continue;
      const p = P(n), r = w * (BIG[n] ? 1.35 : 1.05);
      c.beginPath(); c.arc(p[0], p[1], r, 0, Math.PI * 2);
      c.fillStyle = "#0d0e0c"; c.fill();
      c.lineWidth = Math.max(1.5, w * 0.45);
      c.strokeStyle = filled(n) ? FILLED : "#ffffff"; c.stroke();
      if (BIG[n]) { c.beginPath(); c.arc(p[0], p[1], r * 0.38, 0, Math.PI * 2); c.fillStyle = filled(n) ? FILLED : color; c.fill(); }
    }
    c.restore();
  }

  // Colours for the three parts of the swing, used by the hand path and the graphs.
  const PHASE = { back: "#4fb3ff", down: "#ff6b5e", through: "#c9c7bd" };
  window.LabFigure = { draw, rgba, PHASE, YELLOW };
})();
