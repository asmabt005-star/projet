from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

DB_USER = "root"
DB_PASSWORD = "Aida1998"
DB_HOST = "localhost"
DB_PORT = "3306"
DB_NAME = "fsei_stock"

DATABASE_URL = (
    f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}"
    f"@{DB_HOST}:{DB_PORT}/{DB_NAME}?charset=utf8mb4"
)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)

def test_connection():
    try:
        with engine.connect() as connection:
            result = connection.execute(text("SELECT DATABASE()"))
            print("MySQL connected:", result.scalar())
            return True
    except SQLAlchemyError as error:
        print("MySQL connection error:", error)
        return False