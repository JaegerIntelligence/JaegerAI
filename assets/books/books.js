// Maeve Books page: the shelf, one open book (chapters, reader, bible), and the reference notes.
const KEY = new URLSearchParams(location.search).get("key") || "";
const $ = (id) => document.getElementById(id);
const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const api = (path) => path + (path.includes("?") ? "&" : "?") + "key=" + encodeURIComponent(KEY);

async function get(path) {
  const response = await fetch(api(path));
  const data = await response.json();
  if (!response.ok || data.error) throw new Error(data.error || response.statusText);
  return data;
}
async function post(path, body) {
  const response = await fetch(api(path), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
  const data = await response.json();
  if (!response.ok || data.error) throw new Error(data.error || response.statusText);
  return data;
}
async function act(path, body, note) {
  try {
    const data = await post(path, body);
    if (note) toast(note);
    return data;
  } catch (error) { toast(error.message, true); return null; }
}

let toastTimer = null;
function toast(text, bad = false) {
  const box = $("toast");
  box.textContent = text;
  box.className = "toast" + (bad ? " error" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.add("hidden"), bad ? 9000 : 4500);
}
function zoom(src) {
  const box = $("lightbox");
  box.querySelector("img").src = src;
  box.classList.remove("hidden");
}
$("lightbox").onclick = () => $("lightbox").classList.add("hidden");

function ask(title, hint, initial = "", ok = "Go") {
  return new Promise((resolve) => {
    const dialog = $("ask");
    $("ask-title").textContent = title;
    $("ask-hint").textContent = hint || "";
    $("ask-text").value = initial;
    $("ask-ok").textContent = ok;
    dialog.onclose = () => resolve(dialog.returnValue === "ok" ? $("ask-text").value.trim() : null);
    dialog.showModal();
    $("ask-text").focus();
  });
}

const state = { overview: null, book: null, chapter: null, tab: "cast", kind: "novel", genres: new Set(["Isekai", "Shonen"]),
  editing: null, pageEditor: null, ref: null };

const fileUrl = (bookId, folder, name, v) => api(`/files/book/${encodeURIComponent(bookId)}/${folder}/${encodeURIComponent(name)}`) + (v ? `&v=${v}` : "");

// ---------- views ----------
function show(view) {
  document.body.dataset.view = view;
  document.querySelectorAll(".sections button").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
}
document.querySelectorAll(".sections button").forEach((b) => b.onclick = () => !b.disabled && show(b.dataset.view));

async function loadOverview() {
  state.overview = await get("/api/overview");
  renderEngine();
  renderShelf();
  renderRefs();
  fillArtChoices();
}

function renderEngine() {
  const o = state.overview || {};
  const busy = Object.values(o.status || {}).find(Boolean);
  const engine = $("engine");
  engine.className = "engine" + (busy ? " busy" : o.online ? "" : " offline");
  engine.textContent = busy || (o.online ? "Runs on this PC · online, can research" : "Runs on this PC · offline");
  $("rs-online").textContent = o.online ? "Online: Maeve can look things up now." : "Offline: research works the next time you're online. The notes below still work.";
  $("rs-go").disabled = !o.online;
}

// ---------- new book ----------
document.body.dataset.kind = "novel";
document.querySelectorAll("#kind-toggle button").forEach((b) => b.onclick = () => {
  state.kind = b.dataset.kind;
  document.body.dataset.kind = state.kind;
  document.querySelectorAll("#kind-toggle button").forEach((x) => x.classList.toggle("on", x === b));
  $("nb-chapters").value = state.kind === "novel" ? 10 : 6;
});

function fillArtChoices() {
  const o = state.overview;
  const options = Object.entries(o.looks).filter(([key]) => key !== "ln").map(([key, label]) => `<option value="${key}">${esc(label)}</option>`)
    .concat((o.styles || []).map((name) => `<option value="${esc(name)}">Style: ${esc(name)}</option>`));
  const current = $("nb-art").value;
  $("nb-art").innerHTML = options.join("");
  if (current) $("nb-art").value = current;
  const chips = $("nb-genres");
  if (!chips.childElementCount) {
    chips.innerHTML = o.genres.map((g) => `<button class="chip${state.genres.has(g) ? " on" : ""}" data-g="${esc(g)}">${esc(g)}</button>`).join("");
    chips.querySelectorAll(".chip").forEach((chip) => chip.onclick = () => {
      const g = chip.dataset.g;
      if (state.genres.has(g)) state.genres.delete(g); else if (state.genres.size < 4) state.genres.add(g);
      chip.classList.toggle("on", state.genres.has(g));
    });
  }
}

function characterOptions(selected) {
  const chars = (state.overview && state.overview.characters) || [];
  return `<option value="">No Studio face</option>` + chars.map((c) => `<option value="${c.id}"${c.id === selected ? " selected" : ""}>${esc(c.name)}</option>`).join("");
}
$("nb-add-cast").onclick = () => {
  const row = document.createElement("div");
  row.className = "cast-row";
  row.innerHTML = `<input class="field" placeholder="Name in the story"><input class="field" placeholder="Role (heroine, rival…)">
    <select class="field">${characterOptions("")}</select><button class="link danger" title="Remove">✕</button>`;
  row.querySelector("button").onclick = () => row.remove();
  $("nb-cast").appendChild(row);
};

$("nb-start").onclick = async () => {
  const cast = [...document.querySelectorAll("#nb-cast .cast-row")].map((row) => {
    const [name, role, studio] = row.querySelectorAll("input, select");
    return { name: name.value.trim(), role: role.value.trim(), studio: studio.value };
  }).filter((c) => c.name);
  const body = {
    kind: state.kind, title: $("nb-title").value.trim(), genres: [...state.genres], premise: $("nb-premise").value.trim(),
    protagonist: $("nb-hero").value.trim(), inspirations: $("nb-inspired").value.trim(), chapters: +$("nb-chapters").value,
    words: +$("nb-words").value, pages: +$("nb-pages").value, pov: $("nb-pov").value, illustrations: $("nb-illus").value,
    art: state.kind === "manga" ? $("nb-art").value : "ln", rtl: $("nb-rtl").value === "1", screentone: $("nb-tone").checked,
    heat: $("nb-heat").value, research: $("nb-research").checked, characters: cast,
  };
  $("nb-start").disabled = true;
  const data = await act("/api/book/new", body, "Maeve is planning your book: research, world, cast, outline and cover.");
  $("nb-start").disabled = false;
  if (data) {
    ["nb-title", "nb-premise", "nb-hero", "nb-inspired"].forEach((id) => $(id).value = "");
    $("nb-cast").innerHTML = "";
    await loadOverview();
    openBook(data.book);
  }
};

function renderShelf() {
  const list = state.overview.books;
  $("shelf-count").textContent = list.length ? `${list.length} book${list.length === 1 ? "" : "s"}` : "";
  $("shelf").innerHTML = list.length ? list.map((b) => `
    <div class="book-card" data-id="${b.id}">
      <div class="cover" style="${b.cover ? `background-image:url('${fileUrl(b.id, "covers", b.cover)}')` : ""}">${b.cover ? "" : "◆"}</div>
      <div class="meta"><span class="kind ${b.kind}">${b.kind === "manga" ? "Manga" : "Light novel"}</span>
        <b>${esc(b.title || "Planning…")}</b>
        <small>${esc((b.genres || []).join(" · "))}<br>${b.chapters} of ${b.planned || "?"} chapters written</small></div>
    </div>`).join("") : `<div class="empty"><div class="core-glow"></div><h2>No books yet</h2>
      <p>Pick light novel or manga, a genre or two, and a premise (or none), and Maeve plans the whole thing.</p></div>`;
  $("shelf").querySelectorAll(".book-card").forEach((card) => card.onclick = () => openBook(card.dataset.id));
}

// ---------- the open book ----------
async function openBook(id, chapterN) {
  try { state.book = await get(`/api/book?id=${encodeURIComponent(id)}`); }
  catch (error) { toast(error.message, true); return; }
  if (chapterN !== undefined) state.chapter = chapterN;
  else if (!state.book || state.chapter === null || state.lastBook !== id) state.chapter = null;
  state.lastBook = id;
  $("book-tab").disabled = false;
  $("book-tab-name").textContent = state.book.title || "Book";
  show("book");
  renderBook();
}
async function reloadBook() {
  if (!state.book) return;
  const scroll = $("reader").scrollTop;
  try { state.book = await get(`/api/book?id=${encodeURIComponent(state.book.id)}`); } catch { return; }
  $("book-tab-name").textContent = state.book.title || "Book";
  renderBook(true);
  $("reader").scrollTop = scroll;
}

function renderBook(keep) {
  const b = state.book;
  $("book-head").innerHTML = `<div class="mini-cover" style="${b.cover ? `background-image:url('${fileUrl(b.id, "covers", b.cover)}')` : ""}"></div>
    <div><span class="kind ${b.kind}">${b.kind === "manga" ? "Manga" : "Light novel"}</span><b>${esc(b.title || "Planning…")}</b>
    <small>${esc(b.subtitle || (b.genres || []).join(" · "))}</small></div>`;
  const head = $("book-head").querySelector(".mini-cover");
  if (b.cover) head.onclick = () => zoom(fileUrl(b.id, "covers", b.cover));
  const entries = {};
  (b.chapters || []).forEach((c) => entries[c.n] = c);
  const total = Math.max((b.outline || []).length, ...(b.chapters || []).map((c) => c.n), 0);
  let html = `<div class="ch${state.chapter === null ? " on" : ""}" data-n=""><span class="n">◆</span><div>Overview<small>premise, outline</small></div></div>`;
  for (let n = 1; n <= total; n++) {
    const entry = entries[n] || {};
    const plan = (b.outline || [])[n - 1] || {};
    const detail = entry.state === "written" ? (b.kind === "manga" ? `${entry.pages || 0} pages` : `${(entry.words || 0).toLocaleString()} words`)
      : entry.state === "writing" ? "being written…" : "planned";
    html += `<div class="ch ${entry.state || "planned"}${state.chapter === n ? " on" : ""}" data-n="${n}"><span class="n">${n}</span>
      <div>${esc(entry.title || plan.title || "Chapter " + n)}<small>${detail}</small></div></div>`;
  }
  $("chapters").innerHTML = html;
  $("chapters").querySelectorAll(".ch").forEach((row) => row.onclick = () => {
    state.chapter = row.dataset.n ? +row.dataset.n : null;
    state.editing = null; state.pageEditor = null;
    renderBook(); $("reader").scrollTop = 0;
  });
  setBusy(b.busy || (state.overview.status || {})[b.id] || "");
  renderReader();
  renderSide();
}

function setBusy(text) {
  $("busy").classList.toggle("hidden", !text);
  $("busy-text").textContent = text || "";
}

function writtenCount() { return (state.book.chapters || []).filter((c) => c.state === "written").length; }

$("write-next").onclick = () => act("/api/book/write", { book: state.book.id }, "Maeve is writing the next chapter.");
$("write-many").onclick = () => act("/api/book/write", { book: state.book.id, count: +$("write-count").value },
  `Maeve will write ${$("write-count").value} chapters, one after another. You can read each as it lands.`);
$("stop").onclick = () => act("/api/book/stop", { book: state.book.id });
$("outline-more").onclick = () => act("/api/book/outline-more", { book: state.book.id, count: 3 }, "Maeve is planning 3 more chapters.");

function paragraphs(text) {
  return String(text || "").split("\n").map((line) => line.trim()).filter(Boolean).map((line) => {
    const sys = line.match(/^[【\[](.+)[】\]]$/);
    return sys ? `<div class="sys">${esc(sys[1])}</div>` : `<p>${esc(line)}</p>`;
  }).join("");
}

function renderReader() {
  const b = state.book;
  const reader = $("reader");
  const tools = $("chapter-tools");
  tools.innerHTML = "";
  if (state.chapter === null) {
    $("where").textContent = b.kind === "manga" ? "Manga" : "Light novel";
    $("chapter-title").textContent = b.title || "Planning…";
    const outline = (b.outline || []).map((item, i) => `<div class="ol-item"><b>${i + 1}. ${esc(item.title)}</b><p>${esc(item.summary)}</p></div>`).join("");
    reader.innerHTML = `<div class="overview">
      ${b.cover ? `<img class="hero-cover" src="${fileUrl(b.id, "covers", b.cover)}" alt="cover">` : ""}
      <h2>${esc(b.title || "Maeve is planning this book…")}</h2>${b.subtitle ? `<div class="sub">${esc(b.subtitle)}</div>` : ""}
      <p class="logline">${esc(b.bible.logline || b.premise || "")}</p>
      <p class="hint">${esc((b.genres || []).join(" · "))}${b.inspirations ? " · inspired by " + esc(b.inspirations) : ""}</p>
      ${outline ? `<h3 style="margin-top:22px">Outline</h3>${outline}` : `<p class="writing-note">The outline appears here once Maeve has planned it.</p>`}
    </div>`;
    const cover = reader.querySelector(".hero-cover");
    if (cover) cover.onclick = () => zoom(cover.src);
    return;
  }
  const n = state.chapter;
  const data = (b.chapter_data || {})[String(n)];
  const plan = (b.outline || [])[n - 1] || {};
  $("where").textContent = `Chapter ${n}`;
  $("chapter-title").textContent = (data && data.title) || plan.title || "";
  const button = (label, fn, title = "") => {
    const el = document.createElement("button");
    el.className = "ghost"; el.textContent = label; el.title = title; el.onclick = fn;
    tools.appendChild(el);
  };
  const entry = (b.chapters || []).find((c) => c.n === n) || {};
  button(data ? "↻ Rewrite chapter" : "✎ Write this chapter", async () => {
    const notes = data ? await ask(`Rewrite chapter ${n}`, "Notes for Maeve (optional). The current version is kept.", "", "Rewrite") : "";
    if (notes === null) return;
    act("/api/book/write", { book: b.id, chapter: n, notes }, `Maeve is ${data ? "rewriting" : "writing"} chapter ${n}.`);
  });
  if (!data) {
    reader.innerHTML = `<div class="overview"><h2>${esc(plan.title || "Chapter " + n)}</h2><p class="logline">${esc(plan.summary || "")}</p>
      ${(plan.beats || []).length ? `<ul>${plan.beats.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
      ${plan.cliffhanger ? `<p class="hint">Ends on: ${esc(plan.cliffhanger)}</p>` : ""}
      <p class="writing-note">${entry.state === "writing" ? "Maeve is writing this chapter…" : "Not written yet."}</p></div>`;
    return;
  }
  if (b.kind === "novel") {
    button("✦ Illustrate", async () => {
      const description = await ask("New illustration", "Describe the moment, or leave empty for Maeve's pick.", "", "Paint");
      if (description !== null) act("/api/chapter/illustrate", { book: b.id, chapter: n, description }, "Maeve is painting an illustration.");
    });
    renderNovelChapter(data);
  } else {
    button("↻ Redraw all pages", () => act("/api/manga/redraw", { book: b.id, chapter: n }, "Maeve is redrawing the chapter's panels."));
    renderMangaChapter(data);
  }
}

function renderNovelChapter(data) {
  const b = state.book;
  const reader = $("reader");
  const pictures = {};
  (data.illustrations || []).forEach((item) => (pictures[item.after_scene || 0] ||= []).push(item));
  let html = `<div class="prose">`;
  (data.scenes || []).forEach((scene, i) => {
    const editing = state.editing === i;
    html += `<div class="scene" data-i="${i}"><div class="scene-tools">
        <button class="link" data-do="edit">${editing ? "Cancel" : "✎ Edit"}</button>
        ${editing ? `<button class="link" data-do="save">✓ Save</button>` : `<button class="link" data-do="rewrite">↻ Rewrite scene</button>`}</div>
      ${editing ? `<textarea>${esc(scene.text)}</textarea>` : paragraphs(scene.text)}
      ${(pictures[i] || []).map((p) => `<figure class="illustration"><img src="${fileUrl(b.id, "art", p.file)}" alt="${esc(p.caption)}"></figure>`).join("")}
    </div>`;
  });
  const planned = ((data.plan || {}).scenes || []).length;
  if ((data.scenes || []).length < planned) html += `<p class="writing-note">Maeve is writing scene ${(data.scenes || []).length + 1} of ${planned}…</p>`;
  html += `</div>`;
  reader.innerHTML = html;
  reader.querySelectorAll(".illustration img").forEach((img) => img.onclick = () => zoom(img.src));
  reader.querySelectorAll(".scene").forEach((el) => {
    const i = +el.dataset.i;
    el.querySelectorAll("[data-do]").forEach((btn) => btn.onclick = async () => {
      if (btn.dataset.do === "edit") { state.editing = state.editing === i ? null : i; renderReader(); }
      if (btn.dataset.do === "save") {
        const text = el.querySelector("textarea").value;
        if (await act("/api/chapter/save", { book: b.id, chapter: state.chapter, scene: i, text }, "Saved. The earlier text is kept.")) state.editing = null;
      }
      if (btn.dataset.do === "rewrite") {
        const notes = await ask("Rewrite this scene", "What should change? (empty: Maeve makes it livelier). The current text is kept.", "", "Rewrite");
        if (notes !== null) act("/api/chapter/rewrite-scene", { book: b.id, chapter: state.chapter, scene: i, notes }, "Maeve is rewriting the scene.");
      }
    });
  });
}

function renderMangaChapter(data) {
  const b = state.book;
  const reader = $("reader");
  const pages = data.pages || [];
  reader.innerHTML = `<div class="pages">${pages.map((page) => `
    <div class="page" data-p="${page.n}">
      <div class="page-tools"><span>Page ${page.n} · ${esc(page.pacing)} · ${(page.panels || []).length} panels</span>
        <span><button class="link" data-do="words">✎ Edit words</button><button class="link" data-do="redraw">↻ Redraw page</button>
        <button class="link" data-do="rescript">✦ Re-script</button></span></div>
      ${page.file ? `<img src="${fileUrl(b.id, "pages", page.file, page.v)}" alt="page ${page.n}">`
        : `<div class="ph">${(page.panels || []).length ? "Waiting for the panels to be drawn…" : "Maeve is scripting this page…"}<br><small>${esc(page.summary)}</small></div>`}
      ${state.pageEditor === page.n ? pageEditor(page) : ""}
    </div>`).join("")}</div>`;
  reader.querySelectorAll(".page img").forEach((img) => img.onclick = () => zoom(img.src));
  reader.querySelectorAll(".page").forEach((el) => {
    const p = +el.dataset.p;
    el.querySelectorAll("[data-do]").forEach((btn) => btn.onclick = async () => {
      const kind = btn.dataset.do;
      if (kind === "words") { state.pageEditor = state.pageEditor === p ? null : p; renderReader(); }
      if (kind === "redraw") act("/api/manga/redraw", { book: b.id, chapter: state.chapter, page: p }, `Maeve is redrawing page ${p}.`);
      if (kind === "rescript") {
        const notes = await ask(`Re-script page ${p}`, "What should change? Maeve rewrites the panels and draws them again.", "", "Re-script");
        if (notes !== null) act("/api/manga/rescript", { book: b.id, chapter: state.chapter, page: p, notes }, `Maeve is re-scripting page ${p}.`);
      }
      if (kind === "reletter") {
        const panels = [...el.querySelectorAll(".panel-edit")].map((box) => ({
          size: box.querySelector("[data-k=size]").value, caption: box.querySelector("[data-k=caption]").value,
          sfx: box.querySelector("[data-k=sfx]").value, picture: box.querySelector("[data-k=picture]").value,
          bubbles: [...box.querySelectorAll(".bubble-row")].map((row) => ({
            speaker: row.querySelector("[data-k=speaker]").value, text: row.querySelector("[data-k=text]").value,
            kind: row.querySelector("[data-k=kind]").value })),
        }));
        if (await act("/api/manga/reletter", { book: b.id, chapter: state.chapter, page: p, panels }, "Re-lettered. The art wasn't touched.")) reloadBook();
      }
      if (kind === "panel") act("/api/manga/redraw", { book: b.id, chapter: state.chapter, page: p, panel: +btn.dataset.i }, "Maeve is redrawing that panel.");
      if (kind === "add-bubble") {
        const box = btn.closest(".panel-edit").querySelector(".bubbles");
        box.insertAdjacentHTML("beforeend", bubbleRow({ speaker: "", text: "", kind: "speech" }));
        wireBubbleRemove(el);
      }
    });
    wireBubbleRemove(el);
  });
}
const KINDS = ["speech", "thought", "shout", "whisper", "system"];
function bubbleRow(bubble) {
  return `<div class="bubble-row"><input class="field" data-k="speaker" value="${esc(bubble.speaker)}" placeholder="Speaker">
    <input class="field" data-k="text" value="${esc(bubble.text)}" placeholder="Words">
    <select class="field" data-k="kind">${KINDS.map((k) => `<option${k === bubble.kind ? " selected" : ""}>${k}</option>`).join("")}</select>
    <button class="link danger" data-rm title="Remove">✕</button></div>`;
}
function wireBubbleRemove(el) { el.querySelectorAll("[data-rm]").forEach((b) => b.onclick = () => b.closest(".bubble-row").remove()); }
function pageEditor(page) {
  return `<div class="page-editor">${(page.panels || []).map((panel, i) => `
    <div class="panel-edit"><div class="head"><span>Panel ${i + 1} · ${esc(panel.shot)}</span>
      <span><select class="field small" data-k="size">${["splash", "big", "medium", "small"].map((s) => `<option${s === panel.size ? " selected" : ""}>${s}</option>`).join("")}</select>
      <button class="link" data-do="panel" data-i="${i}" title="Draw this panel again (uses the picture text below)">↻ Redraw panel</button></span></div>
      <textarea data-k="picture" rows="2" title="What the panel shows (used when it's redrawn)">${esc(panel.picture)}</textarea>
      <div class="two" style="margin-top:6px"><input class="field" data-k="caption" value="${esc(panel.caption)}" placeholder="Caption (narration box)">
        <input class="field" data-k="sfx" value="${esc(panel.sfx)}" placeholder="Sound effect"></div>
      <div class="bubbles">${(panel.bubbles || []).map(bubbleRow).join("")}</div>
      <button class="link" data-do="add-bubble">＋ Balloon</button>
    </div>`).join("")}
    <div class="row end"><button class="primary" data-do="reletter">✓ Re-letter the page</button></div>
    <p class="hint">Re-lettering is instant and keeps the art. A changed size moves panels, so redraw the page after that.</p></div>`;
}

// ---------- side: cast, world, outline, craft, export, settings ----------
document.querySelectorAll("#side-tabs .tab").forEach((t) => t.onclick = () => {
  state.tab = t.dataset.tab;
  document.querySelectorAll("#side-tabs .tab").forEach((x) => x.classList.toggle("active", x === t));
  renderSide();
});

function iconUrl(id) {
  const c = ((state.overview && state.overview.characters) || []).find((x) => x.id === id);
  return c && c.icon ? api(`/files/character/${id}.png`) : "";
}

function renderSide() {
  const b = state.book;
  const side = $("side");
  if (!b) { side.innerHTML = ""; return; }
  const save = (changes, note = "Saved.") => act("/api/book/update", { book: b.id, changes }, note);
  if (state.tab === "cast") {
    const cast = b.bible.characters || [];
    side.innerHTML = (cast.length ? "" : `<p class="hint">The cast appears once Maeve has planned the book.</p>`) + cast.map((c, i) => {
      const icon = iconUrl(c.studio);
      return `<div class="person" data-i="${i}"><div class="who"><div class="face" style="${icon ? `background-image:url('${icon}')` : ""}">${icon ? "" : esc((c.name || "?")[0])}</div>
        <div><b>${esc(c.name)}</b><small>${esc([c.role, c.gender, c.age && "age " + c.age].filter(Boolean).join(" · "))}</small></div></div>
        <p>${esc(c.personality)}</p>
        <div class="face-pick"><select class="field" data-k="studio" title="A Studio character LoRA keeps this face the same in every picture">${characterOptions(c.studio)}</select>
          <input type="range" min="0.3" max="1.2" step="0.05" value="${c.strength ?? 0.85}" data-k="strength" title="Face strength"></div>
        <details><summary>Edit details</summary>
          ${["name", "role", "gender", "age", "look", "outfit", "personality", "voice", "goal", "arc"].map((k) =>
            `<label class="slider-label">${k}</label>${["look", "personality", "arc", "goal"].includes(k)
              ? `<textarea rows="2" data-k="${k}">${esc(c[k])}</textarea>` : `<input class="field" data-k="${k}" value="${esc(c[k])}">`}`).join("")}
        </details></div>`;
    }).join("") + `<div class="row"><button class="ghost" id="cast-add">＋ Character</button><button class="primary" id="cast-save">Save cast</button></div>
      <p class="hint">Faces: give a character a Studio face and its LoRA draws them (one face per picture: the panel's focus character). Others are drawn from their look.</p>`;
    const collect = () => [...side.querySelectorAll(".person")].map((el) => {
      const c = { ...cast[+el.dataset.i] };
      el.querySelectorAll("[data-k]").forEach((input) => c[input.dataset.k] = input.dataset.k === "strength" ? +input.value : input.value);
      return c;
    });
    side.querySelectorAll("[data-k=studio], [data-k=strength]").forEach((input) => input.onchange = () => save({ bible: { characters: collect() } }, "Face saved."));
    $("cast-save").onclick = () => save({ bible: { characters: collect() } });
    $("cast-add").onclick = () => save({ bible: { characters: [...collect(), { name: "New character", role: "" }] } });
  } else if (state.tab === "world") {
    const w = b.bible;
    side.innerHTML = `<label class="label">Logline</label><textarea rows="3" id="w-logline">${esc(w.logline)}</textarea>
      <label class="label">World</label><textarea rows="6" id="w-world">${esc(w.world)}</textarea>
      <label class="label">Power system</label><textarea rows="5" id="w-power">${esc(w.power_system)}</textarea>
      <label class="label">Tone</label><input class="field" id="w-tone" value="${esc(w.tone)}">
      <label class="label">Places</label>${(w.places || []).map((p) => `<p class="hint"><b>${esc(p.name)}</b>: ${esc(p.description)}</p>`).join("")}
      <label class="label">Continuity <small>(facts later chapters keep; one per line)</small></label><textarea rows="6" id="w-cont">${esc((b.continuity || []).join("\n"))}</textarea>
      <div class="row end"><button class="primary" id="w-save">Save</button></div>`;
    $("w-save").onclick = () => save({ bible: { logline: $("w-logline").value, world: $("w-world").value, power_system: $("w-power").value, tone: $("w-tone").value },
      continuity: $("w-cont").value.split("\n").map((x) => x.trim()).filter(Boolean) });
  } else if (state.tab === "outline") {
    side.innerHTML = (b.outline || []).map((item, i) => `<div class="ol-edit" data-i="${i}"><label class="label">Chapter ${i + 1}</label>
      <input class="field" data-k="title" value="${esc(item.title)}"><textarea rows="4" data-k="summary" style="margin-top:4px">${esc(item.summary)}</textarea></div>`).join("")
      + `<div class="row"><button class="ghost" id="ol-replan">↻ Re-plan everything</button><button class="primary" id="ol-save">Save outline</button></div>
      <p class="hint">Edit any chapter before it's written and Maeve follows it. Re-plan makes a new world, cast and outline (written chapters stay).</p>`;
    $("ol-save").onclick = () => save({ outline: [...side.querySelectorAll(".ol-edit")].map((el, i) => ({ ...b.outline[i],
      title: el.querySelector("[data-k=title]").value, summary: el.querySelector("[data-k=summary]").value })) });
    $("ol-replan").onclick = () => confirm("Make a new world, cast and outline for this book?") && act("/api/book/plan", { book: b.id, fresh: true }, "Maeve is re-planning the book.");
  } else if (state.tab === "craft") {
    side.innerHTML = `<p class="hint">The craft card is distilled from the reference notes and goes with every chapter Maeve writes. Edit it to steer her style.</p>
      <textarea rows="16" id="craft">${esc(b.craft)}</textarea>
      <div class="row end"><button class="primary" id="craft-save">Save</button></div>
      <label class="label">Notes this book uses</label>${(b.references || []).concat([]).map((s) => `<span class="src researched">${esc(s)}</span>`).join(" ") || `<p class="hint">Built-in notes only.</p>`}`;
    $("craft-save").onclick = () => save({ craft: $("craft").value });
  } else if (state.tab === "export") {
    const written = writtenCount();
    side.innerHTML = `<p class="hint">${written} chapter${written === 1 ? "" : "s"} finished.</p>
      <div class="two"><div><label class="label">From chapter</label><input class="field" type="number" id="ex-first" min="1" value="1"></div>
      <div><label class="label">To</label><input class="field" type="number" id="ex-last" min="1" value="${Math.max(1, written)}"></div></div>
      <div class="row"><button class="primary" id="ex-pdf">${b.kind === "manga" ? "Make the PDF" : "PDF + EPUB"}</button></div>
      <p class="hint">${b.kind === "manga" ? "Cover first, then every page." : "A5 pages with the cover, a character page and the illustrations. The EPUB opens in Apple Books on your iPhone."}</p>
      <label class="label">Cover</label><div class="row"><button class="ghost" id="ex-cover">↻ Paint a new cover</button></div>
      <label class="label">Made so far</label>${(b.exports || []).slice().reverse().map((e) => `<div class="export-item">Ch ${e.first}-${e.last} ·
        ${e.files.map((f) => `<a href="${fileUrl(b.id, "exports", f)}&download=1">${esc(f.split(".").pop().toUpperCase())}</a>`).join("")}
        <small class="hint">${new Date(e.time * 1000).toLocaleString()}</small></div>`).join("") || `<p class="hint">Nothing yet.</p>`}
      <p class="hint">Files are in data\\books\\shelf\\${esc(b.id)}\\exports.</p>
      <div class="row" style="margin-top:30px"><button class="ghost danger" id="ex-archive">Archive this book</button></div>
      <p class="hint">Archiving moves it to data\\books\\archive. Nothing is deleted.</p>`;
    $("ex-pdf").onclick = () => act("/api/book/export", { book: b.id, format: "pdf", first: +$("ex-first").value, last: +$("ex-last").value }, "Maeve is binding the book.");
    $("ex-cover").onclick = async () => {
      const description = await ask("New cover", "Describe it, or leave empty for Maeve's pick. The old cover is kept.", "", "Paint");
      if (description !== null) act("/api/book/cover", { book: b.id, description }, "Maeve is painting a new cover.");
    };
    $("ex-archive").onclick = async () => {
      if (!confirm("Move this book to the archive? It stays on disk in data\\books\\archive.")) return;
      if (await act("/api/book/archive", { book: b.id }, "Archived.")) { state.book = null; $("book-tab").disabled = true; show("shelf"); loadOverview(); }
    };
  } else {
    const s = b.settings;
    const artOptions = Object.entries(state.overview.looks).map(([k, l]) => `<option value="${k}"${k === s.art ? " selected" : ""}>${esc(l)}</option>`)
      .concat((state.overview.styles || []).map((n) => `<option value="${esc(n)}"${n === s.art ? " selected" : ""}>Style: ${esc(n)}</option>`)).join("");
    side.innerHTML = `<label class="label">Title</label><input class="field" id="s-title" value="${esc(b.title)}">
      <label class="label">Subtitle</label><input class="field" id="s-sub" value="${esc(b.subtitle)}">
      <label class="label">Premise</label><textarea rows="4" id="s-premise">${esc(b.premise)}</textarea>
      <div class="two"><div><label class="label">Chapters</label><input class="field" type="number" id="s-chapters" value="${s.chapters}"></div>
        ${b.kind === "novel" ? `<div><label class="label">Words a chapter</label><input class="field" type="number" step="200" id="s-words" value="${s.words}"></div>`
          : `<div><label class="label">Pages a chapter</label><input class="field" type="number" id="s-pages" value="${s.pages}"></div>`}</div>
      <label class="label">Art</label><select class="field" id="s-art">${artOptions}</select>
      ${b.kind === "novel" ? `<label class="label">Narration</label><select class="field" id="s-pov"><option value="first"${s.pov === "first" ? " selected" : ""}>First person</option><option value="third"${s.pov === "third" ? " selected" : ""}>Third person</option></select>
        <label class="label">Illustrations</label><select class="field" id="s-illus">${["color", "bw", "off"].map((v) => `<option value="${v}"${v === s.illustrations ? " selected" : ""}>${{ color: "Color", bw: "Black and white", off: "None" }[v]}</option>`).join("")}</select>`
        : `<label class="label">Reading direction</label><select class="field" id="s-rtl"><option value="1"${s.rtl ? " selected" : ""}>Right to left</option><option value="0"${s.rtl ? "" : " selected"}>Left to right</option></select>
        <label class="check"><input type="checkbox" id="s-tone"${s.screentone ? " checked" : ""}> Screentone dots</label>`}
      <label class="label">Romance</label><select class="field" id="s-heat">${["off", "sweet", "steamy"].map((v) => `<option value="${v}"${v === s.heat ? " selected" : ""}>${{ off: "Fade to black", sweet: "Sweet", steamy: "Steamy" }[v]}</option>`).join("")}</select>
      <div class="row end"><button class="primary" id="s-save">Save</button></div>`;
    $("s-save").onclick = () => {
      const settings = { chapters: +$("s-chapters").value, art: $("s-art").value, heat: $("s-heat").value };
      if (b.kind === "novel") Object.assign(settings, { words: +$("s-words").value, pov: $("s-pov").value, illustrations: $("s-illus").value });
      else Object.assign(settings, { pages: +$("s-pages").value, rtl: $("s-rtl").value === "1", screentone: $("s-tone").checked });
      save({ title: $("s-title").value, subtitle: $("s-sub").value, premise: $("s-premise").value, settings });
    };
  }
}

// ---------- references ----------
function renderRefs() {
  const list = state.overview.references || [];
  $("ref-list").innerHTML = list.map((r) => `<div class="ref-item${state.ref === r.slug ? " on" : ""}" data-s="${r.slug}">${esc(r.title)}
    <span class="src ${r.source}">${r.source}</span><small>${esc(r.topics)}${r.date ? " · " + esc(r.date) : ""}</small></div>`).join("");
  $("ref-list").querySelectorAll(".ref-item").forEach((el) => el.onclick = () => openRef(el.dataset.s));
}
function markdown(text) {
  const body = text.replace(/^---[\s\S]*?---\s*/, "");
  return body.split("\n").reduce((out, line) => {
    if (/^\s*-\s+/.test(line)) out.push(`<li>${esc(line.replace(/^\s*-\s+/, ""))}</li>`);
    else if (/^#+\s/.test(line)) out.push(`<h3>${esc(line.replace(/^#+\s/, ""))}</h3>`);
    else if (line.trim()) out.push(`<p>${esc(line)}</p>`);
    return out;
  }, []).join("").replace(/(<li>.*?<\/li>)+/g, (m) => `<ul>${m}</ul>`);
}
async function openRef(slug) {
  state.ref = slug;
  renderRefs();
  const meta = (state.overview.references || []).find((r) => r.slug === slug) || {};
  const data = await get(`/api/reference?slug=${encodeURIComponent(slug)}`).catch((e) => ({ text: "" }));
  $("ref-title").textContent = meta.title || slug;
  $("ref-meta").textContent = `${meta.source || ""}${meta.sources ? " · sources: " + meta.sources : ""}`;
  $("ref-body").innerHTML = markdown(data.text || "");
  $("ref-text").value = data.text || "";
  $("ref-text").classList.add("hidden"); $("ref-body").classList.remove("hidden");
  $("ref-edit").classList.remove("hidden"); $("ref-save").classList.add("hidden");
  $("ref-edit").textContent = meta.source === "built-in" ? "Edit a copy" : "Edit";
}
$("ref-edit").onclick = () => {
  $("ref-text").classList.remove("hidden"); $("ref-body").classList.add("hidden");
  $("ref-save").classList.remove("hidden"); $("ref-edit").classList.add("hidden");
};
$("ref-save").onclick = async () => {
  if (await act("/api/reference/save", { slug: state.ref, text: $("ref-text").value }, "Notes saved (the earlier version is archived).")) {
    await loadOverview(); openRef(state.ref);
  }
};
$("rs-go").onclick = async () => {
  const topic = $("rs-topic").value.trim();
  if (!topic) return;
  if (await act("/api/reference/research", { topic, kind: $("rs-kind").value, book: state.book && state.book.id },
    `Maeve is researching ${topic}. The notes appear here when she's done.`)) $("rs-topic").value = "";
};

// ---------- live updates ----------
function listen() {
  const events = new EventSource(api("/api/events"));
  events.onmessage = async (message) => {
    const event = JSON.parse(message.data);
    if (event.type === "status") {
      (state.overview.status ||= {})[event.book] = event.text;
      if (!event.text) delete state.overview.status[event.book];
      renderEngine();
      if (state.book && event.book === state.book.id) setBusy(event.text);
    } else if (event.type === "book") {
      if (state.book && event.book === state.book.id && !(state.editing !== null && event.chapter === state.chapter)) reloadBook();
      if (document.body.dataset.view === "shelf" || !state.book || event.book !== state.book.id) {
        state.overview.books = (await get("/api/overview")).books; renderShelf();
      }
    } else if (event.type === "error") {
      toast(event.text, true);
    } else if (event.type === "note") {
      toast(event.text);
    } else if (event.type === "exported") {
      toast("The book is ready: see Export.");
      if (state.book && event.book === state.book.id) { state.tab = "export"; document.querySelectorAll("#side-tabs .tab").forEach((x) => x.classList.toggle("active", x.dataset.tab === "export")); reloadBook(); }
    } else if (event.type === "references") {
      await loadOverview();
      if (event.slug) toast("New reference notes saved.");
    }
  };
  events.onerror = () => { events.close(); setTimeout(listen, 3000); };
}

loadOverview().then(listen).catch((error) => toast(error.message, true));
