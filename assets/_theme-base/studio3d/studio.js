import * as THREE from "three";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { RoomEnvironment } from "three/addons/environments/RoomEnvironment.js";

const KEY = new URLSearchParams(location.search).get("key") || "";
const $ = (id) => document.getElementById(id);
const $$ = (selector) => [...document.querySelectorAll(selector)];
const bulk = { on: false, ids: new Set() };  // gallery multi-select
// On the PC the page lives at "/"; on phone Maeve it lives at "/studio/" (the phone server passes it on).
const BASE = location.pathname.replace(/\/[^/]*$/, "");
const api = (path) => `${BASE}${path}${path.includes("?") ? "&" : "?"}key=${encodeURIComponent(KEY)}`;
if (BASE) {  // opened from phone Maeve: a way back to the chat
  document.body.classList.add("phone");
  const back = document.createElement("a");
  back.className = "back-home"; back.href = "/"; back.textContent = "‹ Maeve"; back.title = "Back to the chat";
  document.querySelector(".top").prepend(back);
}
const KIND_OF = { models: ["model"], audio: ["sound", "music"], animations: ["animation"], pictures: ["picture"], videos: ["video"], train: ["training"] };
const SECTION_OF = { model: "models", sound: "audio", music: "audio", animation: "animations", picture: "pictures", video: "videos", training: "train" };
const state = {
  section: "models", mode: "text", audio: "sound", quality: "balanced", takes: 3,
  pictures: {}, slot: "front", jobs: new Map(), selected: { models: null, audio: null, animations: null, pictures: null, videos: null, train: null },
  look: "textured", shown: null, engines: {}, moves: [], picked: new Set(), character: null, glb: null, search: "",
};

// ---------- viewport ----------
const canvas = $("view");
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true });
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.outputColorSpace = THREE.SRGBColorSpace;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
const scene = new THREE.Scene();
scene.environment = new THREE.PMREMGenerator(renderer).fromScene(new RoomEnvironment(), 0.04).texture;
const camera = new THREE.PerspectiveCamera(40, 1, 0.01, 100);
const controls = new OrbitControls(camera, canvas);
controls.enableDamping = true;
controls.autoRotate = true;
controls.autoRotateSpeed = 1.6;
const key = new THREE.DirectionalLight(0xffe6f6, 1.6); key.position.set(2, 3, 2); scene.add(key);
const rim = new THREE.DirectionalLight(0xff6fd8, 1.4); rim.position.set(-3, 2, -2); scene.add(rim);
scene.add(new THREE.HemisphereLight(0xc9a7ff, 0x1a0718, 0.5));
const grid = new THREE.GridHelper(4, 24, 0x7a2f7a, 0x3a1a40);
grid.material.transparent = true; grid.material.opacity = 0.45; scene.add(grid);
const glow = new THREE.Mesh(new THREE.CircleGeometry(0.6, 64), new THREE.MeshBasicMaterial({ color: 0xff6fd8, transparent: true, opacity: 0.08 }));
glow.rotation.x = -Math.PI / 2; glow.position.y = 0.002; scene.add(glow);
let model = null, originals = new Map(), mixer = null, clips = [], playing = true;
const clock = new THREE.Clock();
const clay = new THREE.MeshStandardMaterial({ color: 0xd9c8d6, roughness: 0.75, metalness: 0 });
const wire = new THREE.MeshBasicMaterial({ color: 0xff6fd8, wireframe: true, transparent: true, opacity: 0.6 });

function resize() {
  const { clientWidth: w, clientHeight: h } = canvas;
  renderer.setSize(w, h, false); camera.aspect = w / Math.max(h, 1); camera.updateProjectionMatrix();
}
addEventListener("resize", resize);
(function loop() {
  requestAnimationFrame(loop);
  const delta = clock.getDelta();
  if (mixer && playing) mixer.update(delta);
  controls.update(); renderer.render(scene, camera);
})();
resize();
camera.position.set(1.6, 1.2, 2.2); controls.target.set(0, 0.5, 0);

function frame() {
  if (!model) return;
  const box = new THREE.Box3().setFromObject(model), size = box.getSize(new THREE.Vector3());
  const radius = Math.max(size.x, size.y, size.z) || 1;
  controls.target.set(0, size.y / 2, 0);
  camera.position.set(radius * 1.55, size.y * 0.8 + radius * 0.45, radius * 2.2);
  grid.scale.setScalar(Math.max(radius, 0.5)); glow.scale.setScalar(radius);
}

function applyLook() {
  if (!model) return;
  model.traverse((o) => {
    if (!o.isMesh) return;
    if (!originals.has(o)) originals.set(o, o.material);
    o.material = state.look === "clay" ? clay : state.look === "wire" ? wire : originals.get(o);
  });
}

function clearModel() {
  if (model) scene.remove(model);
  model = null; mixer = null; clips = []; state.shown = null; $("stats").textContent = "";
}

const loader = new GLTFLoader();
function load(url, label) {
  if (!url || state.shown === url) return;
  state.shown = url;
  loader.load(api(url), (gltf) => {
    if (state.shown !== url) return;
    if (model) scene.remove(model);
    originals = new Map();
    model = gltf.scene;
    const box = new THREE.Box3().setFromObject(model), centre = box.getCenter(new THREE.Vector3());
    const size = box.getSize(new THREE.Vector3()), scale = 1.2 / (Math.max(size.x, size.y, size.z) || 1);
    model.scale.setScalar(scale);
    model.position.set(-centre.x * scale, -box.min.y * scale, -centre.z * scale);
    let faces = 0;
    model.traverse((o) => {
      if (o.isMesh) faces += (o.geometry.index ? o.geometry.index.count : o.geometry.attributes.position.count) / 3;
      if (o.isSkinnedMesh) o.frustumCulled = false;
    });
    scene.add(model); applyLook(); frame();
    mixer = null; clips = gltf.animations || [];
    if (clips.length) { mixer = new THREE.AnimationMixer(model); mixer.clipAction(clips[0]).play(); }
    $("stats").textContent = `${Math.round(faces).toLocaleString()} faces · ${label || decodeURIComponent(url.split("/").pop())}`;
  });
}

// ---------- toolbar ----------
$$("[data-look]").forEach((b) => b.onclick = () => {
  $$("[data-look]").forEach((x) => x.classList.toggle("on", x === b));
  state.look = b.dataset.look; applyLook();
});
$("spin").onclick = () => { controls.autoRotate = !controls.autoRotate; $("spin").classList.toggle("on", controls.autoRotate); };
$("reset").onclick = frame;
$("pause").onclick = () => { playing = !playing; $("pause").textContent = playing ? "❚❚" : "▶"; };
$("clip").onchange = () => { const job = current(); if (job) showAnimation(job); };

// ---------- sections ----------
function setSection(section) {
  state.section = section;
  document.body.dataset.section = section;
  $$(".sections button").forEach((b) => b.classList.toggle("on", b.dataset.section === section));
  $$(".create").forEach((p) => p.classList.toggle("hidden", p.dataset.for !== section));
  $("libraryTitle").textContent = { models: "My models", audio: "My sounds & music", animations: "My characters", pictures: "My pictures", videos: "My videos", train: "My trained LoRAs" }[section];
  $("emptyText").innerHTML = {
    models: "Describe something or drop a picture,<br>and it shows up here as a 3D model.",
    audio: "Describe a sound or a song,<br>and it plays here.",
    animations: "Pick one of your models and some moves,<br>and it comes alive here.",
    pictures: "Describe a picture, or drop one in to redraw,<br>and it shows up here.",
    videos: "Pick a start picture and describe the motion,<br>and the clip plays here.",
    train: "Drop in 15 to 30 pictures of a character or a style,<br>and Maeve learns it as a LoRA.",
  }[section];
  if (section === "animations") { renderPickModels(); loadMoves(); }
  if (section === "pictures") loadPictureOptions();
  if (section === "videos") loadVideoOptions();
  if (section === "train") loadTrainOptions();
  bulk.on = false; bulk.ids.clear(); bulkNote("");
  stopAudio(); clearModel(); render();
}
$$(".sections button").forEach((b) => b.onclick = () => setSection(b.dataset.section));

// ---------- create: models ----------
$$("[data-mode]").forEach((t) => t.onclick = () => {
  state.mode = t.dataset.mode;
  $$("[data-mode]").forEach((x) => x.classList.toggle("active", x === t));
  $$("[data-mode-panel]").forEach((p) => p.classList.toggle("hidden", p.dataset.modePanel !== state.mode));
  paintSlots();
});
$$(".chips").forEach((group) => group.querySelectorAll(".chip").forEach((c) => c.onclick = () => {
  const field = $(group.dataset.fill); field.value = c.textContent; field.focus();
}));
$$("[data-q]").forEach((b) => b.onclick = () => {
  state.quality = b.dataset.q;
  $$("[data-q]").forEach((x) => x.classList.toggle("on", x === b));
});

function readFile(file, then) {
  const reader = new FileReader();
  reader.onload = () => then(reader.result);
  reader.readAsDataURL(file);
}
function paintSlots() {
  $$("[data-slot]").forEach((slot) => {
    const picture = state.pictures[slot.dataset.slot];
    const img = slot.querySelector("img");
    img.classList.toggle("hidden", !picture); slot.querySelector(".drop-text").classList.toggle("hidden", !!picture);
    if (picture) img.src = picture;
  });
}
function takePicture(file, slot) {
  if (!file || !file.type.startsWith("image/")) return;
  readFile(file, (data) => {
    state.pictures[slot] = data; paintSlots();
    if (slot === "front" && !$("name").value) $("name").value = file.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ");
  });
}
$$("[data-slot]").forEach((slot) => {
  const name = slot.dataset.slot;
  slot.onclick = () => { state.slot = name; $("file").click(); };
  slot.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") slot.click(); };
  slot.ondragover = (e) => { e.preventDefault(); slot.classList.add("over"); };
  slot.ondragleave = () => slot.classList.remove("over");
  slot.ondrop = (e) => { e.preventDefault(); slot.classList.remove("over"); takePicture(e.dataTransfer.files[0], name); };
});
$("file").onchange = (e) => { takePicture(e.target.files[0], state.slot); e.target.value = ""; };
addEventListener("paste", (e) => {
  const item = [...e.clipboardData.items].find((i) => i.type.startsWith("image/"));
  if (!item) return;
  if (state.section === "pictures") {
    if (pic.mode === "text") setPictureMode("image");
    takePictureInput(item.getAsFile()); return;
  }
  if (state.section === "videos") { takeVideoStart(item.getAsFile()); return; }
  if (state.section !== "models") return;
  if (state.mode === "text") document.querySelector('[data-mode="image"]').click();
  takePicture(item.getAsFile(), state.mode === "multiview" ? state.slot : "front");
});

async function post(path, body) {
  const response = await fetch(api(path), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

async function generate(kind, body, button, error) {
  error.textContent = "";
  button.disabled = true;
  try {
    const { job } = await post("/api/generate", body);
    upsert(job); select(job.id);
    return true;
  } catch (e) { error.textContent = e.message; return false; }
  finally { button.disabled = false; }
}

document.querySelector('[data-generate="model"]').onclick = async (e) => {
  const body = { kind: "model", mode: state.mode, prompt: $("prompt").value.trim(), name: $("name").value.trim(),
                 quality: state.quality, texture: $("texture").checked };
  if (state.mode !== "text") body.image = state.pictures.front;
  if (state.mode === "multiview") body.views = { left: state.pictures.left, back: state.pictures.back, right: state.pictures.right };
  if (await generate("model", body, e.target, document.querySelector('[data-error="model"]'))) {
    if (state.mode === "text") $("prompt").value = "";
    $("name").value = "";
  }
};
$("prompt").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) document.querySelector('[data-generate="model"]').click(); };

// ---------- create: audio ----------
$$("[data-audio]").forEach((t) => t.onclick = () => {
  state.audio = t.dataset.audio;
  $$("[data-audio]").forEach((x) => x.classList.toggle("active", x === t));
  $$("[data-audio-panel]").forEach((p) => p.classList.toggle("hidden", p.dataset.audioPanel !== state.audio));
});
$$("[data-takes]").forEach((b) => b.onclick = () => {
  state.takes = +b.dataset.takes; $$("[data-takes]").forEach((x) => x.classList.toggle("on", x === b));
});
const clockText = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
$("soundSeconds").oninput = () => { $("soundSecondsText").textContent = `${$("soundSeconds").value} s`; };
$("musicSeconds").oninput = () => { $("musicSecondsText").textContent = clockText(+$("musicSeconds").value); };
document.querySelector('[data-generate="audio"]').onclick = async (e) => {
  const sound = state.audio === "sound";
  const body = sound
    ? { kind: "sound", prompt: $("soundPrompt").value.trim(), seconds: +$("soundSeconds").value, takes: state.takes }
    : { kind: "music", prompt: $("musicPrompt").value.trim(), seconds: +$("musicSeconds").value, lyrics: $("lyrics").value,
        bpm: +$("bpm").value || 0 };
  body.name = $("audioName").value.trim();
  if (await generate(body.kind, body, e.target, document.querySelector('[data-error="audio"]'))) $("audioName").value = "";
};

