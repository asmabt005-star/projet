from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from db_mysql import DATABASE_URL

import hashlib
import secrets
from getpass import getpass

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True
)


def connect():
    return engine.connect()


def test_connection():
    try:
        with connect() as connection:
            result = connection.execute(
                text("SELECT DATABASE()")
            )
            print("MySQL connected:", result.scalar())
            return True

    except SQLAlchemyError as error:
        print("Connection error:", error)
        return False


def hash_password(password):
    salt = secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac(
        'sha256',
        password.encode(),
        bytes.fromhex(salt),
        600000
    ).hex()
    return salt + '$' + hashed


def create_admin(prenom, nom, email, password):
    with engine.begin() as connection:
        exists = connection.execute(
            text("SELECT id FROM utilisateurs WHERE email=:email"),
            {"email": email}
        ).first()

        if exists:
            print("Admin already exists")
            return

        connection.execute(
            text("""
                INSERT INTO utilisateurs
                (prenom, nom, email, mot_de_passe_hash, role)
                VALUES (:prenom, :nom, :email, :password, 'admin')
            """),
            {
                "prenom": prenom,
                "nom": nom,
                "email": email,
                "password": hash_password(password)
            }
        )

    print("Admin created successfully!")


if __name__ == "__main__":
    if test_connection():
        prenom = input("Prenom: ")
        nom = input("Nom: ")
        email = input("Email: ")
        password = getpass("Password: ")
        create_admin(prenom, nom, email, password)
