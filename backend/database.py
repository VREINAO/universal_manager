import os
import logging
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

logger = logging.getLogger("uvicorn")

raw_db_url = os.getenv("DATABASE_URL", "postgresql+psycopg2://postgres:postgres@manager-db:5432/universal_manager")

# Compatibilidad con SQLAlchemy 2.0 y psycopg2
if raw_db_url.startswith("postgresql://"):
    DATABASE_URL = raw_db_url.replace("postgresql://", "postgresql+psycopg2://", 1)
else:
    DATABASE_URL = raw_db_url

try:
    if DATABASE_URL.startswith("sqlite"):
        engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
    else:
        engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_size=10, max_overflow=20)
    # Probar conexión real
    with engine.connect() as conn:
        logger.info(f"Conexión exitosa a la base de datos: {engine.url.render_as_string(hide_password=True)}")
except Exception as e:
    logger.warning(f"Error conectando a Postgres ({e}), usando SQLite de respaldo.")
    engine = create_engine("sqlite:///./manager.db", connect_args={"check_same_thread": False})

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