// ---------- create: animations ----------
function renderPickModels() {
  const models = [...state.jobs.values()].filter((j) => j.kind === "model" && j.state === "done" && j.files["thumb.png"])
    .sort((a, b) => b.created - a.created);
  const box = $("pickModels");
  if (!models.length) { box.innerHTML = `<div class="none">No finished models yet. Make one in Models, or drop a .glb.</div>`; return; }
  box.replaceChildren(...models.map((job) => {
    const b = document.createElement("button");
    b.title = job.title; b.className = state.character === job.id ? "on" : "";
    b.innerHTML = `<img alt="">`; b.querySelector("img").src = api(job.files["thumb.png"]);
    b.onclick = () => {
      state.character = state.character === job.id ? null : job.id; state.glb = null;
      $("glbDrop").classList.remove("loaded"); $("glbDrop").querySelector(".drop-text").innerHTML = "<b>…or drop a .glb character</b>";
      if (state.character && !$("animName").value) $("animName").value = job.title;
      renderPickModels();
    };
    return b;
  }));
}
function takeGlb(file) {
  if (!file || !file.name.toLowerCase().endsWith(".glb")) return;
  readFile(file, (data) => {
    state.glb = data; state.character = null; renderPickModels();
    $("glbDrop").classList.add("loaded"); $("glbDrop").querySelector(".drop-text").textContent = file.name;
    if (!$("animName").value) $("animName").value = file.name.replace(/\.glb$/i, "");
  });
}
const glbDrop = $("glbDrop");
glbDrop.onclick = () => $("glbFile").click();
glbDrop.ondragover = (e) => { e.preventDefault(); glbDrop.classList.add("over"); };
glbDrop.ondragleave = () => glbDrop.classList.remove("over");
glbDrop.ondrop = (e) => { e.preventDefault(); glbDrop.classList.remove("over"); takeGlb(e.dataTransfer.files[0]); };
$("glbFile").onchange = (e) => { takeGlb(e.target.files[0]); e.target.value = ""; };

async function loadMoves() {
  if (state.moves.length) return renderMoves();
  const data = await (await fetch(api("/api/moves"))).json().catch(() => ({ moves: [] }));
  state.moves = data.moves || [];
  if (!state.picked.size) state.moves.filter((m) => /^(idle|walking|female walk|running)$/i.test(m.name)).forEach((m) => state.picked.add(m.id));
  renderMoves();
}
function renderMoves() {
  const query = $("moveSearch").value.trim().toLowerCase();
  const box = $("moves"); box.replaceChildren();
  let pack = null;
  for (const move of state.moves) {
    if (query && !`${move.name} ${move.pack}`.toLowerCase().includes(query)) continue;
    if (move.pack !== pack) { pack = move.pack; const h = document.createElement("h4"); h.textContent = pack; box.append(h); }
    const label = document.createElement("label");
    label.innerHTML = `<input type="checkbox"> <span></span>`;
    label.querySelector("span").textContent = move.name;
    const box2 = label.querySelector("input"); box2.checked = state.picked.has(move.id);
    box2.onchange = () => { box2.checked ? state.picked.add(move.id) : state.picked.delete(move.id); countMoves(); };
    box.append(label);
  }
  countMoves();
}
function countMoves() { $("moveCount").textContent = state.picked.size ? `${state.picked.size} picked` : "(none: just the skeleton)"; }
$("moveSearch").oninput = renderMoves;
document.querySelector('[data-generate="animation"]').onclick = async (e) => {
  const body = { kind: "animation", source: state.character, glb: state.character ? null : state.glb,
                 moves: [...state.picked], in_place: $("inPlace").checked, name: $("animName").value.trim() };
  const error = document.querySelector('[data-error="animation"]');
  if (!body.source && !body.glb) { error.textContent = "Pick one of your models, or drop a .glb character."; return; }
  if (await generate("animation", body, e.target, error)) $("animName").value = "";
};

// ---------- audio stage ----------
const audio = new Audio();
let waveFor = null;
audio.ontimeupdate = () => {
  if (audio.duration) $("seek").value = Math.round(1000 * audio.currentTime / audio.duration);
  $("time").textContent = `${clockText(audio.currentTime)} / ${clockText(audio.duration || 0)}`;
  drawWave();
};
audio.onplay = () => { $("play").textContent = "❚❚"; $("disc").classList.add("spinning"); };
audio.onpause = audio.onended = () => { $("play").textContent = "▶"; $("disc").classList.remove("spinning"); };
$("play").onclick = () => (audio.paused ? audio.play() : audio.pause());
$("seek").oninput = () => { if (audio.duration) audio.currentTime = audio.duration * $("seek").value / 1000; };
function stopAudio() { audio.pause(); }
let peaks = null;
async function loadWave(url) {
  if (waveFor === url) return;
  waveFor = url; peaks = null; drawWave();
  try {
    const buffer = await (await fetch(api(url))).arrayBuffer();
    const decoded = await new AudioContext().decodeAudioData(buffer);
    if (waveFor !== url) return;
    const data = decoded.getChannelData(0), bars = 160, step = Math.floor(data.length / bars) || 1;
    peaks = Array.from({ length: bars }, (_, i) => {
      let max = 0; for (let j = i * step; j < (i + 1) * step && j < data.length; j += 8) max = Math.max(max, Math.abs(data[j]));
      return max;
    });
    drawWave();
  } catch { peaks = null; }
}
function drawWave() {
  const c = $("wave"), g = c.getContext("2d"), w = c.width, h = c.height;
  g.clearRect(0, 0, w, h);
  if (!peaks) return;
  const done = audio.duration ? audio.currentTime / audio.duration : 0, bw = w / peaks.length;
  peaks.forEach((p, i) => {
    const bar = Math.max(2, p * h * 0.9);
    g.fillStyle = i / peaks.length < done ? "#ff6fd8" : "#5a2a63";
    g.fillRect(i * bw + 1, (h - bar) / 2, bw - 2, bar);
  });
}
function showAudio(job) {
  const main = job.kind === "sound" ? "sound.wav" : (job.files["music.ogg"] ? "music.ogg" : "music.flac");
  const url = job.files[main];
  if (!url) return;
  if (!audio.dataset.file || !job.files[audio.dataset.file] || audio.dataset.job !== job.id) {
    audio.dataset.job = job.id; audio.dataset.file = main; audio.src = api(url); loadWave(url);
  }
  const takes = Object.keys(job.files).filter((n) => /^take\d\.wav$/.test(n)).sort();
  const list = $("takeList"); list.replaceChildren();
  if (takes.length) {
    const playTake = (name, label) => {
      const b = document.createElement("button"); b.textContent = label;
      b.className = audio.dataset.file === name ? "on" : "";
      b.onclick = () => { audio.dataset.file = name; audio.src = api(job.files[name]); loadWave(job.files[name]); audio.play(); showAudio(job); };
      if (name !== main) {
        const keep = document.createElement("button"); keep.textContent = "★ make it the main one"; keep.title = "Swap this take with the main sound";
        keep.onclick = async () => { await post("/api/action", { id: job.id, action: "pick", take: name }); audio.dataset.file = ""; waveFor = null; await refresh(); };
        if (audio.dataset.file === name) list.append(b, keep); else list.append(b);
      } else list.append(b);
    };
    playTake(main, "Best take");
    takes.forEach((name, i) => playTake(name, `Take ${i + 2}`));
  }
  const bits = [job.kind === "music" ? "Music" : "Sound effect", job.length ? `${job.length} s` : null,
                job.bpm ? `${job.bpm} BPM` : null, job.key || null, job.seconds ? `made in ${job.seconds} s` : null];
  $("soundMeta").textContent = `${bits.filter(Boolean).join(" · ")}${job.prompt ? ` — “${job.prompt}”` : ""}`;
  $("download").href = api(job.files[audio.dataset.file] || url); $("download").download = `${job.title}${(audio.dataset.file || main).replace(/^[^.]+/, "")}`;
  $("download").textContent = `Download ${(audio.dataset.file || main).split(".").pop()}`;
}

// ---------- animations on stage ----------
function showAnimation(job) {
  const list = job.clips || [];
  const select = $("clip");
  const current = select.value;
  select.replaceChildren(...[{ name: "Rest pose (T-pose)", glb: "rigged.glb" }, ...list].map((c) => {
    const o = document.createElement("option"); o.value = c.glb; o.textContent = c.name; return o;
  }));
  select.value = [...select.options].some((o) => o.value === current) ? current : (list[0] ? list[0].glb : "rigged.glb");
  const file = select.value;
  load(job.files[file], `${select.selectedOptions[0].textContent} · ${file}`);
  $("download").href = api(job.files[file]); $("download").download = `${job.title} ${file}`; $("download").textContent = "Download .glb";
  const fbx = file.replace(/\.glb$/, ".fbx");
  $("downloadFbx").classList.toggle("hidden", !job.files[fbx]);
  if (job.files[fbx]) { $("downloadFbx").href = api(job.files[fbx]); $("downloadFbx").download = `${job.title} ${fbx}`; }
}

// ---------- tags ----------
function renderTags(job) {
  $("tagRow").classList.toggle("hidden", !job || job.state !== "done");
  if (!job) return;
  const list = $("tagList"); list.replaceChildren(...(job.tags || []).map((tag) => {
    const t = document.createElement("span"); t.className = "tag"; t.textContent = tag;
    const x = document.createElement("button"); x.textContent = "×"; x.title = "Remove tag";
    x.onclick = () => saveTags(job, job.tags.filter((other) => other !== tag));
    t.append(x); return t;
  }));
}
async function saveTags(job, tags) {
  try { await post("/api/action", { id: job.id, action: "tags", tags }); } catch (e) { alert(e.message); }
}
$("tagInput").onkeydown = (e) => {
  const job = current();
  if (e.key !== "Enter" || !job) return;
  const tags = $("tagInput").value.split(",").map((t) => t.trim().toLowerCase()).filter(Boolean);
  $("tagInput").value = "";
  if (tags.length) saveTags(job, [...(job.tags || []), ...tags]);
};

// ---------- library ----------
const busy = (job) => ["queued", "waiting", "working"].includes(job.state);
const current = () => state.jobs.get(state.selected[state.section]);
function card(job) {
  const el = document.createElement("div");
  el.className = "card" + (job.id === state.selected[state.section] ? " selected" : "") + (bulk.ids.has(job.id) ? " ticked" : "");
  el.onclick = () => bulk.on ? toggleTick(job.id) : select(job.id);
  const thumb = job.files["thumb.png"] || job.files["concept.png"] || job.files["input.png"] || job.files["source-thumb.png"] || job.files["poster.png"] || job.files["start.png"];
  const audioKind = job.kind === "sound" || job.kind === "music";
  el.innerHTML = (thumb ? `<img class="thumb" alt="" loading="lazy" decoding="async">` : `<div class="placeholder${audioKind ? " audio" : ""}">${audioKind ? (job.kind === "music" ? "♫" : "♪") : "◇"}</div>`) +
    (audioKind || job.kind === "video" || job.kind === "training" || job.mode === "multiview" || job.mode === "repaint" || (job.kind === "picture" && job.mode !== "text") ? `<span class="badge"></span>` : "") +
    (busy(job) ? `<div class="mini"><i style="width:${job.progress || 0}%"></i></div>` : "") +
    `<div class="meta"><div class="title"></div><div class="sub"></div><div class="tags"></div></div><button class="x" title="Remove from the studio">×</button>`;
  if (thumb) el.querySelector("img").src = api(thumb) + `&t=${job.progress}-${job.cleaned || ""}`;
  const badge = el.querySelector(".badge");
  if (badge && job.kind === "training") badge.textContent = { character: "character", style: "style", addon: "add-on" }[job.train_kind] || "LoRA";
  else if (badge && job.kind === "video") badge.textContent = job.from_chat ? `chat · ${job.mode}` : job.mode;
  else if (badge && job.kind === "picture") badge.textContent = { image: "img2img", inpaint: "inpaint", edit: "edit", upscale: "upscaled", touchup: "touch-up" }[job.mode];
  else if (badge) badge.textContent = job.kind === "music" ? "music" : job.kind === "sound" ? "sound" : job.mode === "multiview" ? "multi-view" : job.style || "repaint";
  el.querySelector(".title").textContent = job.title;
  el.querySelector(".tags").textContent = (job.tags || []).filter((t) => t !== job.kind).slice(0, 4).join(" · ");
  { const tick = document.createElement("span"); tick.className = "tick"; tick.textContent = "✓"; el.append(tick); }
  const sub = el.querySelector(".sub");
  const detail = job.kind === "picture" ? [(job.pictures || []).length > 1 ? `${job.pictures.length} pictures` : null, job.size ? `${job.size[0]}×${job.size[1]}` : null].filter(Boolean).join(" · ")
    : job.kind === "training" ? `${job.count} pictures · ${job.steps} steps${job.minutes ? ` · ${job.minutes} min` : ""}`
    : job.kind === "model" ? job.quality : job.kind === "animation" ? `${(job.clips || []).length} moves` : job.length ? `${job.length} s` : "";
  sub.textContent = job.kind === "video" && job.state === "done" ? [job.length || job.duration ? `${job.length || job.duration} s clip` : null, vidMadeIn(job)].filter(Boolean).join(" · ")
    : job.state === "done" && job.kind === "training" ? detail
    : job.state === "done" ? `${detail}${job.seconds ? ` · ${job.seconds}s` : ""}${job.cleaned ? " · tidied" : ""}`
    : job.state === "failed" ? "Didn't finish" : job.stage || "Waiting";
  if (job.state === "failed") sub.classList.add("failed");
  el.querySelector(".x").onclick = async (e) => {
    e.stopPropagation();
    if (!confirm(job.kind === "video" ? `Archive “${job.title}”? It moves to the .removed folder beside Maeve's videos; nothing is deleted.`
      : job.kind === "training" ? `Archive “${job.title}”? Its job folder moves to outputs/lora-training/.removed; the installed LoRA stays in your pickers.`
      : job.kind === "picture" ? `Archive “${job.title}”? It moves to the archive folder (outputs/picture-studio/.removed); nothing is deleted.`
      : `Remove “${job.title}” from the studio? Its files move to the .removed folder; nothing is deleted.`)) return;
    await post("/api/action", { id: job.id, action: "remove" }).catch(() => {});
    state.jobs.delete(job.id); if (state.selected[state.section] === job.id) state.selected[state.section] = null; render();
  };
  return el;
}

