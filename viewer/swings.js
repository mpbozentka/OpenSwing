// Swing picker, library, Add swing, Edit swing, and Archive controls in the header.
(function () {
  "use strict";
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const here = new URLSearchParams(location.search).get("swing") || "out/rory-sim/swing.json";
  const hereClip = (here.match(/out\/([^/]+)\//) || [])[1];
  const api = (path, opt) => fetch(path, Object.assign({ cache: "no-store" }, opt)).then((r) => r.json().then((j) => ({ ok: r.ok, j })));
  const go = (clip) => { location.href = location.pathname + "?swing=out/" + clip + "/swing.json" + location.hash; };
  const toast = (msg, bad) => { if (window.MotionLab && window.MotionLab.toast) window.MotionLab.toast(msg, bad); };

  const isActiveJob = (job) => !!(job && (job.state === "running" || job.state === "queued"));
  function formatJob(job) {
    if (!job) return "";
    if (job.state === "queued") return "Queued — waiting for current job";
    if (job.state === "running") {
      const pct = typeof job.progress === "number" && isFinite(job.progress) ? " (" + Math.round(job.progress) + "%)" : "";
      const head = job.n != null && job.of != null ? "Step " + job.n + " of " + job.of : "Tracking";
      const step = job.step ? ": " + job.step : "";
      return head + step + pct;
    }
    if (job.state === "failed") return job.error || "Tracking failed";
    return "";
  }

  const right = document.querySelector(".top-right");
  const info = document.getElementById("clipInfo");
  if (info) info.hidden = true;
  const pick = el("button", "pill swing-pick", "Swings"); pick.title = "Open the swing library: students, models and their swings";
  if (right) right.prepend(pick);

  let poll = null;
  let all = [];
  function list() {
    return api("/api/swings").then(({ j }) => {
      const swings = Array.isArray(j.swings) ? j.swings : [];
      all = swings;
      if (window.MotionLab && window.MotionLab.setSwings) window.MotionLab.setSwings(swings);
      const mine = swings.find((x) => x.clip === hereClip);
      const run = swings.find((x) => x.job && x.job.state === "running");
      const queuedCount = swings.filter((x) => x.job && x.job.state === "queued").length;
      const busy = !!(run || queuedCount);
      let suffix = "";
      if (run) {
        const pct = typeof run.job.progress === "number" && isFinite(run.job.progress) ? " (" + Math.round(run.job.progress) + "%)" : "";
        const ofPart = run.job.n != null && run.job.of != null ? " " + run.job.n + "/" + run.job.of : "";
        suffix = "  ·  tracking" + ofPart + pct + (queuedCount ? " +" + queuedCount + " queued" : "");
      } else if (queuedCount) {
        suffix = "  ·  " + queuedCount + " queued";
      }
      pick.textContent = (mine ? mine.title : "Swings") + suffix + "  ▾";
      if (lib.open) renderLibrary(swings);
      if (busy && !poll) poll = setInterval(list, 3000);
      if (!busy && poll) { clearInterval(poll); poll = null; }
      return swings;
    }).catch(() => {});
  }

  // ---------- Add swing ----------
  const dlg = el("dialog", "add-dlg");
  dlg.innerHTML =
    '<form method="dialog" class="add-form">' +
    '<h2>Add a swing</h2>' +
    '<p class="add-note">Add a face-on video, a down-the-line video, or both. Tracking runs on this computer and takes a few minutes per video. You can keep using OpenSwing while it works.</p>' +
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

  function populatePeople(listEl, swings) {
    listEl.textContent = "";
    for (const n of [...new Set((swings || []).map((x) => x.person).filter(Boolean))]) {
      const o = el("option"); o.value = n; listEl.append(o);
    }
  }
  function rememberPerson() {            // same golfer as before: keep their height, hand and kind
    const before = all.find((x) => x.person && x.person.toLowerCase() === F("person").value.trim().toLowerCase());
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
      populatePeople(dlg.querySelector("#addPeople"), all);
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
    const fo = F("fo").files[0], dtl = F("dtl").files[0];
    if (!fo && !dtl) { status.textContent = "Pick at least one video. Both give every measurement."; return; }
    body.has = { "face-on": !!fo, "down-the-line": !!dtl };
    const ready = (fo ? upload(clip, "face-on", fo, (p) => (status.textContent = "Sending the face on video… " + p + "%")) : Promise.resolve())
      .then(() => dtl && upload(clip, "down-the-line", dtl, (p) => (status.textContent = "Sending the down the line video… " + p + "%")));
    goBtn.disabled = true; status.textContent = "Starting…";
    ready.then(() => api("/api/add-swing", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }))
      .then(({ ok, j }) => { if (!ok) throw new Error(j.error || "Could not start"); watch(clip, full); })
      .catch((err) => { status.textContent = err.message; goBtn.disabled = false; });
  });

  function watch(clip, label) {
    list();
    const t = setInterval(() => {
      api("/api/job?clip=" + clip).then(({ j }) => {
        if (j.state === "queued") {
          status.textContent = "Queued — waiting for current job. You can close this and keep working; the swing shows up in the library when it is ready.";
        } else if (j.state === "running") {
          status.textContent = formatJob(j) + ". You can close this and keep working; the swing shows up in the library when it is ready.";
        } else if (j.state === "done") {
          clearInterval(t);
          list();
          if (dlg.open) { status.textContent = "Ready. Opening it…"; go(clip); }
          else toast((label || "Swing") + " is ready in the library.");
        } else if (j.state === "failed") {
          clearInterval(t);
          status.textContent = j.error || "It did not finish.";
          goBtn.disabled = false;
          list();
        }
      }).catch(() => {});
    }, 3000);
  }

  // ---------- Edit swing ----------
  const editDlg = el("dialog", "add-dlg edit-dlg");
  editDlg.innerHTML =
    '<form method="dialog" class="add-form">' +
    '<h2>Edit swing</h2>' +
    '<p class="add-note">Update golfer details or club. Changing height or handedness automatically re-measures this swing.</p>' +
    '<div class="add-row two">' +
    '<label>Golfer<input name="person" required maxlength="60" list="editPeople" placeholder="Student or model name" autocomplete="off"><datalist id="editPeople"></datalist></label>' +
    '<label>Is a<select name="kind"><option value="student">Student</option><option value="model">Model</option></select></label>' +
    '</div>' +
    '<label>Swing name<input name="name" required maxlength="60" placeholder="e.g. 7 iron, Nov 23, before" autocomplete="off"></label>' +
    '<div class="add-row">' +
    '<label>Club<select name="club"><option value="iron">Iron</option><option value="driver">Driver</option><option value="wood">Fairway wood or hybrid</option><option value="wedge">Wedge</option></select></label>' +
    '<label>Height<span class="add-h"><input name="ft" type="number" min="3" max="7" value="5" required> ft <input name="inch" type="number" min="0" max="11" value="10" required> in</span></label>' +
    '<label>Plays<select name="hand"><option value="right">Right handed</option><option value="left">Left handed</option></select></label>' +
    '</div>' +
    '<p class="add-status" id="editStatus"></p>' +
    '<div class="add-actions"><button type="button" class="pill" id="editCancel">Cancel</button><button type="submit" class="pill add-go" id="editGo">Save changes</button></div>' +
    '</form>';
  document.body.append(editDlg);
  const editForm = editDlg.querySelector("form"), editStatus = editDlg.querySelector("#editStatus"), editGo = editDlg.querySelector("#editGo");
  const EF = (n) => editForm.elements[n];
  let editing = null;

  function openEdit(s) {
    editing = s;
    editStatus.textContent = "";
    editGo.disabled = false;
    populatePeople(editDlg.querySelector("#editPeople"), all);
    EF("person").value = s.person || "";
    EF("kind").value = s.kind === "model" ? "model" : "student";
    EF("name").value = s.name || "";
    EF("club").value = ["iron", "driver", "wood", "wedge"].includes(s.club) ? s.club : "iron";
    const h = Number(s.height_in) || 70;
    EF("ft").value = Math.floor(h / 12);
    EF("inch").value = Math.round(h % 12);
    EF("hand").value = s.left ? "left" : "right";
    editDlg.showModal();
  }
  editDlg.querySelector("#editCancel").addEventListener("click", () => editDlg.close());

  editForm.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!editing) return;
    const person = EF("person").value.trim();
    const name = EF("name").value.trim();
    const height_in = 12 * Number(EF("ft").value) + Number(EF("inch").value);
    const left = EF("hand").value === "left";
    const remeasure = (Number(editing.height_in) || 70) !== height_in || !!editing.left !== left;
    const body = { clip: editing.clip, person, name, kind: EF("kind").value, club: EF("club").value, height_in, left };
    editGo.disabled = true;
    editStatus.textContent = remeasure ? "Saving and re-measuring…" : "Saving…";
    api("/api/update-swing", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(({ ok, j }) => {
        if (!ok) throw new Error(j.error || "Could not update swing");
        const clip = editing.clip;
        who = person;
        try { localStorage.setItem("lab.library.who", who); } catch (err) {}
        editDlg.close();
        toast("Saved " + (j.title || (person + " · " + name)));
        if (clip === hereClip) location.reload();
        else list().then(renderLibrary);
      })
      .catch((err) => {
        editStatus.textContent = err.message || "Could not update swing";
        editGo.disabled = false;
      });
  });

  function archiveSwing(s) {
    const label = s.title || s.name || s.clip;
    if (!confirm("Move " + label + " to the archive folder? You can still recover the files from _archive/ later.")) return;
    api("/api/delete-swing", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ clip: s.clip }) })
      .then(({ ok, j }) => {
        if (!ok) throw new Error(j.error || "Could not archive swing");
        toast("Moved " + label + " to _archive/");
        if (s.clip === hereClip) go("rory-sim");
        else list().then(renderLibrary);
      })
      .catch((err) => {
        const msg = err.message || "Could not archive swing";
        if (window.MotionLab && window.MotionLab.toast) toast(msg, true);
        else alert(msg);
      });
  }

  // ---------- Library: every golfer and their swings ----------
  const lib = el("dialog", "lib-dlg"), libHost = el("div"); libHost.id = "libHost";
  const libClose = el("button", "pill lib-close", "Close"); libClose.addEventListener("click", () => lib.close());
  lib.append(libHost, libClose); document.body.append(lib);
  let who = null;
  try { who = localStorage.getItem("lab.library.who"); } catch (e) {}

  function viewSummary(views) {
    if (!Array.isArray(views) || views.length !== 1) return "";
    if (views[0] === "face-on") return "Face on only";
    if (views[0] === "down-the-line") return "Down the line only";
    return views[0];
  }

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
        const running = s.job && s.job.state === "running";
        const queued = s.job && s.job.state === "queued";
        const failed = s.job && s.job.state === "failed";
        const activeJob = running || queued;
        const card = el("div", "lib-card" + (s.clip === hereClip ? " here" : "") + (s.ready ? "" : " wait"));
        card.setAttribute("role", "button");
        card.tabIndex = s.ready ? 0 : -1;
        if (!s.ready) card.setAttribute("aria-disabled", "true");
        const pic = el("div", "lib-pic");
        if (s.thumb && s.ready) {
          const v = el("video"); v.muted = true; v.preload = "metadata"; v.playsInline = true; v.src = "/" + s.thumb + "#t=0.5"; pic.append(v);
        } else {
          pic.append(el("span", null, running ? "Tracking" : queued ? "Queued" : failed ? "Did not finish" : "No picture"));
        }
        card.append(pic, el("b", null, s.name || s.title));
        const oneView = viewSummary(s.views);
        const subText = activeJob ? formatJob(s.job)
          : failed ? (s.job.error || "Tracking failed")
          : [s.added, oneView, s.note, s.checked ? "" : "P positions not checked yet"].filter(Boolean).join(" · ") || "Face on and down the line";
        card.append(el("span", "lib-sub", subText));
        if (s.clip === hereClip) card.append(el("span", "lib-open", "Open now"));

        const canEdit = s.ready && !activeJob && s.can_delete !== false;
        const canDelete = s.can_delete !== false && !activeJob;
        if (canEdit || canDelete) {
          const actions = el("div", "lib-actions");
          actions.addEventListener("click", (e) => e.stopPropagation());
          if (canEdit) {
            const editBtn = el("button", "lib-act", "Edit");
            editBtn.type = "button";
            editBtn.addEventListener("click", (e) => { e.stopPropagation(); openEdit(s); });
            actions.append(editBtn);
          }
          if (canDelete) {
            const delBtn = el("button", "lib-act danger", "Archive");
            delBtn.type = "button";
            delBtn.addEventListener("click", (e) => { e.stopPropagation(); archiveSwing(s); });
            actions.append(delBtn);
          }
          card.append(actions);
        }

        const openCard = () => { if (s.ready) location.href = location.pathname + "?swing=out/" + s.clip + "/swing.json"; };
        card.addEventListener("click", openCard);
        card.addEventListener("keydown", (e) => {
          if (e.target !== card) return;
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openCard(); }
        });
        grid.append(card);
      }
      main.append(grid);
    } else main.append(el("p", "lib-none", "No swings yet. Use + Add to bring one in."));
    host.append(side, main);
  }

  const openLib = () => { if (!lib.open) lib.showModal(); list().then(renderLibrary); };
  pick.addEventListener("click", openLib);
  lib.addEventListener("click", (e) => { if (e.target === lib) lib.close(); });
  window.Library = { open: openLib };
  list();
  if (location.hash === "#library") openLib();
})();
