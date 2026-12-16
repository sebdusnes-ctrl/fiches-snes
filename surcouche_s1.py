"""Site d'une autre section (S1) construit à partir de celui-ci.

Le dépôt d'un S1 (modèle : site-s1-modele) ne contient que ses réglages et ses contenus propres ; les fiches,
les stages, les modèles de pages et ce programme viennent de ce dépôt-ci à chaque construction (outils/s1.py).
build.py appelle cette surcouche quand la variable d'environnement SITE_S1 donne le dossier du S1 :

  reglages.yaml                 nom du collège, contacts, liste de diffusion
  contenu/adaptations.yaml      par fiche : masquer, encadré « Dans notre collège », points remplacés ou retirés
  contenu/fiches_locales.yaml   fiches propres au collège (thème « Dans notre collège »)
  contenu/textes.yaml           titres et intros ; vide = texte commun
  contenu/calendrier.yaml       échéances locales, en plus du calendrier commun
  contenu/his/his.yaml          HIS

Une erreur dans ces fichiers n'arrête jamais la publication : l'élément est ignoré et signalé dans « alertes »
(page controle.html, et ticket GitHub).
"""
import datetime as dt
import hashlib
import html
import json
import os
import re
from pathlib import Path

import yaml

THEME_LOCAL = "dans-notre-college"
PARTIES = ("en_bref", "textes", "agir")
A_REGLER = "(nom du collège à régler)"
JOURS_RELECTURE = 60   # durée d'affichage de « le point commun a changé »
NOTE_PIED = ("Fiches de synthèse rédigées par des sections SNES-FSU à partir des publications nationales du SNES-FSU. "
             "En cas de doute, la publication d’origine et la section font foi.")


def lire(fichier, alertes):
    if not fichier.exists():
        return {}
    try:
        d = yaml.safe_load(fichier.read_text(encoding="utf-8")) or {}
        if isinstance(d, dict):
            return d
    except (yaml.YAMLError, UnicodeDecodeError):
        pass
    alertes.append(f"Le fichier {fichier.name} est illisible : il est ignoré. Rétablissez sa version précédente sur GitHub.")
    return {}


def texte(valeur):
    return str(valeur or "").strip()


def nom_college(reglages):
    """« Collège Jean Moulin », « collège Jean Moulin » ou « Jean Moulin » → « Jean Moulin »."""
    return re.sub(r"(?i)^coll[eè]ge\s+", "", texte(reglages.get("nom_college")))


def depot():
    return os.environ.get("GITHUB_REPOSITORY", "")


def adresse_site(reglages):
    """Adresse GitHub Pages déduite du dépôt, sauf adresse imposée dans les réglages."""
    url = texte(reglages.get("adresse_site"))
    if not url and "/" in depot():
        proprio, nom = depot().split("/", 1)
        proprio = proprio.lower()
        url = f"https://{proprio}.github.io/" + ("" if nom.lower() == f"{proprio}.github.io" else f"{nom}/")
    return url


