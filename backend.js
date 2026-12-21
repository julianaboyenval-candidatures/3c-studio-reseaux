/* Base Supabase de 3C Studio Réseaux (même méthode que Studio 158, table agency_docs). */
(function () {
  "use strict";
  const C = window.AGENCY_CONFIG || {};
  const KEY = "agency3c.session", TABLE = "/rest/v1/agency_docs";
  const lsGet = () => { try { return JSON.parse(localStorage.getItem(KEY)); } catch (e) { return null; } };
  const lsSet = v => { try { if (v) localStorage.setItem(KEY, JSON.stringify(v)); else localStorage.removeItem(KEY); } catch (e) { /* stockage indisponible */ } };
  const offline = { code: "unavailable" };
  let session = lsGet(), refreshing = null, loginPromise = null, generation = 0;
  const listeners = {}, docListeners = {};
  let cache = {};

  function keepSession(s) {
    session = { access_token: s.access_token, refresh_token: s.refresh_token, user_id: (s.user && s.user.id) || (session && session.user_id), expires_at: Date.now() + (s.expires_in || 3600) * 1000 };
    lsSet(session);
  }
  async function authCall(grant, body) {
    let res;
    try {
      res = await fetch(C.url + "/auth/v1/token?grant_type=" + grant, { method: "POST", headers: { apikey: C.key, "Content-Type": "application/json" }, body: JSON.stringify(body) });
    } catch (e) { throw offline; }
    if (res.status >= 500 || res.status === 429) throw offline;
    if (!res.ok) throw { code: "denied" };
    keepSession(await res.json());
  }
  function refresh() {
    if (!refreshing) {
      refreshing = authCall("refresh_token", { refresh_token: session.refresh_token })
        .catch(e => { if (e.code === "denied") { lsSet(null); session = null; showLogin(); throw offline; } throw e; })
        .finally(() => { refreshing = null; });
    }
    return refreshing;
  }
  async function api(path, opts, retried) {
    if (!session) throw offline;
    if (session.expires_at < Date.now() + 30000) await refresh();
    let res;
    try {
      res = await fetch(C.url + path, Object.assign({}, opts, { headers: Object.assign({ apikey: C.key, Authorization: "Bearer " + session.access_token, "Content-Type": "application/json" }, opts && opts.headers) }));
    } catch (e) { throw offline; }
    if (res.status === 401 && !retried) { await refresh(); return api(path, opts, true); }
    if (res.status === 401 || res.status >= 500 || res.status === 429) throw offline;
    if (!res.ok) throw { code: "invalid_argument", message: "Erreur " + res.status };
    return res;
  }

  /* Lecture de tous les documents, puis envoi à chaque collection écoutée. */
  let pulling = false, pullAgain = false;
  async function pull() {
    if (!session) return;
    if (pulling) { pullAgain = true; return; }
    pulling = true;
    const started = generation;
    try {
      const rows = [];
      for (let from = 0; ; from += 1000) {
        const res = await api(TABLE + "?select=col,id,data&order=col,id&limit=1000&offset=" + from, { method: "GET" });
        const page = await res.json();
        rows.push(...page);
        if (page.length < 1000) break;
      }
      if (started !== generation) pullAgain = true;
      else { cache = {}; rows.forEach(r => { cache[r.col + "/" + r.id] = r.data; }); Object.keys(listeners).forEach(col => {
        const docs = rows.filter(r => r.col === col).map(r => ({ id: r.id, exists: true, data: () => r.data }));
        listeners[col].forEach(l => l.next({ docs, size: docs.length, empty: !docs.length, metadata: { fromCache: false, hasPendingWrites: false } }));
      }); Object.keys(docListeners).forEach(key => { const d = cache[key]; docListeners[key].forEach(l => l.next({ id: key.split("/")[1], exists: d !== undefined, data: () => d })); }); }
    } catch (e) {
      Object.keys(listeners).forEach(col => listeners[col].forEach(l => { if (l.error) l.error(e); }));
    }
    pulling = false;
    if (pullAgain) { pullAgain = false; pull(); }
  }
  let pullTimer = 0;
  const pullSoon = () => { clearTimeout(pullTimer); pullTimer = setTimeout(pull, 400); };
  addEventListener("online", pullSoon);
  addEventListener("focus", pullSoon);
  document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") pullSoon(); });
  setInterval(() => { if (document.visibilityState === "visible") pull(); }, 60000);

  const db = {
    collection(col) {
      return {
        doc(id) {
          return {
            async set(data) {
              await api(TABLE + "?on_conflict=col,id", { method: "POST", headers: { Prefer: "resolution=merge-duplicates,return=minimal" }, body: JSON.stringify({ user_id: session && session.user_id, col, id, data, updated_at: new Date().toISOString() }) });
              cache[col + "/" + id] = data; generation++; pullSoon();
            },
            async update(patch) {
              const cur = cache[col + "/" + id];
              if (cur === undefined) throw { code: "not_found" };
              const next = Object.assign({}, cur, patch);
              Object.keys(patch).forEach(k => { if (patch[k] && patch[k].__delete__) delete next[k]; });
              cache[col + "/" + id] = next;
              await this.set(next);
            },
            onSnapshot(next, error) {
              const key = col + "/" + id, l = { next, error };
              (docListeners[key] = docListeners[key] || []).push(l);
              pullSoon();
              return () => { docListeners[key] = docListeners[key].filter(x => x !== l); };
            },
            async delete() {
              await api(TABLE + "?col=eq." + encodeURIComponent(col) + "&id=eq." + encodeURIComponent(id), { method: "DELETE", headers: { Prefer: "return=minimal" } });
              generation++; pullSoon();
            }
          };
        },
        onSnapshot(next, error) {
          const l = { next, error };
          (listeners[col] = listeners[col] || []).push(l);
          pullSoon();
          return () => { listeners[col] = listeners[col].filter(x => x !== l); };
        }
      };
    }
  };

  /* Écran de connexion : le mot de passe n'est jamais gardé, seulement le jeton de session. */
  function showLogin() {
    if (loginPromise) return loginPromise;
    loginPromise = new Promise(resolve => {
      const box = document.createElement("div");
      box.className = "login";
      box.innerHTML = `<form class="loginform" novalidate>
        <div class="loginlogo">3C</div><h1>Studio Réseaux 🍕</h1><p class="loginsub">Ze Pizza · Fourchette &amp; Roulette</p>
        <label class="f">E-mail<input class="inp" id="l-email" type="email" autocomplete="username" autocapitalize="none" required></label>
        <label class="f">Mot de passe<input class="inp" id="l-pass" type="password" autocomplete="current-password" required></label>
        <div class="err" id="l-err" hidden></div>
        <button class="btn" type="submit">Me connecter</button>
      </form>`;
      document.body.appendChild(box);
      box.querySelector("form").addEventListener("submit", async ev => {
        ev.preventDefault();
        const err = box.querySelector("#l-err"), btn = box.querySelector("button");
        err.hidden = true; btn.disabled = true;
        try {
          await authCall("password", { email: box.querySelector("#l-email").value.trim(), password: box.querySelector("#l-pass").value });
          box.remove(); loginPromise = null; pullSoon(); resolve();
        } catch (e) {
          err.textContent = e.code === "denied" ? "E-mail ou mot de passe incorrect." : "Pas de réseau : il en faut pour te connecter la première fois.";
          err.hidden = false; btn.disabled = false;
        }
      });
    });
    return loginPromise;
  }

  window.AgencyBackend = {
    async ready() { if (!session) await showLogin(); return db; },
    user() { return session && session.user_id; },
    /* rôle du compte connecté : owner, equipe, ou aucun */
    async role() {
      const k = "agency3c.role." + (session && session.user_id);
      try {
        const rows = await (await api("/rest/v1/agency_members?select=*", { method: "GET" })).json();
        const r = rows[0] ? rows[0].role : "aucun";
        try { localStorage.setItem(k, r); localStorage.setItem(k + ".nom", (rows[0] && rows[0].nom) || ""); } catch (e) { /* stockage indisponible */ }
        return r;
      } catch (e) { try { return localStorage.getItem(k) || ""; } catch (x) { return ""; } }
    },
    nom() { try { return localStorage.getItem("agency3c.role." + (session && session.user_id) + ".nom") || ""; } catch (e) { return ""; } },
    /* photo envoyée par l'équipe : dossier equipe/ uniquement */
    async upload(blob) {
      const rnd = Array.from(crypto.getRandomValues(new Uint8Array(12)), x => x.toString(16).padStart(2, "0")).join("");
      const name = "equipe/" + rnd + ".jpg";
      await api("/storage/v1/object/agency3c/" + name, { method: "POST", headers: { "Content-Type": "image/jpeg" }, body: blob });
      return C.url + "/storage/v1/object/public/agency3c/" + name;
    },
    logout() { lsSet(null); session = null; location.reload(); }
  };

  if ("serviceWorker" in navigator) addEventListener("load", () => {
    /* nouvelle version : la page se recharge toute seule, sauf si on est en train d'écrire */
    let avant = !!navigator.serviceWorker.controller, neuve = false;
    const libre = () => { const s = document.getElementById("sheet"); return (!s || s.hidden) && !document.querySelector(".login") && !Array.from(document.querySelectorAll("textarea")).some(t => t.value.trim()) && !/^(INPUT|TEXTAREA|SELECT)$/.test((document.activeElement || {}).tagName || ""); };
    const essai = () => { if (neuve && libre()) { neuve = false; location.reload(); } };
    navigator.serviceWorker.addEventListener("controllerchange", () => { if (avant) { neuve = true; essai(); } avant = true; });
    setInterval(essai, 5000);
    navigator.serviceWorker.register("sw.js").then(r => { document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible") r.update().catch(() => { /* hors ligne */ }); }); }).catch(() => { /* l'appli marche quand même en ligne */ });
  });
})();
