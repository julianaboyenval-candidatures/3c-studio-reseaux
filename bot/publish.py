#!/usr/bin/env python3
"""Publication automatique 3C : Ze Pizza et Fourchette & Roulette, Instagram + Facebook (API Graph Meta).

Lancé toutes les 15 min par GitHub Actions. Ne publie QUE les posts au statut « pret » (jamais les Reels : postés à la main par Juliana)
(validés par Juliana) dont l'heure est arrivée (heure de Paris). Rien de créatif ici.

Environnement : AGENCY_BOT_EMAIL, AGENCY_BOT_PASSWORD (base), AGENCY_META_TOKEN (clé Meta de
Juliana, jeton utilisateur qui gère les deux Pages). Ne jamais afficher ces valeurs.

  publish.py          publie ce qui est dû
  publish.py --test   vérifie l'accès Meta aux deux comptes et liste ce qui serait publié, sans rien publier
                      (met quand même à jour la liste « déjà publié » de l'appli)
"""
import datetime, json, os, sys, time, urllib.error, urllib.parse, urllib.request, zoneinfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import agency

GRAPH = "https://graph.facebook.com/v21.0"
PARIS = zoneinfo.ZoneInfo("Europe/Paris")
AVANCE_MIN, RETARD_MAX_H = 10, 26
TEST = "--test" in sys.argv
NOMS = {"zp": ("ze pizza", "zepizza"), "fr": ("fourchette", "roulette", "f&r")}  # repérage des Pages par leur nom


def log(**kw):
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def graph(method, path, token, **params):
    params["access_token"] = token
    data = urllib.parse.urlencode(params).encode()
    url = f"{GRAPH}/{path}"
    req = urllib.request.Request(url + "?" + data.decode()) if method == "GET" else urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode()).get("error", {})
            msg = f"{err.get('message', '')} (code {err.get('code')}/{err.get('error_subcode', '-')})"
        except Exception:
            msg = f"HTTP {e.code}"
        raise RuntimeError("Meta : " + msg) from None


def comptes(settings):
    """{acc: {page_id, page_name, token, ig_id, ig_name}} pour Ze Pizza et F&R."""
    tok = os.environ.get("AGENCY_META_TOKEN", "").strip()
    if not tok:
        raise RuntimeError("AGENCY_META_TOKEN manquant")
    pages = graph("GET", "me/accounts", tok, fields="id,name,access_token,instagram_business_account{id,username}", limit="100").get("data", [])
    ids = settings.get("metaPages") or {}
    out = {"_vues": [x["name"] for x in pages]}
    for acc, mots in NOMS.items():
        p = next((x for x in pages if x["id"] == ids.get(acc)), None) or next((x for x in pages if any(m in x["name"].lower() for m in mots)), None)
        if not p:
            continue
        ig = p.get("instagram_business_account") or {}
        out[acc] = {"page_id": p["id"], "page_name": p["name"], "token": p["access_token"], "ig_id": ig.get("id"), "ig_name": ig.get("username", "")}
    return out


def attendre(c, token):
    for _ in range(60):  # vidéo : jusqu'à ~5 min de préparation
        st = graph("GET", c, token, fields="status_code").get("status_code")
        if st == "FINISHED":
            return
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram a refusé le média (statut {st})")
        time.sleep(5)
    raise RuntimeError("Instagram met trop de temps à préparer le média")


def instagram(a, p, caption):
    fmt = p.get("format") or "Post"
    tok, ig = a["token"], a["ig_id"]
    if fmt == "Reel":
        params = {"media_type": "REELS", "video_url": p["reelUrl"], "caption": caption, "share_to_feed": "true"}
        if p.get("coverUrl"):
            params["cover_url"] = p["coverUrl"]
        c = graph("POST", f"{ig}/media", tok, **params)["id"]
    elif fmt == "Carrousel" and len(p.get("visualUrls") or []) >= 2:
        kids = [graph("POST", f"{ig}/media", tok, image_url=u, is_carousel_item="true")["id"] for u in p["visualUrls"][:10]]
        for k in kids:
            attendre(k, tok)
        c = graph("POST", f"{ig}/media", tok, media_type="CAROUSEL", children=",".join(kids), caption=caption)["id"]
    elif fmt == "Story":
        c = graph("POST", f"{ig}/media", tok, media_type="STORIES", image_url=p["visualUrl"])["id"]
    else:
        c = graph("POST", f"{ig}/media", tok, image_url=p["visualUrl"], caption=caption)["id"]
    attendre(c, tok)
    m = graph("POST", f"{ig}/media_publish", tok, creation_id=c)["id"]
    return m, graph("GET", m, tok, fields="permalink").get("permalink", "")


