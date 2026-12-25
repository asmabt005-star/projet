# FSEI Stock Manager — prototype 0.1

**Université Hassiba Benbouali de Chlef — Faculté des sciences exactes et informatique**  
**Projet encadré par M. TAHAR ABBES Mounir**  
Année universitaire 2026–2027

## 1. Objet et périmètre

Première implémentation exécutable issue du cahier des charges v0.2. Cette version de démonstration locale utilise Python, FastAPI, Jinja2, SQLite et ReportLab. Django n'était pas disponible dans l'environnement de test ; la pile cible Django/PostgreSQL du cahier des charges n'est donc pas encore implémentée. Le modèle métier est séparé des routes web pour faciliter la migration. Les logos fournis pour le projet sont inclus.

### Fonctions disponibles

- Authentification avec mots de passe salés/hachés PBKDF2-SHA256 (600 000 itérations), sessions signées et jetons CSRF.
- Administration des comptes (création) et trois rôles : administrateur, magasinier, consultation globale. Les opérations métier sont réservées au magasinier ; l'administrateur peut configurer le catalogue et les seuils et créer des comptes.
- Création et consultation des magasins et articles, stocks disponibles distincts par magasin, seuils configurables.
- Réception de consommables conformes et réception unitaire des équipements durables identifiés par numéro d'inventaire.
- Sortie de consommables avec référence d'autorisation, bénéficiaire et structure ; bon de sortie PDF.
- Affectation nominative d'un équipement disponible ; décharge PDF ; le stock est décrémenté une seule fois. La décharge tient lieu de document de remise dans cette version.
- Réintégration d'un équipement avec contrôle de l'état : disponible, maintenance, isolement ; génération du bon PDF. Les biens endommagés ne redeviennent pas distribuables.
- Alertes calculées à la consultation : seuil, rupture, retard de restitution, matériel indisponible.
- Tableau de bord, patrimoine, historique des mouvements, journal d'audit et documents PDF unitaires.
- Transactions SQLite avec `BEGIN IMMEDIATE`, contrainte de stock non négatif, clé unique anti-double soumission, unicité de l'affectation active et de la restitution. Déclencheurs SQL contre modification/suppression des mouvements et de l'audit.

## 2. Installation locale (Windows)

Pré-requis : Python 3.11 ou supérieur, accès à un dépôt de paquets Python pour installer les dépendances. Décompresser le ZIP, ouvrir PowerShell dans le dossier `fsei_stock_manager` et lancer :

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe init_db.py --user admin --role admin
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
```

La commande `init_db.py` demande de choisir et confirmer un mot de passe d'au moins 12 caractères. Aucun mot de passe par défaut n'est fourni. Ouvrir **http://127.0.0.1:8000** dans le navigateur. Se connecter en tant qu'`admin`, puis créer un compte magasinier dans la rubrique Utilisateurs. Se déconnecter et se reconnecter avec ce nouveau compte pour enregistrer les mouvements.

### Linux / macOS

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python init_db.py --user admin --role admin
.venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

La base est créée dans `data/stock.sqlite3`. Elle persiste entre les redémarrages. Ne pas partager le fichier contenant les données ou les mots de passe hachés. Une sauvegarde locale doit être effectuée serveur arrêté, et testée avant utilisation réelle. Le port 8000 est uniquement local dans ces commandes ; aucune mise en ligne publique n'a été effectuée.

## 3. Scénario de recette manuel

1. Créer le magasin `M01` (Central) et deux références : `PAP-A4` (consommable, unité ramette) et `PC-01` (durable, unité unité).
2. Enregistrer une entrée de 10 ramettes, avec une référence de facture fictive. Vérifier 10 unités dans État des stocks.
3. Fixer le seuil à 5. Enregistrer une sortie de 5 ramettes. Consulter l'alerte et le bon PDF. Essayer une sortie de 6 : elle doit être refusée.
4. Réceptionner un ordinateur (quantité 1, inventaire `INV-001`). L'affecter à un bénéficiaire fictif par une décharge. Vérifier que sa disponibilité passe à zéro et qu'il ne figure plus dans les équipements affectables.
5. Réintégrer l'ordinateur en bon état : il redevient disponible. Refaire le cycle avec état endommagé : la disponibilité reste à zéro et l'équipement apparaît en maintenance.
6. Consulter le journal des mouvements, le patrimoine, les alertes et les bons PDF. Se connecter en administrateur pour consulter le journal d'audit.

## 4. Organisation du code

```text
fsei_stock_manager/
  main.py                  Routes web, authentification, génération PDF
  db.py                    Schéma SQL, transactions, règles métier
  init_db.py               Création interactive du compte initial
  templates/index.html     Interfaces Jinja2
  static/style.css         Styles responsive
  static/fsei.png          Logo faculté fourni
  static/uhbc.png          Logo université fourni
  tests/test_app.py        Tests métier et HTTP
  requirements.txt         Dépendances
  requirements-dev.txt     Dépendances de test
