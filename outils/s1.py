"""Construit et entretient le site d'une autre section (S1). Lancé par le workflow du dépôt de cette section.

Usage, dans le dépôt du S1 (ce dépôt-ci étant récupéré dans _commun/) :
  python _commun/outils/s1.py construire   site dans docs/, page de contrôle, script Google, changements de stages
  python _commun/outils/s1.py courriels    HIS et alertes de stages (si la liste de diffusion est en place)
  python _commun/outils/s1.py prevenir     ticket GitHub s'il y a du nouveau à relire (GitHub écrit à la section)
"""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
SITE = Path(os.environ.setdefault("SITE_S1", str(Path.cwd()))).resolve()
sys.path.insert(0, str(RACINE))
import surcouche_s1 as S1  # noqa: E402

VUS = SITE / "contenu" / "suivi_stages.json"
NOUVEAUTES = SITE / "nouveautes.json"
ALERTES = SITE / "contenu" / "suivi_alertes.json"


def lire_json(fichier, defaut):
    try:
        return json.loads(fichier.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaut


def ecrire_json(fichier, donnees):
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(json.dumps(donnees, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def nouveautes_stages():
    """Entrées du journal commun des stages pas encore vues par ce site. Premier passage : rien n'est annoncé."""
    journal = json.loads((RACINE / "contenu" / "stages.json").read_text(encoding="utf-8")).get("journal", [])
    cle = lambda e: "|".join(str(e.get(k, "")) for k in ("jour", "id", "type", "changement"))
    vus = lire_json(VUS, None)
    nouvelles = [] if vus is None else [e for e in journal if cle(e) not in vus]
    ecrire_json(NOUVEAUTES, nouvelles)
    ecrire_json(VUS, [cle(e) for e in journal])
    return nouvelles


def construire():
    lance("his_entretien.py")
    import build
    config = build.construire()
    nouveautes_stages()
    alertes = config["alertes"]
    avant = lire_json(ALERTES, {}).get("alertes", [])
    ecrire_json(ALERTES, {"alertes": alertes})
    ecrire_json(SITE / "nouvelles_alertes.json", [a for a in alertes if a not in avant])
    for a in alertes:
        print("À relire :", a)


def lance(script, *args):
    subprocess.run([sys.executable, str(RACINE / "outils" / script), *args], check=True, cwd=SITE)


def courriels():
    ignorees = []
    url = S1.texte(S1.lire(SITE / "reglages.yaml", ignorees).get("liste_url"))
    if not url:
        print("Pas de liste de diffusion : aucun courriel.")
        return
    if not os.environ.get("LISTE_CLE"):
        sys.exit("La liste de diffusion est réglée, mais la clé LISTE_CLE manque dans les secrets GitHub (tutoriel, 2e partie).")
    os.environ["LISTE_URL"] = url
    lance("alertes.py", str(NOUVEAUTES))
    lance("his.py")


def prevenir():
    alertes = lire_json(SITE / "nouvelles_alertes.json", [])
    if not alertes or not os.environ.get("GITHUB_TOKEN"):
        return
    corps = ("Le site est en ligne, mais ceci est à relire dans l’espace admin :\n\n" + "\n".join(f"- {a}" for a in alertes)
             + "\n\nUne fois corrigé, vous pouvez fermer ce ticket (bouton « Close issue »).")
    req = urllib.request.Request(f"https://api.github.com/repos/{S1.depot()}/issues", method="POST",
                                 data=json.dumps({"title": "Site : points à relire", "body": corps}).encode("utf-8"),
                                 headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print("Ticket créé." if r.status == 201 else f"Ticket : réponse {r.status}")


if __name__ == "__main__":
    actions = {"construire": construire, "courriels": courriels, "prevenir": prevenir}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        sys.exit(__doc__)
    actions[sys.argv[1]]()
