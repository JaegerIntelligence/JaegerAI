"use strict";
// Maeve Music: library views, the player, and the now-playing visualizer.

const KEY = new URLSearchParams(location.search).get("key") || "";
const $ = (id) => document.getElementById(id);
const esc = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const url = (path) => path + (path.includes("?") ? "&" : "?") + "key=" + encodeURIComponent(KEY);
const time = (s) => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

async function api(path, body) {
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await fetch(url(path), options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok || data.error) throw new Error(data.error || response.statusText);
  return data;
}

const state = {
  lib: { albums: [], tracks: [], playlists: [], favorite_artists: [], settings: {}, private: true },
  byTrack: new Map(), byAlbum: new Map(), route: { name: "home" }, history: [], future: [],
  queue: [], index: -1, shuffle: false, repeat: "off", libChip: "playlists", downloads: {},
};

// ---------- library ----------
async function load() {
  const data = await api("/api/library");
  state.lib = data;
  state.byTrack = new Map(data.tracks.map((t) => [t.id, t]));
  state.byAlbum = new Map(data.albums.map((a) => [a.id, a]));
  const counts = new Map();
  data.tracks.forEach((t) => counts.set(t.album_id, [...(counts.get(t.album_id) || []), t]));
  const plain = (s) => String(s || "").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
  data.albums.forEach((a) => {
    const songs = counts.get(a.id) || [];
    a.single = /\s[-–]\s*single$/i.test(a.title) || /\(single\)$/i.test(a.folder || "") ||
      (songs.length === 1 && plain(songs[0].title) === plain(a.title));
  });
  setStatus(data.status || "");
  $("volume").value = data.settings.volume ?? 0.8;
  audio.volume = Number($("volume").value);
  renderSide();
  render();
  updateNow();
}

function setStatus(text) { $("status").textContent = text || ""; }
function albumArt(album, preferMaeve = true) {
  if (!album) return null;
  const maeve = album.maeve && state.lib.settings.show_maeve_covers !== false;
  return preferMaeve && maeve ? url(album.maeve) : album.art ? url(album.art) : null;
}
function trackArt(track) { return albumArt(state.byAlbum.get(track?.album_id)); }
function artists() {
  const map = new Map();
  for (const t of state.lib.tracks) {
    const name = state.byAlbum.get(t.album_id)?.artist || t.artist;
    if (!map.has(name)) map.set(name, { name, tracks: [], albums: new Set() });
    map.get(name).tracks.push(t); map.get(name).albums.add(t.album_id);
  }
  return [...map.values()].sort((a, b) => a.name.localeCompare(b.name));
}
function themes() {
  const map = new Map();
  const add = (name, album, kind) => {
    if (!name) return;
    const key = name.toLowerCase();
    if (!map.has(key)) map.set(key, { name: key, albums: new Set(), kind });
    map.get(key).albums.add(album);
  };
  for (const a of state.lib.albums) { add(a.genre, a.id, "genre"); a.themes.forEach((t) => add(t, a.id, "theme")); }
  for (const t of state.lib.tracks) add(t.genre, t.album_id, "genre");
  return [...map.values()].sort((a, b) => b.albums.size - a.albums.size || a.name.localeCompare(b.name));
}
const PALETTE = ["#8a2f74", "#5b2fa0", "#b03a6e", "#3a2f8a", "#a04a2f", "#2f7a8a", "#7a2f9a", "#c0447e", "#4a6a2f", "#6a2f4a"];
const colorFor = (text) => PALETTE[[...String(text)].reduce((n, c) => n + c.charCodeAt(0), 0) % PALETTE.length];

// ---------- navigation ----------
function go(name, arg, push = true) {
  if (push) { state.history.push(state.route); state.future = []; }
  state.route = { name, arg };
  document.querySelectorAll(".nav button").forEach((b) => b.classList.toggle("on", b.dataset.go === name));
  render();
  $("view").scrollTop = 0;
}
$("back").onclick = () => { if (state.history.length) { state.future.push(state.route); state.route = state.history.pop(); render(); } };
$("fwd").onclick = () => { if (state.future.length) { state.history.push(state.route); state.route = state.future.pop(); render(); } };
document.querySelectorAll("[data-go]").forEach((b) => b.onclick = () => {
  if (b.parentElement.classList.contains("chips")) { state.libChip = b.dataset.go; renderSide(); }
  go(b.dataset.go);
});
$("quick").addEventListener("input", () => { if (state.route.name !== "search") go("search"); renderSearch($("quick").value); });
$("quick").addEventListener("keydown", (e) => { if (e.key === "Enter") { const hits = searchTracks($("quick").value); if (hits.length) playList(hits.map((t) => t.id), 0); } });

function renderSide() {
  document.querySelectorAll(".chips button").forEach((b) => b.classList.toggle("on", b.dataset.go === state.libChip));
  const list = $("libList");
  const item = (art, name, sub, onclick, round) => {
    const div = document.createElement("div");
    div.className = "li";
    div.innerHTML = `<div class="art ${round ? "round" : ""}">${art ? `<img src="${art}" alt="">` : "♪"}</div><div style="min-width:0"><div class="name">${esc(name)}</div><div class="sub">${esc(sub)}</div></div>`;
    div.onclick = onclick;
    list.append(div);
  };
  list.innerHTML = "";
  const favTracks = state.lib.tracks.filter((t) => t.favorite);
  if (state.libChip === "playlists" || state.libChip === "favorites") {
    item(null, "Favorite songs", `Playlist · ${favTracks.length} songs`, () => go("favorites"));
    state.lib.playlists.forEach((p) => item(p.tracks[0] ? trackArt(state.byTrack.get(p.tracks[0])) : null, p.name, `Playlist · ${p.tracks.length} songs`, () => go("playlist", p.id)));
  } else if (state.libChip === "albums") {
    state.lib.albums.forEach((a) => item(albumArt(a), a.title, `Album · ${a.artist}`, () => go("album", a.id)));
  } else if (state.libChip === "artists") {
    artists().forEach((a) => item(albumArt(state.byAlbum.get([...a.albums][0])), a.name, "Artist", () => go("artist", a.name), true));
  } else if (state.libChip === "themes") {
    themes().forEach((t) => item(null, t.name, `${t.kind === "theme" ? "Theme" : "Genre"} · ${t.albums.size} albums`, () => go("theme", t.name)));
  }
}

function render() {
  const { name, arg } = state.route;
  const view = $("view");
  view.innerHTML = "";
  ({ home: renderHome, albums: renderAlbums, album: renderAlbum, artists: renderArtists, artist: renderArtist,
     themes: renderThemes, theme: renderTheme, playlists: renderPlaylists, playlist: renderPlaylist,
     favorites: renderFavorites, search: () => renderSearch($("quick").value), get: renderGet, settings: renderSettings,
     covers: renderCovers }[name] || renderHome)(arg);
  markPlaying();
}

