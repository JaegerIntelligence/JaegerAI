// Maeve on the phone. Everything here talks to maeve_phone.py on the PC; nothing leaves your tailnet.
"use strict";
const $ = (id) => document.getElementById(id);
const SILENT = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";
const state = {
  profile: "professional", chat: null, chats: [], job: null, since: 0, busy: false, upload: null,
  speak: localStorage.getItem("maeve-speak") === "on", voiceTurn: false, session: localStorage.getItem("maeve-session") || "",
  music: null, queue: [], index: -1, shuffle: false, repeat: false, lyrics: null, lyricIndex: -1, tab: "albums",
  gallery: { offset: 0, more: true, loading: false },
};

// ---------- talking to the PC ----------
async function api(path, body, options = {}) {
  const init = { credentials: "same-origin", headers: {} };
  if (state.session) init.headers["X-Maeve-Session"] = state.session;
  if (body instanceof Blob) { init.method = "POST"; init.body = body; init.headers["Content-Type"] = body.type || "application/octet-stream"; }
  else if (body !== undefined) { init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  let answer;
  try { answer = await fetch(path, init); }
  catch (error) { setOnline(false); throw new Error("Can't reach your PC. Is it on, with Maeve or the Hub open?"); }
  setOnline(true);
  let data = {};
  try { data = await answer.json(); } catch { /* not JSON */ }
  if (answer.status === 401 && !options.quiet) { showLogin(); }
  if (answer.status === 403 && /Private Maeve is locked/.test(data.error || "")) { secretLocked(); }
  if (!answer.ok) throw new Error(data.error || `The PC answered ${answer.status}.`);
  return data;
}
function setOnline(on) {
  document.body.classList.toggle("offline", !on);
  $("whoState").textContent = on ? (state.busy ? "Thinking…" : "Online on your PC") : "Can't reach your PC";
}
function toast(text, ms = 3200) {
  const box = $("toast"); box.textContent = text; box.classList.remove("hidden");
  clearTimeout(toast.timer); toast.timer = setTimeout(() => box.classList.add("hidden"), ms);
}

// ---------- sign in ----------
function showLogin() { $("main").classList.add("hidden"); $("login").classList.remove("hidden"); }
async function login() {
  const code = $("loginCode").value.trim();
  if (!code) return;
  $("loginGo").disabled = true; $("loginNote").textContent = "";
  try {
    const data = await api("/api/login", { code }, { quiet: true });
    state.session = data.session; localStorage.setItem("maeve-session", data.session);
    start();
  } catch (error) { $("loginNote").textContent = error.message; }
  $("loginGo").disabled = false;
}
$("loginGo").onclick = login;
$("loginCode").addEventListener("keydown", (e) => { if (e.key === "Enter") login(); });

async function start() {
  let me;
  try { me = await api("/api/me", undefined, { quiet: true }); }
  catch (error) { $("main").classList.remove("hidden"); $("login").classList.add("hidden"); toast(error.message, 6000); return; }
  if (!me.signed_in) return showLogin();
  $("login").classList.add("hidden"); $("main").classList.remove("hidden");
  setProfile("professional");
  updateSpeakLabel();
  loadStyles();
}

// ---------- profiles: Private Maeve sits behind a long press on her name and a PIN ----------
function setProfile(profile) {
  state.profile = profile;
  document.body.className = profile + (state.busy ? " busy" : "");
  const secret = profile === "personal";
  $("whoName").textContent = secret ? "Private Maeve" : "Maeve";
  const art = secret ? "/api/portrait?profile=personal" : "/core.png";
  $("avatar").src = art; $("welcomeArt").src = art;
  $("lockBtn").classList.toggle("hidden", !secret);
  $("picsTitle").textContent = secret ? "Private Maeve's pictures" : "Her pictures";
  document.querySelector('meta[name="theme-color"]').content = secret ? "#170a14" : "#150a17";
  state.gallery = { offset: 0, more: true, loading: false }; $("grid").innerHTML = "";
  state.music = null;
  newChat(); loadChats();
}
function secretLocked() {
  if (state.profile !== "personal") return;
  toast("Private Maeve locked herself after a while. Long-press her name to come back.");
  setProfile("professional");
}
let pressTimer = null;
$("who").addEventListener("pointerdown", () => { pressTimer = setTimeout(secretSwitch, 650); });
["pointerup", "pointerleave", "pointercancel"].forEach((name) => $("who").addEventListener(name, () => clearTimeout(pressTimer)));
$("who").addEventListener("contextmenu", (e) => e.preventDefault());
function secretSwitch() {
  if (navigator.vibrate) navigator.vibrate(15);
  if (state.profile === "personal") { lockSecret(); return; }
  openPin();
}
let pin = "";
function openPin() { pin = ""; drawPin(); $("pinNote").textContent = ""; $("pinPad").classList.remove("hidden"); }
function drawPin() { $("pinDots").innerHTML = "<i></i>".repeat(pin.length); }
$("pinPad").querySelectorAll(".pin-keys button").forEach((button) => button.onclick = async () => {
  const k = button.dataset.k;
  if (k === "cancel") { $("pinPad").classList.add("hidden"); return; }
  if (k === "ok") {
    try { await api("/api/unlock", { pin }); $("pinPad").classList.add("hidden"); setProfile("personal"); }
    catch (error) { $("pinNote").textContent = error.message; pin = ""; drawPin(); }
    return;
  }
  if (pin.length < 12) { pin += button.textContent; drawPin(); }
});
async function lockSecret() {
  try { await api("/api/lock", {}); } catch { /* locked anyway */ }
  setProfile("professional"); closeMenu();
}
$("lockBtn").onclick = lockSecret;

// ---------- chats ----------
async function loadChats() {
  try { state.chats = (await api(`/api/chats?profile=${state.profile}`)).chats; } catch (error) { return; }
  drawChats();
}
function drawChats() {
  const list = $("chatList"), term = $("chatSearch").value.trim().toLowerCase();
  list.innerHTML = "";
  const day = 86400, now = Date.now() / 1000;
  const groups = [["Pinned", (c) => !c.hidden && c.pinned], ["Today", (c) => !c.hidden && !c.pinned && now - (c.active || 0) < day],
                  ["Earlier", (c) => !c.hidden && !c.pinned && now - (c.active || 0) >= day], ["Hidden", (c) => c.hidden]];
  for (const [name, test] of groups) {
    const rows = state.chats.filter((c) => test(c) && (!term || c.title.toLowerCase().includes(term)));
    if (!rows.length) continue;
    const head = document.createElement("div"); head.className = "group"; head.textContent = name;
    const hidden = name === "Hidden";
    if (hidden) {
      head.classList.add("toggle"); head.textContent = (state.showHidden ? "▾ " : "▸ ") + `Hidden (${rows.length})`;
      head.onclick = () => { state.showHidden = !state.showHidden; drawChats(); };
    }
    list.append(head);
    if (hidden && !state.showHidden) continue;
    for (const chat of rows) {
      const row = document.createElement("div"); row.className = "chat-row";
      const button = document.createElement("button");
      button.textContent = chat.title; button.classList.toggle("on", chat.id === state.chat);
      button.onclick = () => { openChat(chat.id); closeDrawer(); };
      const more = document.createElement("button"); more.className = "chat-more"; more.setAttribute("aria-label", "Chat options");
      more.textContent = "⋯"; more.onclick = (e) => { e.stopPropagation(); chatOptions(chat, row); };
      row.append(button, more); list.append(row);
    }
  }
  if (!list.children.length) list.innerHTML = '<div class="note center">No chats yet.</div>';
}
function chatOptions(chat, row) {
  document.querySelectorAll(".chat-actions").forEach((el) => el.remove());
  const box = document.createElement("div"); box.className = "chat-actions";
  const hide = document.createElement("button"); hide.textContent = chat.hidden ? "Restore chat" : "Hide chat";
  hide.onclick = async () => {
    try { await api("/api/chat/hide", { profile: state.profile, id: chat.id, hidden: !chat.hidden }); }
    catch (error) { toast(error.message); return; }
    if (!chat.hidden && state.chat === chat.id) newChat();
    toast(chat.hidden ? "Chat restored." : "Chat hidden. Find it under Hidden at the bottom.");
    loadChats();
  };
  const del = document.createElement("button"); del.className = "danger"; del.textContent = "Delete chat";
  del.onclick = async () => {
    if (!confirm(`Delete \u201c${chat.title}\u201d for good?\n\nIts messages can't be brought back. Pictures it made stay in her gallery.`)) return;
    try { await api("/api/chat/delete", { profile: state.profile, id: chat.id }); }
    catch (error) { toast(error.message); return; }
    if (state.chat === chat.id) newChat();
    toast("Chat deleted."); loadChats();
  };
  box.append(hide, del); row.after(box);
}
$("chatSearch").oninput = drawChats;
async function openChat(id) {
  state.chat = id; $("messages").innerHTML = ""; $("welcome").classList.add("hidden");
  try {
    const { messages } = await api(`/api/chat?profile=${state.profile}&id=${id}`);
    messages.forEach((m) => addTurn(m));
    scrollDown(true);
  } catch (error) { notice(error.message, true); }
}
function newChat() {
  state.chat = null; $("messages").innerHTML = ""; $("welcome").classList.remove("hidden"); clearUpload();
}
$("newChat").onclick = () => { newChat(); closeDrawer(); };
$("chatsBtn").onclick = () => { $("drawer").classList.remove("hidden"); loadChats(); };
function closeDrawer() { $("drawer").classList.add("hidden"); }

// ---------- messages ----------
function esc(text) { return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]); }
function inline(text) {
  return text
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[\s(])\*([^*\n]+)\*(?=[\s).,!?]|$)/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|\s)(https?:\/\/[^\s<]+)/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>');
}
function markdown(source) {
  const parts = esc(source || "").split(/```/);
  let html = "";
  parts.forEach((part, i) => {
    if (i % 2) { html += `<pre><code>${part.replace(/^[\w+-]*\n/, "")}</code></pre>`; return; }
    let list = null;
    for (const block of part.split(/\n{2,}/)) {
      const lines = block.split("\n").filter((l) => l.trim());
      if (!lines.length) continue;
      if (lines.every((l) => /^\s*([-*•]|\d+[.)])\s+/.test(l))) {
        const ordered = /^\s*\d/.test(lines[0]);
        list = ordered ? "ol" : "ul";
        html += `<${list}>` + lines.map((l) => `<li>${inline(l.replace(/^\s*([-*•]|\d+[.)])\s+/, ""))}</li>`).join("") + `</${list}>`;
      } else if (/^#{1,4}\s/.test(lines[0]) && lines.length === 1) {
        html += `<h4>${inline(lines[0].replace(/^#+\s*/, ""))}</h4>`;
      } else {
        html += `<p>${lines.map(inline).join("<br>")}</p>`;
      }
    }
  });
  return html;
}
function splitTools(text) {
  const at = (text || "").indexOf("\n\n[Tools used:");
  return at < 0 ? [text, ""] : [text.slice(0, at), text.slice(at + 2).replace(/^\[Tools used:\s*|\]$/g, "")];
}
function addUser(text, image) {
  const row = document.createElement("div"); row.className = "msg you";
  const bubble = document.createElement("div"); bubble.className = "bubble";
  bubble.textContent = text.replace(/\n\nAttached files\n[\s\S]*$/, "") || (image ? "" : "");
  if (image) { const img = document.createElement("img"); img.className = "photo"; img.src = image; bubble.append(img); }
  row.append(bubble); $("messages").append(row);
}
function addMaeve(message) {
  const row = document.createElement("div"); row.className = "msg maeve";
  const bubble = document.createElement("div"); bubble.className = "bubble";
  const [text, tools] = splitTools(message.text || "");
  const body = document.createElement("div"); body.className = "text"; body.innerHTML = markdown(text); bubble.append(body);
  if (message.image) {
    const img = document.createElement("img"); img.className = "photo"; img.loading = "lazy"; img.src = message.image;
    img.onclick = () => openViewer(message.image); bubble.append(img);
  }
  if (message.video) {
    const video = document.createElement("video"); video.src = message.video; video.controls = true; video.playsInline = true;
    video.preload = "metadata"; bubble.append(video);
  }
  if (tools) { const t = document.createElement("div"); t.className = "tools"; t.textContent = "Tools used: " + tools; bubble.append(t); }
  const actions = document.createElement("div"); actions.className = "actions";
  const listen = document.createElement("button"); listen.textContent = "▶ Listen"; listen.onclick = () => speak(text, listen);
  const copy = document.createElement("button"); copy.textContent = "Copy";
  copy.onclick = async () => { try { await navigator.clipboard.writeText(text); toast("Copied."); } catch { toast("Couldn't copy."); } };
  actions.append(listen, copy); bubble.append(actions);
  row.append(bubble); $("messages").append(row);
  return text;
}
function addTurn(m) { addUser(m.user || ""); addMaeve(m); }
function notice(text, error = false) {
  const div = document.createElement("div"); div.className = "notice" + (error ? " error" : ""); div.textContent = text;
  $("messages").append(div); scrollDown();
}
function scrollDown(force) {
  const box = $("transcript");
  if (force || box.scrollHeight - box.scrollTop - box.clientHeight < 260) box.scrollTop = box.scrollHeight;
}