// ----- gallery: hide it, and pick several to save, archive or delete -----
function setLibrary(open) {
  document.body.classList.toggle("no-library", !open);
  $("libraryOpen").classList.toggle("hidden", open);
  try { localStorage.setItem("studio-library", open ? "open" : "closed"); } catch (e) { /* private window */ }
}
$("libraryClose").onclick = () => setLibrary(false);
$("libraryOpen").onclick = () => setLibrary(true);
try { if (localStorage.getItem("studio-library") === "closed") setLibrary(false); } catch (e) { /* ignore */ }
function visibleJobs() {
  const kinds = KIND_OF[state.section];
  return [...state.jobs.values()].filter((j) => kinds.includes(j.kind) && inProfile(j) && matches(j));
}
const inProfile = (job) => job.kind !== "video" || job.profile === vid.profile;
function bulkNote(text) { $("bulkNote").textContent = text || ""; }
function renderBulk() {
  document.body.classList.toggle("picking", bulk.on);
  $("selectMode").classList.toggle("on", bulk.on);
  $("bulkBar").classList.toggle("hidden", !bulk.on);
  $("bulkCount").textContent = `${bulk.ids.size} selected`;
  ["bulkSave", "bulkArchive", "bulkDelete"].forEach((id) => { $(id).disabled = !bulk.ids.size; });
}
function setPicking(on) { bulk.on = on; bulk.ids.clear(); bulkNote(""); render(); }
function toggleTick(id) { bulk.ids.has(id) ? bulk.ids.delete(id) : bulk.ids.add(id); render(); }
$("selectMode").onclick = () => setPicking(!bulk.on);
$("bulkDone").onclick = () => setPicking(false);
$("bulkAll").onclick = () => { visibleJobs().forEach((j) => bulk.ids.add(j.id)); render(); };
$("bulkNone").onclick = () => { bulk.ids.clear(); render(); };
async function bulkRemove(action) {
  const ids = [...bulk.ids], n = ids.length, what = n === 1 ? "this one" : `these ${n}`;
  const ask = action === "archive"
    ? `Archive ${what}? They move to the archive folder (.removed next to them); nothing is deleted.`
    : `Delete ${what}? They go to the Windows Recycle Bin, so you can still restore them from there.`;
  if (!n || !confirm(ask)) return;
  bulkNote(action === "archive" ? "Archiving…" : "Moving to the Recycle Bin…");
  try {
    const { gone } = await post("/api/bulk", { ids, action });
    gone.forEach((id) => { state.jobs.delete(id); bulk.ids.delete(id); if (state.selected[state.section] === id) state.selected[state.section] = null; });
    const skipped = n - gone.length;
    bulkNote(`${action === "archive" ? "Archived" : "Deleted"} ${gone.length}.${skipped ? ` ${skipped} still working, so left alone.` : ""}`);
  } catch (error) { bulkNote(error.message); }
  render();
}
$("bulkArchive").onclick = () => bulkRemove("archive");
$("bulkDelete").onclick = () => bulkRemove("delete");
$("bulkSave").onclick = async () => {
  const ids = [...bulk.ids]; if (!ids.length) return;
  if (document.body.classList.contains("phone")) {  // on the phone: download them to the phone instead
    const files = ids.flatMap((id) => { const j = state.jobs.get(id); return j ? (j.pictures || (j.clip ? [j.clip] : [])).filter((name) => j.files[name]).map((name) => [j, name]) : []; });
    const ext = (name) => (name.match(/\.(\w+)$/) || [, "png"])[1].toLowerCase();
    // iPhone: one share sheet with every picture, so "Save Images" puts them all in Photos at once.
    if (navigator.canShare) {
      try {
        bulkNote("Getting the pictures ready…");
        const shared = await Promise.all(files.map(async ([j, name], i) => new File([await (await fetch(api(j.files[name]))).blob()],
          `${j.title.replace(/[^\w .-]+/g, "").trim() || "picture"}${files.length > 1 ? ` ${i + 1}` : ""}.${ext(name)}`, { type: ext(name) === "mp4" ? "video/mp4" : "image/png" })));
        if (navigator.canShare({ files: shared })) {
          bulkNote("Tap Save Images to put them in Photos.");
          try { await navigator.share({ files: shared }); }
          catch (error) {
            if (error.name !== "NotAllowedError") throw error;
            // Safari wants a fresh tap once the pictures have loaded: offer one.
            const again = document.createElement("button"); again.className = "ghost tiny";
            again.textContent = `Save ${shared.length} to Photos`;
            again.onclick = () => navigator.share({ files: shared }).then(() => bulkNote("Shared.")).catch(() => {});
            $("bulkNote").replaceChildren("Ready. ", again); return;
          }
          return bulkNote(`Shared ${shared.length} picture${shared.length === 1 ? "" : "s"}.`);
        }
      } catch (error) { if (error.name === "AbortError") return bulkNote(""); }
    }
    for (const [j, name] of files) {
      const a = document.createElement("a"); a.href = api(j.files[name]); a.download = `${j.title}${files.length > 1 ? ` ${name.replace(/\D/g, "")}` : ""}.${ext(name)}`;
      document.body.append(a); a.click(); a.remove(); await new Promise((r) => setTimeout(r, 400));
    }
    return bulkNote(`Downloading ${files.length} picture${files.length === 1 ? "" : "s"} to this phone.`);
  }
  bulkNote("Choose a folder in the window that opened…");
  try {
    const { folder } = await post("/api/pick-folder", {});
    if (!folder) return bulkNote("");
    const { copied } = await post("/api/bulk", { ids, action: "save", folder });
    bulkNote(`Saved ${copied} file${copied === 1 ? "" : "s"} to ${folder}`);
  } catch (error) { bulkNote(error.message); }
};

function matches(job) {
  const words = state.search.toLowerCase().split(/\s+/).filter(Boolean);
  const text = `${job.title} ${job.prompt || ""} ${(job.tags || []).join(" ")} ${job.style || ""}`.toLowerCase();
  return words.every((w) => text.includes(w));
}
$("search").oninput = () => { state.search = $("search").value; render(); };

function render() {
  const kinds = KIND_OF[state.section];
  const all = [...state.jobs.values()].filter((j) => kinds.includes(j.kind) && inProfile(j)).sort((a, b) => b.created - a.created);
  const jobs = all.filter(matches);
  $("cards").replaceChildren(...jobs.map(card));
  renderBulk();
  $("count").textContent = all.length ? (jobs.length === all.length ? `${all.length}` : `${jobs.length} of ${all.length}`) : "";
  let job = current();
  if (!job && all.length) { state.selected[state.section] = all[0].id; job = all[0]; }
  const done = job && job.state === "done";
  $("empty").classList.toggle("hidden", !!job);
  $("stageTitle").textContent = job ? job.title : "";
  $("actions").classList.toggle("hidden", !done);
  $$("#actions [data-show]").forEach((el) => el.classList.toggle("hidden", !job || !el.dataset.show.split(" ").includes(job.kind)));
  const working = job && busy(job);
  $("progress").classList.toggle("hidden", !working && !(job && job.state === "failed"));
  if (job && (working || job.state === "failed")) {
    const pct = job.state === "failed" ? 0 : job.progress || 0;
    $("ringBar").style.strokeDashoffset = 327 - 327 * pct / 100;
    $("percent").textContent = job.state === "failed" ? "!" : `${pct}%`;
    $("stageText").textContent = job.state === "failed" ? (job.error || "It didn't finish.") : job.stage;
    $("stop").textContent = job.state === "failed" ? "Try again" : "Stop";
    const shot = job.kind === "training" ? job.files["thumb.png"] : job.files["input.png"] && job.mode === "repaint" ? job.files["input.png"] : job.files["concept.png"] || job.files["picture-1.png"] || job.files["input.png"] || job.files["source-thumb.png"] || job.files["start.png"];
    $("concept").classList.toggle("hidden", !shot);
    if (shot && !$("concept").src.includes(shot)) $("concept").src = api(shot);
  }
  const audioJob = job && (job.kind === "sound" || job.kind === "music");
  $("soundStage").classList.toggle("hidden", !(done && audioJob));
  const animation = done && job.kind === "animation";
  ["clip", "pause", "clipSep"].forEach((id) => $(id).classList.toggle("hidden", !animation));
  if (done && audioJob) showAudio(job);
  else if (animation) showAnimation(job);
  else if (done && job.kind === "model") {
    const best = job.files["clean.glb"] || job.files["model.glb"] || job.files["shape.glb"];
    if (best) { $("download").href = api(best); $("download").download = `${job.title}.glb`; $("download").textContent = "Download .glb"; }
    $("downloadFbx").classList.add("hidden");
    load(best);
  }
  if (model && !(done && (job.kind === "model" || job.kind === "animation"))) clearModel();
  if (!audioJob) stopAudio();
  renderTags(job);
  if (state.section === "animations") renderPickModels();
  renderPictureStage(job, done);
  renderVideoStage(job, done);
  renderTrainStage(job, done);
}

function select(id) {
  const job = state.jobs.get(id);
  if (job && SECTION_OF[job.kind] !== state.section) setSection(SECTION_OF[job.kind]);
  if (state.selected[state.section] !== id) { pic.shown = 0; pic.zoom = false; }
  pic.editing = false;
  state.selected[state.section] = id; state.shown = null; render();
}
function upsert(job) { state.jobs.set(job.id, job); render(); }

$("stop").onclick = async () => {
  const job = current(); if (!job) return;
  if (job.state === "failed") { const { job: again } = await post("/api/action", { id: job.id, action: "again" }); upsert(again); select(again.id); }
  else await post("/api/action", { id: job.id, action: "stop" }).catch(() => {});
};

// ---------- actions ----------
let repaintQuality = "balanced";
$$("[data-rq]").forEach((b) => b.onclick = (e) => {
  e.preventDefault(); repaintQuality = b.dataset.rq; $$("[data-rq]").forEach((x) => x.classList.toggle("on", x === b));
});
$$("[data-act]").forEach((b) => b.onclick = async () => {
  const job = current(); if (!job) return;
  const action = b.dataset.act;
  try {
    if (action === "tidy") {
      const dialog = $("tidyDialog"); dialog.showModal();
      dialog.onclose = async () => {
        if (dialog.returnValue !== "ok") return;
        b.disabled = true; b.textContent = "Tidying…";
        try { await post("/api/action", { id: job.id, action, height: +$("height").value, faces: +$("faces").value }); state.shown = null; await refresh(); }
        catch (error) { alert(error.message); }
        finally { b.disabled = false; b.textContent = "Tidy for games"; }
      };
      return;
    }
    if (action === "repaint") {
      const { styles } = await (await fetch(api("/api/styles"))).json();
      if (!styles.length) { alert("There are no saved picture styles yet. Teach Maeve a style in chat first."); return; }
      $("styleSelect").replaceChildren(...styles.map((name) => { const o = document.createElement("option"); o.textContent = name; return o; }));
      const dialog = $("repaintDialog"); dialog.showModal();
      dialog.onclose = async () => {
        if (dialog.returnValue !== "ok") return;
        try {
          const { job: made } = await post("/api/generate", { kind: "model", mode: "repaint", source: job.id, style: $("styleSelect").value, quality: repaintQuality });
          upsert(made); select(made.id);
        } catch (error) { alert(error.message); }
      };
      return;
    }
    if (action === "animate") {
      state.character = job.id; state.glb = null; $("animName").value = job.title;
      setSection("animations"); return;
    }
    const result = await post("/api/action", { id: job.id, action });
    if (result.job) { upsert(result.job); select(result.job.id); }
  } catch (error) { alert(error.message); }
});