// ---------- shared pieces ----------
function card(art, title, sub, onopen, onplay, { round = false, badge = "" } = {}) {
  const div = document.createElement("div");
  div.className = "card";
  div.innerHTML = `<div class="art ${round ? "round" : ""}">${art ? `<img src="${art}" alt="" loading="lazy">` : "♪"}${badge ? `<span class="badge">${esc(badge)}</span>` : ""}</div>
    <div class="name">${esc(title)}</div><div class="sub">${esc(sub)}</div><button class="hover-play" title="Play">▶</button>`;
  div.onclick = onopen;
  div.querySelector(".hover-play").onclick = (e) => { e.stopPropagation(); onplay(); };
  return div;
}
function albumCard(a) {
  const badge = a.pending ? "✦ New cover to check" : a.maeve ? "✦ Maeve cover" : a.cover_state === "making" ? "Maeve is drawing…" : a.cover_state === "queued" ? "Cover queued" : "";
  return card(albumArt(a), a.title, `${a.single ? "Single · " : ""}${a.year ? a.year + " · " : ""}${a.artist}`, () => go("album", a.id), () => playAlbum(a.id), { badge });
}
function section(title, nodes, more, row = true) {
  if (!nodes.length) return;
  const h = document.createElement("h2");
  h.innerHTML = `<span>${esc(title)}</span>${more ? "<a>Show all</a>" : ""}`;
  if (more) h.querySelector("a").onclick = more;
  const box = document.createElement("div");
  box.className = row ? "row" : "grid";
  box.append(...nodes);
  $("view").append(h, box);
}
function hero({ kind, title, meta, art, round, tint, extra }) {
  const div = document.createElement("div");
  div.className = "hero";
  div.style.setProperty("--tint", tint || colorFor(title));
  div.innerHTML = `<div class="cover ${round ? "round" : ""}">${art ? `<img src="${art}" alt="">` : kind === "Playlist" ? "♫" : "♪"}</div>
    <div><div class="kind">${esc(kind)}</div><h1>${esc(title)}</h1><div class="meta">${meta}</div>${extra || ""}</div>`;
  $("view").append(div);
  return div;
}
function actions(ids, { fav, onfav, more } = {}) {
  const div = document.createElement("div");
  div.className = "actions";
  div.innerHTML = `<button class="big-play" title="Play">▶</button><button class="icon" title="Shuffle play">⤮</button>${onfav ? `<button class="icon ${fav ? "on" : ""}" title="Favorite">${fav ? "♥" : "♡"}</button>` : ""}${more ? '<button class="icon" title="More">⋯</button>' : ""}`;
  const [play, shuffle, ...rest] = div.querySelectorAll("button");
  play.onclick = () => playList(ids, 0);
  shuffle.onclick = () => { state.shuffle = true; $("shuffle").classList.add("on"); playList(ids, Math.floor(Math.random() * ids.length)); };
  if (onfav) rest.shift().onclick = onfav;
  if (more) rest.shift().onclick = (e) => more(e);
  $("view").append(div);
  return div;
}
function trackTable(tracks, { showAlbum = true, showArt = true, playlist = null } = {}) {
  if (!tracks.length) return;
  const table = document.createElement("table");
  table.className = "tracks";
  table.innerHTML = `<tr><th>#</th><th>Title</th>${showAlbum ? "<th>Album</th>" : ""}<th>Plays</th><th></th><th>⏱</th><th></th></tr>`;
  const ids = tracks.map((t) => t.id);
  tracks.forEach((t, i) => {
    const tr = document.createElement("tr");
    tr.className = "t";
    tr.dataset.track = t.id;
    const art = showArt ? trackArt(t) : null;
    tr.innerHTML = `<td>${i + 1}</td>
      <td><div class="mini">${showArt ? (art ? `<img src="${art}" alt="" loading="lazy">` : '<span class="ph"></span>') : ""}<div style="min-width:0"><div class="tt">${esc(t.title)}</div><div class="ta"><a data-artist>${esc(t.artist)}</a></div></div></div></td>
      ${showAlbum ? `<td><a data-album>${esc(t.album)}</a></td>` : ""}<td>${t.plays || ""}</td>
      <td><button class="hb ${t.favorite ? "on" : ""}" title="Favorite">${t.favorite ? "♥" : "♡"}</button></td><td>${time(t.duration)}</td>
      <td><button class="hb" data-more title="More">⋯</button></td>`;
    tr.ondblclick = () => playList(ids, i);
    tr.querySelector("td:first-child").onclick = () => playList(ids, i);
    tr.querySelector("[data-artist]").onclick = (e) => { e.stopPropagation(); go("artist", state.byAlbum.get(t.album_id)?.artist || t.artist); };
    tr.querySelector("[data-album]")?.addEventListener("click", (e) => { e.stopPropagation(); go("album", t.album_id); });
    tr.querySelector(".hb").onclick = (e) => { e.stopPropagation(); favorite("track", t.id, !t.favorite); };
    tr.querySelector("[data-more]").onclick = (e) => { e.stopPropagation(); trackMenu(e, t, playlist); };
    tr.oncontextmenu = (e) => { e.preventDefault(); trackMenu(e, t, playlist); };
    table.append(tr);
  });
  $("view").append(table);
}
function empty(title, text) {
  const div = document.createElement("div");
  div.className = "empty";
  div.innerHTML = `<b>${esc(title)}</b>${text}`;
  $("view").append(div);
  return div;
}
function sortTracks(list) { return [...list].sort((a, b) => (a.disc || 1) - (b.disc || 1) || (a.track || 999) - (b.track || 999) || a.title.localeCompare(b.title)); }

// ---------- views ----------
function renderHome() {
  const hour = new Date().getHours();
  const hello = hour < 5 ? "Up late" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const g = document.createElement("div");
  g.className = "greet";
  g.textContent = `${hello}, the user`;
  $("view").append(g);
  if (!state.lib.tracks.length) {
    const box = empty("Your library is empty for now",
      `<p>Maeve looks for music in ${esc((state.lib.settings.folders || []).join(", "))}.<br>Drop music files on this window, add a folder in Settings, or get free music from the Internet Archive.</p>`);
    const b = document.createElement("button"); b.className = "pill"; b.textContent = "Get free music"; b.onclick = () => go("get");
    box.append(b);
    return;
  }
  const tiles = document.createElement("div");
  tiles.className = "tiles";
  const tile = (art, title, onclick) => {
    const div = document.createElement("div");
    div.className = "tile";
    div.innerHTML = `<div class="art">${art ? `<img src="${art}" alt="">` : "♥"}</div><span>${esc(title)}</span>`;
    div.onclick = onclick;
    tiles.append(div);
  };
  tile(null, "Favorite songs", () => go("favorites"));
  state.lib.playlists.slice(0, 3).forEach((p) => tile(p.tracks[0] ? trackArt(state.byTrack.get(p.tracks[0])) : null, p.name, () => go("playlist", p.id)));
  const recent = [...state.lib.albums].sort((a, b) => b.added - a.added);
  recent.slice(0, 8 - tiles.children.length).forEach((a) => tile(albumArt(a), a.title, () => go("album", a.id)));
  $("view").append(tiles);
  const waiting = state.lib.albums.filter((a) => a.pending);
  if (waiting.length) section("Maeve's new covers to check", waiting.map(albumCard));
  section("Recently added", recent.slice(0, 14).map(albumCard), () => go("albums"));
  const maeve = state.lib.albums.filter((a) => a.maeve);
  section("Maeve's covers", maeve.slice(0, 14).map(albumCard));
  const played = [...state.lib.tracks].filter((t) => t.plays).sort((a, b) => b.plays - a.plays).slice(0, 10);
  if (played.length) { const h = document.createElement("h2"); h.textContent = "Your most played"; $("view").append(h); trackTable(played); }
  section("Artists", artists().slice(0, 14).map((a) => card(albumArt(state.byAlbum.get([...a.albums][0])), a.name, "Artist", () => go("artist", a.name), () => playList(a.tracks.map((t) => t.id), 0), { round: true })), () => go("artists"));
  section("Themes", themes().slice(0, 12).map(themeCard), () => go("themes"));
}
function themeCard(t) {
  const div = document.createElement("div");
  div.className = "theme-card";
  div.style.background = `linear-gradient(135deg, ${colorFor(t.name)}, #1b0c1e)`;
  div.innerHTML = `${esc(t.name)}<small>${t.albums.size} album${t.albums.size === 1 ? "" : "s"}</small>`;
  div.onclick = () => go("theme", t.name);
  return div;
}
function renderAlbums() {
  hero({ kind: "Your library", title: "Albums", meta: `${state.lib.albums.length} albums`, tint: "#5b2fa0" });
  section("", state.lib.albums.map(albumCard), null, false);
  if (!state.lib.albums.length) empty("No albums yet", "Add music in Settings, or get some free music.");
}
function renderAlbum(id) {
  const a = state.byAlbum.get(id);
  if (!a) return renderHome();
  const tracks = sortTracks(state.lib.tracks.filter((t) => t.album_id === id));
  const total = tracks.reduce((n, t) => n + (t.duration || 0), 0);
  let showMaeve = Boolean(a.maeve);
  const coverNote = a.pending ? "" : a.cover_state === "making" ? "Maeve is redrawing this cover with her in it…" :
    a.cover_state === "queued" ? "Maeve will redraw this cover when she's free." : a.cover_state === "none" || a.cover_state === "failed" ? (a.cover_note || "") : "";
  const h = hero({
    kind: a.single ? "Single" : "Album", title: a.title, art: albumArt(a, showMaeve), tint: colorFor(a.title),
    meta: `<b>${esc(a.artist)}</b>${a.year ? " · " + esc(a.year) : ""} · ${tracks.length} songs, ${Math.round(total / 60)} min`,
    extra: `<div class="themes-edit" id="themeEdit"></div>${coverNote ? `<div class="note">${esc(coverNote)}</div>` : ""}`,
  });
  if (a.art) {  // every album: Maeve redraws its cover, in a style picked here
    const redraw = document.createElement("button");
    redraw.className = "swap redraw"; redraw.textContent = "✦ Redraw";
    redraw.title = "Maeve redraws this cover with her in it, in a style you pick";
    redraw.onclick = () => redrawDialog(a);
    h.querySelector(".cover").append(redraw);
  }
  if (a.maeve && a.art) {
    const swap = document.createElement("button");
    swap.className = "swap"; swap.textContent = "Show original";
    swap.onclick = () => { showMaeve = !showMaeve; h.querySelector(".cover img").src = albumArt(a, showMaeve); swap.textContent = showMaeve ? "Show original" : "Show Maeve's cover"; };
    h.querySelector(".cover").append(swap);
  }
  h.querySelector("b").style.cursor = "pointer";
  h.querySelector("b").onclick = () => go("artist", a.artist);
  themeEditor(a);
  if (a.pending) coverReview(a);
  actions(tracks.map((t) => t.id), {
    fav: a.favorite, onfav: () => favorite("album", a.id, !a.favorite),
    more: (e) => menu(e, [
      ["Add to queue", () => addQueue(tracks.map((t) => t.id))],
      ...playlistItems(tracks.map((t) => t.id)),
      null,
      ...([ 
        ...(a.pending ? [["Use Maeve's new cover", () => cover(a.id, "approve")], ["Try again", () => cover(a.id, "make")]] : []),
        [a.maeve ? "Redraw Maeve's cover…" : "Make a Maeve cover…", () => redrawDialog(a)],
        ...(a.maeve ? [["Use the original cover", () => cover(a.id, "clear")]] : []),
      ]),
      ["Open folder", () => api("/api/folder", { album: a.id })],
    ]),
  });
  trackTable(tracks, { showAlbum: false, showArt: false });
}
// A cover Maeve made waits here until the user picks: use it, have her try again, or keep what shows now.
function coverReview(a) {
  const box = document.createElement("div");
  box.className = "review";
  const now = albumArt(a);
  box.innerHTML = `<div class="review-head"><b>Maeve made a new cover</b><span>It shows only once you say so.</span></div>
    <div class="review-pics">
      <figure><img alt="" src="${url(a.pending)}"><figcaption>Maeve's new cover</figcaption></figure>
      ${now ? `<figure><img alt="" src="${now}"><figcaption>${a.maeve ? "Her cover now" : "The original"}</figcaption></figure>` : ""}
    </div>
    <div class="review-buttons"><button class="pill" data-a="approve">Use it</button>
      <button class="ghost" data-a="make">Try again</button>
      <button class="ghost" data-a="keep">${a.maeve ? "Keep her cover now" : "Keep the original"}</button></div>`;
  box.querySelectorAll("img").forEach((img) => img.onclick = () => lightbox(img.src, img.nextElementSibling.textContent));
  box.querySelectorAll("button").forEach((b) => b.onclick = () => cover(a.id, b.dataset.a));
  $("view").append(box);
}