// ---------- sending and her reply ----------
const input = $("input");
input.addEventListener("input", grow);
function grow() { input.style.height = "auto"; input.style.height = Math.min(150, input.scrollHeight) + "px"; }
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && window.matchMedia("(pointer: fine)").matches) { e.preventDefault(); send(); }
});
$("sendBtn").onclick = () => state.busy ? cancel() : send();
document.querySelectorAll(".chip").forEach((chip) => chip.onclick = () => {
  if (chip.dataset.text === "Play some music") return openMusic();
  input.value = chip.dataset.text; grow(); input.focus();
});
function setBusy(on) {
  state.busy = on; document.body.classList.toggle("busy", on);
  $("live").classList.toggle("hidden", !on);
  if (on) { $("liveText").innerHTML = ""; $("liveStatusText").textContent = "Maeve is thinking…"; }
  setOnline(!document.body.classList.contains("offline"));
}
function unlockAudio() {
  // Phones only let sound play after a tap: start the voice player silently now so her reply can be heard later.
  const voice = $("voice");
  if (!voice.src || voice.src.startsWith("data:")) { voice.src = SILENT; voice.play().catch(() => {}); }
}
async function send(fromVoice = false) {
  const text = input.value.trim();
  if (!text && !state.upload) return;
  if (state.speak || fromVoice) unlockAudio();
  state.voiceTurn = fromVoice;
  $("welcome").classList.add("hidden");
  addUser(text, state.upload ? state.upload.preview : null);
  const upload = state.upload ? state.upload.name : null;
  const refMode = state.refMode, motionText = $("motionInput").value;
  input.value = ""; grow(); clearUpload(); scrollDown(true);
  state.refMode = refMode; $("motionInput").value = motionText;
  setBusy(true);
  try {
    const reference = upload && state.profile === "personal" ? state.refMode : "";
    const motion = reference === "video" ? $("motionInput").value.trim() : "";
    const { job } = await api("/api/send", { profile: state.profile, conversation: state.chat, text, upload, style: state.style, reference, motion });
    state.job = job; state.since = 0; poll();
    setRefMode(""); $("motionInput").value = "";
  } catch (error) { setBusy(false); setRefMode(""); notice(error.message, true); }
}
async function cancel() {
  if (state.job) { try { await api("/api/cancel", { job: state.job }); } catch { /* it ends anyway */ } }
  $("liveStatusText").textContent = "Stopping…";
}
let pollTimer = null, polling = false;
function poll() { clearTimeout(pollTimer); if (!polling) pollOnce(); }
async function pollOnce() {
  const job = state.job;
  if (!job) return;
  polling = true;
  let data;
  try { data = await api(`/api/job?id=${job}&since=${state.since}`); }
  catch (error) { polling = false; pollTimer = setTimeout(poll, 2500); return; }
  polling = false;
  if (job !== state.job) return;
  if (data.partial) { $("liveText").innerHTML = markdown(splitTools(data.partial)[0]); scrollDown(); }
  for (const event of data.events) {
    state.since = event.n + 1;
    if (event.type === "status") $("liveStatusText").textContent = event.text;
    else if (event.type === "activity") $("liveStatusText").textContent = event.text.split("\n")[0].slice(0, 120);
    else if (event.type === "approval") askApproval(job, event);
    else if (event.type === "notice") notice(event.text);
    else if (event.type === "error") notice(event.text, true);
    else if (event.type === "reply") {
      $("live").classList.add("hidden");
      const text = addMaeve(event.message);
      if (event.conversation) state.chat = event.conversation;
      scrollDown(true);
      if (state.speak || state.voiceTurn) speak(text);
      loadChats();
    }
  }
  if (data.done) { state.job = null; setBusy(false); return; }
  pollTimer = setTimeout(poll, data.partial ? 350 : 700);
}
function askApproval(job, event) {
  const card = document.createElement("div"); card.className = "approval";
  const titles = { run_command: "Run this command on your PC?", write_file: "Write this file?", edit_file: "Make this edit?" };
  card.innerHTML = `<b></b><pre></pre><div class="row"><button class="no">Don't</button><button class="yes">Allow</button></div>`;
  card.querySelector("b").textContent = titles[event.tool] || `Allow ${event.tool}?`;
  card.querySelector("pre").textContent = event.description;
  const answer = async (allow) => {
    card.querySelectorAll("button").forEach((b) => b.disabled = true);
    try { await api("/api/approve", { job, id: event.id, allow }); card.querySelector(".row").textContent = allow ? "Allowed." : "Not allowed."; }
    catch (error) { card.querySelector(".row").textContent = error.message; }
  };
  card.querySelector(".yes").onclick = () => answer(true);
  card.querySelector(".no").onclick = () => answer(false);
  $("messages").append(card); scrollDown(true);
  if (navigator.vibrate) navigator.vibrate([30, 60, 30]);
}

