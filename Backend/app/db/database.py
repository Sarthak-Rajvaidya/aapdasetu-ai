
"""
Database configuration for AapdaSetu AI.

Responsibilities:
    - Create the SQLAlchemy database engine.
    - Configure SQLite-specific connection settings.
    - Create the session factory.
    - Initialize the declarative Base.
    - Provide a reusable database dependency.

Supports:
    - SQLite
    - PostgreSQL
    - Other SQLAlchemy-supported databases
"""

from typing import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import (
    declarative_base,
    sessionmaker,
    Session,
)

from app.core.config import settings


# ============================================================
# DATABASE CONFIGURATION
# ============================================================

DATABASE_URL = settings.DATABASE_URL

# SQLite requires this setting when database connections
# are accessed across multiple threads, such as FastAPI.
connect_args = {}

if DATABASE_URL.startswith("sqlite"):
    connect_args = {
        "check_same_thread": False,
    }


# ============================================================
# DATABASE ENGINE
# ============================================================

engine = create_engine(
    DATABASE_URL,
    connect_args=connect_args,
    pool_pre_ping=True,
)


# ============================================================
# SESSION FACTORY
# ============================================================

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


# ============================================================
# DECLARATIVE BASE
# ============================================================

Base = declarative_base()


# ============================================================
# DATABASE DEPENDENCY
# ============================================================

def get_db() -> Generator[Session, None, None]:
    """
    Provides a database session to FastAPI endpoints.

    A new session is created for each request.

    The session is automatically closed after the request,
    including when an exception occurs.
    """

    db = SessionLocal()

    try:
        yield db

    finally:
        db.close()