function themeEditor(a) {
  const box = $("themeEdit");
  const draw = () => {
    box.innerHTML = "";
    if (a.genre) { const g = document.createElement("span"); g.className = "chip"; g.textContent = a.genre; g.onclick = () => go("theme", a.genre.toLowerCase()); box.append(g); }
    a.themes.forEach((t) => {
      const chip = document.createElement("button");
      chip.className = "chip"; chip.textContent = t + "  ✕"; chip.title = "Remove this theme";
      chip.onclick = () => saveThemes(a, a.themes.filter((x) => x !== t)).then(draw);
      box.append(chip);
    });
    const input = document.createElement("input");
    input.placeholder = "+ add a theme";
    input.onkeydown = (e) => { if (e.key === "Enter" && input.value.trim()) saveThemes(a, [...a.themes, input.value.trim()]).then(draw); };
    box.append(input);
  };
  draw();
}
async function saveThemes(a, list) {
  await api("/api/themes", { album: a.id, themes: list });
  a.themes = [...new Set(list.map((t) => t.toLowerCase()))].sort();
  renderSide();
}
function renderArtists() {
  hero({ kind: "Your library", title: "Artists", meta: `${artists().length} artists`, tint: "#8a2f74" });
  section("", artists().map((a) => card(albumArt(state.byAlbum.get([...a.albums][0])), a.name, "Artist", () => go("artist", a.name), () => playList(a.tracks.map((t) => t.id), 0), { round: true })), null, false);
}
function renderArtist(name) {
  const a = artists().find((x) => x.name === name);
  if (!a) return renderArtists();
  const fav = state.lib.favorite_artists.includes(name);
  hero({ kind: "Artist", title: name, art: albumArt(state.byAlbum.get([...a.albums][0])), round: true, meta: `${a.tracks.length} songs · ${a.albums.size} albums` });
  const ids = a.tracks.map((t) => t.id);
  actions(ids, { fav, onfav: () => favorite("artist", name, !fav) });
  const h = document.createElement("h2"); h.textContent = "Popular"; $("view").append(h);
  trackTable([...a.tracks].sort((x, y) => (y.plays || 0) - (x.plays || 0)).slice(0, 10));
  const own = [...a.albums].map((id) => state.byAlbum.get(id)).filter(Boolean);
  section("Albums", own.filter((x) => !x.single).map(albumCard), null, false);
  section("Singles", own.filter((x) => x.single).map(albumCard), null, false);
}
function renderThemes() {
  hero({ kind: "Your library", title: "Themes", meta: "Genres from your music, plus the themes you and Maeve give albums", tint: "#b03a6e" });
  const list = themes();
  section("", list.map(themeCard), null, false);
  if (!list.length) empty("No themes yet", "Open an album and add a theme such as “late night”, “gym” or “boss fight”.");
}
function renderTheme(name) {
  const t = themes().find((x) => x.name === name);
  if (!t) return renderThemes();
  const albums = [...t.albums].map((id) => state.byAlbum.get(id)).filter(Boolean);
  const tracks = state.lib.tracks.filter((x) => t.albums.has(x.album_id) && (t.kind === "theme" || !x.genre || x.genre.toLowerCase() === name));
  hero({ kind: t.kind === "theme" ? "Theme" : "Genre", title: name, meta: `${albums.length} albums · ${tracks.length} songs`, tint: colorFor(name) });
  actions(tracks.map((x) => x.id));
  section("Albums", albums.map(albumCard));
  const h = document.createElement("h2"); h.textContent = "Songs"; $("view").append(h);
  trackTable(tracks);
}
function renderPlaylists() {
  hero({ kind: "Your library", title: "Playlists", meta: `${state.lib.playlists.length} playlists`, tint: "#3a2f8a" });
  const favs = state.lib.tracks.filter((t) => t.favorite);
  const nodes = [card(null, "Favorite songs", `${favs.length} songs`, () => go("favorites"), () => playList(favs.map((t) => t.id), 0)),
    ...state.lib.playlists.map((p) => card(p.tracks[0] ? trackArt(state.byTrack.get(p.tracks[0])) : null, p.name, `${p.tracks.length} songs`, () => go("playlist", p.id), () => playList(p.tracks, 0)))];
  section("", nodes, null, false);
}
function renderPlaylist(id) {
  const p = state.lib.playlists.find((x) => x.id === id);
  if (!p) return renderPlaylists();
  const tracks = p.tracks.map((t) => state.byTrack.get(t)).filter(Boolean);
  hero({ kind: "Playlist", title: p.name, art: tracks[0] ? trackArt(tracks[0]) : null, meta: `${tracks.length} songs` });
  actions(p.tracks, {
    more: (e) => menu(e, [
      ["Rename", async () => { const name = prompt("Playlist name", p.name); if (name) { await api("/api/playlist", { action: "rename", id, name }); load(); } }],
      ["Delete playlist (songs stay)", async () => { if (confirm(`Delete the playlist “${p.name}”? The songs stay in your library.`)) { await api("/api/playlist", { action: "delete", id }); go("playlists"); load(); } }],
    ]),
  });
  if (!tracks.length) empty("This playlist is empty", "Use ⋯ on any song to add it here.");
  trackTable(tracks, { playlist: id });
}
function renderFavorites() {
  const tracks = state.lib.tracks.filter((t) => t.favorite);
  hero({ kind: "Playlist", title: "Favorite songs", meta: `${tracks.length} songs`, tint: "#ff6fd8" });
  actions(tracks.map((t) => t.id));
  if (!tracks.length) empty("No favorites yet", "Tap ♡ on a song to keep it here.");
  trackTable(tracks);
  section("Favorite albums", state.lib.albums.filter((a) => a.favorite).map(albumCard));
  const favArtists = artists().filter((a) => state.lib.favorite_artists.includes(a.name));
  section("Favorite artists", favArtists.map((a) => card(albumArt(state.byAlbum.get([...a.albums][0])), a.name, "Artist", () => go("artist", a.name), () => playList(a.tracks.map((t) => t.id), 0), { round: true })));
}
function searchTracks(query) {
  const words = String(query || "").toLowerCase().split(/\W+/).filter(Boolean);
  if (!words.length) return [];
  return state.lib.tracks.filter((t) => {
    const a = state.byAlbum.get(t.album_id);
    const text = `${t.title} ${t.artist} ${t.album} ${t.genre} ${(a?.themes || []).join(" ")}`.toLowerCase();
    return words.every((w) => text.includes(w));
  });
}
function renderSearch(query) {
  if (state.route.name !== "search") return;
  const view = $("view");
  view.innerHTML = "";
  const q = String(query || "").trim();
  if (!q) {
    const h = document.createElement("h2"); h.textContent = "Browse all"; view.append(h);
    section("", themes().map(themeCard), null, false);
    if (!themes().length) empty("Type to search", "Songs, artists, albums and themes.");
    return;
  }
  const tracks = searchTracks(q);
  const lower = q.toLowerCase();
  const albums = state.lib.albums.filter((a) => `${a.title} ${a.artist} ${a.themes.join(" ")}`.toLowerCase().includes(lower));
  const arts = artists().filter((a) => a.name.toLowerCase().includes(lower));
  if (tracks.length) { const h = document.createElement("h2"); h.textContent = "Songs"; view.append(h); trackTable(tracks.slice(0, 20)); }
  section("Artists", arts.map((a) => card(albumArt(state.byAlbum.get([...a.albums][0])), a.name, "Artist", () => go("artist", a.name), () => playList(a.tracks.map((t) => t.id), 0), { round: true })));
  section("Albums", albums.map(albumCard));
  if (!tracks.length && !albums.length && !arts.length) {
    const box = empty(`Nothing for “${q}” in your library`, "<p>Look for it as free music on the Internet Archive?</p>");
    const b = document.createElement("button"); b.className = "pill"; b.textContent = "Search free music";
    b.onclick = () => { go("get"); $("getQ").value = q; archiveSearch(); };
    box.append(b);
  }
  markPlaying();
}
async function renderCovers() {
  hero({ kind: "Maeve", title: "Maeve's covers", tint: "#ff6fd8",
    meta: "Your Maeve album covers. When an album in your library has the same name, it uses her cover. Drop more covers on this window to add them." });
  const data = await api("/api/cover-archive");
  if (state.route.name !== "covers") return;
  const open = document.createElement("button");
  open.className = "ghost"; open.textContent = "Open the cover archive folder";
  open.onclick = () => api("/api/archive-folder", {});
  $("view").append(open);
  const nodes = data.covers.map((c) => card(url(c.url), c.title, c.album ? "In your library" : "No album with this name yet",
    () => c.album ? go("album", c.album.id) : lightbox(url(c.url), c.title), () => {
      if (c.album) playAlbum(c.album.id); else lightbox(url(c.url), c.title);
    }, { badge: c.album ? "♪ matched" : "" }));
  section("", nodes, null, false);
  if (!nodes.length) empty("No covers yet", "Drop Maeve album covers here, named like “Maeve - Album Title.png”.");
}
function lightbox(src, caption) {
  $("lightImg").src = src; $("lightCap").textContent = caption || ""; $("lightbox").classList.remove("hidden");
}
$("lightbox").onclick = () => $("lightbox").classList.add("hidden");

