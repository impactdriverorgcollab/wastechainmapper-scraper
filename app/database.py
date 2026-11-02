from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from app.config import settings

# psycopg3 requires the +psycopg driver prefix in the SQLAlchemy URL
_db_url = settings.database_url.replace("postgresql://", "postgresql+psycopg://", 1)
engine = create_engine(_db_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_schema(db) -> None:
    """
    Create the scraper's own bookkeeping table if the API migration has not run yet.
    The same table is defined in wastewatch-api/prisma/migrations/20261011000000_*,
    so this is a no-op once that migration is applied.
    """
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS seen_articles (
            url        TEXT        PRIMARY KEY,
            source     TEXT,
            outcome    TEXT        NOT NULL,
            first_seen TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """))
    # Stories that name a local government area but no community. Same table as the API migration
    # 20261101000000_area_mentions.
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS area_mentions (
            id           UUID        PRIMARY KEY DEFAULT gen_random_uuid(),
            lga          TEXT        NOT NULL,
            report_id    UUID,
            title        TEXT        NOT NULL,
            source_url   TEXT        NOT NULL,
            source       TEXT,
            published_at TIMESTAMPTZ,
            created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (lga, source_url)
        )
    """))
    db.commit()