def facebook(a, p, caption):
    fmt, tok, pid = p.get("format") or "Post", a["token"], a["page_id"]
    if fmt == "Story":
        return ""  # stories Facebook : pas gérées, Instagram suffit
    if fmt == "Reel":
        r = graph("POST", f"{pid}/videos", tok, file_url=p["reelUrl"], description=caption)
        return r.get("id", "")
    if fmt == "Carrousel" and len(p.get("visualUrls") or []) >= 2:
        ph = [graph("POST", f"{pid}/photos", tok, url=u, published="false")["id"] for u in p["visualUrls"][:10]]
        params = {"message": caption}
        for i, x in enumerate(ph):
            params[f"attached_media[{i}]"] = json.dumps({"media_fbid": x})
        return graph("POST", f"{pid}/feed", tok, **params).get("id", "")
    r = graph("POST", f"{pid}/photos", tok, url=p["visualUrl"], message=caption, published="true")
    return r.get("post_id") or r.get("id", "")


def pret(p):
    fmt = p.get("format") or "Post"
    if fmt == "Reel":
        return bool(p.get("reelUrl")) and str(p["reelUrl"]).startswith("https://")
    return bool(p.get("visualUrl")) and str(p["visualUrl"]).startswith("https://")


def lire_publies(acc, posts, anciens, now):
    """Lit ce qui est déjà en ligne (par l'appli ou à la main). Lecture seule côté Meta. Renvoie {acc: doc}."""
    connus = {str(p[k]) for p in posts.values() for k in ("igId", "fbId") if p.get(k) and p[k] != "-"}
    limite = (now - datetime.timedelta(days=60)).isoformat()
    out = {}
    for k, a in acc.items():
        items, soucis = [], []

        def lire(reseau, chemin, champs, limit):
            try:
                return graph("GET", chemin, a["token"], fields=champs, limit=limit).get("data", [])
            except Exception as e:
                soucis.append(f"{reseau} : {str(e)[:200]}")
                return None
        ig = lire("Instagram", f"{a['ig_id']}/media", "id,caption,media_type,media_product_type,permalink,timestamp,media_url,thumbnail_url", "40") if a.get("ig_id") else []
        st = lire("Stories Instagram", f"{a['ig_id']}/stories", "id,caption,media_type,permalink,timestamp,media_url,thumbnail_url", "40") if a.get("ig_id") else []
        fb = lire("Facebook", f"{a['page_id']}/published_posts", "id,message,created_time,permalink_url,full_picture", "40")
        for x, story in [(m, False) for m in ig or []] + [(m, True) for m in st or []]:
            video = x.get("media_type") == "VIDEO"
            items.append({"id": x["id"], "ou": "instagram", "type": "Story" if story else "Reel" if video else "Carrousel" if x.get("media_type") == "CAROUSEL_ALBUM" else "Post",
                          "texte": (x.get("caption") or "")[:1200], "at": x.get("timestamp", ""), "lien": x.get("permalink", ""),
                          "image": (x.get("thumbnail_url") if video else x.get("media_url")) or "", "appli": str(x["id"]) in connus})
        for x in fb or []:
            court = str(x["id"]).split("_")[-1]
            items.append({"id": x["id"], "ou": "facebook", "type": "Post", "texte": (x.get("message") or "")[:1200], "at": x.get("created_time", ""),
                          "lien": x.get("permalink_url", ""), "image": x.get("full_picture", ""), "appli": str(x["id"]) in connus or any(c.split("_")[-1] == court for c in connus)})
        # garde ce qui a disparu de la lecture : stories passées, ou réseau momentanément illisible
        vus = {i["id"] for i in items}
        rates = {"instagram"} if ig is None else set()
        if fb is None:
            rates.add("facebook")
        for o in (anciens.get(k) or {}).get("items") or []:
            if o["id"] not in vus and (o.get("type") == "Story" or o.get("ou") in rates):
                items.append({**o, "image": "" if o.get("type") == "Story" else o.get("image", "")})
        items = sorted((i for i in items if i["at"] >= limite[:10]), key=lambda i: i["at"], reverse=True)[:120]
        out[k] = {"items": items, "at": now.isoformat(timespec="seconds"), "soucis": soucis}
    return out