function renderGet() {
  hero({ kind: "Get music", title: "Free music", tint: "#2f7a8a",
    meta: "Search the Internet Archive for music its artists share freely: Creative Commons, public domain, netlabels and the Live Music Archive. Albums download into Music\\Maeve Downloads." });
  const box = document.createElement("div");
  box.innerHTML = `<input id="getQ" class="search-big" placeholder="Artist, album, genre (lo-fi, jazz, synthwave, Grateful Dead…)"><div id="getResults" style="margin-top:14px"></div>`;
  $("view").append(box);
  $("getQ").onkeydown = (e) => { if (e.key === "Enter") archiveSearch(); };
  $("getQ").focus();
}
async function archiveSearch() {
  const q = $("getQ").value.trim();
  const out = $("getResults");
  if (!q) return;
  out.innerHTML = '<div class="note">Searching the Internet Archive…</div>';
  try {
    const { results } = await api("/api/archive?q=" + encodeURIComponent(q));
    out.innerHTML = results.length ? "" : '<div class="note">No free music found for that.</div>';
    for (const r of results) {
      const row = document.createElement("div");
      row.className = "get-row";
      const st = state.downloads[r.id];
      row.innerHTML = `<img src="${esc(r.art)}" alt="" loading="lazy"><div style="min-width:0"><div class="tt" style="font-weight:700">${esc(r.title)}</div>
        <div class="note">${esc(r.artist)}${r.year ? " · " + esc(r.year) : ""} · ${Number(r.downloads).toLocaleString()} downloads</div>
        <div class="lic">${esc(r.license)}${r.license_url ? ` · <a href="${esc(r.license_url)}" target="_blank" style="color:inherit">licence</a>` : ""} · <a href="https://archive.org/details/${encodeURIComponent(r.id)}" target="_blank" style="color:inherit">page</a></div></div>
        <button class="pill" data-id="${esc(r.id)}">${st === "done" ? "In your library" : st === "working" ? "Downloading…" : "Download"}</button>`;
      const b = row.querySelector("button");
      b.disabled = Boolean(st);
      b.onclick = async () => { b.disabled = true; b.textContent = "Queued…"; state.downloads[r.id] = "working"; try { await api("/api/download", { id: r.id }); } catch (e) { b.textContent = e.message; } };
      out.append(row);
    }
  } catch (error) { out.innerHTML = `<div class="note">${esc(error.message)}</div>`; }
}
function renderSettings() {
  const s = state.lib.settings;
  hero({ kind: "Maeve Music", title: "Settings", meta: "", tint: "#3b1850" });
  const box = document.createElement("div");
  box.className = "settings";
  box.innerHTML = `<label>Music folders (one per line)</label><textarea id="sFolders">${esc((s.folders || []).join("\n"))}</textarea>
    <div><button class="ghost" id="sScan">Look for new music now</button> <button class="ghost" id="sOpen">Open Music folder</button></div>
    <label>When a new album has a person on its cover</label>
    <select id="sCovers"><option value="auto">Maeve redraws the cover with her in it</option><option value="off">Leave covers as they are</option></select>
    <div class="note">Covers are made on this PC with her picture models, one at a time, when she isn't busy. They show in place of the originals in both profiles.</div>
    <label>When Maeve makes a cover</label>
    <select id="sReview"><option value="true">It waits for my OK (use it, try again, or keep the original)</option><option value="false">Use it straight away</option></select>
    <label>Show Maeve's covers in place of the originals</label>
    <select id="sShow"><option value="true">Yes</option><option value="false">No, show the originals</option></select>
    <label>Now playing shows</label>
    <select id="sView"><option value="visualizer">Maeve's visualizer</option><option value="cover">The album cover</option><option value="both">Both: the visualizer with the album cover in the middle</option></select>
    <select id="sVisual" style="margin-left:8px"><option value="aura">Aura</option><option value="bloom">Bloom</option><option value="waves">Neon waves</option></select>
    <label>In Both, the album cover</label>
    <select id="sSpin"><option value="true">Spins like a record while music plays</option><option value="false">Stays still</option></select>
    <label>Lyrics</label>
    <select id="sLyrics"><option value="true">Look them up online too (LRCLIB, free) and save them for offline</option><option value="false">Only use .lrc files and lyrics inside my songs</option></select>
    <div class="note">Maeve checks for a .lrc file next to the song first, then lyrics stored in the song file, then LRCLIB.</div>
    <div style="margin-top:22px"><button class="pill" id="sSave">Save</button></div>`;
  $("view").append(box);
  $("sCovers").value = s.covers || "auto";
  $("sShow").value = String(s.show_maeve_covers !== false);
  $("sReview").value = String(s.cover_review !== false);
  $("sView").value = s.view || "visualizer";
  $("sVisual").value = s.visual || "aura";
  $("sSpin").value = String(s.spin_cover !== false);
  $("sLyrics").value = String(s.lyrics_online !== false);
  $("sScan").onclick = () => api("/api/scan", {});
  $("sOpen").onclick = () => api("/api/folder", {});
  $("sSave").onclick = async () => {
    await api("/api/settings", { folders: $("sFolders").value.split("\n").map((x) => x.trim()).filter(Boolean), covers: $("sCovers").value,
      show_maeve_covers: $("sShow").value === "true", cover_review: $("sReview").value === "true", view: $("sView").value, visual: $("sVisual").value,
      spin_cover: $("sSpin").value === "true", lyrics_online: $("sLyrics").value === "true" });
    await load();
    setStatus("Saved.");
  };
}

// ---------- menus and actions ----------
function menu(event, items) {
  const box = $("menu");
  box.innerHTML = "";
  for (const item of items) {
    if (item === null) { box.append(document.createElement("hr")); continue; }
    if (typeof item === "string") { const l = document.createElement("div"); l.className = "label"; l.textContent = item; box.append(l); continue; }
    const b = document.createElement("button");
    b.textContent = item[0];
    b.onclick = () => { box.classList.add("hidden"); item[1](); };
    box.append(b);
  }
  box.classList.remove("hidden");
  const x = Math.min(event.clientX, innerWidth - box.offsetWidth - 8), y = Math.min(event.clientY, innerHeight - box.offsetHeight - 8);
  box.style.left = x + "px"; box.style.top = y + "px";
}
document.addEventListener("click", (e) => { if (!$("menu").contains(e.target) && !e.target.closest("[data-more], .icon")) $("menu").classList.add("hidden"); });
function playlistItems(ids) {
  return ["Add to playlist",
    ["＋ New playlist…", async () => { const name = prompt("New playlist name"); if (name) { await api("/api/playlist", { action: "create", name, tracks: ids }); load(); } }],
    ...state.lib.playlists.map((p) => ["   " + p.name, async () => { await api("/api/playlist", { action: "add", id: p.id, tracks: ids }); load(); setStatus(`Added to ${p.name}.`); }])];
}
function trackMenu(e, t, playlist) {
  menu(e, [
    ["Play next", () => { state.queue.splice(state.index + 1, 0, t.id); renderQueue(); }],
    ["Add to queue", () => addQueue([t.id])],
    [t.favorite ? "Remove from favorites" : "Add to favorites", () => favorite("track", t.id, !t.favorite)],
    null, ...playlistItems([t.id]),
    ...(playlist ? [null, ["Remove from this playlist", async () => { await api("/api/playlist", { action: "remove", id: playlist, track: t.id }); load(); }]] : []),
    null, ["Go to album", () => go("album", t.album_id)], ["Go to artist", () => go("artist", state.byAlbum.get(t.album_id)?.artist || t.artist)],
  ]);
}
async function favorite(kind, ref, on) {
  await api("/api/favorite", { kind, ref, on });
  if (kind === "track") { const t = state.byTrack.get(ref); if (t) t.favorite = on; }
  if (kind === "album") { const a = state.byAlbum.get(ref); if (a) a.favorite = on; }
  if (kind === "artist") state.lib.favorite_artists = on ? [...state.lib.favorite_artists, ref] : state.lib.favorite_artists.filter((x) => x !== ref);
  const scroll = $("view").scrollTop;
  render(); renderSide(); updateNow();
  $("view").scrollTop = scroll;
}
// Redraw: Maeve (always Maeve) redraws the cover in one of the user's saved styles, keeping the original title
// or redrawing it herself. The new cover waits for review like any other.
async function redrawDialog(a) {
  let data = { styles: [], style: "", lettering: "original" };
  try { data = await api("/api/cover-styles"); } catch (e) { setStatus(e.message); }
  const box = document.createElement("div");
  box.className = "redraw-dialog";
  const options = [`<option value="">The cover's own look</option>`,
    ...data.styles.map((s) => `<option value="${esc(s.name)}"${s.name === data.style ? " selected" : ""}>${esc(s.name)}</option>`)].join("");
  box.innerHTML = `<div class="redraw-card">
      <b>Redraw ${esc(a.title)}</b>
      <span>Maeve redraws the whole cover with her in the person's place, keeping only its layout.</span>
      <label>Style<select id="rdStyle">${options}</select></label>
      <label>Title<select id="rdLetters">
        <option value="original"${data.lettering !== "maeve" ? " selected" : ""}>Keep the original title</option>
        <option value="maeve"${data.lettering === "maeve" ? " selected" : ""}>Maeve redraws the title too</option></select></label>
      <div class="review-buttons"><button class="pill" data-go>Redraw</button><button class="ghost" data-x>Cancel</button></div>
    </div>`;
  const close = () => box.remove();
  box.onclick = (e) => { if (e.target === box) close(); };
  box.querySelector("[data-x]").onclick = close;
  box.querySelector("[data-go]").onclick = async () => {
    const style = box.querySelector("#rdStyle").value, lettering = box.querySelector("#rdLetters").value;
    close();
    try {
      await api("/api/cover", { album: a.id, action: "make", style, lettering });
      setStatus(`Maeve will redraw ${a.title}${style ? " in " + style : ""} when she's free.`);
      await load(); if (state.route.name === "album") render();
    } catch (e) { setStatus(e.message); }
  };
  document.body.append(box);
}
async function cover(album, action) {
  const said = { clear: "Showing the original cover.", approve: "Maeve's new cover is in.", keep: "Kept the cover you had." };
  try { await api("/api/cover", { album, action }); setStatus(said[action] || "Maeve will try again when she's free."); await load(); if (state.route.name === "album") render(); }
  catch (e) { setStatus(e.message); }
}

