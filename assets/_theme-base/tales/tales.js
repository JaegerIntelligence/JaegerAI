// Maeve Tales: the page. Every change comes back from the PC over /api/events.
const KEY = new URLSearchParams(location.search).get("key") || "";
const $ = (id) => document.getElementById(id);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
// On the PC the page lives at "/"; on phone Maeve it lives at "/tales/" (the phone server passes it on).
const BASE = location.pathname.replace(/\/[^/]*$/, "");
const api = (path) => `${BASE}${path}${path.includes("?") ? "&" : "?"}key=${encodeURIComponent(KEY)}`;
const VOICES = ["warm", "eve", "alba", "azelma", "fantine", "cosette", "eponine", "marius", "javert", "jean"];
const VOICE_NAMES = { warm: "Warm (Maeve)", eve: "Eve", alba: "Alba", azelma: "Azelma", fantine: "Fantine", cosette: "Cosette",
  eponine: "Eponine", marius: "Marius (male)", javert: "Javert (male, deep)", jean: "Jean (male)" };
const state = {
  view: "play", side: "sheet", data: null, tale: null, taleId: localStorage.getItem("tale") || "",
  heroId: "", hero: null, loreId: "", pendingRoll: null, ticket: "", busy: {}, lastBeat: "",
};

const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const initial = (name) => esc((String(name || "?").trim()[0] || "?").toUpperCase());
const lines = (text) => String(text || "").split(/\n|,(?![^()]*\))/).map((item) => item.trim()).filter(Boolean);

async function get(path) {
  const response = await fetch(api(path));
  const data = await response.json();
  if (data.error) throw new Error(data.error);
  return data;
}
async function post(path, body = {}) {
  const response = await fetch(api(path), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json();
  if (data.error) { toast(data.error, true); throw new Error(data.error); }
  return data;
}
let toastTimer;
function toast(text, bad = false) {
  const box = $("toast");
  box.textContent = text; box.classList.toggle("bad", bad); box.classList.remove("hidden");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => box.classList.add("hidden"), bad ? 7000 : 3500);
}
function lightbox(src) {
  const box = document.createElement("div");
  box.className = "lightbox"; box.innerHTML = `<img src="${src}" alt="">`;
  box.onclick = () => box.remove(); document.body.append(box);
}
const heroFile = (hero) => hero && hero.portrait ? api(`/files/hero/${hero.id}/${encodeURIComponent(hero.portrait)}`) : "";
const taleFile = (kind, name) => api(`/files/tale/${state.taleId}/${kind}/${encodeURIComponent(name)}`);
function thumb(hero, cls = "thumb") {
  const src = heroFile(hero);
  return src ? `<div class="${cls}" style="background-image:url('${src}')"></div>` : `<div class="${cls}">${initial(hero?.name)}</div>`;
}