// ---------- create: pictures ----------
const pic = {
  mode: "text", image: null, imageSize: null, count: 1, width: 1024, height: 1024, preset: "Square",
  loras: [], options: null, shown: 0, editing: false, zoom: false, editKind: "general", scene: null,
  character: "maeve", look: "", cutifier: false, addons: {},
};
async function loadPictureOptions() {
  if (pic.options) return pic.options;
  const answer = await fetch(api("/api/picture-options")).catch(() => null);
  if (answer && answer.status === 403) { pictureLock(true); return null; }
  pictureLock(false);
  try { pic.options = await answer.json(); }
  catch { pic.options = { styles: [], loras: [], samplers: ["euler"], schedulers: ["simple"], presets: [], turbo: { steps: 8, cfg: 1, sampler: "euler", scheduler: "simple" } }; }
  const o = pic.options;
  const style = $("picStyle"), chosen = style.value;
  style.replaceChildren(new Option("None (photo)", ""), ...o.styles.map((s) => new Option(s.lora ? `${s.name}  ·  LoRA` : s.name, s.name)));
  style.value = chosen;
  $("picSampler").replaceChildren(...o.samplers.map((s) => new Option(s, s)));
  $("picScheduler").replaceChildren(...o.schedulers.map((s) => new Option(s, s)));
  $("picSampler").value = o.turbo.sampler; $("picScheduler").value = o.turbo.scheduler;
  renderPresets(); renderLoras(); renderSavedPresets(); renderTextFusion(); renderCharacters(); cutRow(); renderAddons();
  return o;
}
// On phone Maeve, Pictures follows the Secret PIN: locked, the tab shows how to unlock instead.
function pictureLock(locked) {
  document.body.classList.toggle("pictures-locked", locked);
  $("picLocked").classList.toggle("hidden", !locked);
}
// TextFusion: one of V1-V3 at 1.0, or none
function renderTextFusion() {
  const all = pic.options.textfusion || [];
  $("tfRow").classList.toggle("hidden", !all.length);
  $("tfPick").replaceChildren(...[{ file: "", label: "Off" }, ...all].map((t) => {
    const b = document.createElement("button"); b.textContent = t.label;
    b.className = (pic.textfusion || "") === t.file ? "on" : "";
    b.onclick = () => { pic.textfusion = t.file; renderTextFusion(); };
    return b;
  }));
}
// saved presets (custom/picture-presets.json)
function renderSavedPresets(chosen) {
  const select = $("picPreset"), keep = chosen ?? select.value;
  select.replaceChildren(new Option("No preset", ""), ...(pic.options.presets || []).map((p) => new Option(p.name, p.name)));
  select.value = (pic.options.presets || []).some((p) => p.name === keep) ? keep : "";
  $("presetDelete").disabled = !select.value;
}
$("picPreset").onchange = () => {
  const preset = (pic.options.presets || []).find((p) => p.name === $("picPreset").value);
  $("presetDelete").disabled = !preset;
  if (!preset) return;
  const job = { prompt: $("picPrompt").value, mode: pic.mode, settings: { ...preset, loras: preset.loras.map((l) => [l.file, l.strength]), strength: pictureSettings().strength } };
  const seed = $("picSeed").value; applySettings(job); $("picSeed").value = seed;
  if (preset.loras.length) $("loraFold").open = true;
};
$("presetSave").onclick = async () => {
  const name = prompt("Name this preset:", $("picPreset").value || "");
  if (!name) return;
  try { const data = await post("/api/picture-preset", { name, settings: pictureSettings() }); pic.options.presets = data.presets; renderSavedPresets(data.preset.name); }
  catch (e) { alert(e.message); }
};
$("presetDelete").onclick = async () => {
  const name = $("picPreset").value; if (!name || !confirm(`Take the preset “${name}” off the list? It's kept in custom/picture-presets-removed.json.`)) return;
  try { const data = await post("/api/picture-preset", { delete: name }); pic.options.presets = data.presets; renderSavedPresets(""); }
  catch (e) { alert(e.message); }
};
// Character: one at a time (No character, Maeve, ...), each with its approved portrait or an initial
function characterName(id) { return (pic.options?.characters || []).find((c) => c.id === id)?.name || (id === "maeve" ? "Maeve" : id); }
function renderCharacters() {
  const all = pic.options?.characters || [];
  if (pic.character && !all.some((c) => c.id === pic.character) && pic.options) pic.character = "";
  $("charPick").replaceChildren(...[{ id: "", name: "No character" }, ...all].map((c) => {
    const b = document.createElement("button");
    b.type = "button"; b.className = (pic.character || "") === c.id ? "on" : ""; b.title = c.trigger ? `${c.name} (trigger words “${c.trigger}”)` : c.name;
    const face = document.createElement(c.icon ? "img" : "i");
    face.className = "face";
    if (c.icon) { face.src = c.icon; face.alt = ""; } else face.textContent = c.id ? c.name[0] : "∅";
    const name = document.createElement("span"); name.textContent = c.name;
    b.append(face, name);
    b.onclick = () => { pic.character = c.id; pic.look = ""; renderCharacters(); };
    return b;
  }));
  renderLooks();
  maeveRow();
  iconUpdate();
}
// Look: a small toggle under the picker, only for a character with more than one look (Aria: Game / Realistic)
function renderLooks() {
  const looks = (pic.options?.characters || []).find((c) => c.id === pic.character)?.looks || [];
  if (!looks.some((l) => l.id === pic.look)) pic.look = looks[0]?.id || "";
  $("lookPick").classList.toggle("hidden", looks.length < 2);
  $("lookPick").replaceChildren(...looks.map((l) => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = l.label; b.title = `Trigger words “${l.trigger}”`; b.className = pic.look === l.id ? "on" : "";
    b.onclick = () => { pic.look = l.id; renderLooks(); };
    return b;
  }));
}
function maeveRow() {
  $("maeveStrengthRow").classList.toggle("hidden", !pic.character);
  $("charStrengthName").textContent = characterName(pic.character);
  $("maeveStrengthText").textContent = (+$("maeveStrength").value).toFixed(2);
}
$("maeveStrength").oninput = maeveRow;
// Cutifier: No / Yes with its own strength (off by default)
function cutRow() {
  $("cutRow").classList.toggle("hidden", pic.options ? !pic.options.cutifier : false);
  $$("[data-cut]").forEach((b) => b.classList.toggle("on", (b.dataset.cut === "1") === !!pic.cutifier));
  $("cutStrengthRow").classList.toggle("hidden", !pic.cutifier);
  $("cutStrengthText").textContent = (+$("cutStrength").value).toFixed(2);
}
$$("[data-cut]").forEach((b) => { b.onclick = () => { pic.cutifier = b.dataset.cut === "1"; cutRow(); }; });
$("cutStrength").oninput = cutRow;
// More add-ons like Cutifier (Puff, Slope): each No / Yes with its own strength, off by default
function addonState(a) {
  if (!pic.addons[a.id]) pic.addons[a.id] = { on: false, strength: a.strength };
  return pic.addons[a.id];
}
function renderAddons() {
  $("addonRows").replaceChildren(...(pic.options?.addons || []).map((a) => {
    const state = addonState(a);
    const row = document.createElement("div");
    row.innerHTML = `<div class="addon-title"><label class="label"></label></div><div class="segment small"><button type="button">No</button><button type="button">Yes</button></div>
      <div class="addon-strength"><label class="label"><span></span> strength <small></small></label><input type="range" min="0" max="${a.added ? 2 : 1.5}" step="0.05"></div>
      <p class="addon-fixed hidden"></p>`;
    const [title, label] = row.querySelectorAll("label");
    title.textContent = a.name; title.title = a.title + (a.trigger ? ` Adds “${a.trigger}” to the prompt.` : "");
    label.querySelector("span").textContent = a.name;
    if (a.added) {  // added with "Add a LoRA": a small x takes it off the list (the file stays installed)
      const x = document.createElement("button");
      x.type = "button"; x.className = "addon-remove"; x.textContent = "✕"; x.title = `Remove the ${a.name} add-on from this list`;
      x.onclick = () => removeAddon(a);
      row.querySelector(".addon-title").append(x);
    }
    const [no, yes] = row.querySelectorAll(".segment button");
    no.classList.toggle("on", !state.on); yes.classList.toggle("on", state.on);
    no.onclick = () => { state.on = false; renderAddons(); };
    yes.onclick = () => { state.on = true; renderAddons(); };
    const box = row.querySelector(".addon-strength"); box.classList.toggle("hidden", !state.on || a.fixed);
    if (a.fixed) { state.strength = a.strength; const note = row.querySelector(".addon-fixed"); note.textContent = `Yes = ${(+a.strength).toFixed(2)}`; note.classList.toggle("hidden", !state.on); }
    const range = row.querySelector("input"), text = label.querySelector("small");
    range.value = state.strength; text.textContent = (+state.strength).toFixed(2);
    range.oninput = () => { state.strength = +range.value; text.textContent = state.strength.toFixed(2); };
    return row;
  }));
}
// Add a LoRA (Dec 10): drop a .safetensors, Maeve checks what it is, then installs it as a Yes/No add-on
// (one strength, or with a slider) or as a style. Works offline; the same installer answers chat ("/lora ...").
const lora = { upload: null, mode: "slider", info: null };
function loraStatus(text, bad) { const p = $("loraStatus"); p.textContent = text || ""; p.classList.toggle("error", !!bad); }
function loraModeUI() {
  const character = lora.mode === "character";
  $$("[data-lmode]").forEach((b) => b.classList.toggle("on", b.dataset.lmode === lora.mode));
  $("loraStrengthLabel").textContent = lora.mode === "toggle" ? "Yes means" : lora.mode === "style" ? "Style strength" : "Slider starts at";
  $("loraStrengthText").textContent = (+$("loraStrength").value).toFixed(2);
  // a character's strength is the picker's own slider, so the form doesn't ask for one
  $("loraStrengthLabel").parentElement.classList.toggle("hidden", character);
  $("loraStrength").classList.toggle("hidden", character);
  $("loraTriggerHint").textContent = character
    ? (lora.info?.trigger ? "(starts the prompt when this character is picked)" : "(none in the file: type it if you know it, or the name is used)")
    : "(added to the prompt when it's on; blank = none)";
  $("loraInstall").textContent = character ? "Add character" : "Install";
}
$$("[data-lmode]").forEach((b) => b.onclick = () => {
  lora.mode = b.dataset.lmode;
  $("loraStrength").value = lora.mode === "toggle" || lora.mode === "character" ? 1 : 0.8; loraModeUI();
});
// The form sits under whichever box the file was dropped on: "Add a character" (by the picker) or "Add a LoRA"
function loraPlace(character) {
  const box = character ? $("charAdd") : $("loraAdd");
  box.insertBefore($("loraForm"), character ? $("iconDraw") : null);
  box.insertBefore($("loraStatus"), character ? $("iconDraw") : null);
}
$("loraStrength").oninput = loraModeUI;
function loraReset() {
  lora.upload = null; lora.info = null; $("loraForm").classList.add("hidden");
  const drop = $("loraDrop"); drop.classList.remove("busy");
  drop.querySelector(".drop-text").innerHTML = "<b>＋ Add a LoRA</b> <small>drop a .safetensors file here, or click</small>";
  $("charDrop").classList.remove("busy");
  $("charDrop").querySelector(".drop-text").innerHTML = "<b>＋ Add a character</b> <small>drop a character LoRA here, or click</small>";
}
function takeLora(file, character = false) {
  if (!file) return;
  loraPlace(character);
  if (!/\.safetensors$/i.test(file.name)) { loraStatus("That isn't a .safetensors LoRA file.", true); return; }
  if (lora.upload) post("/api/lora-cancel", { file: lora.upload }).catch(() => {});
  loraReset(); loraStatus("");
  const drop = character ? $("charDrop") : $("loraDrop"); drop.classList.add("busy");
  const text = drop.querySelector(".drop-text");
  const xhr = new XMLHttpRequest();
  xhr.open("POST", api("/api/lora-upload"));
  xhr.setRequestHeader("X-File-Name", encodeURIComponent(file.name));
  xhr.setRequestHeader("Content-Type", "application/octet-stream");
  xhr.upload.onprogress = (e) => { if (e.lengthComputable) text.innerHTML = `<b>Sending ${file.name}</b> <small>${Math.round(100 * e.loaded / e.total)}%</small>`; };
  xhr.upload.onload = () => { text.innerHTML = `<b>Checking ${file.name}…</b>`; };
  xhr.onerror = () => { loraReset(); loraStatus("The upload failed. Try again.", true); };
  xhr.onload = () => {
    let data = {}; try { data = JSON.parse(xhr.responseText); } catch {}
    if (xhr.status !== 200) { loraReset(); loraStatus(data.error || `Upload failed (${xhr.status})`, true); return; }
    const i = data.info; lora.upload = data.upload; lora.info = i;
    text.innerHTML = `<b>${file.name}</b>`;
    $("loraInfo").textContent = `Krea 2 LoRA ✓ · ${i.size_mb} MB · rank ${i.rank ?? "?"} · ${Math.round(i.matched * 100)}% of its ${i.layers} layers match Maeve's picture model` +
      (i.trainer ? ` · ${i.trainer}` : "") + (i.trigger ? ` · trigger found: “${i.trigger}”` : " · no trigger word in the file");
    $("loraName").value = i.name || ""; $("loraTrigger").value = i.trigger || "";
    lora.mode = character ? "character" : "slider"; $("loraStrength").value = character ? 1 : 0.8; loraModeUI();
    $("loraForm").classList.remove("hidden"); $("loraName").focus();
  };
  xhr.send(file);
}
const loraDrop = $("loraDrop");
loraDrop.onclick = () => $("loraFile").click();
loraDrop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") loraDrop.click(); };
loraDrop.ondragover = (e) => { e.preventDefault(); loraDrop.classList.add("over"); };
loraDrop.ondragleave = () => loraDrop.classList.remove("over");
loraDrop.ondrop = (e) => { e.preventDefault(); loraDrop.classList.remove("over"); takeLora(e.dataTransfer.files[0]); };
$("loraFile").onchange = (e) => { takeLora(e.target.files[0], lora.forCharacter); lora.forCharacter = false; e.target.value = ""; };
const charDrop = $("charDrop");
charDrop.onclick = () => { lora.forCharacter = true; $("loraFile").click(); };
charDrop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") charDrop.click(); };
charDrop.ondragover = (e) => { e.preventDefault(); charDrop.classList.add("over"); };
charDrop.ondragleave = () => charDrop.classList.remove("over");
charDrop.ondrop = (e) => { e.preventDefault(); charDrop.classList.remove("over"); takeLora(e.dataTransfer.files[0], true); };
loraDrop.addEventListener("click", () => { lora.forCharacter = false; }, true);
// The new character's icon (Dec 12): Maeve draws a portrait with its trigger word; Approve makes it the picker icon,
// Retry draws another with a new seed, Later keeps the letter (the portrait stays in the gallery either way).
const icon = { character: "", job: "" };
async function startIcon(character, retry = false) {
  icon.character = character; icon.job = "";
  $("iconReview").classList.remove("hidden"); $("iconText").textContent = "Starting the portrait…";
  try { const data = await post("/api/character-portrait", { character, retry }); icon.job = data.job.id; state.jobs.set(data.job.id, data.job); }
  catch (error) { $("iconText").textContent = error.message; }
  iconUpdate();
}
function iconUpdate() {
  const chosen = (pic.options?.characters || []).find((c) => c.id === pic.character);
  $("iconDraw").classList.toggle("hidden", !chosen || !!chosen.icon || !!icon.character || !!lora.upload);
  if (!icon.character) { $("iconReview").classList.add("hidden"); return; }
  const job = state.jobs.get(icon.job), name = characterName(icon.character);
  const picture = job && job.state === "done" ? (job.pictures || []).find((p) => job.files[p]) : "";
  const img = $("iconImg");
  if (picture) { const src = api(job.files[picture]); if (img.dataset.src !== src) { img.src = src; img.dataset.src = src; } }
  img.classList.toggle("hidden", !picture);
  $("iconBar").classList.toggle("hidden", !!picture || job?.state === "failed");
  $("iconBar").querySelector("i").style.width = `${job?.progress || 0}%`;
  const trigger = (pic.options?.characters || []).find((c) => c.id === icon.character)?.trigger || name;
  $("iconText").textContent = picture ? `${name}'s portrait, drawn with “${trigger}”. Use it as the icon?`
    : job?.state === "failed" ? `The portrait didn't finish${job.error ? `: ${job.error}` : ""}. Retry?`
    : job ? `Drawing ${name}'s portrait… ${job.stage || "waiting for the GPU"}` : $("iconText").textContent;
  $("iconApprove").disabled = !picture;
  $("iconRetry").disabled = !!job && !picture && job.state !== "failed";
}
$("iconDraw").onclick = () => startIcon(pic.character);
$("iconRetry").onclick = () => startIcon(icon.character, true);
$("iconLater").onclick = () => { icon.character = ""; icon.job = ""; iconUpdate(); };
$("iconApprove").onclick = async () => {
  const job = state.jobs.get(icon.job); if (!job) return;
  $("iconApprove").disabled = true;
  try {
    await post("/api/character-icon", { id: job.id, picture: (job.pictures || [])[0] || "" });
    loraStatus(`${characterName(icon.character)}'s icon is set.`);
    icon.character = ""; icon.job = ""; await reloadPictureOptions();
  } catch (error) { $("iconText").textContent = error.message; $("iconApprove").disabled = false; }
};
$("loraCancel").onclick = () => { if (lora.upload) post("/api/lora-cancel", { file: lora.upload }).catch(() => {}); loraReset(); loraStatus(""); };
async function reloadPictureOptions() { pic.options = null; await loadPictureOptions(); }
$("loraInstall").onclick = async () => {
  const button = $("loraInstall"); button.disabled = true; loraStatus("Installing…");
  try {
    const result = await post("/api/lora-install", { file: lora.upload, mode: lora.mode, name: $("loraName").value.trim(),
      strength: +$("loraStrength").value, trigger: $("loraTrigger").value.trim() });
    loraReset(); await reloadPictureOptions();
    if (result.mode === "character") {  // picked at once, and Maeve starts drawing its icon
      pic.character = result.id; pic.look = ""; renderCharacters(); loraStatus(result.message); startIcon(result.id);
      return;
    }
    if (result.mode !== "style") pic.addons[result.id] = { on: false, strength: result.strength };
    renderAddons(); loraStatus(result.message);
  } catch (error) { loraStatus(error.message, true); }
  finally { button.disabled = false; }
};
async function removeAddon(a) {
  if (!confirm(`Take ${a.name} off the add-on list? The LoRA file stays installed, and you can add it again any time.`)) return;
  try { const r = await post("/api/lora-remove", { id: a.id }); delete pic.addons[a.id]; await reloadPictureOptions(); loraStatus(r.message); }
  catch (error) { loraStatus(error.message, true); }
}
function renderPresets() {
  const box = $("presets");
  box.replaceChildren(...(pic.options.sizes || []).map((p) => {
    const b = document.createElement("button");
    const scale = 22 / Math.max(p.width, p.height);
    b.innerHTML = `<i class="shape" style="width:${Math.round(p.width * scale)}px;height:${Math.round(p.height * scale)}px"></i><span></span><small>${p.width}×${p.height}</small>`;
    b.querySelector("span").textContent = p.label;
    b.className = pic.preset === p.label ? "on" : "";
    b.onclick = () => { pic.preset = p.label; setSize(p.width, p.height, true); };
    return b;
  }));
}
function setSize(width, height, fromPreset) {
  pic.width = Math.round(width); pic.height = Math.round(height);
  $("picWidth").value = pic.width; $("picHeight").value = pic.height;
  if (!fromPreset) pic.preset = (pic.options?.sizes || []).find((p) => p.width === pic.width && p.height === pic.height)?.label || null;
  sizeText(); if (pic.options) renderPresets();
}
function sizeText() {
  const matching = (pic.mode === "image" || pic.mode === "edit") && $("matchInput").checked && pic.imageSize;
  const [w, h] = matching ? pic.imageSize : [pic.width, pic.height];
  $("sizeText").textContent = pic.mode === "inpaint" ? "same as your picture" : `${w} × ${h}${matching ? " (your picture)" : ""}`;
  $("customSize").classList.toggle("off", !!matching);
  $("presets").classList.toggle("hidden", pic.mode === "inpaint" || !!matching);
  $("customSize").classList.toggle("hidden", pic.mode === "inpaint");
}
$("picWidth").onchange = () => setSize(+$("picWidth").value || 1024, pic.height);
$("picHeight").onchange = () => setSize(pic.width, +$("picHeight").value || 1024);
$("swapSize").onclick = () => setSize(pic.height, pic.width);
$("matchInput").onchange = sizeText;

