from collections.abc import Generator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def normalize_database_url(database_url: str) -> str:
    """Normalize postgres:// and postgresql:// URLs to use psycopg v3 explicitly."""
    cleaned = database_url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def create_db_engine(database_url: str) -> Engine:
    """Create a synchronous SQLAlchemy 2 engine for the configured database URL."""
    normalized_url = normalize_database_url(database_url)
    connect_args = (
        {"check_same_thread": False}
        if normalized_url.startswith("sqlite")
        else {}
    )
    return create_engine(
        normalized_url,
        connect_args=connect_args,
        pool_pre_ping=True,
    )


engine = create_db_engine(get_settings().database_url)
SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """Yield a database session per request and close it afterwards."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
