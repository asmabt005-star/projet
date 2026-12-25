"""SQLAlchemy connection configuration for the existing fsei_stock database.

Set FSEI_DATABASE_URL, or set MYSQL_HOST, MYSQL_PORT, MYSQL_USER,
MYSQL_PASSWORD and MYSQL_DATABASE in the environment. No schema is created.
"""
import os
from sqlalchemy import create_engine
from sqlalchemy.engine import URL

_database_url = os.getenv("FSEI_DATABASE_URL")
if _database_url:
    engine = create_engine(_database_url, pool_pre_ping=True, pool_recycle=1800)
else:
    _database = os.getenv("MYSQL_DATABASE", "fsei_stock")
    if _database != "fsei_stock":
        raise RuntimeError("MYSQL_DATABASE doit être fsei_stock pour ce projet.")
    _url = URL.create(
        drivername="mysql+pymysql",
        username=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3306")),
        database=_database,
        query={"charset": "utf8mb4"},
    )
    engine = create_engine(_url, pool_pre_ping=True, pool_recycle=1800)