// ---------- picture style (Forceball, Sketchbook…): new pictures use it until changed; "no style" skips it once ----------
state.style = localStorage.getItem("maeve-style") || "";
async function loadStyles() {
  let styles = [];
  try { styles = (await api("/api/styles")).styles; } catch { /* keep the menu as is */ }
  const select = $("styleSelect");
  select.innerHTML = "";
  select.append(new Option("No style (photo)", ""));
  for (const style of styles) select.append(new Option(style.name + (style.lora ? "  · LoRA" : ""), style.name));
  if (state.style && !styles.some((s) => s.name === state.style)) state.style = "";
  select.value = state.style; drawStyle();
}
function drawStyle() {
  $("styleLabel").textContent = state.style ? `Style: ${state.style}` : "Style";
  $("stylePill").classList.toggle("on", !!state.style);
}
$("styleSelect").onchange = () => {
  state.style = $("styleSelect").value; localStorage.setItem("maeve-style", state.style); drawStyle();
  toast(state.style ? `New pictures will be in your ${state.style} style. Say "no style" in a message to skip it once.`
                    : "New pictures are back to her usual photo look.");
};

// ---------- photos from the phone ----------
$("attachBtn").onclick = () => $("fileInput").click();
$("fileInput").onchange = async () => {
  const file = $("fileInput").files[0]; $("fileInput").value = "";
  if (!file) return;
  try {
    const blob = await shrink(file);
    const preview = URL.createObjectURL(blob);
    $("attachImg").src = preview; $("attachPreview").classList.remove("hidden");
    toast("Sending the photo to your PC…", 1500);
    const { upload } = await api("/api/upload", blob);
    state.upload = { name: upload, preview };
    if (state.profile === "personal") $("refModes").classList.remove("hidden");
  } catch (error) { clearUpload(); toast(error.message || "Couldn't use that photo."); }
};
function shrink(file) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => {
      const scale = Math.min(1, 2048 / Math.max(img.naturalWidth, img.naturalHeight));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(img.naturalWidth * scale); canvas.height = Math.round(img.naturalHeight * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((blob) => blob ? resolve(blob) : reject(new Error("Couldn't read that photo.")), "image/jpeg", 0.88);
      URL.revokeObjectURL(img.src);
    };
    img.onerror = () => reject(new Error("Couldn't read that photo."));
    img.src = URL.createObjectURL(file);
  });
}
function clearUpload() {
  state.upload = null; $("attachPreview").classList.add("hidden");
  setRefMode(""); $("refModes").classList.add("hidden"); $("motionInput").value = "";
}
state.refMode = "";
function setRefMode(mode) {
  state.refMode = mode;
  document.querySelectorAll("#refModes button").forEach((b) => b.classList.toggle("on", b.dataset.mode === mode));
  $("motionInput").classList.toggle("hidden", mode !== "video");
  setTimeout(grow, 0);
  input.placeholder = mode ? "Photo direction (optional). For two people: \u201cMaeve on the left.\u201d" : "Message Maeve\u2026";
}
document.querySelectorAll("#refModes button").forEach((b) => b.onclick = () => setRefMode(b.dataset.mode));
$("attachClear").onclick = clearUpload;

