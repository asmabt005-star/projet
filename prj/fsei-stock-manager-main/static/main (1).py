"""FastAPI application for FSEI Stock Manager, backed by the existing MySQL DB."""
import io
import os
import secrets
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from jinja2 import Environment, FileSystemLoader, select_autoescape
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.utils import simpleSplit
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

import db_mysql_backend as db

BASE = Path(__file__).resolve().parent

@asynccontextmanager
async def lifespan(app):
    db.init()  # Read-only schema/connectivity check; never drops or creates tables.
    yield

app = FastAPI(title="FSEI Stock Manager", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware,
    secret_key=os.getenv("FSEI_SECRET") or secrets.token_hex(32),
    https_only=os.getenv("FSEI_HTTPS") == "1", same_site="lax", max_age=28800)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
env = Environment(loader=FileSystemLoader(BASE / "templates"), autoescape=select_autoescape(["html"]))
env.globals.update(numero=db.numero)

LABELS = {
    "entree": "Bon d’entrée", "sortie": "Bon de sortie",
    "decharge": "Fiche de décharge", "reintegration": "Bon de réintégration",
}
NAV = {
    "dashboard": "Tableau de bord", "magasins": "Magasins", "articles": "Articles",
    "stocks": "État des stocks", "entree": "Entrées", "sortie": "Sorties / Bons",
    "decharge": "Décharges", "reintegration": "Réintégrations", "equipements": "Patrimoine",
    "alertes": "Alertes", "journal": "Journal des mouvements", "comptes": "Utilisateurs", "audit": "Audit",
}


def user(request):
    uid = request.session.get("uid")
    return db.get_user(uid) if uid else None


def token(request):
    if "csrf" not in request.session:
        request.session["csrf"] = secrets.token_urlsafe(32)
    return request.session["csrf"]


def render(request, page, **kw):
    return HTMLResponse(env.get_template("index.html").render(
        user=user(request), page=page, nav=NAV, csrf=token(request),
        cle=secrets.token_urlsafe(24), labels=LABELS,
        flash=request.session.pop("flash", None), **kw))


def redir(url):
    return RedirectResponse(url, status_code=303)


def check(request, form):
    if not secrets.compare_digest(str(form.get("csrf", "")), str(request.session.get("csrf", "!"))):
        raise HTTPException(403, "Jeton de sécurité invalide.")


def access(request, roles=None):
    current = user(request)
    if not current:
        raise HTTPException(401, "Authentification requise.")
    if roles and current["role"] not in roles:
        raise HTTPException(403, "Accès interdit.")
    return current


@app.get("/")
def home(request: Request):
    return redir("/dashboard" if user(request) else "/login")


@app.get("/login")
def login_get(request: Request):
    return render(request, "login")


@app.post("/login")
async def login_post(request: Request):
    form = await request.form()
    check(request, form)
    account = db.authenticate(str(form.get("username", "")), str(form.get("password", "")))
    if not account:
        request.session["flash"] = "Identifiants incorrects. Utilisez votre adresse e-mail et votre mot de passe."
        return redir("/login")
    request.session.clear()
    request.session["uid"] = account["id"]
    token(request)
    return redir("/dashboard")


@app.post("/logout")
async def logout(request: Request):
    form = await request.form()
    check(request, form)
    request.session.clear()
    return redir("/login")


def _operation_document(oid, page):
    rows = db.query(db.OP_SQL + " WHERE x.id=:oid AND x.type=:kind", {"oid": oid, "kind": page})
    return rows[0] if rows else None


