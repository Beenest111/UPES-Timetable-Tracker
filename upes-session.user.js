// ==UserScript==
// @name         UPES timetable: hand new sessions to the bot
// @namespace    upes-timetable-sync
// @version      1.2
// @description  When you log in to MyUPES, quietly saves the new session as UPES_TOKEN in your GitHub repo.
// @match        https://myupes-beta.upes.ac.in/*
// @grant        GM_xmlhttpRequest
// @grant        GM_getValue
// @grant        GM_setValue
// @connect      api.github.com
// @require      https://cdn.jsdelivr.net/npm/tweetnacl@1.0.3/nacl-fast.min.js
// @require      https://cdn.jsdelivr.net/npm/tweetnacl-sealedbox-js@1.2.0/sealedbox.web.js
// ==/UserScript==

const REPO = "YOUR-GITHUB-USERNAME/myupes-timetable-sync";  // ← your own copy of the repo: username/repo-name

const expiry = t => JSON.parse(atob(t.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))).exp;

function newestSession() {
  let best = null, bestExp = 0;
  for (const store of [localStorage, sessionStorage]) {
    for (let i = 0; i < store.length; i++) {
      for (const t of (store.getItem(store.key(i)) || "").match(/eyJ[\w-]+\.[\w-]+\.[\w-]+/g) || []) {
        try { const e = expiry(t); if (e > bestExp) [best, bestExp] = [t, e]; } catch { /* not a session token */ }
      }
    }
  }
  return [best, bestExp];
}

const github = (token, method, path, body) => new Promise((resolve, reject) => GM_xmlhttpRequest({
  method, url: `https://api.github.com/repos/${REPO}/actions/secrets/${path}`, data: body && JSON.stringify(body),
  headers: { Authorization: `Bearer ${token}`, Accept: "application/vnd.github+json", "Content-Type": "application/json" },
  onload: r => r.status < 300 ? resolve(r.responseText ? JSON.parse(r.responseText) : null)
                              : reject(Object.assign(new Error(`GitHub said ${r.status}`), { status: r.status })),
  onerror: () => reject(new Error("couldn't reach GitHub")),
}));

function toast(text) {
  const d = Object.assign(document.createElement("div"), { textContent: text });
  d.style.cssText = "position:fixed;bottom:16px;right:16px;z-index:2147483647;max-width:380px;padding:10px 14px;" +
    "border-radius:8px;background:#1f2937;color:#fff;font:14px/1.4 system-ui,sans-serif;box-shadow:0 4px 16px #0005";
  document.body.append(d);
  setTimeout(() => d.remove(), 10000);
}

const until = ends => new Date(ends * 1000).toLocaleString();
let tried = 0;  // one status note per session per page load, so a problem shows one message, not a stream
async function check() {
  const [session, ends] = newestSession();
  if (!session || ends === tried) return;
  tried = ends;
  if (ends * 1000 < Date.now())
    return toast("⏳ Timetable bot: the MyUPES session in this browser expired. Log in again with Remember me ticked " +
                 "(click Logout first if MyUPES still shows you as logged in).");
  const sent = GM_getValue("sentExp", 0);
  if (ends <= sent) return toast(`✅ Timetable bot is set. It can read your timetable until ${until(sent)}.`);
  let token = GM_getValue("githubToken", "");
  if (!token) {
    token = (prompt("Timetable bot: paste your GitHub token (asked only once).") || "").trim();
    if (!token) return;
    GM_setValue("githubToken", token);
  }
  try {
    const { key, key_id } = await github(token, "GET", "public-key");
    const sealed = sealedBox.seal(new TextEncoder().encode(session), Uint8Array.from(atob(key), c => c.charCodeAt(0)));
    await github(token, "PUT", "UPES_TOKEN", { encrypted_value: btoa(String.fromCharCode(...sealed)), key_id });
    GM_setValue("sentExp", ends);
    toast(`✅ Timetable bot updated. It can read your timetable until ${until(ends)}.`);
  } catch (e) {
    if ([401, 403, 404].includes(e.status)) GM_setValue("githubToken", "");  // token can't do the job: ask again
    toast(`⚠️ Timetable bot NOT updated: ${e.message}. ` + ({ 401: "Your GitHub token is wrong or expired.",
      403: "Your GitHub token needs the Secrets: Read and write permission.",
      404: `Your GitHub token doesn't include the repo ${REPO}.` }[e.status] || "Reload the page to retry."));
  }
}

if (REPO.startsWith("YOUR-GITHUB-USERNAME/")) {
  toast("⚠️ Timetable bot: open this script in Tampermonkey and put your own repo in the REPO line.");
} else {
  check();
  setInterval(check, 30000);  // MyUPES logs you in without reloading the page
}