function setPictureMode(mode) {
  pic.mode = mode;
  $$("[data-pmode]").forEach((x) => x.classList.toggle("active", x.dataset.pmode === mode));
  $("picSource").classList.toggle("hidden", mode === "text");
  $$("[data-pshow]").forEach((el) => el.classList.toggle("hidden", el.dataset.pshow !== mode));
  $("matchRow").classList.toggle("hidden", mode !== "image" && mode !== "edit");
  $("picPromptLabel").textContent = { inpaint: "What goes in the painted area", image: "Describe the new picture",
    edit: pic.editKind === "identity" ? "The new scene, pose or outfit" : "What to change" }[mode] || "Describe the picture";
  $("picPrompt").placeholder = mode === "edit" ? (pic.editKind === "identity" ? "She's standing on a beach at sunset in a white sundress, full body"
    : "Change her sweater to a red silk dress") : "Golden hour on a cliffside garden above the sea, wildflowers, soft wind, cinematic light";
  pic.editing = mode === "inpaint" && !!pic.image;
  sizeText(); render();
}
$$("[data-pmode]").forEach((t) => t.onclick = () => setPictureMode(t.dataset.pmode));

function setPictureInput(data, name) {
  pic.image = data;
  const img = new Image();
  img.onload = () => {
    pic.imageSize = [img.naturalWidth, img.naturalHeight];
    const slot = $("picDrop");
    slot.querySelector("img").src = data; slot.querySelector("img").classList.remove("hidden");
    slot.querySelector(".drop-text").classList.add("hidden");
    resetMask(); sizeText();
    pic.editing = pic.mode === "inpaint"; render();
  };
  img.src = data;
  if (name && !$("picName").value) $("picName").value = name;
}
function takePictureInput(file) {
  if (!file || !file.type.startsWith("image/")) return;
  readFile(file, (data) => setPictureInput(data, file.name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ")));
}
const picDrop = $("picDrop");
picDrop.onclick = () => { if (pic.image && pic.mode === "inpaint" && !pic.editing) { pic.editing = true; render(); return; } $("picFile").click(); };
picDrop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") picDrop.click(); };
picDrop.ondragover = (e) => { e.preventDefault(); picDrop.classList.add("over"); };
picDrop.ondragleave = () => picDrop.classList.remove("over");
picDrop.ondrop = (e) => { e.preventDefault(); picDrop.classList.remove("over"); takePictureInput(e.dataTransfer.files[0]); };
$("picFile").onchange = (e) => { takePictureInput(e.target.files[0]); e.target.value = ""; };

$$("[data-ekind]").forEach((b) => b.onclick = () => {
  pic.editKind = b.dataset.ekind; $$("[data-ekind]").forEach((x) => x.classList.toggle("on", x === b));
  $("sceneRow").classList.toggle("hidden", pic.editKind !== "identity"); setPictureMode("edit");
});
function takeScene(file) {
  if (!file || !file.type.startsWith("image/")) return;
  readFile(file, (data) => {
    pic.scene = data; const drop = $("sceneDrop"); drop.classList.add("loaded");
    drop.querySelector(".drop-text").innerHTML = `<img alt="">`; drop.querySelector("img").src = data;
    drop.title = "Scene picture (right-click to take it off)";
  });
}
const sceneDrop = $("sceneDrop");
sceneDrop.onclick = () => $("sceneFile").click();
sceneDrop.oncontextmenu = (e) => { e.preventDefault(); pic.scene = null; sceneDrop.classList.remove("loaded"); sceneDrop.querySelector(".drop-text").innerHTML = "<b>Drop a scene picture</b>"; };
sceneDrop.ondragover = (e) => { e.preventDefault(); sceneDrop.classList.add("over"); };
sceneDrop.ondragleave = () => sceneDrop.classList.remove("over");
sceneDrop.ondrop = (e) => { e.preventDefault(); sceneDrop.classList.remove("over"); takeScene(e.dataTransfer.files[0]); };
$("sceneFile").onchange = (e) => { takeScene(e.target.files[0]); e.target.value = ""; };
$("editStrength").oninput = () => { $("editStrengthText").textContent = (+$("editStrength").value).toFixed(2); };
$("refBoost").oninput = () => { $("refBoostText").textContent = (+$("refBoost").value).toFixed(2); };
$("strength").oninput = () => { $("strengthText").textContent = `${(+$("strength").value).toFixed(2)} · how much it changes`; };
$("inpaintStrength").oninput = () => { $("inpaintText").textContent = (+$("inpaintStrength").value).toFixed(2); };
$("keepPose").onchange = () => $("poseRow").classList.toggle("hidden", !$("keepPose").checked);
$("poseStrength").oninput = () => { $("poseText").textContent = (+$("poseStrength").value).toFixed(2); };
$$("[data-count]").forEach((b) => b.onclick = () => { pic.count = +b.dataset.count; $$("[data-count]").forEach((x) => x.classList.toggle("on", x === b)); });
function cfgChanged() {
  const cfg = +$("picCfg").value;
  $("cfgText").textContent = cfg.toFixed(1);
  $("picNegative").disabled = cfg <= 1;
  $("negativeState").textContent = cfg <= 1 ? "(off at guidance 1.0)" : "(on)";
}
$("picCfg").oninput = cfgChanged;
$("picSteps").oninput = () => { $("stepsText").textContent = $("picSteps").value; };
$("picDefaults").onclick = () => {
  const t = pic.options?.turbo || { steps: 8, cfg: 1, sampler: "euler", scheduler: "simple" };
  $("picSteps").value = t.steps; $("picCfg").value = t.cfg; $("picSampler").value = t.sampler; $("picScheduler").value = t.scheduler;
  $("picSteps").oninput(); cfgChanged();
};
$("seedDice").onclick = () => { $("picSeed").value = Math.floor(Math.random() * 4294967295); };
$("seedClear").onclick = () => { $("picSeed").value = ""; };
$("seedLast").onclick = () => {
  const job = current(); const seed = job && job.seeds && job.seeds[pic.shown];
  if (seed != null) { $("picSeed").value = seed; $("advancedFold").open = true; }
};

// LoRA stack
function renderLoras() {
  const box = $("loraRows"), all = pic.options?.loras || [];
  $("loraCount").textContent = pic.loras.length ? `${pic.loras.length} on` : all.length ? `${all.length} available` : "none found";
  $("addLora").disabled = !all.length || pic.loras.length >= 6;
  box.replaceChildren(...pic.loras.map((item, index) => {
    const row = document.createElement("div"); row.className = "lora-row";
    const select = document.createElement("select"); select.className = "field";
    select.append(...all.map((l) => new Option(l.label, l.file)));
    select.value = item.file; select.onchange = () => { item.file = select.value; };
    const x = document.createElement("button"); x.className = "x2"; x.textContent = "×"; x.title = "Take this LoRA off";
    x.onclick = () => { pic.loras.splice(index, 1); renderLoras(); };
    const strength = document.createElement("div"); strength.className = "strength";
    strength.innerHTML = `<input type="range" min="-2" max="2" step="0.05"><span></span>`;
    const range = strength.querySelector("input"), text = strength.querySelector("span");
    range.value = item.strength; text.textContent = (+item.strength).toFixed(2);
    range.oninput = () => { item.strength = +range.value; text.textContent = item.strength.toFixed(2); };
    row.append(select, x, strength); return row;
  }));
}
$("addLora").onclick = () => {
  const all = pic.options?.loras || []; if (!all.length) return;
  const unused = all.find((l) => !pic.loras.some((x) => x.file === l.file)) || all[0];
  pic.loras.push({ file: unused.file, strength: 0.8 }); renderLoras();
};

function pictureSettings() {
  return {
    character: pic.character || "", look: pic.look || "", character_strength: +$("maeveStrength").value, maeve: pic.character === "maeve", maeve_strength: +$("maeveStrength").value,
    cutifier: !!pic.cutifier, cutifier_strength: +$("cutStrength").value,
    addons: Object.fromEntries(Object.entries(pic.addons).map(([id, a]) => [id, { on: !!a.on, strength: +a.strength }])), style: $("picStyle").value, loras: pic.loras.map((l) => ({ ...l })),
    width: pic.width, height: pic.height, match_input: $("matchInput").checked, count: pic.count,
    seed: $("picSeed").value === "" ? null : +$("picSeed").value,
    steps: +$("picSteps").value, cfg: +$("picCfg").value, sampler: $("picSampler").value, scheduler: $("picScheduler").value,
    negative: $("picNegative").value.trim(),
    strength: pic.mode === "inpaint" ? +$("inpaintStrength").value : +$("strength").value,
    keep_pose: $("keepPose").checked, pose_strength: +$("poseStrength").value,
    textfusion: pic.textfusion || "",
    edit_kind: pic.editKind, edit_strength: +$("editStrength").value, ref_boost: +$("refBoost").value,
  };
}
function applySettings(job) {
  const s = job.settings || {};
  const mode = ["text", "image", "inpaint", "edit"].includes(job.mode) ? job.mode : "text";
  if (s.edit_kind) { document.querySelector(`[data-ekind="${s.edit_kind}"]`)?.click(); $("editStrength").value = s.edit_strength ?? 1; $("refBoost").value = s.ref_boost ?? 1; $("editStrength").oninput(); $("refBoost").oninput(); }
  $("picPrompt").value = job.prompt || "";
  if ("character" in s || "maeve" in s) {  // a preset without a character keeps whoever is picked
    pic.character = s.character ?? (s.maeve ? "maeve" : ""); pic.look = s.look || "";
    $("maeveStrength").value = s.character_strength ?? s.maeve_strength ?? 1;
  }
  $("picStyle").value = s.style || "";
  if (pic.options) renderCharacters(); else maeveRow();
  pic.cutifier = !!s.cutifier; $("cutStrength").value = s.cutifier_strength ?? 0.5; cutRow();
  pic.addons = Object.fromEntries(Object.entries(s.addons || {}).filter(([, a]) => a.on).map(([id, a]) => [id, { on: !!a.on, strength: +a.strength }]));  // off ones start at their default when picked
  if (pic.options) renderAddons();
  pic.textfusion = s.textfusion || ""; if (pic.options) renderTextFusion();
  pic.loras = (s.loras || []).map(([file, strength]) => ({ file, strength }));
  if (s.width) setSize(s.width, s.height);
  $("matchInput").checked = s.match_input !== false;
  const count = [1, 2, 4, 8].includes(s.count) ? s.count : 1;
  $$("[data-count]").forEach((x) => x.classList.toggle("on", +x.dataset.count === count)); pic.count = count;
  $("picSeed").value = job.seeds && job.seeds.length ? job.seeds[pic.shown] ?? job.seeds[0] : "";
  if (s.steps) { $("picSteps").value = s.steps; $("picCfg").value = s.cfg; $("picSampler").value = s.sampler; $("picScheduler").value = s.scheduler; }
  $("picNegative").value = s.negative || "";
  if (s.strength) { $("strength").value = s.strength; $("inpaintStrength").value = Math.max(0.5, s.strength); }
  $("keepPose").checked = !!s.keep_pose; $("poseStrength").value = s.pose_strength || 0.6;
  ["strength", "inpaintStrength", "poseStrength", "picSteps"].forEach((id) => $(id).oninput());
  $("keepPose").onchange(); cfgChanged(); renderLoras();
  if (s.loras && s.loras.length) $("loraFold").open = true;
  setPictureMode(mode);
}

// "Generate each" (Dec 10, the user): one picture per choice of Character or Prompt following, in one group like copies
async function generatePicture(button, each) {
  const error = document.querySelector('[data-error="picture"]');
  const settings = pictureSettings();
  if (each) settings.each = each;
  const body = { kind: "picture", mode: pic.mode, prompt: $("picPrompt").value.trim(), name: $("picName").value.trim(), settings };
  if (pic.mode !== "text") {
    if (!pic.image) { error.textContent = "Drop in a picture to start from."; return; }
    body.image = pic.image;
  }
  if (pic.mode === "edit" && pic.editKind === "identity" && pic.scene) body.scene = pic.scene;
  if (pic.mode === "inpaint") {
    body.mask = maskData();
    if (!body.mask) { error.textContent = "Paint over the part to redraw first."; pic.editing = true; render(); return; }
  }
  if (await generate("picture", body, button, error)) { $("picName").value = ""; pic.editing = false; pic.shown = 0; render(); }
}
document.querySelector('[data-generate="picture"]').onclick = (e) => generatePicture(e.currentTarget, "");
$$("[data-each]").forEach((b) => b.onclick = () => generatePicture(b, b.dataset.each));
// Dec 10 (The user): no length limit on the prompt. Every word reaches Krea 2 (ComfyUI never cuts it); past about
// 400 words (~512 tokens, what Krea 2 learned on) a note says to lead with what matters most.
let picPromptSeen = null;
function countPicPrompt() {
  const text = $("picPrompt").value;
  if (text === picPromptSeen) return;
  picPromptSeen = text;
  const words = text.split(/\s+/).filter(Boolean).length, note = $("picPromptCount");
  note.classList.toggle("hidden", words < 150);
  note.textContent = `${words.toLocaleString()} words` + (words > 400
    ? " · all of it is used. Krea 2 learned on prompts up to about 400 words, so put the most important details first." : "");
}
$("picPrompt").addEventListener("input", countPicPrompt);
setInterval(countPicPrompt, 700);  // also catches prompts filled in from presets, reruns and Generate prompt
$("picPrompt").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) document.querySelector('[data-generate="picture"]').click(); };

