"""MySQL backend for FSEI Stock Manager (schema fsei_stock).

This module never creates, drops, or migrates the database. It only uses the
existing tables supplied in the project's MySQL schema.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import secrets

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from db_mysql import engine


class RuleError(Exception):
    """A validation or business-rule error safe to show to the user."""


def _params(args):
    if args is None:
        return {}
    if isinstance(args, dict):
        return args
    # Keep compatibility with the former SQLite-style positional calls.
    if isinstance(args, (tuple, list)):
        return {f"p{i}": value for i, value in enumerate(args)}
    return args


def query(sql, args=None):
    """Execute a read query. SQL parameters must use :name placeholders."""
    params = _params(args)
    if isinstance(args, (tuple, list)):
        # Legacy positional SQL is translated only for simple ? placeholders.
        values = iter(args)
        pieces = sql.split('?')
        if len(pieces) > 1:
            sql = pieces[0]
            for i, piece in enumerate(pieces[1:]):
                key = f"p{i}"
                sql += f":{key}" + piece
    with engine.connect() as conn:
        result = conn.execute(text(sql), params)
        return [dict(row._mapping) for row in result]


def execute(sql, args=None):
    params = _params(args)
    if isinstance(args, (tuple, list)):
        values = iter(args)
        pieces = sql.split('?')
        if len(pieces) > 1:
            sql = pieces[0]
            for i, piece in enumerate(pieces[1:]):
                sql += f":p{i}" + piece
    with engine.begin() as conn:
        return conn.execute(text(sql), params).rowcount


def test_connection():
    try:
        with engine.connect() as conn:
            db_name = conn.execute(text("SELECT DATABASE()")).scalar()
            if db_name != "fsei_stock":
                print(f"Attention: base connectée = {db_name!r}, attendu = 'fsei_stock'.")
            else:
                print("MySQL connected:", db_name)
        return True
    except SQLAlchemyError as exc:
        print("MySQL connection error:", exc)
        return False


def init():
    """Check connectivity and required schema without modifying any data."""
    if not test_connection():
        raise RuntimeError("Connexion MySQL impossible. Vérifiez db_mysql.py.")
    connected_db = query("SELECT DATABASE() AS db_name")[0]["db_name"]
    if connected_db != "fsei_stock":
        raise RuntimeError(
            f"Mauvaise base MySQL sélectionnée : {connected_db!r}. La base attendue est 'fsei_stock'."
        )
    required_tables = {
        "utilisateurs", "structures", "categories", "magasins", "articles",
        "stocks", "equipements", "entrees", "detail_entrees", "sorties",
        "detail_sorties", "decharges", "detail_decharges", "reintegrations",
        "mouvements", "audit_log",
    }
    found = {r["TABLE_NAME"] for r in query(
        "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = DATABASE()"
    )}
    missing = sorted(required_tables - found)
    if missing:
        raise RuntimeError("Tables MySQL manquantes : " + ", ".join(missing))


def hash_password(password):
    salt = secrets.token_hex(16)
    value = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), 600000).hex()
    return salt + "$" + value


def verify(password, hashed):
    try:
        salt, value = hashed.split("$", 1)
        check = hashlib.pbkdf2_hmac("sha256", str(password).encode("utf-8"), bytes.fromhex(salt), 600000).hex()
        return secrets.compare_digest(value, check)
    except (ValueError, TypeError, AttributeError):
        return False


def required(value, label, maxlen=200):
    value = str(value or "").strip()
    if not value or len(value) > maxlen:
        raise RuleError(f"{label} obligatoire (maximum {maxlen} caractères).")
    return value


def integer(value, label, minimum=1):
    try:
        number = int(value)
        if number < minimum or number > 100000000:
            raise ValueError
        return number
    except (ValueError, TypeError):
        raise RuleError(f"{label} invalide.")


def numero(row):
    return row.get("numero") or row.get("numero_bon") or row.get("document") or f"DOC-{row.get('id', '')}"


def _audit(conn, uid, action, entity, entity_id=None, details=None):
    conn.execute(text("""INSERT INTO audit_log
        (utilisateur_id, action, entite, entite_id, details)
        VALUES (:uid, :action, :entity, :entity_id, :details)"""),
        {"uid": uid, "action": action[:50], "entity": entity[:50],
         "entity_id": entity_id, "details": str(details or "")[:60000]})


def _require_role(conn, uid, roles):
    role = conn.execute(text("SELECT role FROM utilisateurs WHERE id=:uid AND actif=1"), {"uid": uid}).scalar()
    if role not in roles:
        raise RuleError("Action non autorisée.")
    return role


def authenticate(login, password):
    rows = query("""SELECT id, prenom, nom, email AS username, email,
                          mot_de_passe_hash, role, actif
                   FROM utilisateurs WHERE email=:login AND actif=1""", {"login": str(login or "").strip()})
    if not rows or not verify(password, rows[0]["mot_de_passe_hash"]):
        return None
    return rows[0]


def get_user(uid):
    rows = query("SELECT id, email AS username, role FROM utilisateurs WHERE id=:uid AND actif=1", {"uid": uid})
    return rows[0] if rows else None


def add_user(username, password, role, actor_uid):
    username = required(username, "Identifiant / email", 190)
    if len(str(password or "")) < 12 or len(str(password)) > 128:
        raise RuleError("Mot de passe : 12 à 128 caractères.")
    if role not in ("admin", "magasinier", "consultation"):
        raise RuleError("Rôle invalide.")
    with engine.begin() as conn:
        _require_role(conn, actor_uid, ("admin",))
        # The current HTML form has one identifier field; use it as the email.
        conn.execute(text("""INSERT INTO utilisateurs
            (prenom, nom, email, mot_de_passe_hash, role, actif)
            VALUES (:prenom, :nom, :email, :pwd, :role, 1)"""),
            {"prenom": username[:100], "nom": username[:100], "email": username,
             "pwd": hash_password(str(password)), "role": role})
        new_id = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        _audit(conn, actor_uid, "creation", "utilisateurs", new_id, username)
        return new_id


def add_magasin(uid, code, nom, localisation):
    code, nom = required(code, "Code", 20), required(nom, "Nom", 150)
    with engine.begin() as conn:
        _require_role(conn, uid, ("admin",))
        conn.execute(text("INSERT INTO magasins(code,nom,localisation) VALUES(:code,:nom,:loc)"),
                     {"code": code, "nom": nom, "loc": str(localisation or "").strip()[:150] or None})
        mid = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        _audit(conn, uid, "creation", "magasins", mid, nom)
        return mid


def add_article(uid, ref, nom, categorie, unite, type):
    ref, nom = required(ref, "Référence", 50), required(nom, "Désignation", 200)
    categorie, unite = required(categorie, "Catégorie", 150), required(unite, "Unité", 30)
    if type not in ("consommable", "durable"):
        raise RuleError("Type invalide.")
    with engine.begin() as conn:
        _require_role(conn, uid, ("admin",))
        cat_id = conn.execute(text("SELECT id FROM categories WHERE libelle=:cat"), {"cat": categorie}).scalar()
        if cat_id is None:
            raise RuleError("Catégorie introuvable : ajoutez-la d'abord dans le référentiel des catégories.")
        conn.execute(text("""INSERT INTO articles(reference,designation,categorie_id,type,unite,actif)
                            VALUES(:ref,:nom,:cat,:type,:unite,1)"""),
                     {"ref": ref, "nom": nom, "cat": cat_id, "type": type, "unite": unite})
        aid = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        _audit(conn, uid, "creation", "articles", aid, ref)
        return aid


def _stock_row(conn, magasin_id, article_id, create=False):
    row = conn.execute(text("""SELECT id, quantite FROM stocks
        WHERE magasin_id=:m AND article_id=:a FOR UPDATE"""), {"m": magasin_id, "a": article_id}).mappings().first()
    if row is None and create:
        conn.execute(text("INSERT INTO stocks(magasin_id,article_id,quantite,seuil_alerte) VALUES(:m,:a,0,0)"),
                     {"m": magasin_id, "a": article_id})
        row = conn.execute(text("""SELECT id, quantite FROM stocks
            WHERE magasin_id=:m AND article_id=:a FOR UPDATE"""), {"m": magasin_id, "a": article_id}).mappings().first()
    return row


def set_seuil(uid, m, a, seuil):
    seuil = integer(seuil, "Seuil", 0)
    with engine.begin() as conn:
        _require_role(conn, uid, ("admin", "magasinier"))
        row = _stock_row(conn, m, a, create=True)
        if row is None:
            raise RuleError("Magasin ou article introuvable.")
        conn.execute(text("UPDATE stocks SET seuil_alerte=:s WHERE id=:id"), {"s": seuil, "id": row["id"]})
        _audit(conn, uid, "modification_seuil", "stocks", row["id"], f"seuil={seuil}")


def _change_stock(conn, uid, magasin_id, article_id, delta, movement_type, reference, equipement_id=None):
    row = _stock_row(conn, magasin_id, article_id, create=True)
    if row is None:
        raise RuleError("Magasin ou article introuvable.")
    if int(row["quantite"]) + int(delta) < 0:
        raise RuleError("Stock disponible insuffisant.")
    conn.execute(text("UPDATE stocks SET quantite=quantite+:delta WHERE id=:id"), {"delta": int(delta), "id": row["id"]})
    conn.execute(text("""INSERT INTO mouvements(type,reference,article_id,magasin_id,equipement_id,variation,utilisateur_id)
        VALUES(:type,:ref,:article,:magasin,:eq,:delta,:uid)"""),
        {"type": movement_type, "ref": reference, "article": article_id, "magasin": magasin_id,
         "eq": equipement_id, "delta": int(delta), "uid": uid})


def _date(value, label="Date"):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise RuleError(f"{label} invalide.")


def _new_number(prefix):
    return f"{prefix}-{date.today():%Y%m%d}-{secrets.token_hex(3).upper()}"


def _structure_id(conn, value):
    if value in (None, ""):
        return None
    try:
        sid = int(value)
    except (ValueError, TypeError):
        sid = conn.execute(text("SELECT id FROM structures WHERE nom=:n"), {"n": str(value).strip()}).scalar()
    if sid is not None and not conn.execute(text("SELECT id FROM structures WHERE id=:id"), {"id": sid}).first():
        raise RuleError("Structure introuvable.")
    return sid


def _record_operation(conn, uid, kind, data):
    cle = required(data.get("cle"), "Clé", 100)
    op_date = _date(data.get("date") or date.today().isoformat())
    if kind in ("entree", "sortie"):
        magasin_id = integer(data.get("magasin_id"), "Magasin")
        qte = integer(data.get("qte"), "Quantité")
        article_id = integer(data.get("article_id"), "Article")
        article = conn.execute(text("SELECT id,type FROM articles WHERE id=:id AND actif=1"), {"id": article_id}).mappings().first()
        if not article:
            raise RuleError("Article introuvable.")
        if not conn.execute(text("SELECT id FROM magasins WHERE id=:id AND actif=1"), {"id": magasin_id}).first():
            raise RuleError("Magasin introuvable.")
        if kind == "entree":
            if article["type"] == "durable":
                inventaire = required(data.get("inventaire"), "N° inventaire", 50)
                serie = str(data.get("serie") or "").strip()[:100] or None
                etat = data.get("etat") or "bon"
                if etat not in ("bon", "use", "endommage"):
                    etat = "bon"
                numero = _new_number("EQ")
                conn.execute(text("""INSERT INTO equipements
                    (numero_inventaire,numero_serie,article_id,magasin_id,etat,statut)
                    VALUES(:inv,:serie,:article,:magasin,:etat,'disponible')"""),
                    {"inv": inventaire, "serie": serie, "article": article_id, "magasin": magasin_id, "etat": etat})
                eq_id = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
                _change_stock(conn, uid, magasin_id, article_id, 1, "entree", numero, eq_id)
                _audit(conn, uid, "entree_equipement", "equipements", eq_id, inventaire)
                return eq_id
            price = data.get("prix") or data.get("prix_unitaire") or None
            try:
                price = Decimal(str(price)) if price not in (None, "") else None
                if price is not None and price < 0: raise InvalidOperation
            except (InvalidOperation, ValueError):
                raise RuleError("Prix unitaire invalide.")
            numero = _new_number("BE")
            conn.execute(text("""INSERT INTO entrees
                (numero,date_entree,fournisseur_id,magasin_id,reference_piece,statut,saisi_par,cle_unique)
                VALUES(:num,:dt,NULL,:mag,:piece,'valide',:uid,:cle)"""),
                {"num": numero, "dt": op_date, "mag": magasin_id,
                 "piece": str(data.get("justificatif") or "")[:100] or None, "uid": uid, "cle": cle})
            eid = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
            conn.execute(text("INSERT INTO detail_entrees(entree_id,article_id,quantite,prix_unitaire) VALUES(:e,:a,:q,:p)"),
                         {"e": eid, "a": article_id, "q": qte, "p": price})
            _change_stock(conn, uid, magasin_id, article_id, qte, "entree", numero)
            _audit(conn, uid, "entree", "entrees", eid, numero)
            return eid
        if article["type"] != "consommable":
            raise RuleError("La sortie concerne les articles consommables. Utilisez une décharge pour les équipements durables.")
        beneficiary = required(data.get("beneficiaire"), "Bénéficiaire", 150)
        structure_id = _structure_id(conn, data.get("structure_id") or data.get("structure"))
        numero = _new_number("BS")
        conn.execute(text("""INSERT INTO sorties
            (numero_bon,date_sortie,magasin_id,structure_id,beneficiaire,reference_autorisation,statut,saisi_par,cle_unique)
            VALUES(:num,:dt,:mag,:sid,:ben,:just,'valide',:uid,:cle)"""),
            {"num": numero, "dt": op_date, "mag": magasin_id, "sid": structure_id,
             "ben": beneficiary, "just": str(data.get("justificatif") or "")[:100] or None, "uid": uid, "cle": cle})
        sid = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        conn.execute(text("INSERT INTO detail_sorties(sortie_id,article_id,quantite) VALUES(:s,:a,:q)"),
                     {"s": sid, "a": article_id, "q": qte})
        _change_stock(conn, uid, magasin_id, article_id, -qte, "sortie", numero)
        _audit(conn, uid, "sortie", "sorties", sid, numero)
        return sid
    if kind == "decharge":
        eq_id = integer(data.get("equipement_id"), "Équipement")
        eq = conn.execute(text("""SELECT e.*, a.designation FROM equipements e
            JOIN articles a ON a.id=e.article_id
            WHERE e.id=:id AND e.statut='disponible' FOR UPDATE"""), {"id": eq_id}).mappings().first()
        if not eq:
            raise RuleError("Équipement indisponible ou introuvable.")
        beneficiary = required(data.get("beneficiaire"), "Bénéficiaire", 150)
        structure_id = _structure_id(conn, data.get("structure_id") or data.get("structure"))
        numero = _new_number("DCH")
        due = data.get("echeance") or None
        conn.execute(text("""INSERT INTO decharges
            (numero,date_affectation,beneficiaire,structure_id,lieu_utilisation,date_retour_prevue,statut,saisi_par,cle_unique)
            VALUES(:num,:dt,:ben,:sid,NULL,:due,'valide',:uid,:cle)"""),
            {"num": numero, "dt": op_date, "ben": beneficiary, "sid": structure_id,
             "due": _date(due, "Échéance") if due else None, "uid": uid, "cle": cle})
        did = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        conn.execute(text("INSERT INTO detail_decharges(decharge_id,equipement_id,etat_initial,actif) VALUES(:d,:e,:etat,1)"),
                     {"d": did, "e": eq_id, "etat": eq["etat"]})
        ddid = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        conn.execute(text("UPDATE equipements SET statut='affecte' WHERE id=:id"), {"id": eq_id})
        _change_stock(conn, uid, eq["magasin_id"], eq["article_id"], -1, "affectation", numero, eq_id)
        _audit(conn, uid, "decharge", "decharges", did, numero)
        return did
    if kind == "reintegration":
        dd_id = integer(data.get("affectation_id"), "Décharge active")
        row = conn.execute(text("""SELECT dd.id AS detail_id,dd.equipement_id,e.article_id,e.magasin_id
            FROM detail_decharges dd JOIN equipements e ON e.id=dd.equipement_id
            WHERE dd.id=:id AND dd.actif=1 FOR UPDATE"""), {"id": dd_id}).mappings().first()
        if not row:
            raise RuleError("Affectation active introuvable.")
        etat = data.get("etat") or "bon"
        etat_map = {"bon": "bon", "use": "bon", "endommage": "maintenance", "maintenance": "maintenance", "isolement": "isolement"}
        etat_retour = etat_map.get(etat, "bon")
        numero = _new_number("REI")
        conn.execute(text("""INSERT INTO reintegrations
            (numero,detail_decharge_id,date_retour,etat_retour,motif,saisi_par,cle_unique)
            VALUES(:num,:dt,:dd,:etat,:motif,:uid,:cle)"""),
            {"num": numero, "dt": op_date, "dd": dd_id, "etat": etat_retour,
             "motif": str(data.get("justificatif") or "")[:255] or None, "uid": uid, "cle": cle})
        rid = conn.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        conn.execute(text("UPDATE detail_decharges SET actif=0 WHERE id=:id"), {"id": dd_id})
        new_status = "disponible" if etat_retour == "bon" else ("maintenance" if etat_retour == "maintenance" else "isole")
        conn.execute(text("UPDATE equipements SET statut=:st,etat=:etat WHERE id=:id"),
                     {"st": new_status, "etat": "bon" if etat_retour == "bon" else "endommage", "id": row["equipement_id"]})
        if new_status == "disponible":
            _change_stock(conn, uid, row["magasin_id"], row["article_id"], 1, "reintegration", numero, row["equipement_id"])
        _audit(conn, uid, "reintegration", "reintegrations", rid, numero)
        return rid
    raise RuleError("Type d'opération invalide.")


def op(uid, kind, data):
    if kind not in ("entree", "sortie", "decharge", "reintegration"):
        raise RuleError("Type d'opération invalide.")
    with engine.begin() as conn:
        _require_role(conn, uid, ("admin", "magasinier"))
        # Prevent replay of the same submitted form key across all document tables.
        key = required(data.get("cle"), "Clé", 100)
        for table in ("entrees", "sorties", "decharges", "reintegrations"):
            if conn.execute(text(f"SELECT id FROM {table} WHERE cle_unique=:key"), {"key": key}).first():
                raise RuleError("Cette opération a déjà été enregistrée.")
        return _record_operation(conn, uid, kind, data)


# Read models used by the existing Jinja template.
STOCK_SQL = """SELECT m.nom AS magasin,a.reference AS ref,a.designation AS article,
    s.quantite AS qte,s.seuil_alerte AS seuil,a.unite,s.id AS stock_id
    FROM stocks s JOIN magasins m ON m.id=s.magasin_id JOIN articles a ON a.id=s.article_id"""

OP_SQL = """SELECT x.id,x.type,x.numero,x.date_op,x.magasin,x.ref,x.article,x.qte,x.delta,
    x.inventaire,x.serie,x.beneficiaire,x.structure,x.justificatif,x.etat,x.echeance,
    x.agent,x.notes,x.prix_centimes,x.origine_id
    FROM (
      SELECT e.id,'entree' AS type,e.numero,DATE_FORMAT(e.date_entree,'%Y-%m-%d') AS date_op,m.nom AS magasin,
        a.reference AS ref,a.designation AS article,de.quantite AS qte,de.quantite AS delta,
        NULL AS inventaire,NULL AS serie,NULL AS beneficiaire,NULL AS structure,
        e.reference_piece AS justificatif,NULL AS etat,NULL AS echeance,
        CONCAT(u.prenom,' ',u.nom) AS agent,NULL AS notes,
        CAST(COALESCE(de.prix_unitaire,0)*100 AS UNSIGNED) AS prix_centimes,NULL AS origine_id
      FROM entrees e JOIN detail_entrees de ON de.entree_id=e.id JOIN articles a ON a.id=de.article_id
      JOIN magasins m ON m.id=e.magasin_id JOIN utilisateurs u ON u.id=e.saisi_par WHERE e.statut='valide'
      UNION ALL
      SELECT s.id,'sortie',s.numero_bon,DATE_FORMAT(s.date_sortie,'%Y-%m-%d'),m.nom,a.reference,a.designation,ds.quantite,-ds.quantite,
        NULL,NULL,s.beneficiaire,st.nom,s.reference_autorisation,NULL,NULL,CONCAT(u.prenom,' ',u.nom),NULL,0,NULL
      FROM sorties s JOIN detail_sorties ds ON ds.sortie_id=s.id JOIN articles a ON a.id=ds.article_id
      JOIN magasins m ON m.id=s.magasin_id JOIN utilisateurs u ON u.id=s.saisi_par
      LEFT JOIN structures st ON st.id=s.structure_id WHERE s.statut='valide'
      UNION ALL
      SELECT d.id,'decharge',d.numero,DATE_FORMAT(d.date_affectation,'%Y-%m-%d'),m.nom,a.reference,a.designation,1,-1,
        e.numero_inventaire,e.numero_serie,d.beneficiaire,st.nom,d.numero,e.etat,d.date_retour_prevue,
        CONCAT(u.prenom,' ',u.nom),NULL,0,NULL
      FROM decharges d JOIN detail_decharges dd ON dd.decharge_id=d.id JOIN equipements e ON e.id=dd.equipement_id
      JOIN articles a ON a.id=e.article_id JOIN magasins m ON m.id=e.magasin_id
      JOIN utilisateurs u ON u.id=d.saisi_par LEFT JOIN structures st ON st.id=d.structure_id WHERE d.statut='valide'
      UNION ALL
      SELECT r.id,'reintegration',r.numero,DATE_FORMAT(r.date_retour,'%Y-%m-%d'),m.nom,a.reference,a.designation,1,1,
        e.numero_inventaire,e.numero_serie,d.beneficiaire,st.nom,r.motif,e.etat,NULL,
        CONCAT(u.prenom,' ',u.nom),NULL,0,d.id
      FROM reintegrations r JOIN detail_decharges dd ON dd.id=r.detail_decharge_id
      JOIN decharges d ON d.id=dd.decharge_id JOIN equipements e ON e.id=dd.equipement_id
      JOIN articles a ON a.id=e.article_id JOIN magasins m ON m.id=e.magasin_id
      JOIN utilisateurs u ON u.id=r.saisi_par LEFT JOIN structures st ON st.id=d.structure_id
    ) x"""

EQ_SQL = """SELECT e.id,e.numero_inventaire AS inventaire,e.numero_serie AS serie,
    a.designation AS article,m.nom AS magasin,e.etat,e.statut
    FROM equipements e JOIN articles a ON a.id=e.article_id JOIN magasins m ON m.id=e.magasin_id"""

AFF_SQL = """SELECT dd.id AS id,e.numero_inventaire AS inventaire,a.designation AS article,
    d.beneficiaire,st.nom AS structure,d.date_retour_prevue AS echeance
    FROM detail_decharges dd JOIN decharges d ON d.id=dd.decharge_id
    JOIN equipements e ON e.id=dd.equipement_id JOIN articles a ON a.id=e.article_id
    LEFT JOIN structures st ON st.id=d.structure_id"""


def alerts():
    low = query("""SELECT a.designation AS article,m.nom AS magasin,s.quantite AS qte,
        s.seuil_alerte AS seuil FROM stocks s JOIN articles a ON a.id=s.article_id
        JOIN magasins m ON m.id=s.magasin_id WHERE s.quantite<=s.seuil_alerte ORDER BY s.quantite""")
    late = query("""SELECT e.numero_inventaire AS inventaire,d.beneficiaire,
        d.date_retour_prevue AS echeance FROM detail_decharges dd
        JOIN decharges d ON d.id=dd.decharge_id JOIN equipements e ON e.id=dd.equipement_id
        WHERE dd.actif=1 AND d.date_retour_prevue IS NOT NULL AND d.date_retour_prevue<CURDATE()""")
    unavailable = query("""SELECT e.numero_inventaire AS inventaire,a.designation AS article,
        e.statut FROM equipements e JOIN articles a ON a.id=e.article_id
        WHERE e.statut IN ('maintenance','isole','reforme') ORDER BY e.numero_inventaire""")
    return [low, late, unavailable]


def dashboard_counts():
    rows = query("""SELECT
      (SELECT COUNT(*) FROM articles WHERE actif=1) AS articles,
      (SELECT COUNT(*) FROM magasins WHERE actif=1) AS magasins,
      (SELECT COALESCE(SUM(quantite),0) FROM stocks) AS qte,
      (SELECT COUNT(*) FROM detail_decharges WHERE actif=1) AS affectations,
      (SELECT COUNT(*) FROM entrees WHERE statut='valide' AND DATE_FORMAT(date_entree,'%Y-%m')=DATE_FORMAT(CURDATE(),'%Y-%m')) AS entrees,
      (SELECT COUNT(*) FROM sorties WHERE statut='valide' AND DATE_FORMAT(date_sortie,'%Y-%m')=DATE_FORMAT(CURDATE(),'%Y-%m')) AS sorties""")
    return rows[0]