```

Le schéma SQL est défini dans `db.py`. Relations principales : magasins et articles → stocks ; articles → équipements ; équipements → affectations ; opérations → article, magasin, équipement et utilisateur ; réintégrations → opération de décharge initiale ; audit → utilisateur. Les catégories et structures sont pour l'instant des champs texte et non des référentiels autonomes. Les opérations enregistrent une seule ligne par document. Les numéros sont dérivés de l'identifiant global et de l'année UTC ; ils ne sont pas encore des séquences administratives distinctes.

## 5. Tests

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Résultat dans l'environnement de développement : 8 tests réussis. Ils couvrent notamment l'entrée idempotente, le refus de stock négatif, les alertes, la séparation des magasins, la double affectation, les restitutions, les droits, l'immuabilité du journal, deux sorties simultanées et les pages HTTP / PDF. Les tests utilisent des bases temporaires et ne modifient pas la base utilisateur.

## 6. Écarts et suite du projet

Ce prototype est un jalon de développement, **pas une application de production prête à être exposée sur Internet**. Restent notamment à développer ou valider :

- Architecture cible Django/PostgreSQL, ou validation formelle d'un maintien de FastAPI avec PostgreSQL ; migrations de schéma.
- Demandes, workflow d'approbation hiérarchique, brouillons, réservations, remises partielles, documents à plusieurs lignes ; distinction formelle du bon de sortie et de la décharge pour le matériel durable sans double débit.
- Bons d'entrée et de sortie conformes aux modèles officiels, pièces jointes, fournisseurs, catégories et structures normalisées, dates de réception/remise distinctes de la date de saisie, numérotation officielle, preuves de signature, PDF en arabe si nécessaire.
- Modification/désactivation des référentiels, transferts entre magasins, inventaires physiques et écarts, réintégration exceptionnelle des consommables, correction par compensation, maintenance et réforme, suivi individuel du lieu d'utilisation.
- Gestion des habilitations par magasin/structure, comptes individuels des bénéficiaires, réinitialisation des mots de passe, désactivation de comptes, limitation des tentatives de connexion, gestion de secrets et durcissement de la configuration.
- Historique des alertes, notifications, exports Excel, rapports filtrables, import initial, recherche, pagination, QR codes, interface arabe.
- HTTPS, sauvegardes automatisées et restauration, tests de charge, revue de sécurité, conformité des traitements de données personnelles et validation métier par la faculté.

Les accès sont globaux en lecture dans cette version. Les formulaires de mouvement enregistrent une opération déjà autorisée et remise/réceptionnée ; ils ne remplacent pas les visas administratifs. Les PDF sont des spécimens, pas des pièces signées. Avant tout usage sur de vraies données, faire valider les procédures et durcir les droits.

Pour une session locale stable entre redémarrages, définir une valeur secrète longue et aléatoire dans la variable `FSEI_SECRET`. En l'absence de cette variable, une clé temporaire est générée et les sessions sont invalidées au redémarrage. Ne pas lancer plusieurs processus avec des secrets différents. `FSEI_HTTPS=1` active l'attribut Secure du cookie lorsqu'un futur déploiement HTTPS est configuré.