// ---------- navigation ----------
$$(".sections button").forEach((button) => button.onclick = () => show(button.dataset.view));
function show(view) {
  state.view = view; document.body.dataset.view = view;
  $$(".sections button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("hidden", v.dataset.for !== view));
  if (view === "heroes") renderHeroes();
  if (view === "lore") renderLore();
  if (view === "library") renderLibrary();
}
$$(".tab[data-side]").forEach((tab) => tab.onclick = () => side(tab.dataset.side));
function side(name) {
  state.side = name;
  $$(".tab[data-side]").forEach((t) => t.classList.toggle("active", t.dataset.side === name));
  $$("[data-side-panel]").forEach((p) => p.classList.toggle("hidden", p.dataset.sidePanel !== name));
}

// ---------- data ----------
async function refresh() {
  state.data = await get("/api/overview");
  const { odds, styles, settings } = state.data;
  $("odds").innerHTML = odds.map((o) => `<option ${o === "50/50" ? "selected" : ""}>${esc(o)}</option>`).join("");
  const styleOptions = `<option value="">Tales look (illustrated)</option>` + styles.map((s) => `<option>${esc(s)}</option>`).join("");
  $("new-style").innerHTML = styleOptions; $("set-style").innerHTML = styleOptions;
  for (const id of ["lib-style", "hero-style"]) {
    const keep = localStorage.getItem(id) ?? "";
    $(id).innerHTML = styleOptions; $(id).value = styles.includes(keep) ? keep : "";
    $(id).onchange = () => localStorage.setItem(id, $(id).value);
  }
  $("new-style").value = settings.style || ""; $("new-pictures").value = settings.pictures;
  $("set-narrator").innerHTML = VOICES.map((v) => `<option value="${v}">${VOICE_NAMES[v]}</option>`).join("");
  $("set-narrator").value = settings.narrator_voice; $("set-voices").checked = settings.voices;
  $("hero-genre").innerHTML = state.data.genres.map((g) => `<option>${esc(g)}</option>`).join("");
  renderShelf();
  if (state.view === "heroes") renderHeroes();
  if (state.view === "lore") renderLore();
  if (state.view === "library") renderLibrary();
}

function renderShelf() {
  const list = state.data.tales;
  $("tale-list").innerHTML = list.length ? list.map((t) => {
    const cover = t.cover ? `style="background-image:url('${api(`/files/tale/${t.id}/images/${encodeURIComponent(t.cover)}`)}')"` : "";
    return `<div class="tale-item ${t.id === state.taleId ? "on" : ""}" data-id="${t.id}">
      <div class="thumb" ${cover}>${t.cover ? "" : "✦"}</div>
      <div><b>${esc(t.title)}</b><small>${esc(t.mode)} · chapter ${t.chapter} · scene ${t.scene}${t.fallen ? " · fallen" : ""}</small></div></div>`;
  }).join("") : `<p class="hint">No tales yet.</p>`;
  $$(".tale-item").forEach((item) => item.onclick = () => openTale(item.dataset.id));
}

// ---------- phone-sized screens: one pane at a time (Tales / Story / Sheet) ----------
function setPane(pane) {
  document.body.dataset.pane = pane;
  document.querySelectorAll(".pane-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.pane === pane));
}
(() => {
  const play = document.querySelector(".view.play");
  const tabs = document.createElement("nav");
  tabs.className = "pane-tabs";
  tabs.innerHTML = `<button data-pane="tales">Tales</button><button data-pane="story">Story</button><button data-pane="sheet">Sheet</button>`;
  play.prepend(tabs);
  tabs.querySelectorAll("button").forEach((b) => b.onclick = () => setPane(b.dataset.pane));
  setPane(localStorage.getItem("tale") ? "story" : "tales");
  if (BASE) {  // opened from phone Maeve: a way back to the chat
    document.body.classList.add("phone");
    const back = document.createElement("a");
    back.className = "back-home"; back.href = "/"; back.textContent = "‹ Maeve"; back.title = "Back to the chat";
    document.querySelector(".top").prepend(back);
  }
})();

async function openTale(id) {
  if (!id) return;
  try {
    state.tale = await get(`/api/tale?id=${encodeURIComponent(id)}`);
  } catch { state.taleId = ""; localStorage.removeItem("tale"); renderTale(); return; }
  state.taleId = id; localStorage.setItem("tale", id); setPane("story");
  if (state.tale.busy) state.busy[id] = state.tale.busy;
  renderShelf(); renderTale();
}

// ---------- the story ----------
const RISK_LABEL = ["Safe", "Uncertain", "Elevated", "Dangerous"];
function renderTale() {
  const tale = state.tale;
  const has = !!(tale && state.taleId);
  $("composer").classList.toggle("locked", !has || tale.fallen || !!tale.choices);
  if (!has) {
    $("where").textContent = "Pick a tale or start a new one"; $("tale-title").textContent = "";
    ["mode-badge", "risk-badge", "reroll-badge"].forEach((b) => $(b).textContent = "");
    $("picker").classList.add("hidden"); $("fallen").classList.add("hidden");
    renderStatus(); return;
  }
  const scene = tale.scenes[tale.scenes.length - 1] || {};
  $("where").textContent = `Chapter ${tale.chapter} · Scene ${tale.scene}${scene.title ? " · " + scene.title : ""}`;
  $("tale-title").textContent = tale.title;
  $("mode-badge").textContent = { story: "Story mode", game: "Game mode", challenge: "Challenge mode" }[tale.mode];
  $("risk-badge").textContent = `Risk: ${RISK_LABEL[tale.risk]}`; $("risk-badge").className = `badge risk r${tale.risk}`;
  $("reroll-badge").textContent = tale.mode === "game" ? (tale.rerolls > 0 ? "Reroll ready" : "Reroll used") : "";
  $("acting").innerHTML = tale.party.map((h) => `<option value="${h.id}">${esc(h.name)}</option>`).join("");
  $("acting").classList.toggle("hidden", tale.party.length < 2);
  $("composer").style.gridTemplateColumns = tale.party.length < 2 ? "1fr auto" : "";
  renderFeed(); renderSide(); renderStatus();
  $("picker").classList.toggle("hidden", !tale.choices);
  if (tale.choices) {
    $("plot-a").textContent = tale.choices.plot_a; $("plot-b").textContent = tale.choices.plot_b;
    $$(".plot").forEach((p) => p.classList.toggle("hidden", !tale.scene_picker && p.dataset.choice !== "surprise"));
    $$(".plot.surprise b")[0].textContent = tale.scene_picker ? "Surprise" : "Continue";
    $$(".plot.surprise span")[0].textContent = tale.scene_picker ? "A hidden card. Maeve knows; you don't." : "Maeve decides where the story goes.";
  }
  $("fallen").classList.toggle("hidden", !tale.fallen);
}

function faceFor(name) {
  const tale = state.tale;
  const hero = tale.party.find((h) => h.name.toLowerCase() === String(name).toLowerCase());
  if (hero) return thumb(hero, "face");
  const npc = tale.npcs.find((n) => n.name.toLowerCase() === String(name).toLowerCase());
  if (npc && npc.portrait) return `<div class="face" style="background-image:url('${taleFile("people", npc.portrait)}')"></div>`;
  return `<div class="face">${initial(name)}</div>`;
}

function rollStrip(beat) {
  if (beat.roll) {
    const r = beat.roll;
    const dice = r.dice.map((d) => `<span class="mini">${d > 0 ? "+" : d < 0 ? "−" : "&nbsp;"}</span>`).join("");
    const label = r.outcome === "partial" ? "failure, but…" : r.outcome;
    return `<div class="roll-strip">${esc(r.skill)} (${esc(r.level_name)}) ${dice} → ${esc(r.result_name)} vs ${esc(r.difficulty_name)}
      <span class="outcome ${r.outcome}">${esc(label)}</span>${r.rerolled ? " <small>(rerolled)</small>" : ""}
      ${beat.fall ? `<span class="outcome ${beat.fall.survived ? "success" : "failure"}">death roll ${beat.fall.roll}/${beat.fall.chance}: ${beat.fall.survived ? "survived" : "fallen"}</span>` : ""}</div>`;
  }
  if (beat.oracle) {
    const o = beat.oracle;
    return `<div class="roll-strip">Oracle (${esc(o.odds)}, ${o.chance}%) rolled ${o.roll} → <span class="outcome ${o.answer.toLowerCase().includes("yes") ? "yes" : "no"}">${esc(o.answer)}</span></div>`;
  }
  return "";
}

function renderFeed() {
  const tale = state.tale, feed = $("feed");
  const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 200;
  let html = "", scene = 0;
  for (const beat of tale.beats) {
    if (beat.scene !== scene) {
      scene = beat.scene;
      const info = tale.scenes.find((s) => s.n === scene) || {};
      html += `<div class="scene-break"><div class="n">Chapter ${beat.chapter} · Scene ${scene}</div><div class="t">${esc(info.title || "")}</div></div>`;
    }
    const actor = tale.party.find((h) => h.id === beat.hero);
    let body = "";
    if (beat.action || beat.oracle) {
      body += `<div class="move"><span class="who">${esc(actor?.name || "")}${beat.oracle ? " asks the Oracle" : ""}</span>${esc(beat.action || beat.oracle?.question)}
        ${beat.notes?.length ? `<div class="notes">(${beat.notes.map(esc).join(") (")})</div>` : ""}</div>`;
    }
    body += rollStrip(beat);
    if (beat.image) body += `<div class="panel-art"><img src="${taleFile("images", beat.image)}" alt="" data-zoom></div>`;
    else if (beat.image_state === "drawing") body += `<div class="panel-art"><div class="drawing">Maeve is drawing this moment…</div></div>`;
    for (const part of beat.story) {
      if (part.type === "system") body += `<div class="system-window">${esc(part.text)}</div>`;
      else if (part.type === "speech") body += `<div class="speech">${faceFor(part.speaker)}<div class="bubble"><span class="speaker">${esc(part.speaker)}</span>${esc(part.text)}</div></div>`;
      else body += part.text.split(/\n+/).map((p) => `<p class="narration">${esc(p)}</p>`).join("");
    }
    body += `<div class="beat-tools">
      <button class="link" data-act="speak" data-beat="${beat.id}">▶ Read aloud</button>
      <button class="link" data-act="draw" data-beat="${beat.id}">${beat.image ? "↻ Redraw" : "✎ Draw this"}</button>
      <button class="link" data-act="comic" data-beat="${beat.id}">▦ Comic page</button></div>`;
    if (beat.comic) body += `<img class="comic-thumb" src="${taleFile("comics", beat.comic)}" data-zoom alt="Comic page">`;
    html += `<article class="beat" id="${beat.id}">${body}</article>`;
  }
  if (!tale.beats.length) html = `<div class="empty-stage"><div class="core-glow"></div><h2>${esc(tale.title)}</h2><p>Maeve is setting the first scene…</p></div>`;
  feed.innerHTML = html;
  $$("[data-zoom]", feed).forEach((img) => img.onclick = () => lightbox(img.src));
  $$("[data-act]", feed).forEach((b) => b.onclick = () => beatAction(b.dataset.act, b.dataset.beat));
  const last = tale.beats[tale.beats.length - 1]?.id || "";
  if (last !== state.lastBeat || nearBottom) { state.lastBeat = last; feed.scrollTop = feed.scrollHeight; }
}

async function beatAction(action, beat) {
  if (action === "speak") await post("/api/tale/speak", { tale: state.taleId, beat });
  if (action === "draw") await post("/api/tale/draw", { tale: state.taleId, beat });
  if (action === "comic") { await post("/api/tale/comic", { tale: state.taleId, beat }); toast("Maeve is drawing a comic page. Keep playing; it appears under the moment."); }
}

function renderStatus() {
  const text = state.busy[state.taleId];
  $("status").classList.toggle("hidden", !text); $("status-text").textContent = text || "";
  const any = Object.values(state.busy).some(Boolean);
  $("engine").classList.toggle("busy", any);
  $("engine").textContent = any ? "Maeve is working" : "Runs on this PC, offline";
  $("act").disabled = !!text && /telling|setting|journal|Rolling|closing/.test(text);
}

// ---------- side panels ----------
function renderSide() {
  const tale = state.tale;
  const acting = tale.party.find((h) => h.id === $("acting").value) || tale.party[0];
  $("side-sheet").innerHTML = acting ? sheetHtml(acting, true) : "";
  $$("[data-advance]", $("side-sheet")).forEach((b) => b.onclick = advanceSkill);
  // quests
  const order = { offered: 0, active: 1, done: 2, failed: 3, declined: 4, expired: 5 };
  const quests = [...tale.quests].sort((a, b) => order[a.state] - order[b.state]);
  $("quests").innerHTML = quests.length ? quests.map((q) => `<div class="quest ${q.kind} ${q.state}">
      <b>${esc(q.title)}</b><small>${q.kind === "story" ? "Story quest" : "Scene quest"} · ${q.state}${q.points ? ` · +${q.points} points` : ""}</small>
      <p>${esc(q.detail)}</p>
      ${q.state === "offered" ? `<div class="row"><button class="ghost" data-quest="${q.id}" data-do="accept">Accept</button><button class="link" data-quest="${q.id}" data-do="decline">Decline</button></div>` : ""}
      ${q.state === "active" ? `<button class="link" data-quest="${q.id}" data-do="abandon">Abandon</button>` : ""}</div>`).join("")
    : `<p class="hint">Quests appear when the story offers one. They're offered, never forced, and finishing them earns advancement points.</p>`;
  $$("[data-quest]").forEach((b) => b.onclick = () => post("/api/tale/quest", { tale: state.taleId, quest: b.dataset.quest, action: b.dataset.do }));
  // people
  $("people").innerHTML = tale.npcs.length ? tale.npcs.map((n) => `<div class="person">
      ${n.portrait ? `<div class="thumb" style="background-image:url('${taleFile("people", n.portrait)}')"></div>` : `<div class="thumb">${initial(n.name)}</div>`}
      <div><b>${esc(n.name)}</b>${n.relationship ? ` <span class="tag rel">${esc(n.relationship)}</span>` : ""}<p>${esc(n.description)}</p>${n.goal ? `<p><i>Wants:</i> ${esc(n.goal)}</p>` : ""}
      <button class="link" data-npc="${esc(n.name)}">${n.portrait ? "↻ Repaint" : "✎ Paint portrait"}</button></div></div>`).join("")
    : `<p class="hint">People you meet are tracked here with what they want.</p>`;
  $$("[data-npc]").forEach((b) => b.onclick = () => post("/api/tale/npc-portrait", { tale: state.taleId, name: b.dataset.npc }));
  // journal
  let journal = "";
  for (const chapter of tale.chapters) journal += `<div class="chapter-entry"><div class="n">Chapter ${chapter.n}</div><b>${esc(chapter.title)}</b><p>${esc(chapter.summary)}</p></div>`;
  for (const scene of [...tale.scenes].reverse()) {
    if (!scene.summary) continue;
    journal += `<div class="journal-entry"><div class="n">Chapter ${scene.chapter} · Scene ${scene.n}</div><b>${esc(scene.title)}</b>
      ${scene.image ? `<img src="${taleFile("images", scene.image)}" data-zoom alt="">` : ""}<p>${esc(scene.summary)}</p></div>`;
  }
  $("journal").innerHTML = journal || `<p class="hint">Each scene's summary lands here when it ends.</p>`;
  $$("[data-zoom]", $("journal")).forEach((img) => img.onclick = () => lightbox(img.src));
  $("book-last").value = Math.max(1, tale.scene); $("book-last").max = tale.scene; $("book-first").max = tale.scene;
  $("books").innerHTML = (tale.books || []).map((b) => `<div class="row"><a class="link" href="${taleFile("comics", b.file)}" target="_blank">📖 Scenes ${b.first}–${b.last} (${b.pages.length} pages)</a></div>`).join("");
  // settings
  $("set-title").value = tale.title; $("set-mode").value = tale.mode; $("set-pictures").value = tale.pictures;
  $("set-style").value = tale.style || ""; $("set-picker").checked = tale.scene_picker; $("set-heat").value = tale.heat || "off";
  $("set-lines").value = (tale.lines || []).join("\n"); $("set-veils").value = (tale.veils || []).join("\n");
  const speakers = [...new Set(tale.npcs.map((n) => n.name))];
  $("voice-cast").innerHTML = speakers.map((name) => `<div class="row"><span style="flex:1">${esc(name)}</span>
    <select class="field small" data-voice="${esc(name)}"><option value="">auto</option>${VOICES.map((v) => `<option value="${v}" ${tale.voices?.[name] === v ? "selected" : ""}>${VOICE_NAMES[v]}</option>`).join("")}</select></div>`).join("");
}
$("acting").onchange = renderSide;

function sheetHtml(hero, compact) {
  const attrs = Object.entries(hero.attributes).map(([k, v]) => `<span>${esc(k)}</span><span class="lvl">${esc(v)}</span>`).join("");
  const skills = hero.skills.map((s) => `<span>${esc(s.name)}</span><span class="lvl">${esc(s.level)}</span>`).join("");
  const tags = (list, cls) => list.map((t) => `<span class="tag ${cls}">${esc(t)}</span>`).join("");
  const cost = state.data.advance_cost;
  return `<div class="sheet-head">${thumb(hero)}<div><b>${esc(hero.name)}</b><small>${esc(hero.concept)}</small></div></div>
    <div class="label">Attributes</div><div class="kv">${attrs}</div>
    <div class="label">Skills</div><div class="kv">${skills}</div>
    ${hero.gifts.length ? `<div class="label">Gifts</div><div class="taglist">${tags(hero.gifts, "gift")}</div>` : ""}
    ${hero.faults.length ? `<div class="label">Faults</div><div class="taglist">${tags(hero.faults, "fault")}</div>` : ""}
    ${hero.equipment.length ? `<div class="label">Equipment</div><div class="taglist">${tags(hero.equipment, "")}</div>` : ""}
    <div class="label">Inventory</div><div class="taglist">${tags(hero.inventory, "") || `<span class="hint">Empty</span>`}</div>
    <div class="points">Advancement points: <b>${hero.points}</b> · quests done: ${hero.quests_done}</div>
    ${compact && hero.points >= cost ? `<div class="row"><select class="field small" id="advance-skill">${hero.skills.map((s) => `<option>${esc(s.name)}</option>`).join("")}<option value="__new">New skill…</option></select>
      <button class="ghost" data-advance="${hero.id}">Raise (${cost})</button></div>` : ""}`;
}

async function advanceSkill(event) {
  let skill = $("advance-skill").value;
  if (skill === "__new") { skill = prompt("Name the new skill (starts at Mediocre)") || ""; if (!skill) return; }
  await post("/api/hero/advance", { hero: event.target.dataset.advance, skill });
  await openTale(state.taleId); toast(`${skill} raised.`);
}

$("quest-add").onclick = async () => {
  await post("/api/tale/quest", { tale: state.taleId, action: "new", title: $("quest-title").value, detail: $("quest-detail").value, kind: $("quest-kind").value });
  $("quest-title").value = ""; $("quest-detail").value = "";
};
$("book-go").onclick = async () => {
  await post("/api/tale/comic-book", { tale: state.taleId, first: +$("book-first").value, last: +$("book-last").value });
  toast("Maeve is making the comic book. It can take a while: every page is drawn panel by panel.");
};
$("set-save").onclick = async () => {
  const voices = {}; $$("[data-voice]").forEach((s) => { if (s.value) voices[s.dataset.voice] = s.value; });
  await post("/api/tale/update", { tale: state.taleId, changes: {
    title: $("set-title").value, mode: $("set-mode").value, heat: $("set-heat").value, pictures: $("set-pictures").value, style: $("set-style").value,
    scene_picker: $("set-picker").checked, lines: lines($("set-lines").value), veils: lines($("set-veils").value), voices } });
  await post("/api/settings", { settings: { narrator_voice: $("set-narrator").value, voices: $("set-voices").checked } });
  toast("Saved.");
};
$("xcard-go").onclick = async () => {
  if (!$("xcard").value.trim()) return;
  await post("/api/tale/update", { tale: state.taleId, changes: { x_card: $("xcard").value } });
  $("xcard").value = ""; toast("Dropped from the next moment on.");
};
$("archive-tale").onclick = async () => {
  if (!confirm("Put this tale away? It moves to the archive folder; nothing is deleted.")) return;
  await post("/api/tale/archive", { tale: state.taleId });
  state.taleId = ""; state.tale = null; localStorage.removeItem("tale"); await refresh(); renderTale();
};

// ---------- playing ----------
$("composer").onsubmit = (event) => { event.preventDefault(); act(false); };
$("move").onkeydown = (event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); act(false); } };
$("ask-oracle").onclick = () => act(true);
async function act(oracle) {
  const text = $("move").value.trim();
  if (!text || !state.taleId) return;
  await post("/api/tale/act", { tale: state.taleId, hero: $("acting").value, text, oracle, odds: $("odds").value });
  $("move").value = "";
}
$("end-scene").onclick = () => state.taleId && post("/api/tale/end-scene", { tale: state.taleId });
$("end-chapter").onclick = () => {
  if (!state.taleId) return;
  const title = prompt("Name this chapter (or leave blank and Maeve names it)", "");
  if (title === null) return;
  post("/api/tale/end-chapter", { tale: state.taleId, title });
};
$("rewind").onclick = $("rewind-any").onclick = () => {
  if (state.taleId && confirm("Go back to the start of this scene? What happened since is kept in the tale's file, out of the story.")) post("/api/tale/rewind", { tale: state.taleId });
};
$$(".plot").forEach((p) => p.onclick = () => post("/api/tale/choose", { tale: state.taleId, choice: p.dataset.choice, power: $("power").value }).then(() => $("power").value = ""));
$("power-go").onclick = () => post("/api/tale/choose", { tale: state.taleId, choice: "power", power: $("power").value }).then(() => $("power").value = "");

