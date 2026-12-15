"""Veille des fiches : repère ce qui pourrait rendre une fiche périmée. Écrit contenu/veille.json,
affiché par la page « Veille des fiches » du portail.

Usage : python outils/veille.py      (lancé chaque matin par GitHub Actions, avec le relevé des stages)
Trois signaux :
  - sources modifiées : chaque page source de config.yaml (sauf Légifrance, qui refuse les robots) est relue ;
    son texte est découpé en phrases, et l'on garde l'empreinte de chacune. Des phrases ajoutées ou retirées
    signalent la source, avec les fiches qui la citent. Page morte (erreur, redirection ailleurs) : signalée aussi.
    Premier passage, ou nouvelle source : enregistrée sans être signalée ;
  - nouveaux articles : flux RSS de snes.edu et lille.snes.edu, rapprochés des fiches par les mots de leur titre
    et de leur résumé (à trier à la main) ;
  - fiches anciennes : non modifiées depuis plus d'un an (dates de contenu/suivi_fiches.json).
Ne fait jamais échouer le relevé : une source injoignable est notée, et le reste continue.
"""
import datetime as dt
import hashlib
import html
import json
import re
import ssl
import sys
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parent.parent
SORTIE = RACINE / "contenu" / "veille.json"
SUIVI = RACINE / "contenu" / "suivi_fiches.json"
# Fiches enregistrées sans date au premier passage du suivi (7 novembre 2026) : date de référence.
DEBUT_SUIVI = "2026-11-07"
FLUX = {"SNES-FSU": "https://www.snes.edu/feed/", "SNES-FSU Lille": "https://lille.snes.edu/spip.php?page=backend"}
IGNORES = ("legifrance.gouv.fr",)
ANCIENNE_JOURS = 365
ARTICLES_JOURS = 90
SCORE_MIN = 3
# Phrases qui changent sans que le fond change (compteurs, dates relatives, bandeaux).
BRUIT = re.compile(r"(?i)il y a \d+|\bmis à jour\b|\bmaj\b|cookies?|©|\d+\s+(?:vues?|commentaires?|partages?)|"
                   r"tous droits réservés|newsletter|abonnez|se connecter|partager")
MOTS_VIDES = set("""avec pour dans sans sous chez entre vers depuis pendant leur leurs votre vous nous elle elles
ils sont etre peut doit faut fait faire plus moins tout tous toute toutes cette ceci cela quoi comment quand
quel quelle quels quelles fiche fiches droit droits snes ainsi aussi meme apres avant autre autres encore
chaque deux trois jours mois annee rien bien tres comme dont mais donc""".split())


def contexte_ssl():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return None


