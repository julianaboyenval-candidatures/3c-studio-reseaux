#!/usr/bin/env python3
"""Accès du robot à la base 3C Studio Réseaux (Supabase). Bibliothèque standard uniquement.

Identifiants : variables AGENCY_BOT_EMAIL / AGENCY_BOT_PASSWORD, sinon ~/3c-agency/config/bot.json
({"email":…, "password":…}). Jamais affichés.

  agency.py check                          → « ok » si la connexion marche
  agency.py dump [col]                     → JSON {col:{id:data}} (toutes les collections, ou une seule)
  agency.py get <col> <id>                 → le document (ou null)
  agency.py put <col> <id> <fichier.json>  → crée ou remplace le document
  agency.py update <col> <id> <fichier.json> → fusionne les champs dans le document existant
  agency.py delete <col> <id>
  agency.py upload <fichier> <nom>         → dépose dans le bucket public, affiche l'URL publique
"""
import json, mimetypes, os, sys, urllib.error, urllib.request

URL = "https://vtusvowmjfkpveizkwzs.supabase.co"
BUCKET, TABLE = "agency3c", "/rest/v1/agency_docs"
HERE = os.path.dirname(os.path.abspath(__file__))


def public_key():
    if os.environ.get("AGENCY_SUPABASE_KEY"):
        return os.environ["AGENCY_SUPABASE_KEY"]
    import re
    for p in (os.path.join(HERE, "..", "config.js"), os.path.expanduser("~/3c-agency/web/site/config.js")):
        if os.path.exists(p):
            return re.search(r'key:\s*"([^"]+)"', open(p).read()).group(1)
    sys.exit("Clé publique Supabase introuvable (config.js).")


KEY = public_key()


def req(method, path, body=None, token=None, headers=None, raw=False):
    h = {"apikey": KEY, "Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    h.update(headers or {})
    data = body if raw else (json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(URL + path, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=120) as res:
            txt = res.read().decode() or "null"
            return json.loads(txt) if txt.strip()[:1] in "[{n" else txt
    except urllib.error.HTTPError as e:
        sys.exit(f"Erreur Supabase {e.code} sur {method} {path.split('?')[0]} : {e.read().decode()[:300]}")


def creds():
    e, p = os.environ.get("AGENCY_BOT_EMAIL"), os.environ.get("AGENCY_BOT_PASSWORD")
    if e and p:
        return e, p
    f = os.path.expanduser("~/3c-agency/config/bot.json")
    if os.path.exists(f):
        c = json.load(open(f))
        return c["email"], c["password"]
    sys.exit("Identifiants du robot absents (AGENCY_BOT_EMAIL/PASSWORD ou ~/3c-agency/config/bot.json).")


def login():
    e, p = creds()
    return req("POST", "/auth/v1/token?grant_type=password", {"email": e, "password": p})["access_token"]


def get(tok, col, id_):
    rows = req("GET", f"{TABLE}?select=data&col=eq.{col}&id=eq.{urllib.parse.quote(id_)}", token=tok)
    return rows[0]["data"] if rows else None


def put(tok, col, id_, data):
    req("POST", f"{TABLE}?on_conflict=col,id", {"col": col, "id": id_, "data": data},
        token=tok, headers={"Prefer": "resolution=merge-duplicates,return=minimal"})


def dump(tok, col=None):
    out, off = {}, 0
    while True:
        q = f"{TABLE}?select=col,id,data&order=col,id&limit=1000&offset={off}" + (f"&col=eq.{col}" if col else "")
        rows = req("GET", q, token=tok)
        for r in rows:
            out.setdefault(r["col"], {})[r["id"]] = r["data"]
        if len(rows) < 1000:
            return out
        off += 1000


def upload(tok, path, name):
    ct = mimetypes.guess_type(path)[0] or "application/octet-stream"
    req("POST", f"/storage/v1/object/{BUCKET}/{name}", open(path, "rb").read(), token=tok, raw=True,
        headers={"Content-Type": ct, "x-upsert": "true", "Cache-Control": "max-age=31536000"})
    return f"{URL}/storage/v1/object/public/{BUCKET}/{name}"


import urllib.parse  # noqa: E402


def main(a):
    if not a:
        sys.exit(__doc__)
    tok = login()
    cmd = a[0]
    if cmd == "check":
        req("GET", f"{TABLE}?select=col&limit=1", token=tok); print("ok")
    elif cmd == "dump":
        print(json.dumps(dump(tok, a[1] if len(a) > 1 else None), ensure_ascii=False, indent=1))
    elif cmd == "get":
        print(json.dumps(get(tok, a[1], a[2]), ensure_ascii=False, indent=1))
    elif cmd == "put":
        put(tok, a[1], a[2], json.load(open(a[3], encoding="utf8"))); print("ok", a[1], a[2])
    elif cmd == "update":
        cur = get(tok, a[1], a[2]) or {}
        patch = json.load(open(a[3], encoding="utf8"))
        for k, v in patch.items():
            if isinstance(v, dict) and v.get("__delete__"):
                cur.pop(k, None)
            else:
                cur[k] = v
        put(tok, a[1], a[2], cur); print("ok", a[1], a[2])
    elif cmd == "delete":
        req("DELETE", f"{TABLE}?col=eq.{a[1]}&id=eq.{urllib.parse.quote(a[2])}", token=tok, headers={"Prefer": "return=minimal"}); print("ok")
    elif cmd == "upload":
        print(upload(tok, a[1], a[2]))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