// ---------- dice ----------
function showRoll(message) {
  const r = message.roll, hero = state.tale?.party.find((h) => h.id === message.hero);
  state.pendingRoll = message;
  $("dice").classList.remove("hidden");
  $("dice-skill").innerHTML = `${esc(hero?.name || "")} rolls <b>${esc(r.skill)}</b> (${esc(r.level_name)}) against <b>${esc(r.difficulty_name)}</b> · risk ${esc(r.risk)}`;
  $("dice-row").innerHTML = r.dice.map(() => `<div class="die tumble">?</div>`).join("");
  $("dice-face").outerHTML = hero && hero.portrait ? `<div class="face" id="dice-face" style="background-image:url('${heroFile(hero)}')"></div>` : `<div class="face" id="dice-face">${initial(hero?.name)}</div>`;
  $("dice-marker").style.left = "50%"; $("dice-outcome").textContent = ""; $("dice-math").textContent = "";
  $("dice-reroll").classList.add("hidden");
  setTimeout(() => {
    $$(".die").forEach((die, i) => {
      const d = r.dice[i];
      die.classList.remove("tumble"); die.classList.add(d > 0 ? "plus" : d < 0 ? "minus" : "blank");
      die.textContent = d > 0 ? "+" : d < 0 ? "−" : "";
    });
    const position = Math.max(4, Math.min(96, 50 + r.margin * 11 + 6));
    $("dice-marker").style.left = `${position}%`;
    const label = { "great success": "Great success!", success: "Success", partial: "Failure, but…", failure: "Failure" }[r.outcome];
    $("dice-outcome").textContent = label;
    $("dice-outcome").className = `dice-outcome outcome ${r.outcome}`;
    const mods = r.modifiers.map((m) => `${m.source} ${m.value > 0 ? "+" : ""}${m.value}`).join(", ");
    $("dice-math").textContent = `${r.level_name} ${r.level >= 0 ? "+" : ""}${r.level} · dice ${r.dice.reduce((a, b) => a + b, 0)}${mods ? " · " + mods : ""}${r.luck ? " · luck +1" : ""} = ${r.result_name} vs ${r.difficulty_name}`
      + (message.fall ? ` · death roll ${message.fall.roll} (needs ${message.fall.chance} or less): ${message.fall.survived ? "survived" : "FALLEN"}` : "");
    const canReroll = state.tale?.mode === "game" && state.tale.rerolls > 0 && ["partial", "failure"].includes(r.outcome) && !r.rerolled;
    $("dice-reroll").classList.toggle("hidden", !canReroll);
  }, 1100);
}
function showOracle(o) {
  $("dice").classList.remove("hidden");
  $("dice-skill").innerHTML = `The Oracle · <b>${esc(o.question)}</b> · ${esc(o.odds)} (${o.chance}%)`;
  $("dice-row").innerHTML = `<div class="die tumble" style="width:110px">00</div>`;
  $("dice-marker").style.left = "50%"; $("dice-outcome").textContent = ""; $("dice-math").textContent = "";
  $("dice-reroll").classList.add("hidden");
  const die = $$(".die")[0]; let spins = 0;
  const timer = setInterval(() => { die.textContent = String(1 + Math.floor(Math.random() * 100)); if (++spins > 14) {
    clearInterval(timer); die.classList.remove("tumble"); die.textContent = o.roll;
    $("dice-marker").style.left = `${100 - o.roll}%`;
    $("dice-outcome").textContent = o.answer; $("dice-outcome").className = `dice-outcome outcome ${o.answer.toLowerCase().includes("yes") ? "yes" : "no"}`;
    $("dice-math").textContent = `d100 rolled ${o.roll}; yes on ${o.chance} or less`;
  } }, 70);
}
$("dice-ok").onclick = () => $("dice").classList.add("hidden");
$("dice-reroll").onclick = async () => { $("dice").classList.add("hidden"); await post("/api/tale/reroll", { tale: state.taleId }); };

