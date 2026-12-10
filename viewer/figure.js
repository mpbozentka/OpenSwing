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
    const n = parseInt(hex.slice(1), 16);
    return "rgba(" + (n >> 16) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + a + ")";
  }

  // xy: one frame of points, st: their states (1 = filled in, 2 = lost) or null,
  // idx: name -> index, X/Y: point -> screen, o.size: golfer's height in screen pixels.
  // o.ghost draws a thin, flat figure (the address pose behind the live one).
  function draw(c, xy, st, idx, bones, X, Y, o) {
    o = o || {};
    if (!xy) return;
    const color = o.color || YELLOW, ghost = !!o.ghost;
    const ok = (n) => { const i = idx[n]; return i != null && xy[i] && isNum(xy[i][0]) && (!st || st[i] !== 2); };
    const P = (n) => [X(xy[idx[n]]), Y(xy[idx[n]])];
    const filled = (n) => !!(st && st[idx[n]] === 1);
    const w = clamp((o.size || 420) * 0.0085, 2, 6.5) * (o.weight || 1);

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
      const g = c.createLinearGradient(0, Math.min(a[1], b[1]), 0, Math.max(d[1], e[1]));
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