// ---------- the player ----------
const audio = $("audio");
let actx = null, analyser = null, freq = null, wave = null;
function ensureAudioGraph() {
  if (actx) { if (actx.state === "suspended") actx.resume(); return; }
  actx = new AudioContext();
  const source = actx.createMediaElementSource(audio);
  analyser = actx.createAnalyser();
  analyser.fftSize = 2048;
  analyser.smoothingTimeConstant = 0.78;
  source.connect(analyser); analyser.connect(actx.destination);
  freq = new Uint8Array(analyser.frequencyBinCount);
  wave = new Uint8Array(analyser.fftSize);
}
function current() { return state.byTrack.get(state.queue[state.index]); }
function playList(ids, start = 0) {
  ids = ids.filter((id) => state.byTrack.has(id));
  if (!ids.length) return;
  if (state.shuffle) {
    const first = ids[start];
    const rest = ids.filter((_, i) => i !== start).sort(() => Math.random() - 0.5);
    ids = [first, ...rest]; start = 0;
  }
  state.queue = ids; state.index = start;
  startTrack();
}
function playAlbum(id) { playList(sortTracks(state.lib.tracks.filter((t) => t.album_id === id)).map((t) => t.id), 0); }
function addQueue(ids) { if (state.index < 0) return playList(ids, 0); state.queue.push(...ids); renderQueue(); setStatus(`Added ${ids.length} to the queue.`); }
let counted = false;
function startTrack() {
  const t = current();
  if (!t) return;
  ensureAudioGraph();
  audio.src = url(`/track/${t.id}`);
  audio.play().catch(() => {});
  counted = false;
  updateNow(); markPlaying(); renderQueue(); loadLyrics();
}
function next(auto = false) {
  if (state.repeat === "one" && auto) { audio.currentTime = 0; audio.play(); return; }
  if (state.index + 1 < state.queue.length) { state.index += 1; startTrack(); }
  else if (state.repeat === "all" && state.queue.length) { state.index = 0; startTrack(); }
  else if (auto) { audio.pause(); updateNow(); }
}
function prev() {
  if (audio.currentTime > 3 || state.index <= 0) { audio.currentTime = 0; return; }
  state.index -= 1; startTrack();
}
function toggle() {
  if (!current()) { const ids = state.lib.tracks.map((t) => t.id); if (ids.length) playList(ids, 0); return; }
  ensureAudioGraph();
  audio.paused ? audio.play() : audio.pause();
}
$("play").onclick = toggle;
$("next").onclick = () => next();
$("prev").onclick = prev;
$("shuffle").onclick = () => { state.shuffle = !state.shuffle; $("shuffle").classList.toggle("on", state.shuffle); };
$("repeat").onclick = () => {
  state.repeat = { off: "all", all: "one", one: "off" }[state.repeat];
  $("repeat").classList.toggle("on", state.repeat !== "off");
  $("repeat").textContent = state.repeat === "one" ? "↻¹" : "↻";
};
$("volume").oninput = () => { audio.volume = Number($("volume").value); };
$("volume").onchange = () => api("/api/settings", { volume: Number($("volume").value) });
$("seek").oninput = () => { if (audio.duration) audio.currentTime = (Number($("seek").value) / 1000) * audio.duration; };
audio.addEventListener("ended", () => next(true));
audio.addEventListener("seeked", () => { reportState(); syncLyrics(true); });
let lastReport = 0;
audio.addEventListener("play", () => { updateNow(); reportState(); });
audio.addEventListener("pause", () => { updateNow(); reportState(); });
audio.addEventListener("timeupdate", () => {
  $("pos").textContent = time(audio.currentTime);
  $("dur").textContent = time(audio.duration);
  if (document.activeElement !== $("seek") && audio.duration) $("seek").value = Math.round((audio.currentTime / audio.duration) * 1000);
  if (!audio.paused && performance.now() - lastReport > 5000) reportState();
  syncLyrics();
  const t = current();
  if (t && !counted && audio.currentTime > Math.min(30, (audio.duration || 60) / 2)) {
    counted = true; t.plays = (t.plays || 0) + 1; api("/api/played", { track: t.id }).catch(() => {});
  }
});
audio.addEventListener("error", () => { if (current()) { setStatus(`Couldn't play ${current().title}.`); setTimeout(() => next(true), 800); } });
function reportState() {
  lastReport = performance.now();
  const t = current();
  api("/api/state", { track: t?.id, title: t?.title, artist: t?.artist, album: t?.album, playing: !audio.paused, position: audio.currentTime }).catch(() => {});
}
function updateNow() {
  const t = current();
  $("play").textContent = audio.paused ? "▶" : "⏸";
  $("miniTitle").textContent = t ? t.title : "Nothing playing";
  $("miniArtist").textContent = t ? t.artist : "";
  const art = t ? trackArt(t) : "";
  $("miniArt").src = art || "";
  $("miniHeart").textContent = t?.favorite ? "♥" : "♡";
  $("miniHeart").classList.toggle("on", Boolean(t?.favorite));
  $("nfTitle").textContent = t ? t.title : "";
  $("nfArtist").textContent = t ? `${t.artist} · ${t.album}` : "";
  document.title = t ? `${t.title} · ${t.artist}` : "Maeve Music";
  updateBigCover();
  if (t && "mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({ title: t.title, artist: t.artist, album: t.album, artwork: art ? [{ src: art }] : [] });
  }
}
if ("mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("nexttrack", () => next());
  navigator.mediaSession.setActionHandler("previoustrack", prev);
  navigator.mediaSession.setActionHandler("play", toggle);
  navigator.mediaSession.setActionHandler("pause", toggle);
}
$("miniHeart").onclick = () => { const t = current(); if (t) favorite("track", t.id, !t.favorite); };
$("miniTitle").onclick = () => { const t = current(); if (t) go("album", t.album_id); };
function markPlaying() {
  const id = current()?.id;
  document.querySelectorAll("tr.t").forEach((tr) => tr.classList.toggle("playing", Number(tr.dataset.track) === id));
}
function renderQueue() {
  const list = $("queueList");
  list.innerHTML = "";
  state.queue.forEach((id, i) => {
    const t = state.byTrack.get(id);
    if (!t || i < state.index) return;
    const div = document.createElement("div");
    div.className = "li" + (i === state.index ? " on" : "");
    const art = trackArt(t);
    div.innerHTML = `<div class="art">${art ? `<img src="${art}" alt="">` : "♪"}</div><div style="min-width:0"><div class="name" style="${i === state.index ? "color:var(--pink)" : ""}">${esc(t.title)}</div><div class="sub">${esc(t.artist)}</div></div>`;
    div.ondblclick = () => { state.index = i; startTrack(); };
    list.append(div);
  });
}
$("queueBtn").onclick = () => { $("queuePanel").classList.toggle("hidden"); renderQueue(); };
$("closeQueue").onclick = () => $("queuePanel").classList.add("hidden");
document.addEventListener("keydown", (e) => {
  if (e.target.matches("input, textarea, select")) return;
  if (e.code === "Space") { e.preventDefault(); toggle(); }
  if (e.key === "Escape") $("nowFull").classList.add("hidden");
});

// ---------- now playing: Maeve's visualizer or the album cover ----------
let portrait = new Image();
portrait.src = url("/api/portrait");
let nowView = "visualizer", coverChoice = "maeve";
function openNow() {
  nowView = state.lib.settings.view || "visualizer";
  $("visualPick").value = state.lib.settings.visual || "aura";
  $("nowFull").classList.remove("hidden");
  applyNowView();
  showLyrics(state.lib.settings.lyrics_shown !== false);
}
function applyNowView() {
  document.querySelectorAll("#viewSeg button").forEach((b) => b.classList.toggle("on", b.dataset.view === nowView));
  const animated = nowView === "visualizer" || nowView === "both";
  $("viz").classList.toggle("hidden", !animated);
  $("visualPick").classList.toggle("hidden", !animated);
  $("coverStage").classList.toggle("hidden", nowView !== "cover");
  const a = state.byAlbum.get(current()?.album_id);
  $("coverSeg").classList.toggle("hidden", nowView !== "cover" || !(a?.maeve && a?.art));
  document.querySelectorAll("#coverSeg button").forEach((b) => b.classList.toggle("on", b.dataset.cover === coverChoice));
  updateBigCover();
}
let shownAlbum = null, swap = null;
function updateBigCover() {
  const a = state.byAlbum.get(current()?.album_id);
  const art = a ? albumArt(a, coverChoice === "maeve") : "";
  const albumId = current()?.album_id ?? null;
  // A new album swaps the record on the player; songs from the same album keep it.
  if (shownAlbum !== null && albumId !== shownAlbum && albumImage.complete && albumImage.naturalWidth) {
    const old = new Image(); old.src = albumImage.src;
    swap = { img: old, angle: spinning() ? recordAngle : undefined, t0: performance.now() };
  }
  shownAlbum = albumId;
  $("bigCover").src = art || url("/api/portrait");
  $("coverStage").style.setProperty("--blur", `url("${art || url("/api/portrait")}")`);
  albumImage.src = art || "";
}
$("openNow").onclick = openNow;
$("miniArt").onclick = openNow;
$("closeNow").onclick = () => { $("nowFull").classList.add("hidden"); $("lyricsQuick").classList.remove("on"); };
document.querySelectorAll("#viewSeg button").forEach((b) => b.onclick = () => { nowView = b.dataset.view; applyNowView(); api("/api/settings", { view: nowView }); state.lib.settings.view = nowView; });
document.querySelectorAll("#coverSeg button").forEach((b) => b.onclick = () => { coverChoice = b.dataset.cover; applyNowView(); });
$("visualPick").onchange = () => { state.lib.settings.visual = $("visualPick").value; api("/api/settings", { visual: $("visualPick").value }); };