// ---------- new tale ----------
$("new-tale").onclick = () => {
  const list = state.data.heroes;
  if (!list.length) { toast("Make or recruit a hero first."); show("heroes"); return; }
  $("pick-heroes").innerHTML = list.map((h, i) => `<label>${thumb(h)}<input type="checkbox" value="${h.id}" ${i === 0 ? "checked" : ""}>${esc(h.name)}</label>`).join("");
  $("new-dialog").showModal();
};
$("new-go").onclick = async (event) => {
  event.preventDefault();
  const heroes = $$("#pick-heroes input:checked").map((i) => i.value);
  try {
    const made = await post("/api/tale/new", { heroes, mode: document.querySelector("input[name=mode]:checked").value,
      title: $("new-title").value, opening: $("new-opening").value, pictures: $("new-pictures").value,
      style: $("new-style").value, lines: lines($("new-lines").value), heat: $("new-heat").value });
    $("new-dialog").close(); $("new-title").value = ""; $("new-opening").value = "";
    state.busy[made.tale] = "Maeve is setting the first scene";
    await refresh(); await openTale(made.tale);
  } catch { /* shown */ }
};

// ---------- heroes ----------
function renderHeroes() {
  const list = state.data.heroes;
  $("hero-list").innerHTML = list.map((h) => `<div class="hero-item ${h.id === state.heroId ? "on" : ""}" data-id="${h.id}">${thumb(h)}
    <div><b>${esc(h.name)}</b><small>${esc(h.genre)} · ${h.points} points</small></div></div>`).join("") || `<p class="hint">No heroes yet.</p>`;
  $$(".hero-item", $("hero-list")).forEach((item) => item.onclick = () => { state.heroId = item.dataset.id; fillHero(list.find((h) => h.id === item.dataset.id)); renderHeroes(); });
  $("hero-lore").innerHTML = `<option value="">Its own new Lore Book</option>` + state.data.lore.map((b) => `<option value="${b.id}">${esc(b.name)}</option>`).join("");
  if (!state.hero) fillHero(list.find((h) => h.id === state.heroId) || null);
  else $("hero-lore").value = state.hero.lore_book || "";
}
function blankHero() {
  return { id: "", name: "", pronouns: "", genre: "Fantasy", concept: "", appearance: "", backstory: "",
    attributes: Object.fromEntries(state.data.attributes.map((a) => [a, "Fair"])), skills: [{ name: "", level: "Fair" }, { name: "", level: "Fair" }, { name: "", level: "Fair" }],
    gifts: [], faults: [], equipment: [], inventory: [], points: 0, quests_done: 0, portrait: "", is_maeve: false, lore_book: "" };
}
function fillHero(hero) {
  hero = hero ? JSON.parse(JSON.stringify(hero)) : blankHero();
  state.hero = hero;
  $("hero-name").value = hero.name; $("hero-pronouns").value = hero.pronouns; $("hero-concept-line").value = hero.concept;
  $("hero-appearance").value = hero.appearance; $("hero-backstory").value = hero.backstory; $("hero-genre").value = hero.genre;
  $("hero-maeve").checked = hero.is_maeve;
  $("hero-voice").innerHTML = `<option value="">Auto (matches pronouns)</option>` + VOICES.map((v) => `<option value="${v}">${VOICE_NAMES[v]}</option>`).join("");
  $("hero-voice").value = hero.voice || "";
  ["gifts", "faults", "equipment", "inventory"].forEach((k) => $(`hero-${k}`).value = hero[k].join("\n"));
  const ladder = state.data.ladder.slice(0, -1);
  $("hero-attributes").innerHTML = state.data.attributes.map((a) => `<span>${a}</span><select class="field small" data-attr="${a}">${ladder.map((l) => `<option ${hero.attributes[a] === l ? "selected" : ""}>${l}</option>`).join("")}</select>`).join("");
  renderSkills();
  const src = heroFile(hero);
  $("hero-portrait").style.backgroundImage = src ? `url('${src}')` : ""; $("hero-portrait").classList.toggle("has", !!src);
  $("hero-points").innerHTML = hero.id ? `Advancement points: <b>${hero.points}</b> · quests done: ${hero.quests_done}` : "";
  $("hero-lore").value = hero.lore_book || "";
  ["hero-draw", "hero-export", "hero-archive", "hero-delete"].forEach((b) => $(b).disabled = !hero.id);
}
function renderSkills() {
  const ladder = ["Mediocre", "Fair", "Good", "Great", "Superb"];
  $("hero-skills").innerHTML = state.hero.skills.map((s, i) => `<div class="skill-row"><input class="field" data-skill="${i}" value="${esc(s.name)}" placeholder="Skill">
    <select class="field" data-level="${i}">${ladder.map((l) => `<option ${s.level === l ? "selected" : ""}>${l}</option>`).join("")}</select>
    <span class="lvl"></span><button class="link" data-drop="${i}">✕</button></div>`).join("");
  $$("[data-drop]").forEach((b) => b.onclick = () => { readHero(); state.hero.skills.splice(+b.dataset.drop, 1); renderSkills(); });
}
$("skill-add").onclick = () => { readHero(); state.hero.skills.push({ name: "", level: "Fair" }); renderSkills(); };
function readHero() {
  const h = state.hero;
  Object.assign(h, { name: $("hero-name").value.trim(), pronouns: $("hero-pronouns").value.trim(), concept: $("hero-concept-line").value.trim(),
    appearance: $("hero-appearance").value.trim(), backstory: $("hero-backstory").value.trim(), genre: $("hero-genre").value,
    is_maeve: $("hero-maeve").checked, lore_book: $("hero-lore").value, voice: $("hero-voice").value });
  ["gifts", "faults", "equipment", "inventory"].forEach((k) => h[k] = $(`hero-${k}`).value.split("\n").map((t) => t.trim()).filter(Boolean));
  $$("[data-attr]").forEach((s) => h.attributes[s.dataset.attr] = s.value);
  h.skills = $$("[data-skill]").map((input, i) => ({ name: input.value.trim(), level: $$("[data-level]")[i].value })).filter((s) => s.name);
  return h;
}
$("new-hero").onclick = () => { state.heroId = ""; fillHero(null); renderHeroes(); };
$("hero-save").onclick = async () => {
  const saved = await post("/api/hero/save", { hero: readHero() });
  state.heroId = saved.hero.id; state.hero = null; await refresh(); toast(`${saved.hero.name} saved.`);
};
$("hero-generate").onclick = async () => {
  readHero();
  const made = await post("/api/hero/generate", { concept: $("hero-concept").value, genre: $("hero-genre").value, name: state.hero.name });
  state.ticket = made.ticket; $("hero-progress").textContent = "Maeve is writing the character sheet…"; $("hero-generate").disabled = true;
};
$("hero-draw").onclick = async () => { await post("/api/hero/portrait", { hero: state.hero.id, style: $("hero-style").value }); $("hero-progress").textContent = "Maeve is painting the portrait…"; };
$("hero-export").onclick = async () => {
  const { data } = await post("/api/hero/export", { hero: state.hero.id });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
  link.download = `${state.hero.name || "hero"}.maeve-hero.json`; link.click();
};
$("hero-archive").onclick = async () => {
  if (!confirm(`Archive ${state.hero.name}? The hero moves to the archive folder; nothing is deleted.`)) return;
  await post("/api/hero/archive", { hero: state.hero.id }); state.heroId = ""; state.hero = null; await refresh();
};

