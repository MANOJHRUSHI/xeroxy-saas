from collections.abc import Generator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings


def create_db_engine(database_url: str) -> Engine:
    """Create a synchronous SQLAlchemy 2 engine for the configured database URL."""
    normalized_url = (
        "postgresql://" + database_url[len("postgres://") :]
        if database_url.startswith("postgres://")
        else database_url
    )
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
