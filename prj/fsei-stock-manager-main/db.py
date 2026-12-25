"""Modèle et transactions métier du prototype FSEI."""
import os, sqlite3, hashlib, secrets
from pathlib import Path
from contextlib import contextmanager
from datetime import date
from decimal import Decimal, InvalidOperation
DB = Path(os.getenv('FSEI_DB', str(Path(__file__).parent / 'data' / 'stock.sqlite3')))
SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin','magasinier','consultation')));
CREATE TABLE IF NOT EXISTS magasins(id INTEGER PRIMARY KEY, code TEXT UNIQUE NOT NULL, nom TEXT NOT NULL, localisation TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS articles(id INTEGER PRIMARY KEY, ref TEXT UNIQUE NOT NULL, nom TEXT NOT NULL, categorie TEXT NOT NULL, unite TEXT NOT NULL, type TEXT NOT NULL CHECK(type IN ('consommable','durable')));
CREATE TABLE IF NOT EXISTS stocks(magasin_id INTEGER REFERENCES magasins(id), article_id INTEGER REFERENCES articles(id), qte INTEGER NOT NULL DEFAULT 0 CHECK(qte>=0), seuil INTEGER NOT NULL DEFAULT 5 CHECK(seuil>=0), PRIMARY KEY(magasin_id,article_id));
CREATE TABLE IF NOT EXISTS equipements(id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL REFERENCES articles(id), magasin_id INTEGER NOT NULL REFERENCES magasins(id), inventaire TEXT UNIQUE NOT NULL, serie TEXT, etat TEXT NOT NULL, statut TEXT NOT NULL CHECK(statut IN ('disponible','affecte','maintenance','isole')));
CREATE TABLE IF NOT EXISTS operations(id INTEGER PRIMARY KEY, cle TEXT UNIQUE NOT NULL, type TEXT NOT NULL CHECK(type IN ('entree','sortie','decharge','reintegration')), date_op TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, magasin_id INTEGER NOT NULL REFERENCES magasins(id), article_id INTEGER NOT NULL REFERENCES articles(id), qte INTEGER NOT NULL CHECK(qte>0), delta INTEGER NOT NULL, equipement_id INTEGER REFERENCES equipements(id), origine_id INTEGER REFERENCES operations(id), beneficiaire TEXT NOT NULL DEFAULT '', structure TEXT NOT NULL DEFAULT '', justificatif TEXT NOT NULL DEFAULT '', etat TEXT NOT NULL DEFAULT '', echeance TEXT NOT NULL DEFAULT '', prix_centimes INTEGER NOT NULL DEFAULT 0 CHECK(prix_centimes>=0), notes TEXT NOT NULL DEFAULT '', user_id INTEGER NOT NULL REFERENCES users(id));
CREATE UNIQUE INDEX IF NOT EXISTS retour_unique ON operations(origine_id) WHERE type='reintegration';
CREATE TABLE IF NOT EXISTS affectations(id INTEGER PRIMARY KEY, equipement_id INTEGER NOT NULL REFERENCES equipements(id), operation_id INTEGER UNIQUE NOT NULL REFERENCES operations(id), beneficiaire TEXT NOT NULL, structure TEXT NOT NULL, echeance TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)));
CREATE UNIQUE INDEX IF NOT EXISTS affectation_active ON affectations(equipement_id) WHERE active=1;
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, date_op TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, user_id INTEGER NOT NULL REFERENCES users(id), action TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS no_op_update BEFORE UPDATE ON operations BEGIN SELECT RAISE(ABORT,'Journal immuable'); END;
CREATE TRIGGER IF NOT EXISTS no_op_delete BEFORE DELETE ON operations BEGIN SELECT RAISE(ABORT,'Journal immuable'); END;
CREATE TRIGGER IF NOT EXISTS no_audit_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT,'Audit immuable'); END;
CREATE TRIGGER IF NOT EXISTS no_audit_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT,'Audit immuable'); END;
'''
class RuleError(ValueError): pass

def connect():
    DB.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(DB,timeout=15); c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=15000')
    return c
@contextmanager
def transaction():
    c=connect()
    try:
        c.execute('BEGIN IMMEDIATE'); yield c; c.commit()
    except BaseException:
        c.rollback(); raise
    finally: c.close()
def init():
    with connect() as c: c.executescript(SCHEMA)
def query(sql,args=()):
    c=connect()
    try: return [dict(r) for r in c.execute(sql,args)]
    finally: c.close()
def hash_password(p):
    salt=secrets.token_hex(16); return salt+'$'+hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),600000).hex()
def verify(p,h):
    try:
        salt,v=h.split('$'); return secrets.compare_digest(v,hashlib.pbkdf2_hmac('sha256',p.encode(),bytes.fromhex(salt),600000).hex())
    except (ValueError,TypeError): return False

def required(v,label,maxlen=200):
    s=str(v or '').strip()
    if not s or len(s)>maxlen: raise RuleError(f'{label} obligatoire (maximum {maxlen} caractères).')
    return s

def integer(v,label,minimum=1):
    try: n=int(v)
    except (TypeError,ValueError): raise RuleError(f'{label} invalide.')
    if n<minimum or n>100000000: raise RuleError(f'{label} hors limites.')
    return n

def money(v):
    try:
        d=Decimal(str(v or '0').replace(',','.'))
        if not d.is_finite() or d<0 or d>1000000000 or d!=d.quantize(Decimal('.01')): raise ValueError
        return int(d*100)
    except (ValueError,InvalidOperation): raise RuleError('Prix unitaire invalide (2 décimales maximum).')

def audit(c,uid,action,detail): c.execute('INSERT INTO audit(user_id,action,detail) VALUES (?,?,?)',(uid,action,detail))
def require_role(c,uid,roles):
    r=c.execute('SELECT role FROM users WHERE id=?',(uid,)).fetchone()
    if not r or r['role'] not in roles: raise RuleError('Action non autorisée.')
def add_user(username,password,role,uid=None):
    username=required(username,'Identifiant',80)
    if len(password)<12 or len(password)>128: raise RuleError('Mot de passe : 12 à 128 caractères.')
    if role not in ('admin','magasinier','consultation'): raise RuleError('Rôle invalide.')
    with transaction() as c:
        if uid is not None: require_role(c,uid,('admin',))
        c.execute('INSERT INTO users(username,password,role) VALUES(?,?,?)',(username,hash_password(password),role))
        if uid is not None: audit(c,uid,'COMPTE',username)
 def add_magasin(uid,code,nom,localisation):
    with transaction() as c:
        require_role(c,uid,('admin','magasinier'))
        c.execute('INSERT INTO magasins(code,nom,localisation) VALUES(?,?,?)',(required(code,'Code',40),required(nom,'Nom'),required(localisation,'Localisation'))); audit(c,uid,'MAGASIN',code)
def add_article(uid,ref,nom,categorie,unite,type):
    if type not in ('consommable','durable'): raise RuleError('Type invalide.')
    with transaction() as c:
        require_role(c,uid,('admin','magasinier'))
        c.execute('INSERT INTO articles(ref,nom,categorie,unite,type) VALUES(?,?,?,?,?)',(required(ref,'Référence',40),required(nom,'Désignation'),required(categorie,'Catégorie'),required(unite,'Unité',40),type)); audit(c,uid,'ARTICLE',ref)
def stock(c,m,a):
    c.execute('INSERT OR IGNORE INTO stocks(magasin_id,article_id) VALUES(?,?)',(m,a)); return c.execute('SELECT qte FROM stocks WHERE magasin_id=? AND article_id=?',(m,a)).fetchone()['qte']
def set_seuil(uid,m,a,seuil):
    with transaction() as c:
        require_role(c,uid,('admin','magasinier')); stock(c,m,a)
        c.execute('UPDATE stocks SET seuil=? WHERE magasin_id=? AND article_id=?',(integer(seuil,'Seuil',0),m,a)); audit(c,uid,'SEUIL',f'{m}/{a}: {seuil}')
def delta_stock(c,m,a,delta):
    old=stock(c,m,a)
    if old+delta<0: raise RuleError('Stock disponible insuffisant.')
    c.execute('UPDATE stocks SET qte=qte+? WHERE magasin_id=? AND article_id=?',(delta,m,a))
def op(uid,kind,data):
    """Une confirmation = une transaction atomique ; clé de formulaire anti-double validation."""
    if kind not in ('entree','sortie','decharge','reintegration'): raise RuleError('Opération inconnue.')
    key=required(data.get('cle'),'Clé',100)
    with transaction() as c:
        require_role(c,uid,('magasinier',))
        old=c.execute('SELECT id,user_id,type FROM operations WHERE cle=?',(key,)).fetchone()
        if old:
            if old['user_id']!=uid or old['type']!=kind: raise RuleError('Clé déjà utilisée.')
            return old['id']
        eq=None; origine=None; ben=''; structure=''; echeance=''; etat=''; prix=0; aff=None
        justificatif=str(data.get('justificatif','')).strip()[:200]; notes=str(data.get('notes','')).strip()[:1000]
        if kind=='reintegration':
            aid=integer(data.get('affectation_id'),'Affectation')
            aff=c.execute('SELECT a.*, e.article_id,e.etat FROM affectations a JOIN equipements e ON e.id=a.equipement_id WHERE a.id=? AND a.active=1',(aid,)).fetchone()
            if not aff: raise RuleError('Décharge déjà restituée ou introuvable.')
            m=integer(data.get('magasin_id'),'Magasin'); a=aff['article_id']; eq=aff['equipement_id']; origine=aff['operation_id']; q=1; ben=aff['beneficiaire']; structure=aff['structure']
            etat=data.get('etat'); mapping={'bon':'disponible','endommage':'maintenance','hors_service':'isole'}
            if etat not in mapping: raise RuleError('État de restitution invalide.')
            delta=1 if etat=='bon' else 0
            c.execute('UPDATE equipements SET magasin_id=?,etat=?,statut=? WHERE id=?',(m,etat,mapping[etat],eq)); c.execute('UPDATE affectations SET active=0 WHERE id=?',(aid,))
        elif kind=='decharge':
            eq=integer(data.get('equipement_id'),'Équipement'); e=c.execute('SELECT * FROM equipements WHERE id=?',(eq,)).fetchone()
            if not e or e['statut']!='disponible': raise RuleError('Équipement non disponible.')
            m=e['magasin_id']; a=e['article_id']; q=1; delta=-1; etat=e['etat']
            ben=required(data.get('beneficiaire'),'Bénéficiaire'); structure=required(data.get('structure'),'Structure'); echeance=str(data.get('echeance','')).strip()
            if echeance:
                try: date.fromisoformat(echeance)
                except ValueError: raise RuleError('Échéance invalide.')
            c.execute("UPDATE equipements SET statut='affecte' WHERE id=?",(eq,))
        else:
            m=integer(data.get('magasin_id'),'Magasin'); a=integer(data.get('article_id'),'Article'); q=integer(data.get('qte'),'Quantité')
            art=c.execute('SELECT * FROM articles WHERE id=?',(a,)).fetchone()
            if not art: raise RuleError('Article introuvable.')
            if kind=='entree':
                prix=money(data.get('prix')); justificatif=required(justificatif,'Origine / justificatif'); etat=data.get('etat','bon')
                if etat not in ('bon','endommage','hors_service'): raise RuleError('État invalide.')
                delta=q if etat=='bon' else 0
                if art['type']=='durable':
                    if q!=1: raise RuleError('Matériel durable : une unité identifiée par réception.')
                    inv=required(data.get('inventaire'),'N° inventaire',80); serie=str(data.get('serie','')).strip()[:80]
                    eq=c.execute('INSERT INTO equipements(article_id,magasin_id,inventaire,serie,etat,statut) VALUES(?,?,?,?,?,?)',(a,m,inv,serie,etat,{'bon':'disponible','endommage':'maintenance','hors_service':'isole'}[etat])).lastrowid
                elif etat!='bon': raise RuleError('Prototype : enregistrer uniquement les consommables conformes.')
            else:
                if art['type']!='consommable': raise RuleError('Matériel durable : utiliser une décharge.')
                ben=required(data.get('beneficiaire'),'Réceptionnaire'); structure=required(data.get('structure'),'Structure'); justificatif=required(justificatif,'Autorisation / demande'); delta=-q
        if not c.execute('SELECT id FROM magasins WHERE id=?',(m,)).fetchone(): raise RuleError('Magasin introuvable.')
        delta_stock(c,m,a,delta)
        oid=c.execute('INSERT INTO operations(cle,type,magasin_id,article_id,qte,delta,equipement_id,origine_id,beneficiaire,structure,justificatif,etat,echeance,prix_centimes,notes,user_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(key,kind,m,a,q,delta,eq,origine,ben,structure,justificatif,etat,echeance,prix,notes,uid)).lastrowid
        if kind=='decharge': c.execute('INSERT INTO affectations(equipement_id,operation_id,beneficiaire,structure,echeance) VALUES(?,?,?,?,?)',(eq,oid,ben,structure,echeance))
        audit(c,uid,kind.upper(),str(oid)); return oid

def numero(r): return {'entree':'BE','sortie':'BS','decharge':'DEC','reintegration':'BR'}[r['type']]+'-'+r['date_op'][:4]+'-'+str(r['id']).zfill(6)
STOCK_SQL='SELECT s.*,m.code magasin_code,m.nom magasin,a.ref,a.nom article,a.type,a.categorie,a.unite FROM stocks s JOIN magasins m ON m.id=s.magasin_id JOIN articles a ON a.id=s.article_id'
OP_SQL='SELECT o.*,m.nom magasin,a.ref,a.nom article,a.unite,e.inventaire,e.serie,u.username agent FROM operations o JOIN magasins m ON m.id=o.magasin_id JOIN articles a ON a.id=o.article_id JOIN users u ON u.id=o.user_id LEFT JOIN equipements e ON e.id=o.equipement_id'
EQ_SQL='SELECT e.*,a.nom article,a.ref,m.nom magasin FROM equipements e JOIN articles a ON a.id=e.article_id JOIN magasins m ON m.id=e.magasin_id'
AFF_SQL='SELECT f.*,e.inventaire,e.serie,e.etat,a.nom article,m.nom magasin FROM affectations f JOIN equipements e ON e.id=f.equipement_id JOIN articles a ON a.id=e.article_id JOIN magasins m ON m.id=e.magasin_id'
def alerts():
    return query(STOCK_SQL+' WHERE s.qte<=s.seuil ORDER BY s.qte'),query(AFF_SQL+" WHERE f.active=1 AND f.echeance<>'' AND f.echeance<date('now')"),query(EQ_SQL+" WHERE e.statut IN ('maintenance','isole')")