@app.get("/document/{oid}.pdf")
def document(request: Request, oid: int):
    access(request)
    # The existing template links to this route from operation tables.
    # IDs are scoped by operation type only when the page type is supplied by row data;
    # resolve across the four document types without querying nonexistent legacy tables.
    row = None
    for kind in LABELS:
        row = _operation_document(oid, kind)
        if row:
            break
    if not row:
        raise HTTPException(404, "Document introuvable.")
    buf = io.BytesIO()
    pdf = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    title = LABELS[row["type"]]
    doc_number = db.numero(row)
    pdf.setTitle(f"{title} {doc_number}")
    for filename, x in (("uhbc.png", 42), ("fsei.png", width - 99)):
        image_path = BASE / "static" / filename
        if image_path.exists():
            pdf.drawImage(str(image_path), x, height - 105, 57, 57, mask="auto")
    pdf.setFont("Helvetica", 9)
    pdf.drawCentredString(width/2, height-49, "République algérienne démocratique et populaire")
    pdf.drawCentredString(width/2, height-64, "Université Hassiba Benbouali de Chlef")
    pdf.drawCentredString(width/2, height-79, "Faculté des sciences exactes et informatique")
    pdf.setFillColorRGB(.04, .19, .32)
    pdf.setFont("Helvetica-Bold", 19)
    pdf.drawCentredString(width/2, height-137, title.upper())
    pdf.setFont("Helvetica", 12)
    pdf.drawCentredString(width/2, height-158, doc_number)
    pdf.setFillColorRGB(0, 0, 0)
    fields = [
        ("Date", row.get("date_op")), ("Magasin", row.get("magasin")),
        ("Article", f"{row.get('ref') or ''} — {row.get('article') or ''}"),
        ("Quantité", row.get("qte")), ("Variation du stock", row.get("delta")),
        ("Inventaire", row.get("inventaire")), ("Série", row.get("serie")),
        ("Bénéficiaire", row.get("beneficiaire")), ("Structure", row.get("structure")),
        ("Justificatif / autorisation", row.get("justificatif")),
        ("État constaté", row.get("etat")), ("Échéance", row.get("echeance")),
        ("Agent de saisie", row.get("agent")), ("Observations", row.get("notes")),
    ]
    y = height - 191
    for key, value in fields:
        if value in (None, ""):
            continue
        pdf.setFont("Helvetica-Bold", 9)
        pdf.drawString(44, y, str(key))
        pdf.setFont("Helvetica", 10)
        for line in simpleSplit(str(value), "Helvetica", 10, width-248):
            if y < 90:
                pdf.showPage(); y = height - 50
            pdf.drawString(205, y, line)
            y -= 13
        y -= 9
    if y < 145:
        pdf.showPage(); y = height - 70
    pdf.setFont("Helvetica-Bold", 10)
    for i, label in enumerate(("Magasinier", "Bénéficiaire / réceptionnaire", "Responsable habilité")):
        pdf.drawCentredString(105 + 190*i, y-23, label)
    pdf.setFont("Helvetica-Oblique", 9)
    pdf.drawCentredString(width/2, 45, "Prototype — modèle à valider par la faculté. Signatures manuscrites requises.")
    pdf.save(); buf.seek(0)
    return StreamingResponse(buf, media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{doc_number}.pdf"'})


@app.get("/{page}")
def get_page(request: Request, page: str):
    if not user(request):
        return redir("/login")
    if page not in NAV:
        raise HTTPException(404)
    current = access(request, ("admin",) if page in ("comptes", "audit") else None)
    data = {}
    magasins = db.query("SELECT id,code,nom,localisation FROM magasins WHERE actif=1 ORDER BY nom")
    articles = db.query("""SELECT a.id,a.reference AS ref,a.designation AS nom,
        c.libelle AS categorie,a.unite,a.type FROM articles a
        LEFT JOIN categories c ON c.id=a.categorie_id WHERE a.actif=1 ORDER BY a.designation""")
    if page == "dashboard":
        data.update(stocks=db.query(db.STOCK_SQL),
            operations=db.query(db.OP_SQL + " ORDER BY x.date_op DESC,x.id DESC LIMIT 8"),
            alert_data=db.alerts(), counts=db.dashboard_counts())
    if page in ("magasins", "articles", "stocks", "entree", "sortie"):
        data.update(magasins=magasins, articles=articles)
    if page == "stocks":
        data["stocks"] = db.query(db.STOCK_SQL + " ORDER BY magasin,article")
    if page in LABELS:
        data["operations"] = db.query(db.OP_SQL + " WHERE x.type=:kind ORDER BY x.date_op DESC,x.id DESC", {"kind": page})
    if page == "decharge":
        data["equipements"] = db.query(db.EQ_SQL + " WHERE e.statut='disponible' ORDER BY e.numero_inventaire")
    if page == "reintegration":
        data.update(affectations=db.query(db.AFF_SQL + " WHERE dd.actif=1 ORDER BY d.date_affectation DESC"), magasins=magasins)
    if page == "equipements":
        data.update(equipements=db.query(db.EQ_SQL + " ORDER BY e.numero_inventaire"),
            affectations=db.query(db.AFF_SQL + " WHERE dd.actif=1 ORDER BY d.date_affectation DESC"))
    if page == "alertes":
        data["alert_data"] = db.alerts()
    if page == "journal":
        data["operations"] = db.query(db.OP_SQL + " ORDER BY x.date_op DESC,x.id DESC")
    if page == "comptes":
        data["comptes"] = db.query("SELECT id,email AS username,role FROM utilisateurs ORDER BY email")
    if page == "audit":
        data["audit"] = db.query("""SELECT al.id,al.date_heure AS date_op,u.email AS username,
            al.action,CONCAT(al.entite,': ',COALESCE(al.details,'')) AS detail
            FROM audit_log al LEFT JOIN utilisateurs u ON u.id=al.utilisateur_id
            ORDER BY al.id DESC""")
    return render(request, page, **data)


@app.post("/{page}")
async def post_page(request: Request, page: str):
    if page not in NAV:
        raise HTTPException(404)
    current = access(request)
    form = await request.form()
    check(request, form)
    data = dict(form)
    uid = current["id"]
    try:
        if page == "magasins":
            db.add_magasin(uid, data.get("code"), data.get("nom"), data.get("localisation"))
        elif page == "articles":
            db.add_article(uid, data.get("ref"), data.get("nom"), data.get("categorie"), data.get("unite"), data.get("type"))
        elif page == "stocks":
            db.set_seuil(uid, db.integer(data.get("magasin_id"), "Magasin"),
                         db.integer(data.get("article_id"), "Article"), data.get("seuil"))
        elif page == "comptes":
            if current["role"] != "admin":
                raise HTTPException(403, "Accès interdit.")
            db.add_user(data.get("username"), str(data.get("password", "")), data.get("role"), uid)
        elif page in LABELS:
            if current["role"] not in ("admin", "magasinier"):
                raise HTTPException(403, "Accès interdit.")
            oid = db.op(uid, page, data)
            request.session["flash"] = "Opération enregistrée et document disponible."
            return redir("/" + page + "#op-" + str(oid))
        else:
            raise HTTPException(404)
        request.session["flash"] = "Enregistrement réussi."
    except db.RuleError as exc:
        request.session["flash"] = "Erreur : " + str(exc)
    except IntegrityError:
        request.session["flash"] = "Erreur : référence déjà utilisée ou donnée incompatible avec la base de données."
    except SQLAlchemyError:
        request.session["flash"] = "Erreur MySQL : vérifiez les données saisies et les relations entre les tables."
    return redir("/" + page)
