// Swing picker and "Add swing" in the header.
(function () {
  "use strict";
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const here = new URLSearchParams(location.search).get("swing") || "out/rory-sim/swing.json";
  const hereClip = (here.match(/out\/([^/]+)\//) || [])[1];
  const api = (path, opt) => fetch(path, Object.assign({ cache: "no-store" }, opt)).then((r) => r.json().then((j) => ({ ok: r.ok, j })));
  const go = (clip) => { location.href = location.pathname + "?swing=out/" + clip + "/swing.json" + location.hash; };

  const right = document.querySelector(".top-right");
  const info = document.getElementById("clipInfo");
  info.hidden = true;
  const pick = el("button", "pill swing-pick", "Swings"); pick.title = "Open the swing library: students, models and their swings";
  right.prepend(pick);

  let poll = null;
  function list() {
    return api("/api/swings").then(({ j }) => {
      let busy = false;
      const mine = j.swings.find((x) => x.clip === hereClip);
      const run = j.swings.find((x) => x.job && x.job.state === "running");
      if (run) busy = true;
      pick.textContent = (mine ? mine.title : "Swings") + (run ? "  ·  tracking " + run.job.n + "/" + run.job.of : "") + "  ▾";
      if (busy && !poll) poll = setInterval(list, 5000);
      if (!busy && poll) { clearInterval(poll); poll = null; }
      return j.swings;
    }).catch(() => {});
  }
  list();

  // ---------- Add swing ----------
  const dlg = el("dialog", "add-dlg");
  dlg.innerHTML =
    '<form method="dialog" class="add-form">' +
    '<h2>Add a swing</h2>' +
    '<p class="add-note">A swing needs a face on and a down the line video. Tracking takes a few minutes per video and runs on this computer. You can keep using the Lab while it works.</p>' +
    '<div class="add-row two">' +
    '<label>Golfer<input name="person" required maxlength="60" list="addPeople" placeholder="Student or model name" autocomplete="off"><datalist id="addPeople"></datalist></label>' +
    '<label>Is a<select name="kind"><option value="student">Student</option><option value="model">Model</option></select></label>' +
    '</div>' +
    '<label>Swing name<input name="name" required maxlength="60" placeholder="e.g. 7 iron, Nov 23, before" autocomplete="off"></label>' +
    '<div class="add-row">' +
    '<label>Club<select name="club"><option value="iron">Iron</option><option value="driver">Driver</option><option value="wood">Fairway wood or hybrid</option><option value="wedge">Wedge</option></select></label>' +
    '<label>Height<span class="add-h"><input name="ft" type="number" min="3" max="7" value="5" required> ft <input name="inch" type="number" min="0" max="11" value="10" required> in</span></label>' +
    '<label>Plays<select name="hand"><option value="right">Right handed</option><option value="left">Left handed</option></select></label>' +
    '</div>' +
    '<div>' +
    '<label>Face on video<input name="fo" type="file" accept="video/*,.mp4,.mov,.m4v"></label>' +
    '<label>Down the line video<input name="dtl" type="file" accept="video/*,.mp4,.mov,.m4v"></label>' +
    '</div>' +
    '<p class="add-status" id="addStatus"></p>' +
    '<div class="add-actions"><button type="button" class="pill" id="addCancel">Cancel</button><button type="submit" class="pill add-go" id="addGo">Add swing</button></div>' +
    '</form>';
  document.body.append(dlg);
  const form = dlg.querySelector("form"), status = dlg.querySelector("#addStatus"), goBtn = dlg.querySelector("#addGo");
  const F = (n) => form.elements[n];
  let all = [];
  function rememberPerson() {            // same golfer as before: keep their height, hand and kind
    const before = all.find((x) => x.person.toLowerCase() === F("person").value.trim().toLowerCase());
    if (!before) return;
    F("kind").value = before.kind;
    if (before.height_in) { F("ft").value = Math.floor(before.height_in / 12); F("inch").value = Math.round(before.height_in % 12); }
    F("hand").value = before.left ? "left" : "right";
  }
  F("person").addEventListener("change", rememberPerson);

  function openAdd(person, kind) {
    status.textContent = ""; goBtn.disabled = false; form.reset();
    if (kind) F("kind").value = kind;
    list().then((swings) => {
      all = swings || [];
      const dl = dlg.querySelector("#addPeople"); dl.textContent = "";
      for (const n of [...new Set(all.map((x) => x.person))]) { const o = el("option"); o.value = n; dl.append(o); }
      if (person) { F("person").value = person; rememberPerson(); }
    });
    dlg.showModal();
  }
  dlg.querySelector("#addCancel").addEventListener("click", () => dlg.close());

  function upload(clip, view, file, say) {
    return new Promise((resolve, reject) => {
      const x = new XMLHttpRequest();
      x.open("PUT", "/api/upload?clip=" + clip + "&view=" + view + "&name=" + encodeURIComponent(file.name));
      x.upload.onprogress = (e) => { if (e.lengthComputable) say(Math.round((100 * e.loaded) / e.total)); };
      x.onload = () => { let j = {}; try { j = JSON.parse(x.responseText); } catch (e) {} x.status === 200 ? resolve() : reject(new Error(j.error || "Upload failed")); };
      x.onerror = () => reject(new Error("Upload failed"));
      x.send(file);
    });
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const person = F("person").value.trim(), name = F("name").value.trim(), club = F("club").value;
    const full = person + " · " + name;
    const clip = (full.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 40) || "swing") + "-" + Date.now().toString(36).slice(-4);
    const body = { clip, title: full, person, name, kind: F("kind").value, club, height_in: 12 * Number(F("ft").value) + Number(F("inch").value), left: F("hand").value === "left" };
    let ready;
    {
      const fo = F("fo").files[0], dtl = F("dtl").files[0];
      if (!fo && !dtl) { status.textContent = "Pick at least one video. Both give every measurement."; return; }
      body.has = { "face-on": !!fo, "down-the-line": !!dtl };
      ready = (fo ? upload(clip, "face-on", fo, (p) => (status.textContent = "Sending the face on video… " + p + "%")) : Promise.resolve())
        .then(() => dtl && upload(clip, "down-the-line", dtl, (p) => (status.textContent = "Sending the down the line video… " + p + "%")));
    }
    goBtn.disabled = true; status.textContent = "Starting…";
    ready.then(() => api("/api/add-swing", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }))
      .then(({ ok, j }) => { if (!ok) throw new Error(j.error || "Could not start"); watch(clip); })
      .catch((err) => { status.textContent = err.message; goBtn.disabled = false; });
  });

  function watch(clip) {
    list().then(renderLibrary);
    const t = setInterval(() => {
      api("/api/job?clip=" + clip).then(({ j }) => {
        if (j.state === "running") status.textContent = "Step " + j.n + " of " + j.of + ": " + j.step + ". You can close this and keep working; the swing shows up in the library when it is ready.";
        else if (j.state === "done") { clearInterval(t); status.textContent = "Ready. Opening it…"; go(clip); }
        else if (j.state === "failed") { clearInterval(t); status.textContent = j.error || "It did not finish."; goBtn.disabled = false; list(); }
      }).catch(() => {});
    }, 3000);
  }

  // ---------- Library: every golfer and their swings ----------
  const lib = el("dialog", "lib-dlg"), libHost = el("div"); libHost.id = "libHost";
  const libClose = el("button", "pill lib-close", "Close"); libClose.addEventListener("click", () => lib.close());
  lib.append(libHost, libClose); document.body.append(lib);
  let who = null, libTimer = null;
  try { who = localStorage.getItem("lab.library.who"); } catch (e) {}
  function renderLibrary(swings) {
    const host = libHost;
    if (!Array.isArray(swings)) return;
    all = swings;
    const people = [];
    for (const s of swings) {
      let p = people.find((x) => x.name === s.person);
      if (!p) people.push((p = { name: s.person, kind: s.kind, swings: [] }));
      p.swings.push(s);
    }
    const mine = swings.find((s) => s.clip === hereClip);
    if (!people.some((p) => p.name === who)) who = mine ? mine.person : people[0] && people[0].name;
    host.textContent = "";
    const side = el("aside", "lib-side");
    for (const [kind, word] of [["student", "Students"], ["model", "Models"]]) {
      const head = el("div", "lib-group"); head.append(el("span", null, word));
      const plus = el("button", "lib-plus", "+ Add"); plus.title = "Add a swing for a new " + kind;
      plus.addEventListener("click", () => openAdd("", kind)); head.append(plus);
      side.append(head);
      const group = people.filter((p) => p.kind === kind).sort((a, b) => a.name.localeCompare(b.name));
      if (!group.length) side.append(el("p", "lib-none", "None yet."));
      for (const p of group) {
        const b = el("button", "lib-person" + (p.name === who ? " on" : ""));
        b.append(el("span", null, p.name), el("em", null, String(p.swings.length)));
        b.addEventListener("click", () => { who = p.name; try { localStorage.setItem("lab.library.who", who); } catch (e) {} renderLibrary(all); });
        side.append(b);
      }
    }
    const main = el("div", "lib-main");
    const p = people.find((x) => x.name === who);
    if (p) {
      const top = el("div", "lib-top");
      const t = el("div"); t.append(el("div", "kicker", p.kind === "model" ? "MODEL" : "STUDENT"), el("h1", "lib-name", p.name));
      const addHere = el("button", "pill add-go", "+ Add a swing for " + p.name.split(" ")[0]);
      addHere.addEventListener("click", () => openAdd(p.name, p.kind));
      top.append(t, addHere); main.append(top);
      const grid = el("div", "lib-grid");
      for (const s of p.swings) {
        const running = s.job && s.job.state === "running", failed = s.job && s.job.state === "failed";
        const card = el("button", "lib-card" + (s.clip === hereClip ? " here" : "") + (s.ready ? "" : " wait"));
        const pic = el("div", "lib-pic");
        if (s.thumb && s.ready) { const v = el("video"); v.muted = true; v.preload = "metadata"; v.playsInline = true; v.src = "/" + s.thumb + "#t=0.5"; pic.append(v); }
        else pic.append(el("span", null, running ? "Tracking" : failed ? "Did not finish" : "No picture"));
        card.append(pic, el("b", null, s.name || s.title));
        card.append(el("span", "lib-sub", running ? "Step " + s.job.n + " of " + s.job.of + ": " + s.job.step
          : failed ? (s.job.error || "Tracking failed")
          : [s.added, s.note, s.checked ? "" : "P positions not checked yet"].filter(Boolean).join(" · ") || "Face on and down the line"));
        if (s.clip === hereClip) card.append(el("span", "lib-open", "Open now"));
        card.disabled = !s.ready;
        card.addEventListener("click", () => { location.href = location.pathname + "?swing=out/" + s.clip + "/swing.json"; });
        grid.append(card);
      }
      main.append(grid);
    } else main.append(el("p", "lib-none", "No swings yet. Use + Add to bring one in."));
    host.append(side, main);
    const busy = swings.some((s) => s.job && s.job.state === "running");
    clearTimeout(libTimer);
    if (busy) libTimer = setTimeout(() => { if (lib.open) list().then(renderLibrary); }, 5000);
  }
  const openLib = () => { if (!lib.open) lib.showModal(); list().then(renderLibrary); };
  pick.addEventListener("click", openLib);
  lib.addEventListener("click", (e) => { if (e.target === lib) lib.close(); });
  window.Library = { open: openLib };
  if (location.hash === "#library") openLib();
})();