// Inpaint mask painting
const paint = $("paintCanvas"), paintCtx = paint.getContext("2d");
let erasing = false, strokes = [], painting = false, last = null;
function resetMask() {
  if (!pic.imageSize) return;
  [paint.width, paint.height] = pic.imageSize; strokes = [];
  paintCtx.clearRect(0, 0, paint.width, paint.height);
  $("paintImage").src = pic.image;
}
function fitEditor() {
  if (!pic.imageSize) return;
  const box = $("picEditor"), tools = box.querySelector(".paint-tools");
  const w = box.clientWidth, h = box.clientHeight - tools.offsetHeight - 10;
  const scale = Math.min(w / pic.imageSize[0], h / pic.imageSize[1]);
  $("picPaint").style.width = `${Math.floor(pic.imageSize[0] * scale)}px`;
  $("picPaint").style.height = `${Math.floor(pic.imageSize[1] * scale)}px`;
}
addEventListener("resize", fitEditor);
function point(e) {
  const r = paint.getBoundingClientRect();
  return [(e.clientX - r.left) * paint.width / r.width, (e.clientY - r.top) * paint.height / r.height];
}
function brushWidth() { return +$("brushSize").value * paint.width / Math.max(paint.getBoundingClientRect().width, 1); }
function dab(from, to) {
  paintCtx.globalCompositeOperation = erasing ? "destination-out" : "source-over";
  paintCtx.strokeStyle = paintCtx.fillStyle = "#ff6fd8"; paintCtx.lineCap = "round"; paintCtx.lineWidth = brushWidth();
  paintCtx.beginPath(); paintCtx.moveTo(...from); paintCtx.lineTo(...to); paintCtx.stroke();
}
paint.onpointerdown = (e) => {
  painting = true; paint.setPointerCapture(e.pointerId);
  strokes.push(paintCtx.getImageData(0, 0, paint.width, paint.height)); if (strokes.length > 20) strokes.shift();
  last = point(e); dab(last, last);
};
paint.onpointermove = (e) => { if (!painting) return; const p = point(e); dab(last, p); last = p; };
paint.onpointerup = paint.onpointercancel = () => { painting = false; };
$("brushTool").onclick = () => { erasing = false; $("brushTool").classList.add("on"); $("eraseTool").classList.remove("on"); };
$("eraseTool").onclick = () => { erasing = true; $("eraseTool").classList.add("on"); $("brushTool").classList.remove("on"); };
$("paintUndo").onclick = () => { const prev = strokes.pop(); if (prev) paintCtx.putImageData(prev, 0, 0); };
$("paintClear").onclick = () => { strokes.push(paintCtx.getImageData(0, 0, paint.width, paint.height)); paintCtx.clearRect(0, 0, paint.width, paint.height); };
$("paintInvert").onclick = () => {
  const data = paintCtx.getImageData(0, 0, paint.width, paint.height); strokes.push(paintCtx.getImageData(0, 0, paint.width, paint.height));
  for (let i = 0; i < data.data.length; i += 4) {
    const on = data.data[i + 3] > 0;
    data.data[i] = 255; data.data[i + 1] = 111; data.data[i + 2] = 216; data.data[i + 3] = on ? 0 : 255;
  }
  paintCtx.putImageData(data, 0, 0);
};
addEventListener("keydown", (e) => {
  if (state.section === "pictures" && pic.editing && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); $("paintUndo").click(); }
});
function maskData() {
  if (!paint.width) return null;
  const source = paintCtx.getImageData(0, 0, paint.width, paint.height);
  const out = document.createElement("canvas"); out.width = paint.width; out.height = paint.height;
  const ctx = out.getContext("2d"), data = ctx.createImageData(out.width, out.height);
  let any = false;
  for (let i = 0; i < data.data.length; i += 4) {
    const v = source.data[i + 3] > 20 ? 255 : 0; any ||= v > 0;
    data.data[i] = data.data[i + 1] = data.data[i + 2] = v; data.data[i + 3] = 255;
  }
  if (!any) return null;
  ctx.putImageData(data, 0, 0); return out.toDataURL("image/png");
}

