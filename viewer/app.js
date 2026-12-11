/* OpenSwing viewer. Plain JS, no build step.
 * The integer `S.frame` is the single source of truth. The video follows it
 * when stepping or scrubbing; while playing, it is read back from the video's
 * presented frame. The canvas is always drawn from S.frame, never from video
 * events, so the skeleton steps correctly even if the video can't decode. */
(function () {
  "use strict";

  const VIEW_LABEL = { "face-on": "Face on", "down-the-line": "Down the line" };
  const VIEW_CLIP = { "face-on": "FACE-ON CLIP", "down-the-line": "DOWN-THE-LINE CLIP" };
  const SPEEDS = [1, 0.5, 0.25];
  const P_ORDER = ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8", "P9", "P10"];
  const P_NAMES = {
    P1: "Address",
    P2: "Shaft parallel, takeaway",
    P3: "Lead arm parallel, backswing",
    P4: "Top",
    P5: "Lead arm parallel, downswing",
    P6: "Shaft parallel, downswing",
    P7: "Impact",
    P8: "Shaft parallel, follow-through",
    P9: "Trail arm parallel",
    P10: "Finish",
  };

  const $ = (id) => document.getElementById(id);
  const S = {
    swing: null,
    views: {},          // view key -> result.json
    viewKeys: [],
    view: "face-on",
    frame: 0,
    playing: false,
    clock: null,        // "video" | "synthetic"
    speedIdx: 0,
    showSkeleton: true,
    showHand: true,
    showGhost: false,
    avatar: false,
    showVideo: true,    // with the 3D avatar on too, the video and the avatar sit side by side
    // Flip left to right for viewing only, so a left-handed swing reads like a right-handed one (or back).
    // Nothing saved is changed: the video, points and numbers stay as they were filmed.
    mirror: false,      // remembered per swing
    handed: {},         // clip -> "left" | "right", from markers/<clip>.json
    tab: "analyze",
    sel: null,          // {view, id} graphed on Measurements
    videoBroken: {},    // view key -> true when the browser can't play it
    swings: [],         // array from /api/swings, pushed in by swings.js via setSwings
    compareClip: null,  // selected comparison clip ID, persisted per clip
    hasRaw: false,      // true if current swing has raw points.npz
  };
  const videos = {};
  let rvfcHandle = null, rafHandle = null, synth = null;

  // ---------- data helpers ----------
  const R = () => S.views[S.view];
  const clip = () => R().clip;
  const nFrames = () => clip().frames;
  const fps = () => clip().fps;
  const positions = (view) => (view ? S.views[view] : R()).positions;
  const pAt = (f, view) => positions(view).find((p) => p.frame === f) || null;
  function pBefore(f, view) {
    let best = null;
    for (const p of positions(view)) if (p.frame <= f) best = p;
    return best;
  }
  function pAfter(f, view) {
    return positions(view).find((p) => p.frame > f) || null;
  }
  const clampFrame = (f) => Math.max(0, Math.min(nFrames() - 1, Math.round(f)));
  const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
  const trustClass = (t) => String(t || "").toLowerCase();
  const isNum = (v) => typeof v === "number" && isFinite(v);

  function fmtValue(m, v, withUnit) {
    if (!isNum(v)) return "—";
    let s;
    if (m.unit === "in") {
      const r = Math.round(v * 10) / 10;
      s = (r < 0 ? "-" : "+") + Math.abs(r).toFixed(1) + (withUnit ? " in" : "");
    } else {
      const r = Math.round(v);
      s = String(r === 0 ? 0 : r) + (withUnit ? "°" : "");
    }
    return s;
  }
  function fmtWobble(m) {
    const w = Number(m.wobble);
    if (!isFinite(w)) return "";
    const n = w >= 1 ? w.toFixed(1) : String(Math.round(w * 100) / 100);
    return "±" + n + (m.unit === "in" ? " in" : m.unit);
  }

  // ---------- loading ----------
  async function load() {
    const params = new URLSearchParams(location.search);
    const swingPath = (params.get("swing") || "out/rory-sim/swing.json").replace(/^\/+/, "");
    const get = async (p) => {
      const res = await fetch("/" + p.replace(/^\/+/, ""), { cache: "no-store" });
      if (!res.ok) throw new Error(res.status + " " + res.statusText + " — /" + p);
      return res.json();
    };
    S.swing = await get(swingPath);
    await loadHanded(S.swing.clip);
    try { S.mirror = localStorage.getItem("lab.mirror." + S.swing.clip) === "1"; } catch (e) {}
    try { S.compareClip = localStorage.getItem("openswing.compare." + S.swing.clip) || null; } catch (e) { S.compareClip = null; }
    S.scorecardPath = swingPath.replace(/[^/]*$/, "") + "scorecard.json";
    S.viewKeys = Object.keys(S.swing.views || {});
    const results = await Promise.all(S.viewKeys.map((k) => get(S.swing.views[k])));
    S.viewKeys.forEach((k, i) => (S.views[k] = results[i]));
    if (!S.views[S.view]) S.view = S.viewKeys[0];
    const p1 = positions().find((p) => p.p === "P1");
    S.frame = p1 ? p1.frame : 0;
    const fo = S.views["face-on"] || R();
    const sb = fo.measurements.find((m) => m.id === "side_bend") || fo.measurements[0];
    S.sel = sb ? { view: fo.clip.view || S.viewKeys[0], id: sb.id } : null;
    if (S.sel && !S.views[S.sel.view]) S.sel.view = S.viewKeys[0];
    syncHasRaw();
  }

  function setupVideos() {
    for (const k of ["face-on", "down-the-line"]) {
      const v = $("video-" + k);
      videos[k] = v;
      const r = S.views[k];
      if (!r) { v.hidden = true; continue; }
      v.muted = true;
      v.addEventListener("loadedmetadata", () => { if (k === S.view && !S.playing) seekVideo(); });
      v.addEventListener("error", () => { S.videoBroken[k] = true; updateStageMsg(); });
      v.addEventListener("ended", () => { if (S.playing && S.clock === "video" && k === S.view) pause(); });
      v.src = "/" + r.clip.video.replace(/^\/+/, "");
    }
    showActiveVideo();
  }

  function showActiveVideo() {
    for (const k in videos) videos[k].style.visibility = k === S.view ? "visible" : "hidden";
  }
  const activeVideo = () => videos[S.view];

  function seekVideo() {
    const v = activeVideo();
    if (!v || v.readyState < 1) return;
    try { v.currentTime = (S.frame + 0.5) / fps(); } catch (e) { /* not seekable yet */ }
  }

  function updateStageMsg() {
    const el = $("stageMsg");
    if (!el) return;
    if (S.avatar && !has3d()) {
      const A3 = window.Avatar3D;
      const st = A3 && A3.status && S.swing && S.swing.clip ? A3.status("out/" + S.swing.clip + "/avatar3d.json") : "missing";
      el.textContent = st === "loading" ? "Loading 3D avatar…" : "No 3D avatar file for this swing yet.";
      el.hidden = false;
    } else if (S.videoBroken[S.view]) {
      el.textContent = "No video included for this swing, so the skeleton plays on its own. The README says how to add it.";
      el.hidden = false;
    } else el.hidden = true;
  }

  // ---------- frame + playback ----------
  function setFrame(f, opts) {
    const nf = clampFrame(f);
    if (S.playing && !(opts && opts.fromPlayback)) pause();
    S.frame = nf;
    if (!(opts && opts.fromPlayback)) seekVideo();
    render();
  }

  function play() {
    if (S.playing) return;
    if (S.frame >= nFrames() - 1) setFrame(0);
    S.playing = true;
    $("btnPlay").classList.add("playing");
    const v = activeVideo();
    const broken = S.videoBroken[S.view] || !v || v.error || v.networkState === 3;
    if (broken) { startSynthetic(); return; }
    v.playbackRate = SPEEDS[S.speedIdx];
    S.clock = "video";
    let p;
    try { p = v.play(); } catch (e) { p = Promise.reject(e); }
    Promise.resolve(p).then(() => {
      if (!S.playing) { v.pause(); return; }
      scheduleVideoTick();
    }).catch(() => {
      if (!S.playing) return;
      startSynthetic();
    });
  }

  function scheduleVideoTick() {
    const v = activeVideo();
    if ("requestVideoFrameCallback" in v) rvfcHandle = v.requestVideoFrameCallback(videoTick);
    else rafHandle = requestAnimationFrame(() => videoTick(0, null));
  }

  function videoTick(now, meta) {
    rvfcHandle = rafHandle = null;
    if (!S.playing || S.clock !== "video") return;
    const v = activeVideo();
    const t = meta && isNum(meta.mediaTime) ? meta.mediaTime : v.currentTime;
    const f = Math.min(nFrames() - 1, Math.floor(t * fps() + 0.001));
    if (f !== S.frame) { S.frame = f; render(); }
    if (v.ended || f >= nFrames() - 1) { pause(); return; }
    scheduleVideoTick();
  }

  function startSynthetic() {
    S.clock = "synthetic";
    synth = { t0: performance.now(), f0: S.frame };
    const tick = (now) => {
      rafHandle = null;
      if (!S.playing || S.clock !== "synthetic") return;
      const f = Math.min(nFrames() - 1,
        synth.f0 + Math.floor(((now - synth.t0) / 1000) * fps() * SPEEDS[S.speedIdx]));
      if (f !== S.frame) { S.frame = f; render(); }
      if (f >= nFrames() - 1) { pause(); return; }
      rafHandle = requestAnimationFrame(tick);
    };
    rafHandle = requestAnimationFrame(tick);
  }

  function pause() {
    if (!S.playing) return;
    S.playing = false;
    $("btnPlay").classList.remove("playing");
    const v = activeVideo();
    if (v && rvfcHandle != null && "cancelVideoFrameCallback" in v) v.cancelVideoFrameCallback(rvfcHandle);
    if (rafHandle != null) cancelAnimationFrame(rafHandle);
    rvfcHandle = rafHandle = null;
    for (const k in videos) videos[k].pause();
    S.clock = null;
    seekVideo(); // land exactly on the middle of the frame we're showing
    render();
  }

  const togglePlay = () => (S.playing ? pause() : play());
  const step = (d) => setFrame(S.frame + d);
  function jumpToP(name) {
    const p = positions().find((x) => x.p === name);
    if (p) setFrame(p.frame);
  }

  // ---------- golfer height helper (used for skeleton & hand path sizing) ----------
  const AV_H = new WeakMap();
  function avatarHeight(r) {
    const cached = AV_H.get(r);
    if (cached) return cached;
    const idx = indexOf(r), p1 = (r.positions.find((p) => p.p === "P1") || { frame: 0 }).frame;
    const xy = r.points.xy[p1] || r.points.xy[0], g = (n) => xy[idx[n]];
    let h = r.clip.height * 0.4;
    if (g("head") && g("l_ankle") && g("r_ankle")) h = (g("l_ankle")[1] + g("r_ankle")[1]) / 2 - g("head")[1];
    let floor = Math.max(...["l_heel", "r_heel", "l_big_toe", "r_big_toe"].map((n) => (g(n) ? g(n)[1] : 0)));
    const out = { h, floor };
    AV_H.set(r, out);
    return out;
  }

  // ---------- zoom ----------
  // One zoom per view. k is the magnification; tx, ty move the picture, in stage pixels.
  const ZOOM = {};
  function zoomOf() { return ZOOM[S.view] || (ZOOM[S.view] = { k: 1, tx: 0, ty: 0 }); }
  // the 3D body is ready for this swing (starts loading it the first time)
  function has3d() { const A3 = window.Avatar3D; return !!(A3 && S.swing && S.swing.clip && A3.want("out/" + S.swing.clip + "/avatar3d.json")); }
  // video on the left, 3D avatar on the right
  function isSplit() { return !!(S.avatar && S.showVideo && has3d()); }
  // width of the video's part of the stage (half of it when side by side)
  function paneW() { const st = $("stage"); return isSplit() ? $("overlay").clientWidth || st.clientWidth / 2 : st.clientWidth; }
  // never let both be off: turning one off when the other is already off turns the other back on
  function setVideo(on) { S.showVideo = on; if (!on && !S.avatar) S.avatar = true; render(); }
  function setAvatar(on) { S.avatar = on; if (!on && !S.showVideo) S.showVideo = true; render(); }
  function applyZoom() {
    const z = zoomOf(), stage = $("stage");
    const cw = paneW(), ch = stage.clientHeight;
    z.k = Math.min(10, Math.max(1, z.k));
    z.tx = Math.min(0, Math.max(cw - cw * z.k, z.tx));      // never drag the picture off the stage
    z.ty = Math.min(0, Math.max(ch - ch * z.k, z.ty));
    for (const k in videos) {
      const zz = ZOOM[k] || { k: 1, tx: 0, ty: 0 };
      videos[k].style.transformOrigin = "0 0";
      videos[k].style.transform = (S.mirror ? "translate(" + cw + "px,0) scaleX(-1) " : "") + "translate(" + zz.tx + "px," + zz.ty + "px) scale(" + zz.k + ")";
    }
    const b = $("btnZoom");
    if (b) { b.textContent = z.k > 1.001 ? "Zoom " + z.k.toFixed(1) + "x · reset" : "Zoom to golfer"; b.classList.toggle("on", z.k > 1.001); }
    stage.style.cursor = z.k > 1.001 ? "grab" : "";
    draw();
  }
  function zoomAt(px, py, factor) {
    if (S.mirror) px = paneW() - px;        // zoom works on the unflipped picture
    const z = zoomOf(), k0 = z.k, k1 = Math.min(10, Math.max(1, k0 * factor));
    z.tx = px - (px - z.tx) * (k1 / k0); z.ty = py - (py - z.ty) * (k1 / k0); z.k = k1;
    applyZoom();
  }
  function resetZoom() { const z = zoomOf(); z.k = 1; z.tx = 0; z.ty = 0; applyZoom(); }
  function zoomToGolfer() {
    const r = R(), c = r.clip, stage = $("stage"), cw = paneW(), ch = stage.clientHeight;
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    for (const fr of r.points.xy) for (const pt of fr) if (pt) { x0 = Math.min(x0, pt[0]); x1 = Math.max(x1, pt[0]); y0 = Math.min(y0, pt[1]); y1 = Math.max(y1, pt[1]); }
    if (x1 < x0) return;
    const h = y1 - y0, w = x1 - x0;                         // leave room around the body for the club
    x0 -= 0.45 * h; x1 += 0.45 * h; y0 -= 0.35 * h; y1 += 0.08 * h;
    const s0 = Math.min(cw / c.width, ch / c.height), ox = (cw - c.width * s0) / 2, oy = (ch - c.height * s0) / 2;
    const bx0 = ox + x0 * s0, bx1 = ox + x1 * s0, by0 = oy + y0 * s0, by1 = oy + y1 * s0;
    const z = zoomOf();
    z.k = Math.min(10, Math.max(1, Math.min(cw / (bx1 - bx0), ch / (by1 - by0))));
    z.tx = cw / 2 - ((bx0 + bx1) / 2) * z.k; z.ty = ch / 2 - ((by0 + by1) / 2) * z.k;
    applyZoom();
  }
  function bindZoom() {
    const stage = $("stage");
    stage.addEventListener("wheel", (e) => {
      e.preventDefault();
      const r = stage.getBoundingClientRect();
      const step = e.ctrlKey ? 0.02 : 0.0025;               // ctrlKey = trackpad pinch
      zoomAt(e.clientX - r.left, e.clientY - r.top, Math.exp(-e.deltaY * step));
    }, { passive: false });
    let drag = null;
    stage.addEventListener("pointerdown", (e) => {
      if (e.target.closest("button") || zoomOf().k <= 1.001) return;
      drag = { x: e.clientX, y: e.clientY, tx: zoomOf().tx, ty: zoomOf().ty };
      stage.setPointerCapture(e.pointerId); stage.style.cursor = "grabbing";
    });
    stage.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const z = zoomOf(); z.tx = drag.tx + (S.mirror ? -1 : 1) * (e.clientX - drag.x); z.ty = drag.ty + e.clientY - drag.y; applyZoom();
    });
    const end = () => { if (drag) { drag = null; applyZoom(); } };
    stage.addEventListener("pointerup", end); stage.addEventListener("pointercancel", end);
    stage.addEventListener("dblclick", (e) => { if (!e.target.closest("button")) (zoomOf().k > 1.001 ? resetZoom() : zoomToGolfer()); });
    $("btnZoom").addEventListener("click", () => (zoomOf().k > 1.001 ? resetZoom() : zoomToGolfer()));
    if ("ResizeObserver" in window) new ResizeObserver(() => applyZoom()).observe(stage);
  }

  // ---------- setting a P position by hand ----------
  function toast(msg, bad) {
    let el = document.getElementById("labToast");
    if (!el) {
      el = document.createElement("div"); el.id = "labToast";
      el.style.cssText = "position:fixed;left:50%;bottom:28px;transform:translateX(-50%);padding:10px 16px;border-radius:10px;font:500 14px Inter,system-ui,sans-serif;z-index:50;box-shadow:0 6px 24px rgba(0,0,0,.5);transition:opacity .3s";
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.style.background = bad ? "#e0603f" : "#F5C518"; el.style.color = "#0d0e0c"; el.style.opacity = "1";
    clearTimeout(toast.t); toast.t = setTimeout(() => (el.style.opacity = "0"), bad ? 6000 : 2500);
  }
  let savingMarker = false;
  function syncMarkerPick() {
    const sel = $("markerPick");
    if (!sel) return;
    const posList = S.swing && S.views[S.view] ? positions() : [];
    sel.textContent = "";
    const defOpt = document.createElement("option");
    defOpt.value = "";
    defOpt.textContent = "Set P here…";
    sel.appendChild(defOpt);
    for (const pName of P_ORDER) {
      const pObj = posList.find((x) => x.p === pName);
      const label = (pObj && pObj.name) || P_NAMES[pName] || pName;
      const opt = document.createElement("option");
      opt.value = pName;
      opt.textContent = "Set " + pName + " (" + label + ") here";
      sel.appendChild(opt);
    }
    sel.value = "";
    sel.disabled = !S.hasRaw;
    sel.title = S.hasRaw
      ? "Move a P1–P10 position to the current frame (or press Shift + 1 to 0)"
      : "Editing P positions requires raw tracking data (points.npz), which is not included for this swing";
  }

  async function setMarkerHere(name) {
    if (savingMarker || S.tab !== "analyze") return;
    if (S.playing) pause();
    const frame = S.frame, view = S.view, sel = S.sel;
    savingMarker = true;
    toast("Saving " + name + " at frame " + (frame + 1) + "…");
    try {
      const res = await fetch("/api/marker", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clip: S.swing.clip, view, p: name, frame }) });
      const out = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(out.error || (res.status + " " + res.statusText));
      if (window.Avatar3D && window.Avatar3D.invalidate) {
        window.Avatar3D.invalidate("out/" + S.swing.clip + "/avatar3d.json");
      }
      await load();
      S.view = view; S.frame = frame; if (sel) S.sel = sel;
      buildTicks();
      syncMarkerPick();
      render();
      toast(name + " set to frame " + (frame + 1) + " (was " + (out.was + 1) + ") · " + (view === "face-on" ? "face on" : "down the line") + " only");
    } catch (err) {
      toast("Could not set " + name + ": " + (err && err.message ? err.message : err), true);
    } finally { savingMarker = false; }
  }

  // ---------- dynamic comparison target & swings list ----------
  function getCompareClip() {
    if (!S.swing) return null;
    if (S.compareClip) {
      if (!S.swings.length || S.swings.some((x) => x.clip === S.compareClip)) return S.compareClip;
    }
    return /iron|wedge/i.test([S.swing.title, S.swing.clip, S.swing.club].join(" ")) ? "rory-iron" : "rory-sim";
  }
  function setCompareClip(c) {
    S.compareClip = c || null;
    if (S.swing && S.swing.clip) {
      try {
        if (S.compareClip) localStorage.setItem("openswing.compare." + S.swing.clip, S.compareClip);
        else localStorage.removeItem("openswing.compare." + S.swing.clip);
      } catch (e) {}
    }
    render();
  }
  function syncHasRaw() {
    if (!S.swing || !S.swings.length) {
      S.hasRaw = false;
    } else {
      const sw = S.swings.find((x) => x.clip === S.swing.clip);
      S.hasRaw = !!(sw && ("has_raw" in sw ? sw.has_raw : sw.hasRaw));
    }
    syncMarkerPick();
  }
  function setSwings(list) {
    S.swings = Array.isArray(list) ? list : [];
    syncHasRaw();
    if (S.swing) render();
  }
  function getSwings() { return S.swings || []; }
  function titleOfClip(c) {
    if (!c) return null;
    const sw = (S.swings || []).find((x) => x.clip === c);
    if (sw && sw.title) return sw.title;
    if (/^rory-/i.test(c)) return "Rory";
    return c;
  }

  function cycleSpeed() {
    S.speedIdx = (S.speedIdx + 1) % SPEEDS.length;
    const sp = SPEEDS[S.speedIdx];
    $("btnSpeed").textContent = sp + "x";
    for (const k in videos) videos[k].playbackRate = sp;
    if (S.playing && S.clock === "synthetic") synth = { t0: performance.now(), f0: S.frame };
  }

  function setView(k) {
    if (!S.views[k] || k === S.view) return;
    const wasPlaying = S.playing;
    if (wasPlaying) pause();
    // On a P position, land on that P in the other view; between P positions,
    // interpolate between matching P positions so both views stay on the same moment.
    const prevFrame = S.frame;
    const fromPos = positions();
    const onP = pAt(prevFrame);
    S.view = k;
    const toPos = positions();
    const same = onP && toPos.find((p) => p.p === onP.p);
    let nextFrame = prevFrame;
    if (same) {
      nextFrame = same.frame;
    } else {
      const pairFrom = [], pairTo = [];
      for (const pName of P_ORDER) {
        const a = fromPos.find((p) => p.p === pName);
        const b = toPos.find((p) => p.p === pName);
        if (a && b) { pairFrom.push(a); pairTo.push(b); }
      }
      if (pairFrom.length >= 2) nextFrame = matchFrame(prevFrame, pairFrom, pairTo);
    }
    S.frame = clampFrame(nextFrame);
    showActiveVideo();
    applyZoom();
    seekVideo();
    updateStageMsg();
    buildTicks();
    syncMarkerPick();
    render();
  }

  function setTab(t) {
    if (S.playing && t !== "analyze") pause();
    S.tab = t;
    for (const b of document.querySelectorAll(".tab")) b.classList.toggle("active", b.dataset.tab === t);
    $("screen-analyze").hidden = t !== "analyze";
    for (const id of ["measurements", "compare"]) $("screen-" + id).hidden = t !== "data";
    $("screen-rory").hidden = t !== "data" || !S.swing || S.swing.clip !== "rory-sim";   // the answer-key check only exists for that swing
    document.querySelector("main").classList.toggle("data", t === "data");
    $("viewToggle").hidden = false;
    if (history.replaceState) history.replaceState(null, "", location.search + (t === "analyze" ? "" : "#" + t));
    if (t === "data" && !$("screen-rory").hidden) loadScorecard();
    render();
  }

  // The scorecard is regenerated after every run, so re-read it on each visit.
  async function loadScorecard() {
    if (!S.scorecardPath) return;
    try {
      const res = await fetch("/" + S.scorecardPath, { cache: "no-store" });
      S.scorecard = res.ok ? await res.json() : null;
    } catch (e) {
      S.scorecard = null;
    }
    if (S.tab === "data") renderRory();
  }

  // ---------- rendering ----------
  function render() {
    if (!S.swing) return;
    renderHeader();
    if (S.tab === "analyze") renderAnalyze();
    else {
      renderMeasurements();
      if (window.Compare) window.Compare.render();
      if (!$("screen-rory").hidden) renderRory();
    }
  }

  function renderHeader() {
    const c = clip();
    const info = [S.swing.title || c.title, c.capture_note].filter(Boolean).join(" · ");
    $("clipInfo").textContent = info;
    $("clipInfo").title = info;
    for (const b of $("viewToggle").querySelectorAll("button")) {
      b.classList.toggle("active", b.dataset.view === S.view);
      b.disabled = !S.views[b.dataset.view];
    }
  }

  function renderAnalyze() {
    const r = R(), c = r.clip, f = S.frame;
    const at = pAt(f), before = pBefore(f), after = pAfter(f);

    // transport line
    const src = r.markers_source ? " · " : "";
    const where = $("whereLine");
    where.textContent = "";
    const lead = at ? at.p + " · " + at.name
      : before && after ? before.p + " → " + after.p
      : before ? "After " + before.p : "Before " + (after ? after.p : "P1");
    where.append(lead + " · frame " + (f + 1) + src);
    if (r.markers_source) {
      const b = document.createElement("b");
      b.textContent = r.markers_source;
      where.appendChild(b);
    }

    const tog = (id, on) => { $(id).classList.toggle("on", !!on); $(id).setAttribute("aria-pressed", on ? "true" : "false"); };
    tog("btnSkeleton", S.showSkeleton); tog("btnHand", S.showHand); tog("btnGhost", S.showGhost); tog("btnAvatar", S.avatar); tog("btnMirror", S.mirror);
    $("btnMirror").title = mirrorTitle();
    tog("btnVideo", S.showVideo);
    const use3d = S.avatar && has3d();
    const split = !!(use3d && S.showVideo);
    const no2d = !S.showVideo || (use3d && !split);
    $("btnSkeleton").disabled = $("btnGhost").disabled = no2d;
    $("stage").classList.toggle("avatar-on", use3d && !split);
    $("stage").classList.toggle("split", split);
    updateStageMsg();

    renderTimeline(before);
    renderSidebar(at, before, after);
    if (window.Graphs) window.Graphs.sync();
    draw();
  }

  let sidebarCache = { key: null, result: null, items: [] };
  function renderSidebar(at, before, after) {
    const r = R(), f = S.frame;
    const view = VIEW_LABEL[S.view].toLowerCase();
    if (at) {
      $("sideKicker").textContent = "AT " + at.p + " · FROM ADDRESS";
      const parts = at.name.split(",");
      $("sideTitle").textContent = parts[0].trim();
      const rest = parts.slice(1).join(",").trim();
      $("sideSub").textContent = rest ? cap(rest) + " · " + view : cap(view);
    } else {
      $("sideKicker").textContent = "FRAME " + (f + 1);
      $("sideTitle").textContent = before && after ? before.p + " → " + after.p
        : before ? "After " + before.p : "Before " + (after ? after.p : "P1");
      $("sideSub").textContent = before && after ? "Between positions · " + view : cap(view);
    }

    const cacheKey = (S.swing ? S.swing.clip : "") + "|" + S.view + "|" + r.measurements.map((m) => m.id).join(",");
    if (sidebarCache.key !== cacheKey || sidebarCache.result !== r) {
      const box = $("mrows");
      box.textContent = "";
      const p1 = r.positions.find((p) => p.p === "P1");
      const items = [];
      for (const m of r.measurements) {
        const row = document.createElement("div");
        row.className = "mrow";
        const tc = trustClass(m.trust);
        row.innerHTML =
          '<span class="mg"></span><div class="mtxt"><div class="ml"></div><div class="ms"></div></div>' +
          '<div class="mv"></div>' +
          '<div class="mt ' + tc + '-t"><span class="dot ' + tc + '"></span></div>' +
          '<div class="mbar"><i class="mbar-home"></i><i class="mbar-now"></i></div>';
        row.querySelector(".ml").textContent = m.label;
        row.querySelector(".ms").textContent = m.sub || "";
        row.querySelector(".ms").title = m.sub || "";
        row.querySelector(".mt").append(m.trust);
        row.title = m.trust + ": " + (m.why || "") + "\nThe bar shows where this sits between its lowest and highest in the swing; the tick is address.\nClick to put this on the graph or take it off.";
        const rg = rangeOf(r, m);
        const bar = row.querySelector(".mbar");
        const barHome = bar.querySelector(".mbar-home");
        const barNow = bar.querySelector(".mbar-now");
        const home = p1 && m.series ? m.series[p1.frame] : null;
        if (rg.ok && isNum(home)) {
          barHome.style.left = Math.max(0, Math.min(100, ((home - rg.lo) / (rg.hi - rg.lo)) * 100)) + "%";
        } else {
          barHome.hidden = true;
        }
        const key = S.view + ":" + m.id;
        row.addEventListener("click", () => { if (window.Graphs) window.Graphs.toggle(key); });
        box.appendChild(row);
        items.push({ m, key, row, mg: row.querySelector(".mg"), mv: row.querySelector(".mv"), bar, barNow, rg });
      }
      sidebarCache = { key: cacheKey, result: r, items };
    }

    for (const it of sidebarCache.items) {
      const m = it.m;
      const v = m.series ? m.series[f] : null;
      const ok = isNum(v);
      const val = fmtValue(m, v, true);
      it.mv.textContent = (m.trust === "Rough" && ok ? "≈ " : "") + val;
      it.mv.classList.toggle("na", !ok);
      if (it.rg.ok && ok) {
        it.bar.classList.remove("na");
        it.barNow.style.left = Math.max(0, Math.min(100, ((v - it.rg.lo) / (it.rg.hi - it.rg.lo)) * 100)) + "%";
      } else {
        it.bar.classList.add("na");
      }
      const col = window.Graphs ? window.Graphs.colorOf(it.key) : null;
      it.row.classList.toggle("graphed", !!col);
      if (col) {
        it.row.style.setProperty("--mc", col);
        it.mg.style.background = col;
        it.mg.style.borderColor = col;
      } else {
        it.row.style.removeProperty("--mc");
        it.mg.style.background = "";
        it.mg.style.borderColor = "";
      }
    }
  }

  // lowest and highest a measurement reaches between P1 and P10
  const rangeCache = new WeakMap();
  function rangeOf(r, m) {
    let g = rangeCache.get(m);
    if (g) return g;
    const fr = r.positions.map((p) => p.frame), a = Math.min.apply(null, fr), b = Math.max.apply(null, fr);
    let lo = Infinity, hi = -Infinity;
    for (let i = a; i <= b; i++) { const v = m.series ? m.series[i] : null; if (isNum(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }
    g = { lo, hi, a, b, ok: isFinite(lo) && hi - lo > 1e-6 };
    rangeCache.set(m, g);
    return g;
  }

  function buildTicks() {
    const box = $("tlTicks");
    box.textContent = "";
    const n = nFrames() - 1 || 1;
    for (const p of positions()) {
      const x = (p.frame / n) * 100 + "%";
      const tick = document.createElement("div");
      tick.className = "tick";
      tick.style.left = x;
      tick.dataset.p = p.p;
      const lab = document.createElement("button");
      lab.className = "tlabel";
      lab.style.left = x;
      lab.textContent = p.p;
      lab.dataset.p = p.p;
      const keyNum = p.p === "P10" ? "0" : p.p.slice(1);
      lab.title = p.p + " · " + p.name + " · frame " + (p.frame + 1) + "\nClick to jump · Shift + " + keyNum + " to move here";
      lab.addEventListener("pointerdown", (e) => e.stopPropagation());
      lab.addEventListener("click", (e) => { e.stopPropagation(); setFrame(p.frame); });
      box.append(tick, lab);
    }
    layoutTickLabels();
  }

  // Labels for positions only a few frames apart (P8/P9) drop to a second row.
  function layoutTickLabels() {
    if (!S.swing || !S.views || !S.views[S.view]) return;
    const tl = $("timeline");
    const width = tl.clientWidth;
    if (!width) return;
    const n = nFrames() - 1 || 1;
    let lastX = -1e9, lastLow = false, anyLow = false;
    for (const p of positions()) {
      const px = (p.frame / n) * width;
      const low = px - lastX < 22 && !lastLow;
      for (const el of $("tlTicks").querySelectorAll('[data-p="' + p.p + '"]')) el.classList.toggle("low", low);
      lastLow = low;
      lastX = px;
      anyLow = anyLow || low;
    }
    tl.classList.toggle("two-rows", anyLow);
  }

  function renderTimeline(before) {
    const n = nFrames() - 1 || 1;
    const pct = (S.frame / n) * 100 + "%";
    $("tlFill").style.width = pct;
    $("tlHead").style.left = pct;
    const cur = before ? before.p : null;
    for (const el of $("tlTicks").children) el.classList.toggle("on", el.dataset.p === cur);
  }

  // ---------- canvas ----------
  const canvas = $("overlay");
  const ctx = canvas.getContext("2d");

  let lastSplit = false;
  function draw() {
    if (!S.swing || !S.views || !S.views[S.view] || S.tab !== "analyze") return;
    const stage = $("stage");
    const split = isSplit();
    stage.classList.toggle("split", split);
    // the video's width just changed (side by side on or off): redo the zoom and mirror for the new width
    if (split !== lastSplit) { lastSplit = split; applyZoom(); return; }
    const cw = paneW(), ch = stage.clientHeight;
    const dpr = window.devicePixelRatio || 1;
    if (canvas.width !== Math.round(cw * dpr) || canvas.height !== Math.round(ch * dpr)) {
      canvas.width = Math.round(cw * dpr);
      canvas.height = Math.round(ch * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cw, ch);

    const r = R(), c = r.clip, f = S.frame;
    // Same math as CSS object-fit: contain on the <video>, so they line up.
    const s0 = Math.min(cw / c.width, ch / c.height);
    const Zm = zoomOf();
    const s = s0 * Zm.k;
    const ox = ((cw - c.width * s0) / 2) * Zm.k + Zm.tx, oy = ((ch - c.height * s0) / 2) * Zm.k + Zm.ty;
    const X = S.mirror ? (pt) => cw - (ox + pt[0] * s) : (pt) => ox + pt[0] * s, Y = (pt) => oy + pt[1] * s;

    // 3D body when avatar3d.json exists for this swing
    const A3 = window.Avatar3D, use3d = S.avatar && has3d();
    for (const k in videos) videos[k].style.opacity = !S.showVideo || (use3d && !split) ? "0" : "";
    if (A3) A3.show(use3d, split);
    if (A3 && A3.setMirror) A3.setMirror(S.mirror);
    if (use3d) {
      const fp = (n) => { const q = positions().find((p) => p.p === n); return q ? q.frame : null; };
      A3.setRow(S.view, f, { p1: fp("P1"), p4: fp("P4"), p7: fp("P7"), trail: S.showHand });
      drawGhost3d(f);
      if (!split) return;                     // 3D only: nothing to draw on the video
    } else if (!S.showVideo) {
      return;
    }

    const frameOfP = (n) => { const q = positions().find((p) => p.p === n); return q ? q.frame : null; };
    const p1 = positions().find((p) => p.p === "P1");
    const A = avatarHeight(r), size = A.h * s;
    const LF = window.LabFigure;

    // hand path from P1 to now: blue going back, red coming down, pale after the hit
    if (S.showHand && p1 && r.hand_path && f > p1.frame) {
      const f4 = frameOfP("P4"), f7 = frameOfP("P7");
      const colorAt = (i) => (f4 != null && i <= f4 ? LF.PHASE.back : f7 != null && i > f7 ? LF.PHASE.through : LF.PHASE.down);
      const good = (h) => h && isNum(h[0]) && isNum(h[1]);
      const wd = Math.max(2, Math.min(4, size * 0.006));
      ctx.save();
      ctx.lineJoin = ctx.lineCap = "round";
      // dark edge first, in one go
      ctx.strokeStyle = "rgba(8,9,7,0.5)"; ctx.lineWidth = wd + 2.5;
      ctx.beginPath();
      let pen = false;
      for (let i = p1.frame; i <= f; i++) {
        const h = r.hand_path[i];
        if (!good(h)) { pen = false; continue; }
        if (pen) ctx.lineTo(X(h), Y(h)); else { ctx.moveTo(X(h), Y(h)); pen = true; }
      }
      ctx.stroke();
      // then the colour, bucketed into 10 alpha steps per phase (~10-12 stroke calls total)
      const span = Math.max(1, f - p1.frame);
      const STEPS = 10;
      ctx.lineWidth = wd;
      let curCol = null, curBucket = -1, penUp = true, hasSeg = false;
      const flush = () => {
        if (!hasSeg) return;
        ctx.globalAlpha = 0.5 + 0.5 * ((curBucket + 0.5) / STEPS);
        ctx.strokeStyle = curCol;
        ctx.stroke();
        hasSeg = false;
      };
      for (let i = p1.frame + 1; i <= f; i++) {
        const a = r.hand_path[i - 1], b = r.hand_path[i];
        if (!good(a) || !good(b)) { penUp = true; continue; }
        const col = colorAt(i);
        const bucket = Math.min(STEPS - 1, Math.floor(((i - p1.frame) / span) * STEPS));
        if (col !== curCol || bucket !== curBucket) {
          flush();
          curCol = col; curBucket = bucket;
          ctx.beginPath();
          penUp = true;
        }
        if (penUp) { ctx.moveTo(X(a), Y(a)); penUp = false; }
        ctx.lineTo(X(b), Y(b));
        hasSeg = true;
      }
      flush();
      ctx.globalAlpha = 1;
      // a dot where the hands were at each position already passed
      ctx.font = "600 10px Inter, sans-serif"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      for (const p of positions()) {
        if (p.frame > f || p.frame < p1.frame) continue;
        const h = r.hand_path[p.frame];
        if (!good(h)) continue;
        const x = X(h), y = Y(h), col = colorAt(p.frame), on = p.frame === f;
        ctx.beginPath(); ctx.arc(x, y, on ? 9 : 7.5, 0, Math.PI * 2);
        ctx.fillStyle = on ? col : "rgba(13,14,12,0.9)"; ctx.fill();
        ctx.lineWidth = 1.5; ctx.strokeStyle = col; ctx.stroke();
        ctx.fillStyle = on ? "#0d0e0c" : "#f2f0e8";
        ctx.fillText(p.p.slice(1), x, y + 0.5);
      }
      ctx.restore();
    }

    if (!r.points) return;
    const P = r.points, idx = indexOf(r);
    // where the golfer stood at address, faint, behind the live skeleton
    if (S.showGhost && p1 && f !== p1.frame && P.xy[p1.frame]) {
      LF.draw(ctx, P.xy[p1.frame], null, idx, P.bones, X, Y, { ghost: true, color: "rgba(242,240,232,0.42)", size });
    }
    if (!S.showSkeleton || !P.xy[f]) return;
    LF.draw(ctx, P.xy[f], P.state[f], idx, P.bones, X, Y, { size });
  }

  const idxCache = new WeakMap();
  function indexOf(r) {
    let m = idxCache.get(r);
    if (!m) {
      m = {};
      r.points.names.forEach((n, i) => (m[n] = i));
      idxCache.set(r, m);
    }
    return m;
  }

  // ---------- measurements ----------
  function selected() {
    if (!S.sel) return null;
    const r = S.views[S.sel.view];
    const m = r && r.measurements.find((x) => x.id === S.sel.id);
    return m ? { r, m, view: S.sel.view } : null;
  }

  function renderMeasurements() {
    $("mNote").textContent = S.swing.note || "";
    const sel = selected();
    if (sel) {
      const { m, view } = sel;
      const tc = trustClass(m.trust);
      $("gTitle").textContent = m.label + (m.trust === "Rough" ? " ≈" : "");
      const sub = m.sub ? cap(m.sub) + "." : "";
      $("gSub").textContent = VIEW_LABEL[view].replace("Face on", "Face-on").replace("Down the line", "Down-the-line") + " clip. " + sub;
      const tr = $("gTrust");
      tr.className = "g-trust " + tc + "-t";
      tr.textContent = "● " + m.trust + (m.why ? " · " + m.why : "");
      $("gBand").textContent = "Shaded band shows the tracking wobble, about " + fmtWobble(m) + ".";
    }
    renderGraph(sel);
    renderTable();
  }

  function niceStep(span, target) {
    const raw = span / Math.max(1, target);
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    for (const k of [1, 2, 2.5, 5, 10]) if (raw <= k * mag) return k * mag;
    return 10 * mag;
  }

  function renderGraph(sel) {
    const svg = $("graph");
    svg.textContent = "";
    if (!sel) return;
    const { r, m, view } = sel;
    const W = Math.max(320, svg.clientWidth || 800), H = svg.clientHeight || 300;
    svg.setAttribute("viewBox", "0 0 " + W + " " + H);
    const pos = r.positions;
    const p1 = pos.find((p) => p.p === "P1") || pos[0];
    const p10 = pos.find((p) => p.p === "P10") || pos[pos.length - 1];
    const f0 = p1.frame, f1 = Math.max(p10.frame, f0 + 1);
    const w = Number(m.wobble) || 0;
    const series = m.series || [];
    // Comparison swing at each P position (its own frames), if available
    const C = window.Compare;
    const cmpClip = C && C.modelName ? C.modelName() : getCompareClip();
    const cmpTitle = (C && C.modelTitle && C.modelTitle()) || titleOfClip(cmpClip) || "Rory";
    const isSame = !cmpClip || cmpClip === S.swing.clip;
    const comp = !isSame && C && C.model ? C.model(view) : null;
    const rm = comp && comp.measurements.find((x) => x.id === m.id);
    const compAt = (p) => (rm && rm.at && isNum(rm.at[p]) ? rm.at[p] : null);

    let lo = Infinity, hi = -Infinity;
    for (let i = f0; i <= f1; i++) {
      const v = series[i];
      if (isNum(v)) { lo = Math.min(lo, v - w); hi = Math.max(hi, v + w); }
    }
    for (const p of pos) {
      for (const v of [m.at ? m.at[p.p] : null, compAt(p.p)]) if (isNum(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    }
    if (!isFinite(lo)) { lo = 0; hi = 1; }
    if (hi - lo < (m.unit === "in" ? 1 : 4)) {
      const mid = (hi + lo) / 2, half = m.unit === "in" ? 0.5 : 2;
      lo = mid - half; hi = mid + half;
    }
    const stp = niceStep(hi - lo, 5);
    lo = Math.floor(lo / stp) * stp;
    hi = Math.ceil(hi / stp) * stp;

    const L = 52, Rm = 18, T = 30, B = 44;
    const x = (f) => L + ((f - f0) / (f1 - f0)) * (W - L - Rm);
    const y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
    const NS = "http://www.w3.org/2000/svg";
    const el = (tag, attrs, text, parent) => {
      const e = document.createElementNS(NS, tag);
      for (const k in attrs) e.setAttribute(k, attrs[k]);
      if (text != null) e.textContent = text;
      (parent || svg).appendChild(e);
      return e;
    };
    const defs = el("defs", {});
    const grad = el("linearGradient", { id: "gArea", x1: 0, x2: 0, y1: 0, y2: 1 }, null, defs);
    el("stop", { offset: "0", "stop-color": "#f5c518", "stop-opacity": "0.30" }, null, grad);
    el("stop", { offset: "1", "stop-color": "#f5c518", "stop-opacity": "0" }, null, grad);

    // the three parts of the swing, tinted
    const fOf = (n) => { const q = pos.find((p) => p.p === n); return q ? q.frame : null; };
    const f4 = fOf("P4"), f7 = fOf("P7");
    if (f4 != null && f7 != null) {
      for (const [a, b, cls, name] of [[f0, f4, "back", "BACKSWING"], [f4, f7, "down", "DOWNSWING"], [f7, f1, "through", "FOLLOW-THROUGH"]]) {
        el("rect", { class: "phase " + cls, x: x(a), y: T, width: Math.max(0, x(b) - x(a)), height: H - T - B });
        if (x(b) - x(a) > 90) el("text", { class: "phase-l " + cls, x: x(a) + 8, y: T - 10 }, name);
      }
    }

    const decimals = stp < 1 ? (stp < 0.1 ? 2 : 1) : 0;
    for (let v = lo; v <= hi + stp / 2; v += stp) {
      const yy = y(v);
      el("line", { class: "grid" + (Math.abs(v) < 1e-9 ? " zero" : ""), x1: L, x2: W - Rm, y1: yy, y2: yy });
      const lab = (Math.abs(v) < 1e-9 ? 0 : v).toFixed(decimals) + (m.unit === "in" ? "″" : "°");
      el("text", { class: "ylab", x: L - 10, y: yy + 4, "text-anchor": "end" }, lab);
    }

    // Highlight the P the video is on (active view), by name.
    const curName = (pAt(S.frame) || {}).p;
    const cur = curName ? pos.find((p) => p.p === curName) : null;
    const nowFrame = S.view === view ? S.frame : null;
    let lastX = -1e9, lastLow = false;
    for (const p of pos) {
      const xx = x(p.frame);
      const on = cur && cur.p === p.p;
      const low = xx - lastX < 26 && !lastLow; // P8/P9 can sit a few frames apart
      lastX = xx; lastLow = low;
      el("line", { class: "guide" + (on ? " on" : ""), x1: xx, x2: xx, y1: T, y2: H - B });
      const lab = el("text", { class: "xlab" + (on ? " on" : ""), x: xx, y: H - B + (low ? 33 : 19), "text-anchor": "middle" }, p.p);
      lab.addEventListener("click", () => setFrame(p.frame));
    }

    // wobble band + area + line, broken where the series has gaps
    const segs = [];
    let segm = null;
    for (let i = f0; i <= f1; i++) {
      const v = series[i];
      if (isNum(v)) { if (!segm) segs.push((segm = [])); segm.push([i, v]); }
      else segm = null;
    }
    const base = y(lo <= 0 && hi >= 0 ? 0 : lo);
    for (const sg of segs) {
      const pts = sg.map(([i, v]) => x(i).toFixed(1) + "," + y(v).toFixed(1));
      el("polygon", { class: "area", fill: "url(#gArea)", points: [x(sg[0][0]).toFixed(1) + "," + base.toFixed(1)].concat(pts, [x(sg[sg.length - 1][0]).toFixed(1) + "," + base.toFixed(1)]).join(" ") });
      if (w > 0) {
        const up = sg.map(([i, v]) => x(i).toFixed(1) + "," + y(v + w).toFixed(1));
        const dn = sg.slice().reverse().map(([i, v]) => x(i).toFixed(1) + "," + y(v - w).toFixed(1));
        el("polygon", { class: "band", points: up.concat(dn).join(" ") });
      }
      el("polyline", { class: "line", points: pts.join(" ") });
    }

    // Comparison swing: dashed line through its value at each position
    if (rm) {
      const rp = pos.map((p) => [x(p.frame), compAt(p.p)]).filter((q) => q[1] != null);
      if (rp.length > 1) el("polyline", { class: "rline", points: rp.map((q) => q[0].toFixed(1) + "," + y(q[1]).toFixed(1)).join(" ") });
      for (const p of pos) {
        const v = compAt(p.p);
        if (v == null) continue;
        const d = el("rect", { class: "rdot", x: x(p.frame) - 3.5, y: y(v) - 3.5, width: 7, height: 7, transform: "rotate(45 " + x(p.frame) + " " + y(v) + ")" });
        el("title", {}, cmpTitle + " at " + p.p + " · " + fmtValue(m, v, true), d);
      }
    }

    if (nowFrame != null && nowFrame >= f0 && nowFrame <= f1 && !cur) {
      el("line", { class: "now", x1: x(nowFrame), x2: x(nowFrame), y1: T, y2: H - B });
    }

    for (const p of pos) {
      let v = m.at ? m.at[p.p] : null;
      if (!isNum(v)) v = series[p.frame];
      if (!isNum(v)) continue;
      const on = cur && cur.p === p.p;
      const d = el("circle", { class: "pdot" + (on ? " on" : ""), cx: x(p.frame), cy: y(v), r: on ? 6 : 4 });
      el("title", {}, p.p + " · " + fmtValue(m, v, true), d);
      if (on) {
        const txt = fmtValue(m, v, true), bw = txt.length * 7.4 + 16, up = y(v) - T > 34;
        const bx = Math.max(L, Math.min(W - Rm - bw, x(p.frame) - bw / 2)), by = up ? y(v) - 32 : y(v) + 12;
        el("rect", { class: "vbadge", x: bx, y: by, width: bw, height: 22, rx: 6 });
        el("text", { class: "vbadge-t", x: bx + bw / 2, y: by + 15, "text-anchor": "middle" }, txt);
      }
    }

    // key
    const key = $("gKey");
    if (key) {
      key.textContent = "";
      const item = (cls, text) => { const s = document.createElement("span"); s.className = "gkey " + cls; s.textContent = text; key.appendChild(s); };
      item("mine", S.swing.title || "This swing");
      if (rm) item("rory", cmpTitle + " at each position");
      if (w > 0) item("wob", "Tracking wobble");
    }
  }

  // a small line of the whole swing for one table row
  function sparkline(r, m) {
    const g = rangeOf(r, m), Wd = 92, Hd = 22;
    if (!g.ok) return "";
    const n = 48; let d = "", pen = false;
    for (let k = 0; k <= n; k++) {
      const v = m.series[Math.round(g.a + ((g.b - g.a) * k) / n)];
      if (!isNum(v)) { pen = false; continue; }
      d += (pen ? "L" : "M") + (2 + (k / n) * (Wd - 4)).toFixed(1) + " " + (2 + (1 - (v - g.lo) / (g.hi - g.lo)) * (Hd - 4)).toFixed(1);
      pen = true;
    }
    return '<svg class="spark" viewBox="0 0 ' + Wd + " " + Hd + '" width="' + Wd + '" height="' + Hd + '"><path d="' + d + '"/></svg>';
  }

  function renderTable() {
    const table = $("ptable");
    table.textContent = "";
    const names = positions().map((p) => p.p);
    const curP = (pAt(S.frame) || {}).p || null;

    const cg = document.createElement("colgroup");
    cg.innerHTML = '<col class="c-name"><col class="c-trust"><col class="c-spark">' + names.map(() => "<col>").join("");
    table.appendChild(cg);

    const thead = table.createTHead();
    const hr = thead.insertRow();
    const th0 = document.createElement("th");
    th0.className = "lead";
    th0.colSpan = 3;
    th0.textContent = "Value at each position";
    hr.appendChild(th0);
    for (const n of names) {
      const th = document.createElement("th");
      th.className = "pcol" + (n === curP ? " on" : "");
      th.textContent = n;
      const p = positions().find((x) => x.p === n);
      th.title = n + " · " + p.name + " · frame " + (p.frame + 1) + " (click to put the video here)";
      th.addEventListener("click", () => setFrame(p.frame));
      hr.appendChild(th);
    }

    const tb = table.createTBody();
    for (const k of S.viewKeys) {
      const r = S.views[k];
      const sr = tb.insertRow();
      sr.className = "section";
      const sc = sr.insertCell();
      sc.colSpan = 3 + names.length;
      sc.textContent = VIEW_CLIP[k] || k.toUpperCase() + " CLIP";
      for (const m of r.measurements) {
        const tr = tb.insertRow();
        const isSel = S.sel && S.sel.view === k && S.sel.id === m.id;
        tr.className = "mrow-t" + (isSel ? " sel" : "");
        const tc = trustClass(m.trust);
        const c1 = tr.insertCell();
        c1.className = "name";
        c1.innerHTML = '<span class="dot ' + tc + '"></span>';
        c1.append(m.label + (m.trust === "Rough" ? " ≈" : ""));
        const u = document.createElement("span");
        u.className = "u";
        u.textContent = m.unit === "in" ? " in" : " " + m.unit;
        c1.appendChild(u);
        c1.title = m.sub || "";
        const c2 = tr.insertCell();
        c2.className = "trust " + tc + "-t";
        c2.textContent = m.trust;
        c2.title = m.why || "";
        const c3 = tr.insertCell();
        c3.className = "sp";
        c3.innerHTML = sparkline(r, m);
        c3.title = "The whole swing, P1 to P10";
        for (const n of names) {
          const v = m.at ? m.at[n] : null;
          const td = tr.insertCell();
          td.className = "v" + (n === curP ? " on" : "") + (isNum(v) ? "" : " na");
          td.textContent = fmtValue(m, v, false);
        }
        tr.addEventListener("click", () => { S.sel = { view: k, id: m.id }; renderMeasurements(); });
      }
    }
  }

  // ---------- rory test ----------
  const RORY_SECTIONS = {
    "Face on": { label: "Face on" },
    "DTL": { label: "Down the line" },
    "Both views": { label: "Both views", caption: "Only possible on this clip, because both cameras filmed the same swing." },
    "—": { label: "Not measured yet" },
  };

  function rNum(v, unit, decimals) {
    if (!isNum(v)) return "—";
    return v.toFixed(decimals) + (unit === "°" ? "°" : unit || "");
  }

  function renderRory() {
    const sc = S.scorecard;
    const section = $("screen-rory");
    const has = !!(sc && Array.isArray(sc.rows));
    $("roryLater").hidden = has;
    $("roryBody").hidden = !has;
    section.classList.toggle("later", !has);
    if (!has) return;

    const hist = Array.isArray(sc.history) ? sc.history : [];
    $("rKicker").textContent = "RORY TEST · DRIVER · RUN " + Math.max(1, hist.length);
    $("rWithin").textContent = sc.within;
    $("rOf").textContent = "of " + sc.of + " within tolerance";
    $("rText").textContent = "Published 3D numbers stay hidden while OpenSwing measures, then it is scored. " + (sc.caveat || "");
    $("rSource").textContent = sc.source ? "Source: " + sc.source : "";

    const runs = $("rRuns");
    runs.textContent = "";
    hist.forEach((h, i) => {
      const run = document.createElement("div");
      run.className = "r-run" + (i === hist.length - 1 ? " latest" : "");
      run.title = (h.date ? h.date + " · " : "") + (h.label || "");
      run.innerHTML = '<span class="r-run-name"></span><span class="r-bar"></span><span class="r-run-n"></span><span class="r-run-l"></span>';
      run.querySelector(".r-run-name").textContent = "Run " + (i + 1);
      run.querySelector(".r-bar").style.width = (h.of ? Math.max(0, Math.min(1, h.within / h.of)) * 160 : 0) + "px";
      run.querySelector(".r-run-n").textContent = h.within + "/" + h.of;
      run.querySelector(".r-run-l").textContent = h.label || "";
      runs.appendChild(run);
    });

    const table = $("rTable");
    table.textContent = "";
    const head = table.createTHead().insertRow();
    const cols = [["Measurement", ""], ["At", ""], ["Clip", ""], ["Trust", ""], ["GEARS", "num"],
      ["OpenSwing", "num"], ["Gap", "num"], ["Allowed", "num"], ["Result", "res"]];
    for (const [t, c] of cols) {
      const th = document.createElement("th");
      th.textContent = t;
      if (c) th.className = c;
      head.appendChild(th);
    }
    const order = [];
    const groups = {};
    for (const r of sc.rows) {
      const k = r.clip || "—";
      if (!groups[k]) { groups[k] = []; order.push(k); }
      groups[k].push(r);
    }
    const tb = table.createTBody();
    for (const k of order) {
      const meta = RORY_SECTIONS[k] || { label: k };
      const sr = tb.insertRow();
      sr.className = "rsec";
      const sc0 = sr.insertCell();
      sc0.colSpan = cols.length;
      sc0.innerHTML = '<span class="sl"></span>' + (meta.caption ? '<span class="sc"></span>' : "");
      sc0.querySelector(".sl").textContent = meta.label;
      if (meta.caption) sc0.querySelector(".sc").textContent = meta.caption;
      for (const r of groups[k]) {
        const tr = tb.insertRow();
        const unit = r.unit || "";
        const res = String(r.result || "");
        const outside = res === "Outside";
        const td = (cls, text) => {
          const c = tr.insertCell();
          if (cls) c.className = cls;
          if (text != null) c.textContent = text;
          return c;
        };
        const name = td("mname", r.measurement);
        if (r.note) {
          const n = document.createElement("span");
          n.className = "rnote";
          n.textContent = r.note;
          name.appendChild(n);
        }
        td("at", r.at || "—");
        td("clip", r.clip || "—");
        const trust = td("trust " + (r.trust && r.trust !== "—" ? trustClass(r.trust) + "-t" : "dim"));
        if (r.trust && r.trust !== "—") {
          trust.innerHTML = '<span class="dot ' + trustClass(r.trust) + '"></span>';
          trust.append(r.trust);
        } else trust.textContent = "—";
        td("num", (r.minimum ? ">" : "") + rNum(r.gears, unit, 0));
        td("num" + (isNum(r.lab) ? "" : " dim"), (r.trust === "Rough" && isNum(r.lab) ? "≈ " : "") + rNum(r.lab, unit, 1));
        td("num gap" + (outside ? " outside" : "") + (isNum(r.gap) ? "" : " dim"),
          isNum(r.gap) ? (r.gap < 0 ? "-" : "+") + Math.abs(r.gap).toFixed(1) : "—");
        td("num allowed", r.minimum ? "at least" : "±" + r.allowed);
        td("res " + (res === "Within" ? "within" : outside ? "outside" : "notm"), res || "—");
      }
    }
  }

  // ---------- input ----------
  // ---------- Comparison swing see-through in 3D ----------
  // Matching frame: the same share of the way between the same two P positions.
  function matchFrame(f, mine, theirs) {
    const a = mine.map((p) => p.frame), b = theirs.map((p) => p.frame);
    if (f <= a[0]) return b[0] - (a[0] - f);
    for (let i = 0; i < a.length - 1; i++) if (f <= a[i + 1]) return b[i] + ((f - a[i]) / Math.max(1, a[i + 1] - a[i])) * (b[i + 1] - b[i]);
    return b[b.length - 1] + (f - a[a.length - 1]);
  }
  function drawGhost3d(f) {
    const A3 = window.Avatar3D, C = window.Compare;
    const name = C && C.modelName ? C.modelName() : getCompareClip();
    const off = () => { A3.setGhost(null); S.ghostFlipped = null; syncGhostButton(); };
    if (!S.ghost || !name || name === S.swing.clip) return off();
    const comp = C && C.model ? C.model(S.view) : null;
    if (!comp) return off();
    const path = "out/" + name + "/avatar3d.json";
    const pick = (ps) => P_ORDER.map((p) => ps.find((q) => q.p === p)).filter(Boolean);
    const mine = pick(positions()), theirs = pick(comp.positions);
    if (mine.length !== 10 || theirs.length !== 10) return off();
    const rf = Math.max(0, Math.min(comp.clip.frames - 1, Math.round(matchFrame(f, mine, theirs))));
    const rows = A3.rowsOf ? A3.rowsOf(path, S.view) : null;
    if (!rows) { A3.setGhost(path, 0, null); A3.setGhost(null); return; }   // still loading; the "avatar3d" event redraws
    const myRows = A3.rowsOf("out/" + S.swing.clip + "/avatar3d.json", S.view);
    S.ghostFlipped = A3.setGhost(path, rows[rf], { curRow0: myRows ? myRows[mine[0].frame] : 0, ghostRow0: rows[theirs[0].frame] });
    syncGhostButton();
  }
  function syncGhostButton() {
    const b = $("btnRory3d"); if (!b) return;
    const C = window.Compare;
    const name = C && C.modelName ? C.modelName() : getCompareClip();
    const label = (C && C.modelTitle && C.modelTitle()) || titleOfClip(name) || "Rory";
    b.hidden = !name || name === (S.swing && S.swing.clip);
    b.classList.toggle("on", !!S.ghost);
    // The comparison golfer is drawn the same hand as the open swing, so say so when that is flipped
    const flipped = S.ghostFlipped != null && name && shownHand() !== handedOf(name);
    b.textContent = S.ghost ? label + " overlaid" + (flipped ? " · flipped to " + shownHand() + "-handed" : "") : "Overlay " + label;
    b.title = "Draw " + label + " see-through on top, the same height, matched P position to P position, turned to the same hand (R)";
  }

  // ---------- snapshot, CSV export, and keyboard shortcuts help ----------
  function downloadBlob(blob, filename) {
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function saveSnapshot() {
    if (!S.swing || !S.views[S.view]) return;
    try {
      const stage = $("stage");
      const stageW = stage.clientWidth, stageH = stage.clientHeight;
      if (!stageW || !stageH) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const off = document.createElement("canvas");
      off.width = Math.round(stageW * dpr);
      off.height = Math.round(stageH * dpr);
      const octx = off.getContext("2d");
      octx.setTransform(dpr, 0, 0, dpr, 0, 0);
      octx.fillStyle = "#10110e";
      octx.fillRect(0, 0, stageW, stageH);

      const use3d = S.avatar && has3d();
      const split = !!(use3d && S.showVideo);
      const avCanvas = $("avatar3d");
      if (use3d && window.Avatar3D && window.Avatar3D.refresh) window.Avatar3D.refresh();

      if (!use3d || split) {
        const cw = paneW();
        const r = R(), c = r.clip;
        const v = activeVideo();
        octx.save();
        octx.beginPath();
        octx.rect(0, 0, cw, stageH);
        octx.clip();
        if (S.showVideo && v && !S.videoBroken[S.view] && v.readyState >= 2) {
          const vw = v.videoWidth || c.width, vh = v.videoHeight || c.height;
          const s0 = Math.min(cw / vw, stageH / vh);
          const Zm = zoomOf(), s = s0 * Zm.k;
          const ox = ((cw - vw * s0) / 2) * Zm.k + Zm.tx;
          const oy = ((stageH - vh * s0) / 2) * Zm.k + Zm.ty;
          octx.save();
          if (S.mirror) { octx.translate(cw, 0); octx.scale(-1, 1); }
          octx.drawImage(v, ox, oy, vw * s, vh * s);
          octx.restore();
        }
        if (canvas.width > 0 && canvas.height > 0) {
          octx.drawImage(canvas, 0, 0, cw, stageH);
        }
        octx.restore();
      }
      if (use3d && avCanvas && avCanvas.width > 0 && avCanvas.height > 0) {
        const x0 = split ? paneW() : 0;
        const w0 = split ? stageW - x0 : stageW;
        octx.drawImage(avCanvas, x0, 0, w0, stageH);
        if (split) {
          octx.fillStyle = "#24271f";
          octx.fillRect(x0, 0, 1, stageH);
        }
      }

      const filename = (S.swing.clip || "swing") + "-" + S.view + "-f" + (S.frame + 1) + ".png";
      if (off.toBlob) {
        off.toBlob((blob) => {
          if (!blob) { toast("Could not create snapshot image.", true); return; }
          downloadBlob(blob, filename);
          toast("Saved " + filename);
        }, "image/png");
      } else {
        const a = document.createElement("a");
        a.href = off.toDataURL("image/png");
        a.download = filename;
        document.body.appendChild(a); a.click(); a.remove();
        toast("Saved " + filename);
      }
    } catch (err) {
      toast("Could not save snapshot: " + (err && err.message ? err.message : err), true);
    }
  }

  function exportCsv() {
    if (!S.swing || !S.viewKeys.length) return;
    const csvCell = (v) => {
      if (v == null) return "";
      const s = String(v);
      return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    };
    const rows = [["View", "Measurement", "Unit", "Trust"].concat(P_ORDER)];
    for (const k of S.viewKeys) {
      const r = S.views[k];
      if (!r || !Array.isArray(r.measurements)) continue;
      const viewName = VIEW_LABEL[k] || k;
      for (const m of r.measurements) {
        const row = [viewName, m.label || m.id, m.unit || "", m.trust || ""];
        for (const p of P_ORDER) {
          const val = m.at ? m.at[p] : null;
          row.push(isNum(val) ? (m.unit === "in" ? (Math.round(val * 10) / 10).toFixed(1) : String(Math.round(val * 10) / 10)) : "");
        }
        rows.push(row);
      }
    }
    const csv = rows.map((r) => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
    const filename = (S.swing.clip || "swing") + "-measurements.csv";
    downloadBlob(new Blob([csv], { type: "text/csv;charset=utf-8" }), filename);
    toast("Downloaded " + filename);
  }

  function setupHelpDialog() {
    const dlg = $("helpDlg");
    if (!dlg) return;
    const sections = [
      ["Playback & positions (Swing tab)", [
        ["Space", "Play or pause"],
        ["← / →", "Step back or forward 1 frame"],
        ["Shift + ← / →", "Jump back or forward 10 frames"],
        ["1–9, 0", "Jump to P1–P9 or P10"],
        ["Shift + 1–9, 0", "Move P1–P10 marker to the current frame"],
      ]],
      ["Video, 3D & zoom (Swing tab)", [
        ["V", "Show or hide video"],
        ["A", "Show or hide 3D avatar"],
        ["R", "Toggle comparison overlay in 3D"],
        ["Z", "Zoom to golfer or reset zoom"],
        ["+ / -", "Zoom in or out"],
      ]],
      ["Data tab & general", [
        ["M", "Mirror left / right (viewing only)"],
        ["← / → or 1–0", "Switch P position on Compare"],
        ["?", "Open or close this shortcuts list"],
        ["Esc", "Close open dialog"],
      ]],
    ];
    dlg.textContent = "";
    const wrap = document.createElement("div");
    wrap.className = "help-body";
    const head = document.createElement("div");
    head.className = "help-head";
    const h2 = document.createElement("h2");
    h2.textContent = "Keyboard shortcuts";
    const close = document.createElement("button");
    close.type = "button";
    close.className = "pill";
    close.id = "helpClose";
    close.textContent = "Close";
    close.addEventListener("click", () => dlg.close());
    head.append(h2, close);
    wrap.appendChild(head);
    for (const [title, items] of sections) {
      const h3 = document.createElement("h3");
      h3.className = "help-sec";
      h3.textContent = title;
      wrap.appendChild(h3);
      const list = document.createElement("div");
      list.className = "help-list";
      for (const [key, desc] of items) {
        const row = document.createElement("div");
        row.className = "help-row";
        const kbd = document.createElement("kbd");
        kbd.className = "help-key";
        kbd.textContent = key;
        const span = document.createElement("span");
        span.textContent = desc;
        row.append(kbd, span);
        list.appendChild(row);
      }
      wrap.appendChild(list);
    }
    dlg.appendChild(wrap);
    dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
  }

  function toggleHelp() {
    const dlg = $("helpDlg");
    if (!dlg) return;
    if (dlg.open) dlg.close();
    else dlg.showModal();
  }

  // ---------- mirror ----------
  const handedOf = (clip) => S.handed[clip] || "right";
  // how the open swing is shown right now: as filmed, or flipped
  const shownHand = () => { const h = handedOf(S.swing && S.swing.clip); return S.mirror ? (h === "left" ? "right" : "left") : h; };
  function mirrorTitle() {
    const h = handedOf(S.swing && S.swing.clip), other = h === "left" ? "right" : "left";
    return S.mirror ? "Flipped: this " + h + "-handed swing is shown as " + other + "-handed. Click to show it as filmed (M)"
      : "Flip left to right, so this " + h + "-handed swing is shown as " + other + "-handed (M). Viewing only: nothing saved changes";
  }
  function setMirror(on) {
    S.mirror = !!on;
    try { localStorage.setItem("lab.mirror." + S.swing.clip, S.mirror ? "1" : "0"); } catch (e) {}
    applyZoom();
    render();
  }
  async function loadHanded(clip) {
    if (!clip || S.handed[clip]) return S.handed[clip];
    try {
      const r = await fetch("/markers/" + clip + ".json", { cache: "no-store" });
      if (r.ok) { const m = await r.json(); S.handed[clip] = m.handed === "left" ? "left" : "right"; }
    } catch (e) { /* treat as right handed */ }
    return S.handed[clip];
  }

  function bindUI() {
    for (const b of document.querySelectorAll(".tab")) b.addEventListener("click", () => setTab(b.dataset.tab));
    for (const b of $("viewToggle").querySelectorAll("button")) b.addEventListener("click", () => setView(b.dataset.view));
    $("btnPlay").addEventListener("click", togglePlay);
    $("btnBack").addEventListener("click", () => step(-1));
    $("btnFwd").addEventListener("click", () => step(1));
    $("btnSpeed").addEventListener("click", cycleSpeed);
    $("btnSkeleton").addEventListener("click", () => { S.showSkeleton = !S.showSkeleton; render(); });
    $("btnHand").addEventListener("click", () => { S.showHand = !S.showHand; render(); });
    $("btnGhost").addEventListener("click", () => { S.showGhost = !S.showGhost; render(); });
    window.addEventListener("avatar3d", () => { if (S.swing && S.views && S.views[S.view]) render(); });   // render, so the buttons catch up once the 3D body has loaded
    $("btnAvatar").addEventListener("click", () => setAvatar(!S.avatar));
    $("btnVideo").addEventListener("click", () => setVideo(!S.showVideo));
    $("btnMirror").addEventListener("click", () => setMirror(!S.mirror));
    if ($("btnSnapshot")) $("btnSnapshot").addEventListener("click", saveSnapshot);
    if ($("btnExportCsv")) $("btnExportCsv").addEventListener("click", exportCsv);
    if ($("btnHelp")) $("btnHelp").addEventListener("click", toggleHelp);
    setupHelpDialog();
    const mp = $("markerPick");
    if (mp) {
      mp.addEventListener("change", () => {
        const val = mp.value;
        mp.value = "";
        mp.blur();
        if (val) setMarkerHere(val);
      });
    }

    // Keep Space from re-clicking stage/transport buttons without blocking Enter for accessibility
    for (const b of document.querySelectorAll(".stage button, .transport button")) {
      b.addEventListener("keydown", (e) => { if (e.key === " ") e.preventDefault(); });
    }

    const tl = $("timeline");
    let dragging = false;
    const scrubTo = (e) => {
      const rect = tl.getBoundingClientRect();
      const t = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
      const f = Math.round(t * (nFrames() - 1));
      if (f !== S.frame || S.playing) setFrame(f);
    };
    tl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      dragging = true;
      tl.setPointerCapture(e.pointerId);
      scrubTo(e);
    });
    tl.addEventListener("pointermove", (e) => { if (dragging) scrubTo(e); });
    const stop = () => (dragging = false);
    tl.addEventListener("pointerup", stop);
    tl.addEventListener("pointercancel", stop);

    document.addEventListener("keydown", (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const openDlg = document.querySelector("dialog[open]");
      if (openDlg) {
        if (e.key === "?" && openDlg.id === "helpDlg") { e.preventDefault(); openDlg.close(); }
        return;
      }
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "?") { e.preventDefault(); toggleHelp(); return; }
      if (e.key === "m" || e.key === "M") { e.preventDefault(); setMirror(!S.mirror); return; }
      if (S.tab !== "analyze") return;
      if (e.key === "ArrowLeft") { e.preventDefault(); step(e.shiftKey ? -10 : -1); }
      else if (e.key === "ArrowRight") { e.preventDefault(); step(e.shiftKey ? 10 : 1); }
      else if (e.key === " " || e.code === "Space") { e.preventDefault(); togglePlay(); }
      else if ((e.key === "r" || e.key === "R") && S.avatar) { e.preventDefault(); S.ghost = !S.ghost; render(); }
      else if (e.key === "a" || e.key === "A") { e.preventDefault(); setAvatar(!S.avatar); }
      else if (e.key === "v" || e.key === "V") { e.preventDefault(); setVideo(!S.showVideo); }
      else if (e.key === "z" || e.key === "Z") { e.preventDefault(); (zoomOf().k > 1.001 ? resetZoom() : zoomToGolfer()); }
      else if (e.key === "=" || e.key === "+" || e.key === "-" || e.key === "_") { e.preventDefault(); const st = $("stage"); zoomAt(paneW() / 2, st.clientHeight / 2, (e.key === "-" || e.key === "_") ? 1 / 1.25 : 1.25); }
      else if (e.shiftKey && /^Digit[0-9]$/.test(e.code)) { e.preventDefault(); const d = e.code.slice(5); setMarkerHere(d === "0" ? "P10" : "P" + d); }
      else if (/^[0-9]$/.test(e.key)) { e.preventDefault(); jumpToP(e.key === "0" ? "P10" : "P" + e.key); }
    });

    if ("ResizeObserver" in window) {
      new ResizeObserver(() => draw()).observe($("stage"));
      new ResizeObserver(() => layoutTickLabels()).observe($("timeline"));
      new ResizeObserver(() => { if (S.swing && S.tab === "data") renderGraph(selected()); }).observe($("graph"));
    } else {
      window.addEventListener("resize", () => render());
    }
  }

  function showError(err) {
    const box = $("loadError");
    box.hidden = false;
    box.textContent = "Couldn't open that swing.\n\n" + (err && err.message ? err.message : String(err)) +
      "\n\nClick Swings at the top to pick another or add your own. If nothing loads, run `python3 serve.py` in the project folder and open http://127.0.0.1:8765/";
  }

  // ---------- drag to resize: video / graph height, measurements panel width ----------
  // Sizes are remembered in this browser. Double-click a handle to go back to the default.
  window.LabLayout = { graphH: null };
  function bindResize() {
    const an = $("screen-analyze");
    const num = (k) => { try { const v = parseFloat(localStorage.getItem(k)); return v > 0 ? v : null; } catch (e) { return null; } };
    const keep = (k, v) => { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, String(Math.round(v))); } catch (e) {} };
    const setSide = (w) => { if (w) an.style.setProperty("--side-w", Math.round(w) + "px"); else an.style.removeProperty("--side-w"); };
    const setGraph = (h) => { window.LabLayout.graphH = h; if (window.Graphs) window.Graphs.sync(); };
    setSide(num("lab.sideW"));
    window.LabLayout.graphH = num("lab.graphH");
    const graphNow = () => { const g = $("gdock").querySelector("svg"); return window.LabLayout.graphH || (g ? g.getBoundingClientRect().height : 220); };

    function drag(handle, onStart, onMove, onEnd, onReset) {
      handle.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        handle.setPointerCapture(e.pointerId);
        handle.classList.add("on"); document.body.classList.add("resizing");
        const x0 = e.clientX, y0 = e.clientY, start = onStart();
        const move = (ev) => onMove(start, ev.clientX - x0, ev.clientY - y0);
        const up = () => {
          handle.removeEventListener("pointermove", move); handle.removeEventListener("pointerup", up); handle.removeEventListener("pointercancel", up);
          handle.classList.remove("on"); document.body.classList.remove("resizing"); onEnd();
        };
        handle.addEventListener("pointermove", move); handle.addEventListener("pointerup", up); handle.addEventListener("pointercancel", up);
      });
      handle.addEventListener("dblclick", onReset);
    }
    // the line under the video and the line over the graph both move the same border: down = bigger video, smaller graph
    const clampH = (h) => Math.max(110, Math.min(window.innerHeight * 0.7, h));
    for (const id of ["rzStage", "rzGraph"]) {
      drag($(id), graphNow, (h0, dx, dy) => setGraph(clampH(h0 - dy)), () => keep("lab.graphH", window.LabLayout.graphH),
        () => { keep("lab.graphH", null); setGraph(null); });
    }
    const side = an.querySelector(".side");
    const clampW = (w) => Math.max(240, Math.min(window.innerWidth * 0.55, w));
    drag($("rzSide"), () => side.getBoundingClientRect().width, (w0, dx) => setSide(clampW(w0 - dx)), () => keep("lab.sideW", side.getBoundingClientRect().width),
      () => { keep("lab.sideW", null); setSide(null); });
  }

  async function init() {
    bindUI();
    bindResize();
    try {
      await load();
    } catch (err) {
      showError(err);
      return;
    }
    setupVideos();
    bindZoom();
    applyZoom();
    buildTicks();
    syncMarkerPick();
    updateStageMsg();
    const hash = location.hash.replace("#", "");
    setTab(["data", "measurements", "compare", "rory"].includes(hash) ? "data" : "analyze");
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => render());
  }

  // Exposed for other viewer modules, console, and headless checks.
  window.MotionLab = {
    state: S, render, setFrame, jumpToP, setView, setTab, play, pause,
    setMarkerHere, setMirror, loadHanded, handedOf, shownHand,
    getCompareClip, setCompareClip, setSwings, getSwings, toast,
  };
  init();
})();