def regler(config, textes, site, alertes):
    """Remplace tout ce qui est propre à la section d'origine : rien d'elle ne doit passer chez une autre."""
    r = lire(site / "reglages.yaml", alertes)
    nom = nom_college(r)
    section = f"du collège {nom}" if nom else f"du collège {A_REGLER}"
    config["college"] = f"Collège {nom}" if nom else f"Collège {A_REGLER}"
    config["url_commun"] = config.get("url_site", "")
    config["url_site"] = adresse_site(r)
    contact = config.setdefault("contact", {})
    contact.pop("courriel", None)
    contact["correspondant"] = texte(r.get("correspondant"))
    contact["courriels"] = [texte(c) for c in r.get("courriels") or [] if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", texte(c))]
    if len(contact["courriels"]) < len([c for c in r.get("courriels") or [] if texte(c)]):
        alertes.append("Réglages : une adresse électronique est mal écrite, elle n’est pas affichée.")
    liste = config.setdefault("liste_diffusion", {})
    url = texte(r.get("liste_url"))
    if url and not re.fullmatch(r"https://script\.google\.com/macros/s/[\w-]+/exec", url):
        alertes.append("Réglages : l’adresse de la liste de diffusion doit commencer par https://script.google.com/macros/s/ "
                       "et finir par /exec. Elle est ignorée.")
        url = ""
    liste.update(url=url, responsable=f"la section SNES-FSU (S1) {section}")
    config["pdf_visuels"] = False
    config["reglages_s1"] = r

    locaux = {k: v for k, v in lire(site / "contenu" / "textes.yaml", alertes).items() if texte(v)}
    textes.update(note_pied=NOTE_PIED, permanence="")
    textes.update(locaux)
    textes["section"] = f"SNES-FSU — section {section}"
    if texte(r.get("permanence")):
        textes["permanence"] = texte(r["permanence"])


def normaliser(t):
    """Pour retrouver un point copié depuis le site : sans mise en forme, espaces, guillemets ni casse."""
    t = html.unescape(re.sub(r"\*\*|\[|\]\([^)]*\)", "", str(t)))
    t = t.replace("’", "'").replace("‘", "'")
    return re.sub(r"\s+", " ", t).strip(" .…•").lower()


def remplacer_point(fiche, debut, nouveau):
    """Remplace (ou retire, si nouveau est vide) le seul point contenant « debut ». Renvoie (message, point d'origine)."""
    cle = normaliser(debut)
    if len(cle) < 15:
        return "le début du point à remplacer est trop court (une dizaine de mots, copiés depuis la fiche)", None
    trouves = [(p, i) for p in PARTIES for i, t in enumerate(fiche.get(p) or []) if cle in normaliser(t)]
    if not trouves:
        return f"le point « {debut[:60]}… » n’existe pas, ou plus, dans la fiche commune : adaptation non appliquée", None
    if len(trouves) > 1:
        return f"plusieurs points contiennent « {debut[:60]}… » : copiez-en davantage", None
    partie, i = trouves[0]
    origine = fiche[partie][i]
    if nouveau:
        fiche[partie][i] = nouveau
    elif partie == "en_bref" and len(fiche[partie]) == 1:
        return "impossible de retirer le seul point de « En bref »", None
    else:
        del fiche[partie][i]
    return None, origine


def adapter(config, themes, site, alertes):
    """Applique adaptations et fiches locales aux fiches communes (avant tout contrôle de liens)."""
    par_id = {f["id"]: f for th in themes for f in th["fiches"]}
    masquees = set()
    fichier_suivi = site / "contenu" / "suivi_adaptations.json"
    try:
        ancien = json.loads(fichier_suivi.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        ancien = {}
    suivi, aujourdhui = {}, dt.date.today()
    empreinte = lambda t: hashlib.sha1(str(t).encode("utf-8")).hexdigest()[:12]
    for a in lire(site / "contenu" / "adaptations.yaml", alertes).get("adaptations") or []:
        f = par_id.get(a.get("fiche"))
        if not f:
            if a.get("fiche"):
                alertes.append(f"Adaptation : la fiche « {a['fiche']} » n’existe plus, l’adaptation est ignorée.")
            continue
        if a.get("masquer"):
            masquees.add(f["id"])
            continue
        faits = 0
        for p in a.get("points") or []:
            debut, nouveau = texte(p.get("debut")), texte(p.get("nouveau"))
            if not debut:
                continue
            message, origine = remplacer_point(f, debut, nouveau)
            if message:
                alertes.append(f"Fiche « {f['titre']} » : {message}.")
                continue
            faits += 1
            # Le point commun évolue : l'adaptation locale est peut-être périmée. Signalé jusqu'à relecture.
            cle, r = f"{f['id']}|{normaliser(debut)[:80]}", {"commun": empreinte(origine), "local": empreinte(nouveau), "change_le": ""}
            av = ancien.get(cle)
            if av and av["local"] == r["local"]:
                r["change_le"] = aujourdhui.isoformat() if av["commun"] != r["commun"] else av.get("change_le", "")
            suivi[cle] = r
            if r["change_le"] and (aujourdhui - dt.date.fromisoformat(r["change_le"])).days < JOURS_RELECTURE:
                alertes.append(f"Fiche « {f['titre']} » : le point commun que vous avez remplacé (« {debut[:60]}… ») a changé "
                               f"le {dt.date.fromisoformat(r['change_le']):%d/%m/%Y}. Relisez votre version.")
        encadre = texte(a.get("encadre"))
        if encadre or faits:
            f["local"] = {"encadre": encadre, "points": faits}
    fichier_suivi.parent.mkdir(parents=True, exist_ok=True)
    fichier_suivi.write_text(json.dumps(suivi, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    for th in themes:
        th["fiches"] = [f for f in th["fiches"] if f["id"] not in masquees]
    locales = fiches_locales(config, site, alertes)
    if locales:
        theme = {"id": THEME_LOCAL, "titre": "Dans notre collège", "couleur": "#3067b7",
                 "description": "Les fiches propres à notre établissement, rédigées par la section.", "fiches": locales}
        for f in locales:
            f["theme"] = theme
        themes.insert(0, theme)
    themes[:] = [th for th in themes if th["fiches"]]

    # Liens vers une fiche masquée ou inexistante : on garde le texte. Adresses du site d'origine : les nôtres.
    ids = {f["id"] for th in themes for f in th["fiches"]}
    def corriger(v):
        if isinstance(v, str):
            v = re.sub(r"\[([^\]]+)\]\(fiche:([a-z0-9-]+)\)", lambda m: m.group(0) if m.group(2) in ids else m.group(1), v)
            return v.replace(config["url_commun"], config["url_site"]) if config["url_commun"] and config["url_site"] else v
        if isinstance(v, list):
            return [corriger(x) for x in v]
        if isinstance(v, dict):
            return {k: corriger(x) for k, x in v.items()}
        return v
    for th in themes:
        for f in th["fiches"]:
            for k in (*PARTIES, "snes", "liens", "local"):
                if f.get(k):
                    f[k] = corriger(f[k])
    config["textes"] = corriger(config["textes"])


def fiches_locales(config, site, alertes):
    res, vus = [], set()
    for f in lire(site / "contenu" / "fiches_locales.yaml", alertes).get("fiches") or []:
        titre = texte(f.get("titre")) or "sans titre"
        points = {p: [texte(x) for x in f.get(p) or [] if texte(x)] for p in PARTIES}
        ident = texte(f.get("id"))
        if not re.fullmatch(r"[a-z0-9-]+", ident) or not texte(f.get("titre")) or not points["en_bref"]:
            alertes.append(f"Fiche locale « {titre} » : il manque le titre, l’adresse (minuscules, chiffres, tirets) "
                           "ou « En bref ». Elle n’est pas publiée.")
            continue
        ident = "local-" + ident.removeprefix("local-")
        if ident in vus:
            alertes.append(f"Fiche locale « {titre} » : une autre fiche a la même adresse. Elle n’est pas publiée.")
            continue
        vus.add(ident)
        config["sources"][ident] = {"titre": texte(f.get("source")) or "section SNES-FSU du collège", "detail": "", "url": ""}
        res.append({"id": ident, "titre": titre, "resume": texte(f.get("resume")), **points, "source": {"doc": ident},
                    "sources": [{"doc": ident}]})
    return res


def echeances_locales(site, par_id, alertes):
    """Échéances propres au collège ; les dates mal écrites sont signalées et ignorées."""
    bonnes = []
    for e in lire(site / "contenu" / "calendrier.yaml", alertes).get("echeances") or []:
        valide = texte(e.get("titre"))
        for k in ("du", "au"):
            m = re.fullmatch(r"(\d{1,2})/(\d{1,2})", texte(e.get(k)))
            try:
                dt.date(2024, int(m.group(2)), int(m.group(1)))
            except (AttributeError, ValueError):
                valide = ""
        if not valide:
            alertes.append(f"Calendrier : « {texte(e.get('titre')) or 'sans titre'} » : titre manquant ou date mal écrite "
                           "(JJ/MM). L’échéance est ignorée.")
            continue
        bonnes.append(dict(e, fiches=[i for i in e.get("fiches") or [] if i in par_id]))
    return bonnes


def controles(config, alertes):
    """Lignes de la page controle.html : (état, titre, quoi faire)."""
    r, url = config["reglages_s1"], config["url_site"]
    lignes = [
        ("ok" if nom_college(r) else "faire", "Nom du collège", config["college"] if nom_college(r) else
         "Espace admin → Réglages du site → Nom du collège."),
        ("ok" if config["contact"]["courriels"] else "faire", "Adresse de la section",
         ", ".join(config["contact"]["courriels"]) or "Espace admin → Réglages du site → Adresses électroniques."),
        ("ok" if url else "faire", "Adresse du site", url or "Elle se règle toute seule sur GitHub."),
        ("ok" if config["liste_diffusion"]["url"] else "option", "Liste de diffusion et compteur de visites",
         "En place." if config["liste_diffusion"]["url"] else "Facultatif : deuxième partie du tutoriel."),
    ]
    return lignes + [("alerte", "À relire", a) for a in alertes]


def config_admin(config, themes_communs, his):
    """Formulaires de l'espace admin d'un S1 : uniquement ses fichiers à lui."""
    def champ(nom, libelle, aide="", widget="string", **plus):
        return {"name": nom, "label": libelle, "widget": widget, "hint": aide, "required": False, **plus}
    gras = "**gras** pour mettre en gras."
    def points(nom, libelle, **plus):
        return champ(nom, libelle, gras, "list", field={"name": "point", "label": "Point", "widget": "text"}, **plus)
    fiches = [{"label": f"{th['titre']} · {f['titre']}", "value": f["id"]} for th in themes_communs for f in th["fiches"]]
    def fichier(nom, libelle, chemin, champs):
        return {"name": nom, "label": libelle, "files": [{"name": nom, "label": libelle, "file": chemin, "fields": champs}]}
    commun = config["textes"]
    return {
        "backend": {"name": "github", "repo": depot() or "compte/depot", "branch": "main"},
        "site_url": config["url_site"], "display_url": config["url_site"],
        "media_folder": "images", "public_folder": "/images",
        "editor": {"preview": False}, "output": {"yaml": {"quote": "double"}},
        "collections": [
            fichier("reglages", "Réglages du site", "reglages.yaml", [
                champ("nom_college", "Nom du collège", "Sans le mot « collège », ex. Jean Moulin"),
                {"name": "courriels", "label": "Adresses électroniques de la section", "widget": "list", "required": False,
                 "hint": "Visibles par tout le monde : demandez l’accord de chaque personne. Pas d’adresse académique.",
                 "field": {"name": "courriel", "label": "Adresse", "widget": "string"}},
                champ("correspondant", "Vos correspondant·es", "Facultatif, ex. Camille D. (anglais). Avec leur accord."),
                champ("permanence", "Où vous trouver", "ex. Panneau syndical en salle des professeurs"),
                champ("liste_url", "Adresse de la liste de diffusion", "Facultatif, 2e partie du tutoriel : adresse finissant par /exec"),
                champ("adresse_site", "Adresse du site", "À laisser vide.")]),
            his,
            fichier("adaptations", "Adapter une fiche", "contenu/adaptations.yaml", [
                {"name": "adaptations", "label": "Adaptations", "label_singular": "adaptation", "widget": "list", "required": False,
                 "summary": "{{fields.fiche}}", "fields": [
                     {"name": "fiche", "label": "Fiche", "widget": "select", "options": fiches},
                     champ("encadre", "Encadré « Dans notre collège »", "Ajouté à la fiche. " + gras, "text"),
                     {"name": "points", "label": "Points à remplacer ou à retirer", "label_singular": "point", "widget": "list", "required": False,
                      "summary": "{{fields.debut}}", "fields": [
                          {"name": "debut", "label": "Début du point d’origine", "widget": "text",
                           "hint": "Copiez les dix premiers mots depuis la fiche."},
                          champ("nouveau", "Votre texte", "Vide : le point est retiré. " + gras, "text")]},
                     champ("masquer", "Masquer toute la fiche", "La page disparaît du site.", "boolean", default=False)]}]),
            fichier("fiches_locales", "Nos propres fiches", "contenu/fiches_locales.yaml", [
                {"name": "fiches", "label": "Fiches", "label_singular": "fiche", "widget": "list", "required": False, "summary": "{{fields.titre}}",
                 "fields": [
                     {"name": "titre", "label": "Titre", "widget": "string"},
                     {"name": "id", "label": "Adresse de la page", "widget": "string",
                      "pattern": ["^[a-z0-9-]+$", "minuscules sans accent, chiffres et tirets"],
                      "hint": "ex. salle-des-profs. Ne plus la changer ensuite : elle est dans le QR code."},
                     champ("resume", "Résumé (une ligne)"), points("en_bref", "En bref") | {"required": True},
                     points("textes", "Ce que disent les textes"), points("agir", "Ce que vous pouvez faire"),
                     champ("source", "Source", "ex. Règlement intérieur voté au CA du 12/11/2026")]}]),
            fichier("calendrier", "Nos échéances", "contenu/calendrier.yaml", [
                {"name": "echeances", "label": "Échéances", "label_singular": "échéance", "widget": "list", "required": False,
                 "hint": "Affichées en haut de l’accueil pendant leur période, en plus du calendrier commun.",
                 "summary": "{{fields.titre}} ({{fields.du}} → {{fields.au}})", "fields": [
                     {"name": "titre", "label": "Titre", "widget": "string"}, champ("texte", "Texte court", "", "text"),
                     {"name": "du", "label": "Du (JJ/MM)", "widget": "string"}, {"name": "au", "label": "Au (JJ/MM)", "widget": "string"},
                     champ("fiches", "Fiches à remonter", "", "select", multiple=True, options=fiches)]}]),
            fichier("textes", "Textes du site", "contenu/textes.yaml", [
                champ(k, l, "Vide : texte commun, « " + texte(commun.get(k))[:110] + "… »", w) for k, l, w in (
                    ("titre_site", "Titre du site", "string"), ("accroche", "Accroche de l’accueil", "text"),
                    ("esprit", "Encadré « Faire valoir ses droits »", "text"), ("note_pied", "Note en bas de page", "text"),
                    ("inscription_intro", "Page Inscription : introduction", "text"))]),
        ],
    }


def script_google(config, racine, site):
    """Écrit dans liste_diffusion/ le script Google au nom du collège, prêt à copier. Rien sans nom ni adresse."""
    nom, courriels = nom_college(config["reglages_s1"]), config["contact"]["courriels"]
    if not (nom and courriels and config["url_site"]):
        return False
    js = lambda t: t.replace("\\", "").replace("'", "’")
    source = racine / "outils" / "liste_diffusion"
    code = (source / "Code.gs").read_text(encoding="utf-8")
    origine = yaml.safe_load((racine / "config.yaml").read_text(encoding="utf-8"))
    for ancien, nouveau in ((origine["college"][1:], js(f"ollège {nom}")), (origine["url_site"], config["url_site"]),
                            (origine["contact"]["courriels"][0], js(courriels[0]))):
        if ancien not in code:
            raise RuntimeError(f"Code.gs : « {ancien} » introuvable")
        code = code.replace(ancien, nouveau)
    cible = site / "liste_diffusion"
    cible.mkdir(exist_ok=True)
    (cible / "Code.gs").write_text(code, encoding="utf-8")
    (cible / "HIS.html").write_text((source / "HIS.html").read_text(encoding="utf-8"), encoding="utf-8")
    return True


def accueil_depot(config, site):
    """README.md du dépôt du S1 : sa page d'accueil sur GitHub, avec les liens cliquables vers le site."""
    url = config["url_site"]
    if not url:
        return
    titre = config["college"] if nom_college(config["reglages_s1"]) else "votre collège"
    (site / "README.md").write_text(f"""# Le site de la section SNES-FSU : {titre}

## [Ouvrir le site]({url})

| | |
|---|---|
| **[Espace admin]({url}admin/)** | Réglages, HIS, adaptation des fiches |
| **[Contrôle du site]({url}controle.html)** | Ce qui est en place, ce qui reste à faire |
| **[Affiche avec le QR code]({url}affiche.html)** | À imprimer |
| **[Tutoriel]({config["url_commun"]}tuto-s1/)** | Installation, usage au quotidien, dépannage |

Adresse à donner aux collègues : {url}

Cette page et le dossier `docs` sont refaits à chaque construction : ne les modifiez pas, tout se règle dans l'espace admin.
Les fiches communes, les stages et le programme viennent du dépôt
[fiches-snes](https://github.com/sebdusnes-ctrl/fiches-snes) de la section du collège Joséphine Baker.
""", encoding="utf-8")