// the picture on stage
function showPicture(job) {
  const pictures = (job.pictures || []).filter((name) => job.files[name]);
  if (pic.shown >= pictures.length) pic.shown = 0;
  const name = pictures[pic.shown];
  const main = $("picMain");
  if (name) { const url = api(job.files[name]); if (main.dataset.url !== url) { main.dataset.url = url; main.src = url; } }
  $("picView").classList.toggle("zoom", pic.zoom);
  const strip = $("picStrip");
  strip.replaceChildren(...(pictures.length > 1 ? pictures : []).map((n, i) => {
    const b = document.createElement("button"); b.className = i === pic.shown ? "on" : ""; b.title = job.labels?.[i] || (job.seeds?.[i] != null ? `Seed ${job.seeds[i]}` : n);
    b.innerHTML = `<img alt="">`; b.querySelector("img").src = api(job.files[n]);
    if (job.labels?.[i]) { const tag = document.createElement("span"); tag.textContent = job.labels[i]; b.append(tag); }
    b.onclick = () => { pic.shown = i; render(); };
    return b;
  }));
  const s = job.settings || {}, label = job.labels?.[pic.shown] || "";
  const bits = [label && s.each ? `<b>${label}</b>` : null, job.size ? `${job.size[0]} × ${job.size[1]}` : null, job.seeds?.[pic.shown] != null ? `seed <b>${job.seeds[pic.shown]}</b>` : null,
    { text: "text to image", image: "image to image", inpaint: "inpaint", edit: s.edit_kind === "identity" ? "identity edit" : "edit", upscale: `upscaled ${job.factor || ""}×`, touchup: "face & hair touch-up" }[job.mode],
    s.each === "character" ? null : s.character ? characterName(s.character) + (s.look ? ` (${s.look})` : "") : s.maeve ? "Maeve" : null, s.cutifier ? `Cutifier ${(+s.cutifier_strength).toFixed(2)}` : null,
    ...Object.entries(s.addons || {}).filter(([, a]) => a.on).map(([id, a]) => `${(pic.options?.addons || []).find((x) => x.id === id)?.name || id} ${(+a.strength).toFixed(2)}`), s.style || null, s.each === "textfusion" ? null : s.textfusion ? `TextFusion ${s.textfusion.replace(/^TextFusion|\.safetensors$/g, "")}` : null, (s.loras || []).length ? `${s.loras.length} LoRA${s.loras.length > 1 ? "s" : ""}` : null,
    job.mode !== "upscale" && job.mode !== "touchup" && s.steps ? `${s.steps} steps · cfg ${s.cfg} · ${s.sampler}/${s.scheduler}` : null,
    job.seconds ? `made in ${job.seconds} s` : null, job.note || null];
  $("picMeta").innerHTML = bits.filter(Boolean).join(" · ");
  if (name) { $("download").href = api(job.files[name]); $("download").download = `${job.title}${pictures.length > 1 ? ` ${pic.shown + 1}` : ""}.png`; $("download").textContent = "Download"; }
  $$("[data-needs-maeve]").forEach((b) => b.classList.toggle("hidden", !s.maeve));
}
$("picMain").onclick = () => { pic.zoom = !pic.zoom; render(); };
addEventListener("keydown", (e) => {
  if (state.section !== "pictures" || pic.editing || /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName)) return;
  const job = current(); const n = (job?.pictures || []).length;
  if (n > 1 && (e.key === "ArrowRight" || e.key === "ArrowLeft")) { pic.shown = (pic.shown + (e.key === "ArrowRight" ? 1 : n - 1)) % n; render(); }
});
function renderPictureStage(job, done) {
  const editing = state.section === "pictures" && pic.mode === "inpaint" && pic.editing && !!pic.image;
  const showing = state.section === "pictures" && (editing || (done && job.kind === "picture"));
  $("pictureStage").classList.toggle("hidden", !showing);
  $("pictureStage").classList.toggle("editing", editing);
  $("picEditor").classList.toggle("hidden", !editing);
  $("picView").classList.toggle("hidden", editing);
  $("picStrip").classList.toggle("hidden", editing); $("picMeta").classList.toggle("hidden", editing);
  if (editing) {
    $("empty").classList.add("hidden"); $("progress").classList.add("hidden"); $("actions").classList.add("hidden");
    $("stageTitle").textContent = "Paint the part to redraw";
    requestAnimationFrame(fitEditor);
  } else if (showing) showPicture(job);
}

// picture actions
$$("[data-pact]").forEach((b) => b.onclick = async () => {
  const job = current(); if (!job || job.kind !== "picture") return;
  const name = (job.pictures || [])[pic.shown];
  const act = b.dataset.pact;
  try {
    if (act === "upscale2" || act === "upscale4" || act === "touchup") {
      const mode = act === "touchup" ? "touchup" : "upscale";
      const { job: made } = await post("/api/generate", { kind: "picture", mode, source: job.id, picture: name, settings: { factor: act === "upscale4" ? 4 : 2 } });
      upsert(made); select(made.id); return;
    }
    if (act === "reuse") {
      const mode = ["upscale", "touchup"].includes(job.mode) ? "text" : job.mode;
      applySettings({ ...job, mode });
      if (mode !== "text" && job.files["input.png"]) readFile(await (await fetch(api(job.files["input.png"]))).blob(), (url) => setPictureInput(url));
      return;
    }
    const data = await (await fetch(api(job.files[name]))).blob();
    readFile(data, (url) => {
      setPictureMode(act === "inpaint" ? "inpaint" : act === "edit" ? "edit" : "image");
      setPictureInput(url);
      pic.character = (job.settings || {}).character ?? ((job.settings || {}).maeve ? "maeve" : ""); pic.look = (job.settings || {}).look || ""; $("picStyle").value = (job.settings || {}).style || ""; renderCharacters();
      if (act === "edit") $("picPrompt").value = "";
      else if (!$("picPrompt").value) $("picPrompt").value = job.prompt || "";
    });
  } catch (error) { alert(error.message); }
});

// ---------- create: video ----------
const vid = { profile: "personal", mode: "fast", face: "auto", source: null, preview: "", sources: null, options: null, browsing: false };
const vidClock = (s) => s >= 60 ? `${Math.floor(s / 60)} min ${String(Math.round(s % 60)).padStart(2, "0")} s` : `${Math.round(s)} s`;
const vidMadeIn = (job) => job.render_seconds || job.seconds ? `made in ${vidClock(job.render_seconds || job.seconds)}` : null;
const vidError = () => document.querySelector('[data-error="video"]');
function vidEstimate() {
  const o = vid.options || { startup: 30, per_second: { fast: 40, quality: 150 } };
  return o.startup + o.per_second[vid.mode] * +$("vidLength").value;
}
function vidLengthText() { $("vidLengthText").textContent = `${$("vidLength").value} s · takes about ${vidClock(vidEstimate())}`; }
async function loadVideoOptions() {
  const answer = await fetch(api("/api/video-options")).catch(() => null);
  if (answer && answer.status === 403) { videoLock(true); return; }
  videoLock(false);
  if (answer && answer.ok) vid.options = await answer.json().catch(() => null);
  const o = vid.options;
  if (o && !o.ready) $("vidHint").textContent = "The SVI Pro video engine isn't installed on this PC, so clips can't be made.";
  if (o && !o.fast) { document.querySelector('[data-vmode="fast"]').disabled = true; setVidMode("quality"); }
  vidLengthText();
  if (!vid.source) useLatestPicture(true);
}
function videoLock(locked) {
  document.body.classList.toggle("videos-locked", locked);
  $("vidLocked").classList.toggle("hidden", !locked);
}
function setVidMode(mode) {
  vid.mode = mode; $$("[data-vmode]").forEach((b) => b.classList.toggle("on", b.dataset.vmode === mode)); vidLengthText();
}
function setVidFace(face) { vid.face = face; $$("[data-vface]").forEach((b) => b.classList.toggle("on", b.dataset.vface === face)); }
$$("[data-vmode]").forEach((b) => b.onclick = () => setVidMode(b.dataset.vmode));
$$("[data-vface]").forEach((b) => b.onclick = () => setVidFace(b.dataset.vface));
$("vidLength").oninput = vidLengthText;
$$("[data-vprof]").forEach((b) => b.onclick = () => {
  if (vid.profile === b.dataset.vprof) return;
  vid.profile = b.dataset.vprof; vid.sources = null;
  $$("[data-vprof]").forEach((x) => x.classList.toggle("on", x === b));
  if (vid.source && vid.source.type !== "upload") { vid.source = null; vid.preview = ""; paintVidSource(); useLatestPicture(true); }
  if (vid.browsing) renderVidSources();
  state.selected.videos = null; render();
});
function paintVidSource() {
  const drop = $("vidDrop"), img = drop.querySelector("img");
  img.classList.toggle("hidden", !vid.preview); drop.querySelector(".drop-text").classList.toggle("hidden", !!vid.preview);
  if (vid.preview) img.src = vid.preview; else img.removeAttribute("src");
  $("vidSourceText").textContent = vid.source ? vid.source.label : "none yet";
  $$("#vidSources button").forEach((b) => b.classList.toggle("on", !!vid.source && b.dataset.type === vid.source.type && b.dataset.ref === vid.source.ref));
}
const vidThumb = (item) => api(`/api/video-thumb?profile=${vid.profile}&type=${item.type}&ref=${encodeURIComponent(item.ref)}`);
function pickVidSource(item) {
  vid.source = { type: item.type, ref: item.ref, label: item.type === "reference" ? item.label : `${item.label}${item.time ? ` · ${new Date(item.time * 1000).toLocaleDateString()}` : ""}` };
  vid.preview = vidThumb(item); paintVidSource();
}
async function loadVidSources() {
  const answer = await fetch(api(`/api/video-sources?profile=${vid.profile}`));
  const data = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(data.error || "Couldn't list the pictures.");
  vid.sources = data.sources || [];
  return vid.sources;
}
async function useLatestPicture(quiet) {
  try {
    const items = await loadVidSources();
    const item = items.find((i) => i.type !== "reference") || items[0];
    if (!item) { if (!quiet) vidError().textContent = "There's no picture yet. Drop one in."; return; }
    vidError().textContent = ""; pickVidSource(item);
    if (vid.browsing) renderVidSources();
  } catch (error) { if (!quiet) vidError().textContent = error.message; }
}
async function renderVidSources() {
  const box = $("vidSources");
  box.classList.toggle("hidden", !vid.browsing);
  if (!vid.browsing) return;
  if (!vid.sources) { box.innerHTML = `<div class="none">Loading…</div>`; try { await loadVidSources(); } catch (error) { box.innerHTML = `<div class="none"></div>`; box.firstChild.textContent = error.message; return; } }
  if (!vid.sources.length) { box.innerHTML = `<div class="none">No pictures yet in this profile.</div>`; return; }
  box.replaceChildren(...vid.sources.map((item) => {
    const b = document.createElement("button"); b.type = "button"; b.dataset.type = item.type; b.dataset.ref = item.ref;
    b.title = item.label; b.innerHTML = `<img alt="" loading="lazy"><span></span>`;
    b.querySelector("img").src = vidThumb(item); b.querySelector("span").textContent = item.type === "reference" ? "Reference" : item.type === "studio" ? "Studio" : "Maeve";
    b.onclick = () => pickVidSource(item);
    return b;
  }));
  paintVidSource();
}
$("vidLatest").onclick = () => useLatestPicture(false);
$("vidBrowse").onclick = () => { vid.browsing = !vid.browsing; $("vidBrowse").classList.toggle("on", vid.browsing); if (vid.browsing) vid.sources = null; renderVidSources(); };
$("vidUpload").onclick = () => $("vidFile").click();
function takeVideoStart(file) {
  if (!file || !file.type.startsWith("image/")) return;
  readFile(file, (data) => { vid.source = { type: "upload", ref: "", label: file.name || "Pasted picture" }; vid.preview = data; paintVidSource(); });
}
$("vidFile").onchange = (e) => { takeVideoStart(e.target.files[0]); e.target.value = ""; };
{
  const drop = $("vidDrop");
  drop.onclick = () => $("vidFile").click();
  drop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") drop.click(); };
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); takeVideoStart(e.dataTransfer.files[0]); };
}
$("vidSeedDice").onclick = () => { $("vidSeed").value = Math.floor(Math.random() * 4294967295); };
$("vidSeedClear").onclick = () => { $("vidSeed").value = ""; };
$("vidSeedLast").onclick = () => { const job = current(); if (job && job.kind === "video" && job.used_seed != null) $("vidSeed").value = job.used_seed; };
document.querySelector('[data-generate="video"]').onclick = async (e) => {
  const error = vidError();
  if (!vid.source) { error.textContent = "Pick a start picture first."; return; }
  const seed = $("vidSeed").value.trim();
  const body = { kind: "video", prompt: $("vidPrompt").value.trim(), name: $("vidName").value.trim(),
                 settings: { profile: vid.profile, mode: vid.mode, duration: +$("vidLength").value, seed: seed === "" ? null : +seed, keep_face: vid.face } };
  if (vid.source.type === "upload") body.image = vid.preview;
  else body.source = { type: vid.source.type, ref: vid.source.ref };
  if (await generate("video", body, e.target, error)) $("vidName").value = "";
};
$("vidPrompt").onkeydown = (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) document.querySelector('[data-generate="video"]').click(); };
function renderVideoStage(job, done) {
  const clip = done && job.kind === "video" && job.clip && job.files[job.clip];
  const showing = state.section === "videos" && !!clip;
  $("videoStage").classList.toggle("hidden", !showing);
  const player = $("vidMain");
  if (!showing) { if (!player.paused) player.pause(); return; }
  const url = api(clip);
  if (player.dataset.url !== url) {
    player.dataset.url = url;
    player.poster = job.files["poster.png"] ? api(job.files["poster.png"]) : "";
    player.src = url; player.play().catch(() => {});
  }
  $("vidPromptShown").textContent = job.prompt || "";
  const bits = [job.length ? `${job.length} s` : null, job.mode === "quality" ? "Quality" : "Fast",
    job.used_seed != null ? `seed <b>${job.used_seed}</b>` : null, job.identity_lora || job.identity ? "Maeve's face LoRA" : null,
    job.from_chat ? "made in chat" : null, vidMadeIn(job), job.profile === "professional" ? "Professional" : "Personal"];
  $("vidMeta").innerHTML = bits.filter(Boolean).join(" · ");
  $("download").href = url; $("download").download = `${job.title}.mp4`; $("download").textContent = "Download";
}
$$("[data-vact]").forEach((b) => b.onclick = async () => {
  const job = current(); if (!job || job.kind !== "video") return;
  try {
    if (b.dataset.vact === "extend") {
      b.disabled = true;
      const { file } = await post("/api/action", { id: job.id, action: "lastframe" });
      vid.source = { type: "frame", ref: job.id, label: `Last frame of “${job.title}”` };
      vid.preview = api(file) + `&t=${Date.now()}`; paintVidSource();
      if (!$("vidPrompt").value) $("vidPrompt").value = job.prompt || "";
      if (document.body.classList.contains("phone")) document.querySelector('[data-for="videos"]').scrollIntoView({ behavior: "smooth" });
      $("vidPrompt").focus();
      return;
    }
    $("vidPrompt").value = job.prompt || "";
    setVidMode(job.mode === "quality" ? "quality" : "fast");
    $("vidLength").value = job.duration || Math.round(job.length || 5); vidLengthText();
    $("vidSeed").value = job.seed ?? "";
    setVidFace(job.keep_face || "auto");
  } catch (error) { alert(error.message); }
  finally { b.disabled = false; }
});


