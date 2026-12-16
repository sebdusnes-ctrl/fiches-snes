"""Construit deux sites de S1 dans un dossier temporaire à partir du modèle : vierge, puis rempli avec des erreurs.

    python tests/test_s1.py [dossier du modèle]
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parent.parent
MODELE = Path(sys.argv[1]) if len(sys.argv) > 1 else RACINE.parent / "Site_S1_Modele"
SITE = Path(tempfile.mkdtemp(prefix="s1_")) / "site"
shutil.copytree(MODELE, SITE, ignore=shutil.ignore_patterns(".git"))
env = {k: v for k, v in os.environ.items() if k not in ("SITE_S1", "LISTE_URL", "LISTE_CLE", "GITHUB_TOKEN")}
env.update(GITHUB_REPOSITORY="Section-Test/site-snes", PYTHONIOENCODING="utf-8")


def s1(action, code=0, **plus):
    r = subprocess.run([sys.executable, str(RACINE / "outils" / "s1.py"), action], cwd=SITE, env={**env, **plus},
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == code, r.stdout + r.stderr
    return r.stdout + r.stderr


def ecrire(nom, d):
    (SITE / nom).write_text(yaml.safe_dump(d, allow_unicode=True), encoding="utf-8")


page = lambda n: (SITE / "docs" / n).read_text(encoding="utf-8")
avant = {f: f.stat().st_mtime_ns for d in ("contenu", "docs") for f in (RACINE / d).rglob("*") if f.is_file()}

# Rien de la section d'origine ne doit apparaître chez une autre
origine = yaml.safe_load((RACINE / "config.yaml").read_text(encoding="utf-8"))
INTERDITS = ["baker", *origine["contact"]["courriels"], origine["url_site"], origine["liste_diffusion"]["url"], "sebdusnes"]


def sans_fuite():
    for f in SITE.rglob("*"):
        if f.suffix in (".html", ".yml", ".gs", ".js", ".json", ".svg") and "_commun" not in f.parts and ".github" not in f.parts:
            t = f.read_text(encoding="utf-8").lower()
            for mot in INTERDITS:
                assert mot.lower() not in t, (f, mot)


# --- 1. modèle vierge
s1("construire")
sans_fuite()
assert "section-test.github.io/site-snes/" in page("affiche.html") and "à régler" in page("index.html")
assert "Nom du collège" in page("controle.html") and "À faire" in page("controle.html")
assert not (SITE / "docs/static/visuels").exists() and not (SITE / "liste_diffusion").exists()
assert "Pas de liste" in s1("courriels")
accueil = (SITE / "README.md").read_text(encoding="utf-8")
assert "[Ouvrir le site](https://section-test.github.io/site-snes/)" in accueil and "github.io/site-snes/admin/)" in accueil
assert not any("inscription.html" in page(p) for p in ("index.html", "stages.html", "affiche.html", "fiches/punitions.html"))
n = len(list((SITE / "docs/fiches").glob("*.html")))
assert n == sum(len(yaml.safe_load(f.read_text(encoding="utf-8"))["fiches"]) for f in (RACINE / "contenu").glob("*.yaml"))
admin = yaml.safe_load(page("admin/config.yml"))
assert admin["backend"]["repo"] == "Section-Test/site-snes"
assert admin["app_title"].startswith("Espace admin · ") and "Baker" not in admin["app_title"]
for c in admin["collections"]:
    for f in c["files"]:
        assert (SITE / f["file"]).exists(), f["file"]

# --- 2. site rempli, erreurs comprises
com = {f["id"]: f for t in (RACINE / "contenu").glob("*.yaml") for f in yaml.safe_load(t.read_text(encoding="utf-8"))["fiches"]}
point = com["punitions"]["en_bref"][0]
ecrire("reglages.yaml", {"nom_college": "Collège Jean d'Ormesson", "courriels": ["section@exemple.org", "pas une adresse"],
                         "permanence": "Salle 12", "liste_url": "https://exemple.org/x"})
affiche = re.sub(r"<[^>]+>", "", re.search(r"En bref</h2>\s*<ul><li>(.*?)</li>", page("fiches/punitions.html"), re.S).group(1))
ecrire("contenu/adaptations.yaml", {"adaptations": [
    {"fiche": "punitions", "encadre": "Chez nous : **cahier orange**.", "points": [
        {"debut": affiche[:70], "nouveau": "NOTRE VERSION"}, {"debut": com["punitions"]["agir"][0][:60], "nouveau": ""},
        {"debut": "ce texte ne figure nulle part dans la fiche", "nouveau": "x"}, {"debut": "court", "nouveau": "x"}]},
    {"fiche": "stage-syndical", "masquer": True}, {"fiche": "elections-professionnelles", "masquer": True},
    {"fiche": "fiche-disparue", "encadre": "x"}]})
ecrire("contenu/fiches_locales.yaml", {"fiches": [
    {"titre": "Parking", "id": "parking", "en_bref": ["Badge à l’accueil."], "source": "CA du 12/11"}, {"titre": "Sans adresse", "en_bref": ["x"]}]})
ecrire("contenu/calendrier.yaml", {"echeances": [{"titre": "Toute l’année", "du": "01/01", "au": "31/12", "fiches": ["punitions", "zzz"]},
                                                 {"titre": "Fausse date", "du": "31/02", "au": "01/03"}]})
s1("construire")
sans_fuite()
p = page("fiches/punitions.html")
assert "NOTRE VERSION" in p and "<strong>cahier orange</strong>" in p and "adaptée par la section du collège Jean d" in p
assert com["punitions"]["agir"][0][:40] not in p
assert not (SITE / "docs/fiches/stage-syndical.html").exists() and "stage-syndical.html" not in page("index.html") + page("stages.html")
assert "Dans notre collège" in page("index.html") and "CA du 12/11" in page("fiches/local-parking.html")
assert "Toute l’année" in page("index.html") and "Collège Jean d" in page("affiche.html") and "Salle 12" in page("index.html")
c = page("controle.html")
for attendu in ("adresse électronique est mal écrite", "script.google.com", "n’existe pas, ou plus", "trop court", "fiche-disparue",
                "Sans adresse", "Fausse date"):
    assert attendu in c, attendu
assert "stage-syndical" in page("admin/config.yml"), "une fiche masquée doit rester choisissable dans l'admin"
code = (SITE / "liste_diffusion/Code.gs").read_text(encoding="utf-8")
assert "collège Jean d’Ormesson" in code and "'section@exemple.org'" in code and "section-test.github.io/site-snes/" in code
assert len(json.loads((SITE / "nouvelles_alertes.json").read_text(encoding="utf-8"))) >= 7
s1("construire")
assert json.loads((SITE / "nouvelles_alertes.json").read_text(encoding="utf-8")) == [], "un point à relire n'est signalé qu'une fois"

# le point commun change sous une adaptation
suivi = SITE / "contenu/suivi_adaptations.json"
d = json.loads(suivi.read_text(encoding="utf-8"))
cle = next(k for k in d if k.startswith("punitions|"))
d[cle]["commun"] = "autre"
suivi.write_text(json.dumps(d), encoding="utf-8")
s1("construire")
assert "a changé" in page("controle.html")

# nouveautés de stages : seulement celles qui n'ont pas été vues
vus = SITE / "contenu/suivi_stages.json"
v = json.loads(vus.read_text(encoding="utf-8"))
vus.write_text(json.dumps(v[1:]), encoding="utf-8")
s1("construire")
assert len(json.loads((SITE / "nouveautes.json").read_text(encoding="utf-8"))) == 1

# fichier illisible : le site se construit quand même ; liste réglée sans clé : échec explicite
(SITE / "contenu/adaptations.yaml").write_text("a: [", encoding="utf-8")
s1("construire")
assert "illisible" in page("controle.html")
ecrire("reglages.yaml", {"nom_college": "X", "liste_url": "https://script.google.com/macros/s/abc/exec"})
s1("construire")
assert "macros/s/abc/exec" in page("inscription.html") and "inscription.html" in page("index.html")
assert "LISTE_CLE" in s1("courriels", code=1)

apres = {f: f.stat().st_mtime_ns for d in ("contenu", "docs") for f in (RACINE / d).rglob("*") if f.is_file()}
assert avant == apres, "le dépôt commun ne doit pas être modifié"
print("TOUS LES TESTS PASSENT —", SITE)
