"use strict";
const $ = (id) => document.getElementById(id);
const ADMIN = new URLSearchParams(location.search).get("admin") || "";
async function call(path, body) {
  const init = { headers: { "X-Maeve-Admin": ADMIN } };
  if (body !== undefined) { init.method = "POST"; init.body = JSON.stringify(body); init.headers["Content-Type"] = "application/json"; }
  const answer = await fetch(path, init);
  const data = await answer.json().catch(() => ({}));
  if (!answer.ok) throw new Error(data.error || `Error ${answer.status}`);
  return data;
}
function say(text) { $("msg").textContent = text || ""; }
function drawQR(url) {
  const qr = qrcode(0, "M"); qr.addData(url); qr.make();
  $("qr").innerHTML = qr.createSvgTag({ cellSize: 6, margin: 2, scalable: true });
}
async function refresh() {
  let info;
  try { info = await call("/api/admin/info"); } catch (error) { $("qr").textContent = error.message; return; }
  const ts = info.tailscale;
  $("code").textContent = info.code;
  $("s1state").innerHTML = !ts.installed ? '<span class="warn">Not installed yet.</span>'
    : ts.running ? `<span class="ok">✓ Signed in as this PC: ${ts.name || ""}</span>` : `<span class="warn">${ts.note || "Open Tailscale and sign in."}</span>`;
  $("s3state").innerHTML = ts.serving ? '<span class="ok">✓ On</span>' : "";
  $("serveOn").disabled = !ts.running;
  let url = null;
  if (ts.serving && ts.url) url = ts.url;
  else if (info.lan_urls.length) url = info.lan_urls[0];
  if (url) { drawQR(url); $("url").textContent = url; }
  else $("qr").innerHTML = "<div>The phone code appears here once Tailscale is on (steps 1 to 3).</div>";
  $("autostart").checked = info.autostart; $("lan").checked = info.lan;
  $("lanNote").classList.toggle("warn", info.restart_needed);
  if (info.restart_needed) say("Press Restart phone access to apply the home Wi-Fi switch.");
  $("pinState").textContent = info.pin_set ? "A PIN is set. Saving a new one replaces it." : "No PIN yet: Private Maeve stays locked on the phone until you set one.";
  $("phones").textContent = info.phones ? `${info.phones} phone${info.phones === 1 ? "" : "s"} signed in` : "";
}
$("pinSave").onclick = async () => {
  try { const r = await call("/api/admin/pin", { pin: $("pin").value }); $("pin").value = ""; say(r.message); refresh(); }
  catch (error) { say(error.message); }
};
async function serve(on) {
  say(on ? "Asking Tailscale…" : "Turning it off…"); $("enable").innerHTML = "";
  try {
    const r = await call("/api/admin/tailscale", { on });
    say(r.message);
    if (r.link) $("enable").innerHTML = `Tailscale needs one OK first: <a class="pill" target="_blank" rel="noopener" href="${r.link}">Open Tailscale's approval page</a> and approve it. This page shows ✓ On by itself within a few seconds after (press <b>Turn on phone access</b> again if it doesn't).`;
  } catch (error) { say(error.message); }
  refresh();
}
$("serveOn").onclick = () => serve(true);
$("serveOff").onclick = () => serve(false);
$("autostart").onchange = () => call("/api/admin/autostart", { on: $("autostart").checked }).catch((e) => say(e.message));
$("lan").onchange = async () => { try { const r = await call("/api/admin/lan", { on: $("lan").checked }); say(r.message); } catch (e) { say(e.message); } refresh(); };
$("reset").onclick = async () => {
  if (!confirm("Make a new code? Every phone will need to sign in again.")) return;
  try { const r = await call("/api/admin/reset", {}); say(r.message); } catch (error) { say(error.message); }
  refresh();
};
$("restart").onclick = async () => {
  try { const r = await call("/api/admin/restart", {}); say(r.message); } catch (error) { say(error.message); }
  setTimeout(() => location.reload(), 4000);
};
refresh();
setInterval(refresh, 15000);