def telecharger(url):
    """(octets, adresse finale, type) ; lève une exception si la page est injoignable."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (veille des fiches SNES-FSU)"})
    with urllib.request.urlopen(req, timeout=45, context=contexte_ssl()) as r:
        return r.read(), r.geturl(), r.headers.get("content-type", "")


def replier(texte):
    t = unicodedata.normalize("NFKD", texte.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", t).strip()


def texte_html(page):
    """Texte principal d'une page, sans menus, scripts ni pied de page : la zone de contenu (main, article,
    texte SPIP) si elle porte assez de phrases, sinon toute la page."""
    page = re.sub(r"(?is)<(script|style|nav|header|footer|aside|form|noscript|svg)\b.*?</\1>", " ", page)

    def brut(fragment):
        fragment = re.sub(r"(?i)<(?:br|/p|/li|/h\d|/div|/td|/tr)[^>]*>", "\n", fragment)
        return html.unescape(re.sub(r"<[^>]+>", " ", fragment))
    for motif in (r"(?is)<main\b.*?</main>", r"(?is)<article\b.*?</article>",
                  r"(?is)<div[^>]+class=['\"][^'\"]*\b(?:texte|surlignable|entry-content)\b.*"):
        zone = brut(" ".join(re.findall(motif, page)))
        if len(phrases(zone)) >= 15:
            return zone
    return brut(page)


def texte_pdf(octets):
    import fitz  # PyMuPDF
    return "\n".join(p.get_text() for p in fitz.open(stream=octets, filetype="pdf"))


def phrases(texte):
    """Phrases significatives (au moins 30 caractères, sans bruit), normalisées."""
    morceaux = re.split(r"(?<=[.!?;:])\s+|\n+", texte.replace("\xa0", " "))
    vues = {}
    for m in morceaux:
        m = re.sub(r"\s+", " ", m).strip()
        if len(m) >= 30 and not BRUIT.search(m):
            vues.setdefault(hashlib.sha1(replier(m).encode()).hexdigest()[:10], m)
    return vues


def verifier_sources(config, ancien, jour):
    citees = {}
    for th in sorted((RACINE / "contenu").glob("*.yaml")):
        for f in (yaml.safe_load(th.read_text(encoding="utf-8")) or {}).get("fiches") or []:
            sources = f.get("source") or []
            for s in sources if isinstance(sources, list) else [sources]:
                citees.setdefault(s.get("doc"), []).append({"id": f["id"], "titre": f["titre"]})
    resultat = {}
    for doc, src in config["sources"].items():
        url = (src.get("url") or "").strip()
        a = ancien.get(doc) or {}
        r = {"titre": src.get("titre", doc), "url": url, "fiches": citees.get(doc, []),
             "phrases": a.get("phrases", []), "change_le": a.get("change_le"), "changements": a.get("changements", []),
             "ajouts": a.get("ajouts", []), "retraits": a.get("retraits", 0)}
        if not url.startswith("http") or any(d in url for d in IGNORES):
            resultat[doc] = dict(r, statut="non vérifiée", detail="Légifrance refuse les robots : à vérifier à la main"
                                 if url.startswith("http") else "pas d'adresse")
            continue
        try:
            octets, finale, typ = telecharger(url)
        except urllib.error.HTTPError as e:
            if e.code == 403:  # education.gouv.fr (BO) filtre les robots : comme Légifrance
                resultat[doc] = dict(r, statut="non vérifiée", detail="le site refuse les robots (403) : à vérifier à la main")
            else:
                resultat[doc] = dict(r, statut="erreur", detail=f"erreur {e.code}", verifie_le=jour)
            continue
        except Exception as e:  # réseau, délai, certificat
            resultat[doc] = dict(r, statut="injoignable", detail=str(e)[:120], verifie_le=jour)
            continue
        if url.endswith(".pdf") or "pdf" in typ:
            try:
                texte = texte_pdf(octets)
            except Exception:
                texte = ""
        else:
            page = octets.decode("utf-8", "replace")
            texte = texte_html(page)
        vues = phrases(texte)
        if not vues and "pdf" not in typ:
            # Page qui n'est qu'un lien vers un PDF (pense-bête…) : on suit les documents liés.
            vues = {hashlib.sha1(l.encode()).hexdigest()[:10]: f"Document lié : {l}"
                    for l in sorted(set(re.findall(r'href="([^"]+\.pdf)"', page)))}
        r.update(verifie_le=jour, statut="ok", detail="")
        if finale.split("#")[0].rstrip("/") != url.split("#")[0].rstrip("/"):
            r.update(statut="redirigée", detail=f"redirigée vers {finale}")
        if not vues:
            r.update(statut="vide", detail="aucun texte lisible (page changée de forme ?)")
            resultat[doc] = r
            continue
        anciennes = set(r["phrases"])
        if anciennes and anciennes != set(vues):
            ajouts = [vues[h] for h in vues if h not in anciennes]
            retraits = len(anciennes - set(vues))
            r.update(change_le=jour, ajouts=ajouts[:6], nb_ajouts=len(ajouts), retraits=retraits,
                     changements=([jour] + r["changements"])[:6])
        r["phrases"] = sorted(vues)
        # Page qui change presque chaque jour : signalée comme instable (bruit probable).
        recents = [c for c in r["changements"] if (dt.date.fromisoformat(jour) - dt.date.fromisoformat(c)).days < 7]
        r["instable"] = len(recents) >= 4
        resultat[doc] = r
    return resultat


def mots(texte):
    return {m[:-1] if m.endswith(("s", "x")) and len(m) > 4 else m
            for m in re.findall(r"[a-z]{4,}", replier(texte))} - MOTS_VIDES


def lire_flux(ancien, fiches, jour):
    cles = [(f, mots(f"{f['titre']} {f['resume']} {f['id'].replace('-', ' ')}")) for f in fiches]
    articles = {a["url"]: a for a in ancien}
    for source, url in FLUX.items():
        try:
            xml = telecharger(url)[0].decode("utf-8", "replace")
        except Exception as e:
            print(f"Flux {source} injoignable : {e}")
            continue
        for item in re.findall(r"(?s)<item>(.*?)</item>", xml):
            def champ(nom):
                m = re.search(rf"(?s)<{nom}>(.*?)</{nom}>", item)
                return html.unescape(re.sub(r"<!\[CDATA\[|\]\]>|<[^>]+>", " ", html.unescape(m.group(1)))).strip() if m else ""
            lien = champ("link")
            if not lien or lien in articles:
                continue
            titre, resume = re.sub(r"\s+", " ", champ("title")), re.sub(r"\s+", " ", champ("description"))[:400]
            m_titre, m_tout = mots(titre), mots(f"{titre} {resume}")
            proches = []
            for f, k in cles:
                score = 2 * len(k & m_titre) + len((k & m_tout) - m_titre)
                if score >= SCORE_MIN:
                    proches.append({"id": f["id"], "titre": f["titre"], "score": score})
            proches.sort(key=lambda p: -p["score"])
            articles[lien] = {"url": lien, "titre": titre, "resume": resume[:250], "source": source,
                              "repere_le": jour, "fiches": proches[:3]}
    limite = (dt.date.fromisoformat(jour) - dt.timedelta(days=ARTICLES_JOURS)).isoformat()
    garde = [a for a in articles.values() if a["repere_le"] >= limite]
    return sorted(garde, key=lambda a: a["repere_le"], reverse=True)


def fiches_anciennes(fiches, jour):
    suivi = json.loads(SUIVI.read_text(encoding="utf-8")) if SUIVI.exists() else {}
    res = []
    for f in fiches:
        date = (suivi.get(f["id"]) or {}).get("date") or DEBUT_SUIVI
        age = (dt.date.fromisoformat(jour) - dt.date.fromisoformat(date)).days
        if age > ANCIENNE_JOURS:
            res.append({"id": f["id"], "titre": f["titre"], "date": date, "jours": age})
    return sorted(res, key=lambda x: -x["jours"])


def stages_a_voir(jour):
    """Stages à venir dont le lieu ou la date vient de changer (journal du relevé, 14 derniers jours), ou dont
    les deux sources donnent des lieux précis différents (tableau d'inscription / page du SNES-FSU Lille)."""
    f = RACINE / "contenu" / "stages.json"
    if not f.exists():
        return []
    d = json.loads(f.read_text(encoding="utf-8"))
    a_venir = {s["id"]: s for s in d.get("stages", []) if (s.get("date") or "9999") >= jour}
    limite = (dt.date.fromisoformat(jour) - dt.timedelta(days=14)).isoformat()
    res = [{"cle": f"{e['id']}:{e['jour']}:{e['type']}", "stage": e["stage"], "date": a_venir[e["id"]].get("date"),
            "quoi": e["changement"], "jour": e["jour"]}
           for e in d.get("journal", []) if e["jour"] >= limite and e["type"] in ("lieu", "date", "nouveau")
           and e["id"] in a_venir]
    res += [{"cle": f"{s['id']}:ecart:{s['lieu_autre']}", "stage": s["titre"], "date": s.get("date"), "jour": jour,
             "quoi": f"lieux différents : tableau « {s['lieu']} », page du SNES-FSU Lille « {s['lieu_autre']} »"}
            for s in a_venir.values() if s.get("lieu_autre")]
    return res


def main():
    jour = dt.date.today().isoformat()
    config = yaml.safe_load((RACINE / "config.yaml").read_text(encoding="utf-8"))
    fiches = [f for th in sorted((RACINE / "contenu").glob("*.yaml"))
              for f in (yaml.safe_load(th.read_text(encoding="utf-8")) or {}).get("fiches") or []]
    ancien = json.loads(SORTIE.read_text(encoding="utf-8")) if SORTIE.exists() else {}
    sources = verifier_sources(config, ancien.get("sources", {}), jour)
    donnees = {
        "verifie_le": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "site": (config.get("url_site") or "").rstrip("/") + "/",
        "sources": sources,
        "articles": lire_flux(ancien.get("articles", []), fiches, jour),
        "anciennes": fiches_anciennes(fiches, jour),
        "stages": stages_a_voir(jour),
    }
    SORTIE.write_text(json.dumps(donnees, ensure_ascii=False, indent=1), encoding="utf-8")
    nb = {s: sum(1 for v in sources.values() if v["statut"] == s) for s in ("ok", "redirigée", "erreur", "injoignable", "vide", "non vérifiée")}
    changees = [d for d, v in sources.items() if v.get("change_le") == jour]
    print(f"Sources : {nb} ; modifiées aujourd'hui : {', '.join(changees) or 'aucune'}")
    print(f"Articles suivis : {len(donnees['articles'])} ; fiches anciennes : {len(donnees['anciennes'])}")


if __name__ == "__main__":
    sys.exit(main())