// ---------- create: train a LoRA (Dec 11) ----------
const train = { kind: "character", level: "normal", preset: null, pictures: [], options: null, triggerTouched: false };
const TRAIN_HINTS = {
  character: "A person or character. Use clear pictures of them: different outfits, poses, angles and places. Their face, hair and body go into the trigger word.",
  style: "An art style. Use pictures with many different subjects in the same look. The look goes into the trigger word.",
  addon: "Anything else: an outfit, a look, a pose or a concept. It becomes a Yes/No switch with a strength slider in Pictures.",
};
async function loadTrainOptions() {
  const answer = await fetch(api("/api/train-options")).catch(() => null);
  if (answer && answer.status === 403) { pictureLock(true); $("trainLocked").classList.remove("hidden"); $("trainForm").classList.add("hidden"); return; }
  $("trainLocked").classList.add("hidden"); $("trainForm").classList.remove("hidden");
  try { train.options = await answer.json(); } catch { train.options = null; }
  const o = train.options || {};
  if (!train.preset) setTrainPreset(o.auto || "pc");
  $("trainGpu").textContent = o.gpu_gb ? `(this one has ${o.gpu_gb} GB)` : "";
  renderTrainTimes();
  if (o.ready === false) document.querySelector('[data-error="training"]').textContent = "The Krea 2 trainer (runtime/krea2-training) isn't installed on this computer.";
}
function renderTrainTimes() {
  const o = train.options; if (!o) return;
  const per = (o.presets || []).find((p) => p.id === train.preset)?.seconds_per_step || 1.6;
  for (const level of o.levels || []) {
    const el = $(`tl${level.id[0].toUpperCase()}${level.id.slice(1)}`);
    if (el) el.textContent = `${level.steps} steps · ~${Math.round(level.steps * per / 60 + 6)} min`;
  }
}
function setTrainKind(kind) {
  train.kind = kind;
  $$("[data-tk]").forEach((b) => b.classList.toggle("on", b.dataset.tk === kind));
  $("trainKindHint").textContent = TRAIN_HINTS[kind];
  $("trainStrength").value = kind === "character" ? 1 : 0.8; $("trainStrengthText").textContent = (+$("trainStrength").value).toFixed(2);
  suggestTrigger();
}
function setTrainPreset(preset) { train.preset = preset; $$("[data-tp]").forEach((b) => b.classList.toggle("on", b.dataset.tp === preset)); renderTrainTimes(); }
function suggestTrigger() {
  if (train.triggerTouched) return;
  const base = $("trainName").value.toLowerCase().replace(/[^a-z0-9]/g, "").slice(0, 20);
  $("trainTrigger").value = base ? base + { character: "char", style: "style", addon: "lora" }[train.kind] : "";
}
$$("[data-tk]").forEach((b) => b.onclick = () => setTrainKind(b.dataset.tk));
$$("[data-tl]").forEach((b) => b.onclick = () => { train.level = b.dataset.tl; $$("[data-tl]").forEach((x) => x.classList.toggle("on", x === b)); });
$$("[data-tp]").forEach((b) => b.onclick = () => setTrainPreset(b.dataset.tp));
$("trainName").oninput = suggestTrigger;
$("trainTrigger").oninput = () => { train.triggerTouched = !!$("trainTrigger").value.trim(); };
$("trainStrength").oninput = () => { $("trainStrengthText").textContent = (+$("trainStrength").value).toFixed(2); };
setTrainKind("character");

// Pictures are shrunk here (longest side 1600 px, JPEG) so even 80 of them go in one request, from the phone too.
function shrinkPicture(file) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
      const c = document.createElement("canvas");
      c.width = Math.round(img.naturalWidth * scale); c.height = Math.round(img.naturalHeight * scale);
      c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(url);
      resolve({ name: file.name, data: c.toDataURL("image/jpeg", 0.93), small: Math.min(img.naturalWidth, img.naturalHeight) < 256 });
    };
    img.onerror = () => { URL.revokeObjectURL(url); resolve(null); };
    img.src = url;
  });
}
const TRAIN_PICTURE = /\.(png|jpe?g|webp|bmp)$/i;
// A dropped folder arrives as one empty "file"; read its entries (and subfolders) instead.
function readDroppedEntry(entry) {
  if (entry.isFile) return new Promise((done) => entry.file((f) => done([f]), () => done([])));
  if (!entry.isDirectory) return Promise.resolve([]);
  const reader = entry.createReader();
  return new Promise((done) => {
    const all = [];
    const more = () => reader.readEntries(async (batch) => {   // readEntries gives at most ~100 at a time
      if (!batch.length) {
        const nested = await Promise.all(all.map(readDroppedEntry));
        return done(nested.flat().sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true })));
      }
      all.push(...batch); more();
    }, () => done([]));
    more();
  });
}
async function takeDroppedTrainPictures(dataTransfer) {
  const entries = [...(dataTransfer.items || [])].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
  if (!entries.some((e) => e.isDirectory)) return takeTrainPictures(dataTransfer.files);
  $("trainCount").textContent = "(reading the folder…)";
  const files = (await Promise.all(entries.map(readDroppedEntry))).flat();
  const folder = entries.find((e) => e.isDirectory)?.name || "";
  return takeTrainPictures(files, folder);
}
async function takeTrainPictures(files, folderName = "") {
  const error = document.querySelector('[data-error="training"]'); error.textContent = "";
  const pictures = [...files].filter((f) => f.type.startsWith("image/") || TRAIN_PICTURE.test(f.name));
  if (!pictures.length && files.length) {
    error.textContent = "No pictures found there (PNG, JPG, WEBP or BMP).";
    renderTrainThumbs(); return;
  }
  const max = train.options?.max || 80;
  $("trainCount").textContent = "(reading…)";
  let skipped = 0;
  for (const file of pictures) {
    if (train.pictures.length >= max) { skipped++; continue; }
    if (train.pictures.some((p) => p.name === file.name)) continue;
    const shrunk = await shrinkPicture(file);
    if (!shrunk || shrunk.small) { skipped++; continue; }
    train.pictures.push(shrunk);
  }
  if (!$("trainName").value && pictures[0]) {
    const words = folderName || (pictures[0].webkitRelativePath || "").split("/")[0] || "";
    if (words) { $("trainName").value = words.replace(/[_-]+/g, " ").slice(0, 40); suggestTrigger(); }
  }
  if (skipped) error.textContent = `${skipped} picture${skipped === 1 ? " was" : "s were"} left out (too small, unreadable, or over ${max}).`;
  renderTrainThumbs();
}
function renderTrainThumbs() {
  const n = train.pictures.length;
  $("trainCount").textContent = n ? `${n} picked${n < (train.options?.min || 5) ? ` · at least ${train.options?.min || 5}` : n < 15 ? " · 15 to 30 is best" : ""}` : "(15 to 30 is best)";
  $("trainClear").classList.toggle("hidden", !n);
  $("trainThumbs").replaceChildren(...train.pictures.map((p, i) => {
    const box = document.createElement("div");
    const img = document.createElement("img"); img.src = p.data; img.alt = p.name; img.title = p.name;
    const x = document.createElement("button"); x.textContent = "×"; x.title = "Leave this one out";
    x.onclick = () => { train.pictures.splice(i, 1); renderTrainThumbs(); };
    box.append(img, x); return box;
  }));
}
const trainDrop = $("trainDrop");
trainDrop.onclick = () => $("trainFiles").click();
trainDrop.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") trainDrop.click(); };
trainDrop.ondragover = (e) => { e.preventDefault(); trainDrop.classList.add("over"); };
trainDrop.ondragleave = () => trainDrop.classList.remove("over");
trainDrop.ondrop = (e) => { e.preventDefault(); trainDrop.classList.remove("over"); takeDroppedTrainPictures(e.dataTransfer); };
$("trainFiles").onchange = (e) => { takeTrainPictures(e.target.files); e.target.value = ""; };
$("trainClear").onclick = () => { train.pictures = []; renderTrainThumbs(); };
document.querySelector('[data-generate="training"]').onclick = async (e) => {
  const error = document.querySelector('[data-error="training"]');
  if (!$("trainName").value.trim()) { error.textContent = "Give it a name first."; return; }
  if (train.pictures.length < (train.options?.min || 5)) { error.textContent = `Add at least ${train.options?.min || 5} pictures (15 to 30 is best).`; return; }
  e.target.textContent = "Sending the pictures…";
  const body = { kind: "training", name: $("trainName").value.trim(), train_kind: train.kind, level: train.level,
                 preset: train.preset || "auto", trigger: $("trainTrigger").value.trim(), notes: $("trainNotes").value.trim(),
                 strength: +$("trainStrength").value, pictures: train.pictures.map((p) => p.data) };
  const ok = await generate("training", body, e.target, error);
  e.target.textContent = "Train";
  if (ok) { train.pictures = []; renderTrainThumbs(); $("trainName").value = ""; $("trainTrigger").value = ""; train.triggerTouched = false; }
};

function renderTrainStage(job, done) {
  const showing = state.section === "train" && !!job && job.kind === "training" && done;
  $("trainStage").classList.toggle("hidden", !showing);
  if (!showing) return;
  const info = $("trainInfo");
  {
    info.innerHTML = `<b></b><br>Trigger word <code></code> · ${job.count} pictures · ${job.steps} steps · ${job.minutes || "?"} min on ${job.preset === "low" ? "Low VRAM" : "this PC"}<br><small></small>`;
    info.querySelector("b").textContent = `Installed as ${job.installed_as || "a LoRA"}.`;
    info.querySelector("code").textContent = job.trigger;
    info.querySelector("small").textContent = `${job.lora_file || ""}${(job.checkpoints || []).length ? ` · part-way checkpoints kept in the job folder: ${job.checkpoints.length}` : ""}`;
  }
  $("trainTests").classList.toggle("hidden", !(job.tests || []).some((id) => state.jobs.has(id)));
  const captions = job.captions || [];
  const pics = Object.keys(job.files).filter((n) => /^pic-\d+\.png$/.test(n)).sort();
  const key = `${job.id}|${pics.length}|${captions.length}`;
  if ($("trainGrid").dataset.key === key) return;
  $("trainGrid").dataset.key = key;
  $("trainGrid").replaceChildren(...pics.map((name, i) => {
    const fig = document.createElement("figure");
    const img = document.createElement("img"); img.loading = "lazy"; img.src = api(job.files[name]);
    const cap = document.createElement("figcaption"); cap.textContent = captions[i] || "";
    fig.append(img, cap); return fig;
  }));
}
$("trainTests").onclick = () => { const job = current(); const id = (job?.tests || []).find((t) => state.jobs.has(t)); if (id) select(id); };
$("trainUse").onclick = async () => {
  const job = current(); if (!job) return;
  setSection("pictures");
  await loadPictureOptions(); await reloadPictureOptions();
  if (job.train_kind === "character") { pic.character = (pic.options?.characters || []).find((c) => c.name === job.name)?.id || pic.character; renderCharacters(); }
  else if (job.train_kind === "style") { $("picStyle").value = job.name; }
  $("picPrompt").focus();
};

// ---------- data ----------
async function refresh() {
  const response = await fetch(api("/api/jobs"));
  const data = await response.json();
  state.engines = data.engines || {};
  const missing = Object.entries(state.engines).filter(([, ok]) => !ok).map(([name]) => name);
  $("engine").classList.toggle("off", missing.length > 0);
  $("engine").textContent = missing.length ? `Not installed: ${missing.join(", ")}` : "Runs on this PC, offline";
  state.jobs = new Map(data.jobs.map((j) => [j.id, j]));
  render();
}

if (location.hash === "#pictures") setSection("pictures");
if (location.hash === "#videos") setSection("videos");
if (location.hash === "#train") setSection("train");
const events = new EventSource(api("/api/events"));
events.onmessage = (e) => {
  const m = JSON.parse(e.data);
  if (m.type !== "job") return;
  const before = state.jobs.get(m.job.id);
  state.jobs.set(m.job.id, m.job);
  if (m.job.id === state.selected[state.section] && m.job.state === "done" && (!before || before.state !== "done")) state.shown = null;
  render();
  if (m.job.id === icon.job) iconUpdate();
};
refresh();