// ---------- voice: you talk, Whisper on the PC writes it down; she answers in her own voice ----------
let recorder = null, chunks = [], recordTimer = null;
$("micBtn").onclick = async () => {
  if (recorder) { recorder.stop(); return; }
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    toast("Talking needs the secure Tailscale link (https://…ts.net). Open Maeve from that link."); return;
  }
  unlockAudio();
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
  catch { toast("Maeve needs microphone permission for this."); return; }
  const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus", "audio/webm"].find((t) => MediaRecorder.isTypeSupported(t)) || "";
  recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined); chunks = [];
  recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  recorder.onstop = async () => {
    stream.getTracks().forEach((t) => t.stop()); clearTimeout(recordTimer);
    $("micBtn").classList.remove("recording"); document.body.classList.remove("listening");
    const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" }); recorder = null;
    if (blob.size < 2000) return;
    $("whoState").textContent = "Listening back…";
    try {
      const { text } = await api("/api/transcribe", blob);
      setOnline(true);
      if (!text) { toast("I didn't catch that. Try again a little closer."); return; }
      input.value = (input.value ? input.value + " " : "") + text; grow();
      send(true);
    } catch (error) { toast(error.message); setOnline(true); }
  };
  recorder.start();
  $("micBtn").classList.add("recording"); document.body.classList.add("listening");
  $("whoState").textContent = "Listening… tap the mic when you're done";
  recordTimer = setTimeout(() => recorder && recorder.stop(), 60000);
};
async function speak(text, button) {
  if (button) button.textContent = "… Getting her voice";
  try {
    const { url } = await api("/api/speak", { profile: state.profile, text });
    const voice = $("voice"); voice.src = url;
    const player = $("player"), wasPlaying = !player.paused;
    if (wasPlaying) player.volume = 0.25;
    voice.onended = () => { player.volume = 1; };
    await voice.play();
  } catch (error) { toast(error.message || "Tap Listen to hear her."); }
  if (button) button.textContent = "▶ Listen";
}
function updateSpeakLabel() { $("speakToggle").innerHTML = `Read replies aloud: <b>${state.speak ? "on" : "off"}</b>`; }
$("speakToggle").onclick = () => {
  state.speak = !state.speak; localStorage.setItem("maeve-speak", state.speak ? "on" : "off"); updateSpeakLabel();
  if (state.speak) unlockAudio();
};

