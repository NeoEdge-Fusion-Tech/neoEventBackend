import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, declarative_base

# Load .env from project root first, then allow media_classifier/.env overrides
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(dotenv_path=BASE_DIR / ".env")
load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env")

from urllib.parse import quote_plus

ENV = os.getenv("ENV", "local")
IS_LOCAL = ENV == "local"

if IS_LOCAL:
    DB_NAME = os.getenv("LOCAL_DB_NAME") or os.getenv("DB_NAME", "neoE_db")
    DB_USER = os.getenv("LOCAL_DB_USER") or os.getenv("DB_USER", "postgres")
    DB_PASSWORD = os.getenv("LOCAL_DB_PASSWORD") or os.getenv("DB_PASSWORD", "")
    DB_HOST = os.getenv("LOCAL_DB_HOST") or os.getenv("DB_HOST", "localhost")
    DB_PORT = os.getenv("LOCAL_DB_PORT") or os.getenv("DB_PORT", "5432")
else:
    DB_NAME = os.getenv("DB_NAME", "neoE_db")
    DB_USER = os.getenv("DB_USER", "postgres")
    DB_PASSWORD = os.getenv("DB_PASSWORD", "")
    DB_HOST = os.getenv("DB_HOST", "localhost")
    DB_PORT = os.getenv("DB_PORT", "5432")

# URL-encode the user and password in case they contain special characters like '@'
safe_user = quote_plus(DB_USER)
safe_password = quote_plus(DB_PASSWORD)

DATABASE_URL = f"postgresql://{safe_user}:{safe_password}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