def main():
    now = datetime.datetime.now(PARIS)
    tok = agency.login()
    data = agency.dump(tok)
    posts = data.get("posts", {})
    settings = (data.get("meta") or {}).get("settings") or {}

    def save(pid, p):
        if not TEST:
            agency.put(tok, "posts", pid, p)

    def hist(p, action, text=""):
        p["history"] = (p.get("history") or [])[-30:] + [{"at": now.isoformat(timespec="seconds"), "by": "claude", "action": action, "text": text}]

    try:
        acc = comptes(settings)
        vues = acc.pop("_vues", [])
        for k, a in acc.items():
            log(compte=k, page=a["page_name"], instagram=a["ig_name"] or "AUCUN")
        manque = [k for k in NOMS if k not in acc]
        if manque:
            log(attention=f"Pages introuvables avec cette clé : {', '.join(manque)}", pages_vues=vues)
    except Exception as e:
        log(erreur_meta=str(e)); log(resume={"publies": 0, "erreurs": 1, "probleme_acces": str(e)})
        return 2

    try:  # ce qui est déjà en ligne, pour que Juliana et le robot évitent les doublons (ne bloque jamais la publication)
        for k, doc in lire_publies(acc, posts, data.get("publies") or {}, now).items():
            agency.put(tok, "publies", k, doc)
            log(lu=k, instagram=sum(i["ou"] == "instagram" for i in doc["items"]), facebook=sum(i["ou"] == "facebook" for i in doc["items"]), soucis=doc["soucis"])
    except Exception as e:
        log(attention="lecture des publications impossible : " + str(e)[:200])

    publies = erreurs = 0
    for pid, p in sorted(posts.items(), key=lambda kv: (kv[1].get("date") or "", kv[1].get("time") or "")):
        if p.get("status") != "pret" or not p.get("date") or p.get("example"):
            continue
        if (p.get("format") or "Post") == "Reel":
            continue  # Reels : Juliana les poste elle-même sur Instagram (sons Insta), jamais en automatique
        try:
            t = datetime.datetime.fromisoformat(f"{p['date']}T{p.get('time') or '12:00'}").replace(tzinfo=PARIS)
        except Exception:
            continue
        if t > now + datetime.timedelta(minutes=AVANCE_MIN):
            continue
        a = acc.get(p.get("account"))
        if not a:
            continue
        if now - t > datetime.timedelta(hours=RETARD_MAX_H):
            p["status"], p["error"] = "erreur", "Heure dépassée depuis plus d'un jour : choisis une nouvelle date puis « Réessayer »."
            hist(p, "erreur", p["error"]); save(pid, p); erreurs += 1; log(erreur=pid, message=p["error"]); continue
        if not pret(p):
            log(saute=pid, raison="visuel ou vidéo pas en ligne (adresse https manquante)"); continue
        caption = p.get("caption") or ""
        if TEST:
            log(serait_publie=pid, compte=p.get("account"), format=p.get("format"), quand=t.isoformat()); continue
        try:
            if not p.get("igId") and a.get("ig_id"):
                p["igId"], p["permalink"] = instagram(a, p, caption)
                save(pid, p)  # pas de doublon si Facebook échoue ensuite
            if not p.get("fbId"):
                p["fbId"] = facebook(a, p, caption) or "-"
            p["status"], p["error"] = "publie", ""
            p["publishedAt"] = datetime.datetime.now(PARIS).isoformat(timespec="seconds")
            hist(p, "publié", "Instagram + Facebook"); save(pid, p); publies += 1
            log(publie=pid, permalink=p.get("permalink", ""))
        except Exception as e:
            p["status"], p["error"] = "erreur", str(e)[:400]
            hist(p, "erreur", p["error"]); save(pid, p); erreurs += 1; log(erreur=pid, message=p["error"])
    log(resume={"publies": publies, "erreurs": erreurs, "test": TEST})
    return 1 if erreurs else 0


if __name__ == "__main__":
    sys.exit(main())