// ---------- menu ----------
$("moreBtn").onclick = (e) => { e.stopPropagation(); $("menu").classList.toggle("hidden"); };
function closeMenu() { $("menu").classList.add("hidden"); }
document.addEventListener("click", (e) => { if (!$("menu").contains(e.target)) closeMenu(); });
$("signOut").onclick = async () => {
  try { await api("/api/logout", {}); } catch { /* signed out anyway */ }
  localStorage.removeItem("maeve-session"); state.session = ""; closeMenu(); showLogin();
};
document.querySelectorAll("[data-close]").forEach((el) => el.addEventListener("click", () => $(el.dataset.close).classList.add("hidden")));

// ---------- her pictures ----------
$("picsBtn").onclick = () => { $("pictures").classList.remove("hidden"); if (!$("grid").children.length) morePictures(); };
async function morePictures() {
  const g = state.gallery;
  if (g.loading || !g.more) return;
  g.loading = true; $("gridMore").textContent = "Loading…";
  try {
    const data = await api(`/api/gallery?profile=${state.profile}&offset=${g.offset}&limit=60`);
    for (const picture of data.pictures) {
      const img = document.createElement("img"); img.loading = "lazy"; img.src = picture.thumb; img.alt = picture.title;
      img.onclick = () => openViewer(picture.url, picture.name);
      $("grid").append(img);
    }
    g.offset += data.pictures.length; g.more = data.more;
    $("gridMore").textContent = g.offset ? (g.more ? "" : `${g.offset} pictures`) : "No pictures yet. Ask her for one.";
  } catch (error) { $("gridMore").textContent = error.message; }
  g.loading = false;
}
$("grid").addEventListener("scroll", () => { const g = $("grid"); if (g.scrollHeight - g.scrollTop - g.clientHeight < 600) morePictures(); });
let viewing = null;
function openViewer(url, name) {
  viewing = url;
  const video = /\.mp4($|\?)/.test(url);
  $("viewerImg").classList.toggle("hidden", video); $("viewerVideo").classList.toggle("hidden", !video);
  if (video) $("viewerVideo").src = url; else $("viewerImg").src = url;
  $("viewerSave").href = url; $("viewerSave").download = name || url.split("/").pop();
  $("viewer").classList.remove("hidden");
}
$("viewerClose").onclick = () => { $("viewer").classList.add("hidden"); $("viewerVideo").pause(); };
$("viewerShare").onclick = async () => {
  try {
    const blob = await (await fetch(viewing, { credentials: "same-origin" })).blob();
    const file = new File([blob], viewing.split("/").pop().split("?")[0], { type: blob.type });
    if (navigator.canShare && navigator.canShare({ files: [file] })) await navigator.share({ files: [file] });
    else toast("Use Save on this phone instead.");
  } catch (error) { if (error.name !== "AbortError") toast("Couldn't share it."); }
};

