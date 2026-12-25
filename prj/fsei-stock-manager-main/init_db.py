import argparse,getpass,db,sqlite3
p=argparse.ArgumentParser(description='Initialisation locale du prototype')
p.add_argument('--user',default='admin'); p.add_argument('--role',choices=['admin','magasinier','consultation'],default='admin'); args=p.parse_args()
db.init(); a=getpass.getpass('Mot de passe (12 caractères minimum) : '); b=getpass.getpass('Confirmer : ')
if a!=b: raise SystemExit('Mots de passe différents.')
try: db.add_user(args.user,a,args.role)
except (db.RuleError,sqlite3.IntegrityError) as e: raise SystemExit(str(e))
print('Compte créé :',args.user,args.role)