$("hero-delete").onclick = async () => {
  const h = state.hero, book = state.data.lore.find((b) => b.id === h.lore_book);
  if (!confirm(`Delete ${h.name} for good? Their sheet and portraits are erased and can't be brought back. Tales they played stay on the shelf to read.`)) return;
  const shared = book && state.data.heroes.some((o) => o.id !== h.id && o.lore_book === book.id);
  const lore = !!book && !shared && confirm(`Also delete their Lore Book "${book.name}"? OK deletes it, Cancel keeps it.`);
  const done = await post("/api/hero/delete", { hero: h.id, lore });
  state.heroId = ""; state.hero = null; if (done.lore_deleted && state.loreId === done.lore_deleted) state.loreId = "";
  await refresh(); toast(`${h.name} deleted` + (done.lore_deleted ? " with their Lore Book." : "."));
};

// ---------- lore ----------
const LORE_KEYS = ["world", "locations", "characters", "history", "notes"];
function renderLore() {
  const books = state.data.lore;
  if (!state.loreId && books.length) state.loreId = books[0].id;
  $("lore-list").innerHTML = books.map((b) => `<div class="hero-item ${b.id === state.loreId ? "on" : ""}" data-id="${b.id}"><div class="thumb">❖</div>
    <div><b>${esc(b.name)}</b><small>${esc(b.genre)} · ${state.data.heroes.filter((h) => h.lore_book === b.id).map((h) => esc(h.name)).join(", ") || "no heroes"}</small></div></div>`).join("") || `<p class="hint">Every hero gets a Lore Book when saved.</p>`;
  $$(".hero-item", $("lore-list")).forEach((item) => item.onclick = () => { state.loreId = item.dataset.id; renderLore(); });
  const book = books.find((b) => b.id === state.loreId) || { id: "", name: "", genre: "" };
  $("lore-name").value = book.name; $("lore-genre").value = book.genre;
  LORE_KEYS.forEach((k) => $(`lore-${k}`).value = book[k] || "");
  $("lore-delete").disabled = !book.id;
}
$("lore-delete").onclick = async () => {
  const book = state.data.lore.find((b) => b.id === state.loreId);
  if (!book) return;
  const users = state.data.heroes.filter((h) => h.lore_book === book.id).map((h) => h.name);
  if (!confirm(`Delete the Lore Book "${book.name}" for good? It can't be brought back.` + (users.length ? ` ${users.join(", ")} will get a fresh, empty Lore Book.` : ""))) return;
  await post("/api/lore/delete", { book: book.id }); state.loreId = ""; await refresh(); toast("Lore Book deleted.");
};
$("new-lore").onclick = () => { state.loreId = "__new"; renderLore(); $("lore-name").focus(); };
$("lore-save").onclick = async () => {
  const book = { id: state.loreId === "__new" ? "" : state.loreId, name: $("lore-name").value, genre: $("lore-genre").value };
  LORE_KEYS.forEach((k) => book[k] = $(`lore-${k}`).value);
  const saved = await post("/api/lore/save", { book }); state.loreId = saved.book.id; await refresh(); toast("Lore Book saved.");
};

