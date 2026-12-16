"""Met en page le tutoriel « le site de votre section » : tuto/index.html (écrit à la main) → tuto/tuto-site-section.pdf.

Usage : python outils/tuto_s1.py      (Playwright, en local ; à relancer après chaque modification du tutoriel)
"""
from pathlib import Path

from playwright.sync_api import sync_playwright

TUTO = Path(__file__).resolve().parent.parent / "tuto"

with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page()
    pg.goto((TUTO / "index.html").as_uri())
    pg.pdf(path=str(TUTO / "tuto-site-section.pdf"), format="A4", print_background=True, display_header_footer=True,
           header_template="<span></span>", margin={"top": "14mm", "bottom": "16mm", "left": "15mm", "right": "15mm"},
           footer_template='<p style="font-size:8px;color:#666;width:100%;text-align:center">Le site de votre section · '
                           'page <span class="pageNumber"></span> / <span class="totalPages"></span></p>')
    b.close()
print("tuto/tuto-site-section.pdf")