// ---------- music: your library on the PC, playing on the phone ----------
const player = $("player");
const ICON_PLAY = '<svg viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>';
const ICON_PAUSE = '<svg viewBox="0 0 24 24"><path d="M7 5h4v14H7zM13 5h4v14h-4z"/></svg>';
$("musicBtn").onclick = openMusic;
async function openMusic() {
  $("music").classList.remove("hidden");
  if (!state.music) {
    $("musicList").innerHTML = '<div class="note center">Loading your music…</div>';
    try { state.music = await api("/api/music/library"); } catch (error) { $("musicList").innerHTML = `<div class="note center">${esc(error.message)}</div>`; return; }
    state.music.byId = new Map(state.music.tracks.map((t) => [t.id, t]));
    state.music.albumById = new Map(state.music.albums.map((a) => [a.id, a]));
  }
  drawMusic();
}
document.querySelectorAll(".music-tabs button").forEach((b) => b.onclick = () => {
  state.tab = b.dataset.tab; document.querySelectorAll(".music-tabs button").forEach((x) => x.classList.toggle("on", x === b)); drawMusic();
});
$("musicSearch").oninput = () => drawMusic();
function cover(album) {
  if (!album) return "/core.png";
  const art = album.maeve || album.art;
  return art ? "/music" + art : "/core.png";
}
function time(s) { s = Math.max(0, Math.floor(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; }
function drawMusic(albumId) {
  const list = $("musicList"), m = state.music, term = $("musicSearch").value.trim().toLowerCase();
  list.innerHTML = "";
  if (!m) return;
  const match = (...values) => !term || values.some((v) => (v || "").toString().toLowerCase().includes(term));
  if (albumId !== undefined) {
    const album = m.albumById.get(albumId), tracks = m.tracks.filter((t) => t.album_id === albumId);
    const head = document.createElement("div"); head.className = "album-head";
    head.innerHTML = `<img src="${cover(album)}" alt=""><div><div class="t"></div><div class="note"></div><div class="row"><button class="pill play-all">Play</button><button class="pill shuffle-all">Shuffle</button><button class="pill back-all">Back</button></div></div>`;
    head.querySelector(".t").textContent = album.title; head.querySelector(".note").textContent = [album.artist, album.year].filter(Boolean).join(" · ");
    head.querySelector(".play-all").onclick = () => playList(tracks, 0);
    head.querySelector(".shuffle-all").onclick = () => { state.shuffle = true; $("shuffleBtn").classList.add("on"); playList(shuffled(tracks), 0); };
    head.querySelector(".back-all").onclick = () => drawMusic();
    list.append(head);
    tracks.forEach((t, i) => list.append(trackRow(t, () => playList(tracks, i), t.track || i + 1)));
    return;
  }
  if (state.tab === "albums") {
    const grid = document.createElement("div"); grid.className = "albums";
    for (const album of m.albums.filter((a) => match(a.title, a.artist, a.genre))) {
      const card = document.createElement("button"); card.className = "album";
      card.innerHTML = `<img loading="lazy" src="${cover(album)}" alt=""><div class="t"></div><div class="a"></div>`;
      card.querySelector(".t").textContent = album.title; card.querySelector(".a").textContent = album.artist || "";
      card.onclick = () => drawMusic(album.id);
      grid.append(card);
    }
    list.append(grid);
  } else if (state.tab === "songs") {
    const tracks = m.tracks.filter((t) => match(t.title, t.artist, t.album)).slice(0, 400);
    tracks.forEach((t, i) => list.append(trackRow(t, () => playList(tracks, i))));
  } else {
    for (const playlist of m.playlists.filter((p) => match(p.name))) {
      const tracks = playlist.tracks.map((id) => m.byId.get(id)).filter(Boolean);
      const row = trackRow({ title: playlist.name, artist: `${tracks.length} songs`, duration: 0 }, () => playList(tracks, 0), "♪");
      list.append(row);
    }
    if (!m.playlists.length) list.innerHTML = '<div class="note center">No playlists yet. Make them in Maeve Music on your PC.</div>';
  }
  if (!list.children.length || (list.firstChild.className === "albums" && !list.firstChild.children.length))
    list.innerHTML = '<div class="note center">Nothing here yet.</div>';
}
function trackRow(t, onclick, number = "") {
  const row = document.createElement("button"); row.className = "track";
  row.classList.toggle("on", state.queue[state.index] && state.queue[state.index].id === t.id);
  row.innerHTML = `<span class="n"></span><span class="tt"><div></div><div class="a"></div></span><span class="d"></span>`;
  row.querySelector(".n").textContent = number;
  row.querySelector(".tt div").textContent = t.title || "Untitled";
  row.querySelector(".tt .a").textContent = [t.artist, t.album].filter(Boolean).join(" · ");
  row.querySelector(".d").textContent = t.duration ? time(t.duration) : "";
  row.onclick = onclick; return row;
}
function shuffled(list) { const a = list.slice(); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; }
function playList(tracks, index) { state.queue = tracks.slice(); playAt(index); }
function playAt(index) {
  if (index < 0 || index >= state.queue.length) return;
  state.index = index;
  const t = state.queue[index], album = state.music && state.music.albumById.get(t.album_id);
  player.src = `/music/track/${t.id}`;
  player.play().catch(() => toast("Tap play to start."));
  $("mpTitle").textContent = $("nowTitle").textContent = t.title || "Untitled";
  $("mpArtist").textContent = $("nowArtist").textContent = [t.artist, t.album].filter(Boolean).join(" · ");
  $("mpArt").src = $("nowArt").src = cover(album);
  $("miniPlayer").classList.remove("hidden");
  if ("mediaSession" in navigator) {
    navigator.mediaSession.metadata = new MediaMetadata({ title: t.title || "", artist: t.artist || "", album: t.album || "",
      artwork: [{ src: new URL(cover(album), location.href).href, sizes: "512x512" }] });
  }
  loadLyrics(t);
  if (!$("music").classList.contains("hidden")) document.querySelectorAll(".track").forEach((r) => r.classList.remove("on"));
}
function next(step = 1) {
  if (!state.queue.length) return;
  let i = state.index + step;
  if (i >= state.queue.length) { if (!state.repeat) return; i = 0; }
  if (i < 0) i = 0;
  playAt(i);
}
function drawPlay() { const html = player.paused ? ICON_PLAY : ICON_PAUSE; $("playBtn").innerHTML = html; $("mpPlay").innerHTML = html; }
const toggle = () => player.paused ? player.play() : player.pause();
$("playBtn").onclick = toggle; $("mpPlay").onclick = (e) => { e.stopPropagation(); toggle(); };
$("mpNext").onclick = (e) => { e.stopPropagation(); next(); };
$("nextBtn").onclick = () => next(); $("prevBtn").onclick = () => player.currentTime > 4 ? (player.currentTime = 0) : next(-1);
$("shuffleBtn").onclick = () => {
  state.shuffle = !state.shuffle; $("shuffleBtn").classList.toggle("on", state.shuffle);
  if (state.shuffle && state.queue.length) { const now = state.queue[state.index]; state.queue = [now, ...shuffled(state.queue.filter((t) => t !== now))]; state.index = 0; }
};
$("repeatBtn").onclick = () => { state.repeat = !state.repeat; $("repeatBtn").classList.toggle("on", state.repeat); };
$("miniPlayer").onclick = () => $("now").classList.remove("hidden");
player.addEventListener("play", drawPlay); player.addEventListener("pause", drawPlay);
player.addEventListener("ended", () => next());
player.addEventListener("timeupdate", () => {
  const d = player.duration || 0, c = player.currentTime || 0;
  $("mpBar").style.width = d ? `${(c / d) * 100}%` : "0";
  if (!seeking) $("seek").value = d ? Math.round((c / d) * 1000) : 0;
  $("tNow").textContent = time(c); $("tAll").textContent = time(d);
  syncLyrics();
});
let seeking = false;
$("seek").addEventListener("input", () => { seeking = true; });
$("seek").addEventListener("change", () => { seeking = false; if (player.duration) player.currentTime = ($("seek").value / 1000) * player.duration; });
if ("mediaSession" in navigator) {
  navigator.mediaSession.setActionHandler("play", () => player.play());
  navigator.mediaSession.setActionHandler("pause", () => player.pause());
  navigator.mediaSession.setActionHandler("nexttrack", () => next());
  navigator.mediaSession.setActionHandler("previoustrack", () => next(-1));
}
drawPlay();

// lyrics, line by line when they're timed
$("lyricsBtn").onclick = () => {
  const on = $("lyrics").classList.toggle("hidden") === false;
  $("now").classList.toggle("with-lyrics", on); $("lyricsBtn").classList.toggle("on", on);
};
async function loadLyrics(t) {
  const box = $("lyrics"); box.innerHTML = '<div class="plain">Looking for lyrics…</div>'; state.lyrics = null; state.lyricIndex = -1;
  let data;
  try { data = await api(`/api/music/lyrics/${t.id}`); } catch { data = {}; }
  if (state.queue[state.index] !== t) return;
  state.lyrics = data; box.innerHTML = "";
  if (data.synced && data.synced.length) {
    data.synced.forEach(([at, words]) => {
      const div = document.createElement("div"); div.textContent = words || "♪";
      div.onclick = () => { player.currentTime = at; }; box.append(div);
    });
  } else if (data.plain) { const div = document.createElement("div"); div.className = "plain"; div.textContent = data.plain; box.append(div); }
  else box.innerHTML = `<div class="plain">${data.instrumental ? "Instrumental ♪" : "No lyrics for this song yet."}</div>`;
}
function syncLyrics() {
  const lyrics = state.lyrics;
  if (!lyrics || !lyrics.synced || !lyrics.synced.length) return;
  const now = player.currentTime + 0.25;
  let i = -1;
  for (let k = 0; k < lyrics.synced.length && lyrics.synced[k][0] <= now; k++) i = k;
  if (i === state.lyricIndex) return;
  state.lyricIndex = i;
  const lines = $("lyrics").children;
  for (let k = 0; k < lines.length; k++) lines[k].classList.toggle("on", k === i);
  if (i >= 0 && lines[i] && !$("lyrics").classList.contains("hidden")) lines[i].scrollIntoView({ block: "center", behavior: "smooth" });
}

// ---------- go ----------
if ("serviceWorker" in navigator && window.isSecureContext) navigator.serviceWorker.register("/sw.js").catch(() => {});
document.addEventListener("visibilitychange", () => { if (!document.hidden && state.job) poll(); });
start();