// ---------- library ----------
function renderLibrary() {
  const painting = state.painting || new Set();
  const order = state.data.genres;
  const list = [...state.data.starters].sort((a, b) => order.indexOf(a.genre) - order.indexOf(b.genre));
  const cards = list.map((h) => {
    const art = h.portrait ? api(`/files/starter/${h.slug}/${encodeURIComponent(h.portrait)}`) : "";
    return `<div class="card">
      <div class="card-art" ${art ? `style="background-image:url('${art}')" data-zoom-src="${art}"` : ""}>${art ? "" : painting.has(h.name) ? "Maeve is painting…" : "No portrait yet"}</div>
      <span class="genre">${esc(h.genre)} · ${esc(h.pronouns)}</span><b>${esc(h.name)}</b>
      <p>${esc(h.concept)}</p><div class="taglist">${h.skills.slice(0, 4).map((s) => `<span class="tag">${esc(s.name)} ${esc(s.level)}</span>`).join("")}</div>
      <div class="row"><button class="primary" data-recruit="${esc(h.name)}">Recruit</button>
      <button class="ghost" data-paint="${esc(h.name)}" ${painting.has(h.name) ? "disabled" : ""}>${painting.has(h.name) ? "Painting…" : h.portrait ? "↻ Redraw" : "✎ Paint"}</button></div></div>`;
  });
  const mine = state.data.heroes.map((h) => `<div class="card"><span class="genre">${esc(h.genre)} · yours</span><b>${esc(h.name)}</b><p>${esc(h.concept)}</p>
      <button class="ghost" data-copy="${h.id}">Recruit a copy</button></div>`);
  $("starters").innerHTML = cards.concat(mine).join("");
  $$("[data-recruit]").forEach((b) => b.onclick = async () => { const r = await post("/api/hero/recruit", { name: b.dataset.recruit }); toast(`${r.hero.name} joined your heroes.`); await refresh(); });
  $$("[data-paint]").forEach((b) => b.onclick = async () => {
    await post("/api/starter/portrait", { name: b.dataset.paint, style: $("lib-style").value });
    (state.painting ||= new Set()).add(b.dataset.paint); renderLibrary();
  });
  $$("[data-zoom-src]").forEach((d) => d.onclick = () => lightbox(d.dataset.zoomSrc));
  const missing = list.filter((h) => !h.portrait && !painting.has(h.name)).length;
  $("paint-all").textContent = missing ? `✎ Paint all ${missing} missing portraits` : "All portraits painted";
  $("paint-all").disabled = !missing;
  $("repaint-all").textContent = `↻ Repaint all ${list.length}`;
  $$("[data-copy]").forEach((b) => b.onclick = async () => { const r = await post("/api/hero/recruit", { hero: b.dataset.copy }); toast(`A copy of ${r.hero.name} joined your heroes.`); await refresh(); });
}
$("import").onchange = async (event) => {
  const file = event.target.files[0]; if (!file) return;
  try { const data = JSON.parse(await file.text()); const r = await post("/api/hero/recruit", { data }); toast(`${r.hero.name} joined your heroes.`); await refresh(); }
  catch (error) { toast(`That file couldn't be loaded: ${error.message}`, true); }
  event.target.value = "";
};