const albumImage = new Image();
const canvas = $("viz"), ctx = canvas.getContext("2d");
const sparks = Array.from({ length: 90 }, () => ({ x: Math.random(), y: Math.random(), v: 0.2 + Math.random(), s: 0.5 + Math.random() * 1.6, a: Math.random() * 6.28 }));
let spin = 0, beat = 0, lastBass = 0, recordAngle = 0, lastFrame = 0;
function bands() {
  if (!analyser) return { bass: 0, mid: 0, high: 0, level: 0 };
  analyser.getByteFrequencyData(freq);
  analyser.getByteTimeDomainData(wave);
  const avg = (a, b) => { let s = 0; for (let i = a; i < b; i++) s += freq[i]; return s / (b - a) / 255; };
  const bass = avg(1, 12), mid = avg(12, 120), high = avg(120, 500);
  return { bass, mid, high, level: (bass + mid + high) / 3 };
}
function star(x, y, r, alpha) {
  ctx.save(); ctx.translate(x, y); ctx.globalAlpha = alpha;
  ctx.beginPath();
  for (let i = 0; i < 8; i++) { const rr = i % 2 ? r * 0.28 : r; const a = (i * Math.PI) / 4; ctx.lineTo(Math.cos(a) * rr, Math.sin(a) * rr); }
  ctx.closePath(); ctx.fillStyle = "#ffd6f4"; ctx.shadowColor = "#ff6fd8"; ctx.shadowBlur = 10; ctx.fill(); ctx.restore();
}
function backdrop(w, h, b) {
  const g = ctx.createRadialGradient(w / 2, h / 2, 0, w / 2, h / 2, Math.max(w, h) * 0.7);
  g.addColorStop(0, `rgba(${60 + b.bass * 90}, 14, ${70 + b.mid * 60}, 1)`);
  g.addColorStop(0.55, "#12061a"); g.addColorStop(1, "#050207");
  ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);
  if (albumImage.complete && albumImage.naturalWidth) {
    ctx.save(); ctx.globalAlpha = 0.12 + b.bass * 0.1; ctx.filter = "blur(40px)";
    ctx.drawImage(albumImage, -60, -60, w + 120, h + 120); ctx.restore();
  }
  for (const p of sparks) {
    p.y -= (p.v * (0.4 + b.level * 3)) / h * 3; p.a += 0.02;
    if (p.y < -0.02) { p.y = 1.02; p.x = Math.random(); }
    star(p.x * w + Math.sin(p.a) * 12, p.y * h, p.s * (2 + b.high * 6), 0.25 + 0.6 * Math.abs(Math.sin(p.a)));
  }
}
// In "Both", the album cover (Maeve's cover when there is one) takes the place of her portrait.
function centerImage() {
  return nowView === "both" && albumImage.complete && albumImage.naturalWidth ? albumImage : portrait;
}
// In "Both" the album cover turns like a record while music plays (Settings can turn that off).
function spinning() { return nowView === "both" && state.lib.settings.spin_cover !== false; }
function circleImage(img, x, y, r, angle) {
  if (!img.complete || !img.naturalWidth) return;
  const record = angle !== undefined || (img === albumImage && spinning());
  ctx.save(); ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.clip();
  ctx.translate(x, y); if (record) ctx.rotate(angle !== undefined ? angle : recordAngle);
  const s = Math.max((r * 2) / img.naturalWidth, (r * 2) / img.naturalHeight);
  const iw = img.naturalWidth * s, ih = img.naturalHeight * s;
  ctx.drawImage(img, -iw / 2, -ih * (img === portrait ? 0.42 : 0.5), iw, ih);
  if (record) {
    ctx.strokeStyle = "rgba(0,0,0,.35)"; ctx.lineWidth = 1;
    for (const k of [0.97, 0.9]) { ctx.beginPath(); ctx.arc(0, 0, r * k, 0, Math.PI * 2); ctx.stroke(); }
    ctx.fillStyle = "#12061a"; ctx.beginPath(); ctx.arc(0, 0, Math.max(3, r * 0.045), 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = "rgba(255,214,244,.7)"; ctx.lineWidth = 1.5; ctx.stroke();
  }
  ctx.restore();
}
// "Both": the record in the middle. On an album change the old record lifts, slides off to the right
// and fades, then the new one slides in from the left and drops onto the player (about 1.8 s).
const easeOut = (t) => 1 - Math.pow(1 - t, 3), easeIn = (t) => t * t * t;
const easeBack = (t) => 1 + 2.2 * Math.pow(t - 1, 3) + 1.2 * Math.pow(t - 1, 2);
function centerRecord(x, y, r, draw) {
  const t = swap ? (performance.now() - swap.t0) / 1000 : 99;
  if (t >= 1.8) { swap = null; draw(centerImage(), x, y, r); return; }
  ctx.save();
  ctx.fillStyle = "rgba(14,4,20,.9)"; ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
  ctx.strokeStyle = "rgba(255,156,230,.35)"; ctx.lineWidth = 1;
  for (const k of [0.95, 0.75, 0.55]) { ctx.beginPath(); ctx.arc(x, y, r * k, 0, Math.PI * 2); ctx.stroke(); }
  ctx.fillStyle = "#ff9ce6"; ctx.beginPath(); ctx.arc(x, y, Math.max(3, r * 0.04), 0, Math.PI * 2); ctx.fill();
  ctx.restore();
  if (t < 0.85) {
    const lift = easeOut(Math.min(1, t / 0.3)), slide = t > 0.25 ? easeIn(Math.min(1, (t - 0.25) / 0.55)) : 0;
    const rr = r * (1 + 0.12 * lift);
    ctx.save();
    ctx.globalAlpha = Math.max(0, 1 - Math.max(0, t - 0.4) / 0.4);
    ctx.shadowColor = "rgba(0,0,0,.7)"; ctx.shadowBlur = 10 + 30 * lift; ctx.shadowOffsetY = 18 * lift;
    draw(swap.img, x + slide * r * 3.2, y - lift * r * 0.25, rr, swap.angle);
    ctx.restore();
  }
  if (t > 0.75) {
    const u = (t - 0.75) / 1.05, slideIn = easeOut(Math.min(1, u / 0.6)), drop = u > 0.62 ? easeBack(Math.min(1, (u - 0.62) / 0.38)) : 0;
    ctx.save();
    ctx.globalAlpha = Math.min(1, u / 0.3);
    ctx.shadowColor = "rgba(0,0,0,.7)"; ctx.shadowBlur = 10 + 30 * (1 - drop); ctx.shadowOffsetY = 18 * (1 - drop);
    draw(centerImage(), x - (1 - slideIn) * r * 3.2, y - (1 - drop) * r * 0.25, r * (1 + 0.12 * (1 - drop)));
    ctx.restore();
  }
}

function drawAura(w, h, b) {
  const cx = w / 2, cy = h / 2 - 20, base = Math.min(w, h) * 0.17 * (1 + beat * 0.06);
  const bars = 140;
  for (let ring = 0; ring < 2; ring++) {
    for (let i = 0; i < bars; i++) {
      const k = i <= bars / 2 ? i : bars - i, f = k / (bars / 2);
      const v = freq ? Math.min(1, (freq[Math.floor(2 + Math.pow(f, 1.6) * 300)] / 255) * (1 + f * 0.9)) : 0;
      const ang = (i / bars) * Math.PI * 2 + spin * (ring ? -0.6 : 1);
      const len = 8 + v * Math.min(w, h) * (ring ? 0.12 : 0.22);
      const r0 = base + 12 + ring * 6;
      ctx.strokeStyle = ring ? `rgba(155, 92, 255, ${0.35 + v * 0.5})` : `hsla(${315 + v * 40}, 100%, ${60 + v * 20}%, ${0.55 + v * 0.45})`;
      ctx.lineWidth = ring ? 2 : 3.2; ctx.lineCap = "round";
      ctx.shadowColor = "#ff6fd8"; ctx.shadowBlur = ring ? 0 : 12 * v;
      ctx.beginPath(); ctx.moveTo(cx + Math.cos(ang) * r0, cy + Math.sin(ang) * r0);
      ctx.lineTo(cx + Math.cos(ang) * (r0 + len), cy + Math.sin(ang) * (r0 + len)); ctx.stroke();
    }
  }
  ctx.shadowBlur = 0;
  const glow = ctx.createRadialGradient(cx, cy, base * 0.8, cx, cy, base * 1.6);
  glow.addColorStop(0, `rgba(255,111,216,${0.35 + beat * 0.4})`); glow.addColorStop(1, "rgba(255,111,216,0)");
  ctx.fillStyle = glow; ctx.beginPath(); ctx.arc(cx, cy, base * 1.6, 0, Math.PI * 2); ctx.fill();
  const auraRecord = (img, x, y, r, angle) => {
    circleImage(img, x, y, r, angle);
    ctx.strokeStyle = "#ff9ce6"; ctx.lineWidth = 3; ctx.beginPath(); ctx.arc(x, y, r + 2, 0, Math.PI * 2); ctx.stroke();
  };
  if (nowView === "both") centerRecord(cx, cy, base, auraRecord); else auraRecord(portrait, cx, cy, base);
  ctx.save(); ctx.translate(cx, cy); ctx.rotate(spin * 0.5);
  ctx.strokeStyle = "rgba(255,214,244,.5)"; ctx.setLineDash([2, 10]); ctx.lineWidth = 2;
  ctx.beginPath(); ctx.arc(0, 0, base * 1.95 + b.bass * 30, 0, Math.PI * 2); ctx.stroke(); ctx.restore();
}
function drawBloom(w, h, b) {
  const cx = w / 2, cy = h / 2 - 20, petals = 12, R = Math.min(w, h) * 0.42;
  ctx.save(); ctx.translate(cx, cy); ctx.rotate(spin * 0.4);
  for (let layer = 3; layer >= 0; layer--) {
    const v = freq ? freq[4 + layer * 22] / 255 : 0;
    const r = R * (0.3 + layer * 0.2) * (0.7 + v * 0.5);
    ctx.fillStyle = `hsla(${300 + layer * 14}, 95%, ${48 + layer * 8}%, ${0.18 + v * 0.3})`;
    ctx.strokeStyle = `hsla(${320 + layer * 10}, 100%, 75%, ${0.4 + v * 0.5})`;
    ctx.lineWidth = 1.5;
    for (let i = 0; i < petals; i++) {
      ctx.save(); ctx.rotate((i / petals) * Math.PI * 2 + layer * 0.26);
      ctx.beginPath(); ctx.moveTo(0, 0);
      ctx.bezierCurveTo(r * 0.35, -r * 0.32, r * 0.75, -r * 0.18, r, 0);
      ctx.bezierCurveTo(r * 0.75, r * 0.18, r * 0.35, r * 0.32, 0, 0);
      ctx.fill(); ctx.stroke(); ctx.restore();
    }
  }
  ctx.restore();
  if (nowView === "both") centerRecord(cx, cy, Math.min(w, h) * 0.14 * (1 + beat * 0.1), circleImage);
  else circleImage(portrait, cx, cy, Math.min(w, h) * 0.09 * (1 + beat * 0.1));
  star(cx, cy - Math.min(w, h) * 0.13, 10 + b.high * 18, 0.9);
}
function drawWaves(w, h, b) {
  const horizon = h * 0.62;
  ctx.save();
  const sun = ctx.createLinearGradient(0, horizon - h * 0.36, 0, horizon);
  sun.addColorStop(0, "#ffd36f"); sun.addColorStop(1, "#ff3fb5");
  ctx.fillStyle = sun; ctx.globalAlpha = 0.85;
  const sr = h * 0.2 * (1 + beat * 0.05);
  ctx.beginPath(); ctx.arc(w / 2, horizon, sr, Math.PI, 0); ctx.fill();
  ctx.globalAlpha = 1; ctx.fillStyle = "#12061a";
  for (let i = 1; i < 7; i++) ctx.fillRect(w / 2 - sr, horizon - i * sr * 0.13, sr * 2, 2 + i * 1.2);
  if (nowView === "both" && (centerImage() !== portrait || swap)) {
    centerRecord(w / 2, horizon - sr * 0.62, sr * 0.55 * (1 + beat * 0.05), (img, x, y, r, angle) => {
      ctx.save(); ctx.shadowColor = "#ff6fd8"; ctx.shadowBlur = 30;
      circleImage(img, x, y, r, angle);
      ctx.restore();
      ctx.strokeStyle = "#ffd6f4"; ctx.lineWidth = 3;
      ctx.beginPath(); ctx.arc(x, y, r + 2, 0, Math.PI * 2); ctx.stroke();
    });
  }
  ctx.strokeStyle = "rgba(255,111,216,.45)"; ctx.lineWidth = 1;
  for (let i = 0; i < 14; i++) { const y = horizon + Math.pow(i / 14, 2) * (h - horizon) + ((spin * 60) % 1) * 4; ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
  for (let i = -16; i <= 16; i++) { ctx.beginPath(); ctx.moveTo(w / 2 + i * 12, horizon); ctx.lineTo(w / 2 + i * w * 0.09, h); ctx.stroke(); }
  if (wave) {
    for (let line = 0; line < 3; line++) {
      ctx.beginPath();
      ctx.strokeStyle = ["#ff6fd8", "#9b5cff", "#ffd6f4"][line]; ctx.lineWidth = 3 - line * 0.6;
      ctx.shadowColor = ctx.strokeStyle; ctx.shadowBlur = 14;
      for (let x = 0; x <= w; x += 4) {
        const i = Math.floor((x / w) * (wave.length - 1));
        const y = horizon - h * 0.3 + ((wave[i] - 128) / 128) * h * (0.16 + line * 0.05) + line * 16;
        x ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
      }
      ctx.stroke();
    }
  }
  ctx.restore();
  ctx.font = "italic 28px Georgia"; ctx.fillStyle = "rgba(255,214,244,.8)"; ctx.textAlign = "right";
  ctx.fillText("✦ Maeve", w - 30, h - 30);
}
function frame() {
  requestAnimationFrame(frame);
  if ($("nowFull").classList.contains("hidden") || (nowView !== "visualizer" && nowView !== "both")) return;
  const w = (canvas.width = canvas.clientWidth * devicePixelRatio) / devicePixelRatio;
  const h = (canvas.height = canvas.clientHeight * devicePixelRatio) / devicePixelRatio;
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  const b = bands();
  if (b.bass > lastBass * 1.12 && b.bass > 0.45) beat = 1;
  lastBass = b.bass * 0.6 + lastBass * 0.4;
  beat *= 0.9;
  spin += 0.002 + b.level * 0.01;
  const now = performance.now(), dt = lastFrame ? Math.min(0.1, (now - lastFrame) / 1000) : 0;
  lastFrame = now;
  if (!audio.paused) recordAngle = (recordAngle + dt * Math.PI * 2 / 6) % (Math.PI * 2);  // one turn every 6 seconds
  backdrop(w, h, b);
  ({ aura: drawAura, bloom: drawBloom, waves: drawWaves }[$("visualPick").value] || drawAura)(w, h, b);
}
requestAnimationFrame(frame);

// ---------- lyrics: a .lrc next to the song, its own tags, or LRCLIB when online; synced line by line ----------
const lyr = { track: null, data: null, index: -2, lines: [], userScroll: 0 };
const LYRIC_SOURCES = { file: "From the .lrc file next to this song", embedded: "From the song file", lrclib: "From LRCLIB (saved for offline)" };
function lyricsVisible() { return !$("nowFull").classList.contains("hidden") && !$("lyrics").classList.contains("hidden"); }
function showLyrics(on) {
  $("lyrics").classList.toggle("hidden", !on);
  $("nowFull").classList.toggle("with-lyrics", on);
  $("lyricsBtn").classList.toggle("on", on);
  $("lyricsQuick").classList.toggle("on", on && !$("nowFull").classList.contains("hidden"));
  if (on) { loadLyrics(); syncLyrics(true); }
}
function setLyricsShown(on) {
  state.lib.settings.lyrics_shown = on;
  api("/api/settings", { lyrics_shown: on }).catch(() => {});
  showLyrics(on);
}
async function loadLyrics() {
  const t = current();
  if (!t) { lyr.track = null; lyr.data = null; renderLyrics("Nothing playing."); return; }
  if (lyr.track === t.id) return;  // already shown, or still looking
  lyr.track = t.id; lyr.data = null;
  renderLyrics("Looking for lyrics…");
  let data;
  try { data = await api(`/api/lyrics/${t.id}`); } catch { data = { source: "offline", synced: [], plain: "" }; }
  if (lyr.track !== t.id) return;
  lyr.data = data;
  renderLyrics();
}
function lyricNote(body, text, cls = "ly-note") { const div = document.createElement("div"); div.className = cls; div.textContent = text; body.append(div); }
function renderLyrics(message) {
  const body = $("lyricsBody"), d = lyr.data;
  body.innerHTML = ""; body.classList.remove("plain"); lyr.lines = []; lyr.index = -2;
  if (message || !d) return lyricNote(body, message || "");
  if (d.synced?.length) {
    d.synced.forEach(([at, words]) => {
      const div = document.createElement("div");
      div.className = "ly-line";
      div.textContent = words || "♪";
      div.onclick = () => { audio.currentTime = at; if (audio.paused) toggle(); };
      body.append(div); lyr.lines.push(div);
    });
    lyricNote(body, LYRIC_SOURCES[d.source] || "", "ly-source");
    syncLyrics(true);
  } else if (d.plain) {
    body.classList.add("plain");
    lyricNote(body, d.plain, "ly-plain");
    lyricNote(body, (LYRIC_SOURCES[d.source] || "") + " · these lyrics aren't timed, so they don't follow along.", "ly-source");
    body.scrollTop = 0;
  } else if (d.instrumental) lyricNote(body, "Instrumental ♪");
  else if (d.source === "offline") lyricNote(body, "No saved lyrics for this song yet. Maeve looks them up when you're online.");
  else lyricNote(body, "No lyrics found for this song. Put a .lrc file next to it with the same name and Maeve will use it.");
}
function lyricLineAt(lines, position) {
  let low = 0, high = lines.length;
  while (low < high) { const mid = (low + high) >> 1; if (lines[mid][0] <= position) low = mid + 1; else high = mid; }
  return low - 1;
}
function syncLyrics(force = false) {
  const d = lyr.data;
  if (!d?.synced?.length || !lyr.lines.length || current()?.id !== lyr.track) return;
  const i = lyricLineAt(d.synced, audio.currentTime + 0.2);
  if (i === lyr.index && !force) return;
  lyr.lines.forEach((el, n) => { el.classList.toggle("on", n === i); el.classList.toggle("past", n < i); });
  lyr.index = i;
  const el = lyr.lines[Math.max(0, i)], body = $("lyricsBody");
  if (el && lyricsVisible() && performance.now() - lyr.userScroll > 4000) {
    body.scrollTo({ top: el.offsetTop - body.clientHeight / 2 + el.offsetHeight / 2, behavior: force ? "auto" : "smooth" });
  }
}
setInterval(() => { if (!audio.paused && lyricsVisible()) syncLyrics(); }, 120);
$("lyricsBody").addEventListener("wheel", () => { lyr.userScroll = performance.now(); }, { passive: true });
$("lyricsBtn").onclick = () => setLyricsShown($("lyrics").classList.contains("hidden"));
$("lyricsQuick").onclick = () => {
  const open = !$("nowFull").classList.contains("hidden");
  if (open && !$("lyrics").classList.contains("hidden")) { $("nowFull").classList.add("hidden"); $("lyricsQuick").classList.remove("on"); return; }
  if (!open) openNow();
  setLyricsShown(true);
};

// ---------- adding music by dropping files ----------
let dragDepth = 0;
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
addEventListener("dragenter", (e) => { if (hasFiles(e)) { dragDepth++; $("dropHint").classList.remove("hidden"); } });
addEventListener("dragleave", () => { if (--dragDepth <= 0) { dragDepth = 0; $("dropHint").classList.add("hidden"); } });
addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
// A dropped folder becomes an album: every file is sent with its place in the folder, then Maeve sorts it
// into Music\Maeve Imports\Artist\Album with tidy names and a cover.
function entryFiles(entry, path = "") {
  return new Promise((resolve) => {
    if (entry.isFile) { entry.file((file) => resolve([{ file, path: path + file.name }]), () => resolve([])); return; }
    const reader = entry.createReader(), entries = [];
    const more = () => reader.readEntries(async (batch) => {
      if (batch.length) { entries.push(...batch); more(); return; }
      const lists = await Promise.all(entries.map((child) => entryFiles(child, path + entry.name + "/")));
      resolve(lists.flat());
    }, () => resolve([]));
    more();
  });
}
async function importFolder(name, files, folderName = name) {
  const keep = files.filter((f) => /\.(mp3|flac|m4a|aac|ogg|oga|opus|wav|webm|png|jpe?g|webp)$/i.test(f.file.name));
  if (!keep.some((f) => !/\.(png|jpe?g|webp)$/i.test(f.file.name))) { setStatus(`“${name}” has no music files.`); return null; }
  const batch = Math.random().toString(36).slice(2) + Date.now().toString(36);
  let n = 0;
  for (const f of keep) {
    setStatus(`Copying ${name}: ${++n} of ${keep.length}…`);
    const r = await fetch(url("/api/import"), { method: "POST", body: f.file, headers: {
      "X-File-Name": encodeURIComponent(f.file.name), "X-Album-Batch": batch,
      "X-Relative-Path": encodeURIComponent(f.path.split("/").slice(1).join("/")) } });
    if (!r.ok) setStatus(`Couldn't copy ${f.file.name}.`);
  }
  setStatus(`Sorting ${name}…`);
  const result = await api("/api/album-import", { batch, folder: folderName });
  const songs = `${result.songs} song${result.songs === 1 ? "" : "s"}`;
  const dupes = result.skipped?.length ? ` Left out ${result.skipped.length} song${result.skipped.length === 1 ? "" : "s"} already in your library.` : "";
  if (!result.albums.length) {
    setStatus(`Everything in ${name} is already in your library, so nothing was added.`);
  } else if (result.albums.length === 1) {
    const cover = { folder: "its own cover", songs: "the cover inside the songs", musicbrainz: "its cover from MusicBrainz",
      plain: "a plain cover until Maeve makes one", kept: "the cover it had" }[result.cover] || "its cover";
    const what = result.albums[0].single ? `the single ${result.album}` : result.album;
    setStatus(`Added ${what} by ${result.artist}: ${songs}, with ${cover}.${dupes}`);
  } else {
    const artists = new Set(result.albums.map((x) => x.artist.toLowerCase())).size;
    setStatus(`Added ${songs} from ${name}: ${result.albums.length} albums by ${artists} artist${artists === 1 ? "" : "s"}, each with its cover.${dupes}`);
  }
  return result;
}

addEventListener("drop", async (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault(); dragDepth = 0; $("dropHint").classList.add("hidden");
  const folders = [...(e.dataTransfer.items || [])].map((item) => item.webkitGetAsEntry && item.webkitGetAsEntry())
    .filter((entry) => entry && entry.isDirectory);
  if (folders.length) {
    for (const folder of folders) {
      try { await importFolder(folder.name, await entryFiles(folder)); }
      catch (error) { setStatus(`Couldn't add ${folder.name}: ${error.message}`); }
    }
    return;
  }
  const files = [...e.dataTransfer.files].filter((f) => /\.(mp3|flac|m4a|aac|ogg|oga|opus|wav|webm|png|jpe?g|webp)$/i.test(f.name));
  if (!files.length) { setStatus("Only music files and cover pictures can be added."); return; }
  const songFiles = files.filter((f) => !/\.(png|jpe?g|webp)$/i.test(f.name));
  if (songFiles.length) {
    try { await importFolder(songFiles.length === 1 ? songFiles[0].name : "your songs", songFiles.map((file) => ({ file, path: "drop/" + file.name })), ""); }
    catch (error) { setStatus(`Couldn't add those songs: ${error.message}`); }
  }
  const pictureFiles = files.filter((f) => /\.(png|jpe?g|webp)$/i.test(f.name));
  if (!pictureFiles.length) return;
  const pictures = pictureFiles.length;
  let done = 0, dupes = 0;
  for (const f of pictureFiles) {
    setStatus(`Adding ${f.name}…`);
    const r = await fetch(url("/api/import"), { method: "POST", headers: { "X-File-Name": encodeURIComponent(f.name) }, body: f });
    const answer = await r.json().catch(() => ({}));
    if (r.ok && answer.duplicate) dupes++;
    else if (r.ok) done++;
  }
  const songs = done - pictures;
  setStatus([songs > 0 ? `Added ${songs} song${songs === 1 ? "" : "s"} to Music\\Maeve Imports.` : "",
    pictures ? `Added ${pictures} cover${pictures === 1 ? "" : "s"} to Maeve's archive.` : "",
    dupes ? `Left out ${dupes} song${dupes === 1 ? "" : "s"} already in your library.` : ""].join(" ").trim());
  api("/api/scan", {});
  if (pictures && state.route.name === "covers") render();
});

$("newPlaylist").onclick = async () => {
  const name = prompt("New playlist name");
  if (!name) return;
  const { id } = await api("/api/playlist", { action: "create", name, tracks: [] });
  await load(); state.libChip = "playlists"; renderSide(); go("playlist", id);
};

// ---------- messages from Maeve ----------
function connect() {
  const source = new EventSource(url("/api/events"));
  source.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.type === "reload") load();
    else if (m.type === "status") setStatus(m.text);
    else if (m.type === "download") {
      state.downloads[m.id] = m.state === "failed" ? undefined : m.state;
      if (m.state === "failed") setStatus(`Download failed: ${m.error}`);
      if (m.state === "done") setStatus(`Downloaded ${m.count} songs.`);
      if (state.route.name === "get") document.querySelectorAll(`#getResults button[data-id="${CSS.escape(m.id)}"]`).forEach((b) => { b.textContent = m.state === "done" ? "In your library" : m.state === "failed" ? "Try again" : "Downloading…"; b.disabled = m.state !== "failed"; });
    } else if (m.type === "play") {
      const go = async () => { if (!m.tracks.every((id) => state.byTrack.has(id))) await load(); state.shuffle = Boolean(m.shuffle); $("shuffle").classList.toggle("on", state.shuffle); playList(m.tracks, 0); };
      go();
    } else if (m.type === "control") {
      const a = m.action;
      if (a === "pause") audio.pause();
      else if (a === "resume" || a === "play") { ensureAudioGraph(); audio.play(); }
      else if (a === "next") next();
      else if (a === "previous") prev();
      else if (a === "stop") { audio.pause(); audio.currentTime = 0; }
      else if (a === "volume" && m.value != null) { audio.volume = Math.max(0, Math.min(1, Number(m.value))); $("volume").value = audio.volume; }
      else if (a === "visualizer" || a === "cover" || a === "both") { openNow(); nowView = a; applyNowView(); }
      else if (a === "lyrics") { if ($("nowFull").classList.contains("hidden")) openNow(); setLyricsShown(true); }
      else if (a === "hide_lyrics") setLyricsShown(false);
      updateNow();
    }
  };
}
load().then(connect).catch((error) => { $("view").innerHTML = `<div class="empty"><b>Maeve Music couldn't load</b>${esc(error.message)}</div>`; });