// ---------- voices ----------
let clips = [];
function playClips(list) {
  clips = list.slice(); const player = $("player");
  const next = () => { const clip = clips.shift(); if (!clip) return; player.src = taleFile("voice", clip); player.play().catch(() => {}); };
  player.onended = next; next();
}

// ---------- live updates ----------
function listen() {
  const events = new EventSource(api("/api/events"));
  events.onmessage = async (event) => {
    const m = JSON.parse(event.data);
    if (m.type === "status") { state.busy[m.tale] = m.text; renderStatus(); if (!m.text && m.tale === state.taleId) openTale(m.tale); }
    if (m.type === "tale") { if (m.tale === state.taleId) await openTale(m.tale); refresh(); }
    if (m.type === "roll" && m.tale === state.taleId) showRoll(m);
    if (m.type === "oracle" && m.tale === state.taleId) showOracle(m.oracle);
    if (m.type === "error") { toast(m.text, true); $("hero-generate").disabled = false; $("hero-progress").textContent = ""; if (m.tale === state.taleId) openTale(m.tale); }
    if (m.type === "scene-ready" && m.tale === state.taleId) toast("This scene has reached a natural close. Press End scene when you're ready.");
    if (m.type === "voice" && m.tale === state.taleId) playClips(m.clips);
    if (m.type === "comic" && m.tale === state.taleId) toast("Comic ready.");
    if (m.type === "hero-draft" && m.ticket === state.ticket) {
      $("hero-generate").disabled = false; $("hero-progress").textContent = "Here's Maeve's sheet. Change anything, then Save hero.";
      const keep = state.hero; fillHero({ ...m.hero, id: keep.id, seed: keep.seed || m.hero.seed, voice: keep.voice || "", portrait: keep.portrait, points: keep.points, quests_done: keep.quests_done, lore_book: keep.lore_book });
    }
    if (m.type === "starter") { state.painting?.delete(m.name); await refresh(); }
    if (m.type === "hero") { $("hero-progress").textContent = ""; await refresh(); if (state.hero && state.hero.id === m.hero) fillHero(state.data.heroes.find((h) => h.id === m.hero)); }
  };
  events.onerror = () => { events.close(); setTimeout(listen, 2000); };
}

(async function start() {
  await refresh();
  if (state.taleId) await openTale(state.taleId); else renderTale();
  side("sheet"); listen();
})();
$("paint-all").onclick = async () => {
  const missing = state.data.starters.filter((h) => !h.portrait).map((h) => h.name);
  await post("/api/starter/portrait", { all: true, style: $("lib-style").value });
  state.painting ||= new Set(); missing.forEach((n) => state.painting.add(n)); renderLibrary();
  toast(`Maeve is painting ${missing.length} portraits, one after another. Keep playing; they appear as they finish.`);
};
$("repaint-all").onclick = async () => {
  const count = state.data.starters.length;
  if (!confirm(`Repaint all ${count} library portraits in "${$("lib-style").selectedOptions[0].textContent}"? The current pictures are kept in their folders.`)) return;
  await post("/api/starter/portrait", { repaint_all: true, style: $("lib-style").value });
  state.painting ||= new Set(); state.data.starters.forEach((h) => state.painting.add(h.name)); renderLibrary();
  toast(`Maeve is repainting ${count} portraits, one after another.`);
};
