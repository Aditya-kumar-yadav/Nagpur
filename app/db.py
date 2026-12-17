from collections.abc import AsyncGenerator
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import settings

engine = create_async_engine(settings.database_url, echo=False, future=True)

if not settings.is_postgres:
    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_wal(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.close()

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def init_extensions_and_indexes() -> None:
    """Initialize PostGIS, pg_trgm, pgvector extensions and spatial/GIN/B-tree indexes on PostgreSQL."""
    if not settings.is_postgres:
        return
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis;"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm;"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector;"))
        await conn.execute(
            text(
                "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
                "location GEOGRAPHY(Point, 4326);"
            )
        )
        await conn.execute(
            text(
                "UPDATE users SET location = "
                "ST_SetSRID(ST_MakePoint(lng, lat), 4326)::geography "
                "WHERE location IS NULL;"
            )
        )
        await conn.execute(
            text("CREATE INDEX IF NOT EXISTS idx_users_location ON users USING GIST (location);")
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_parts_sku_trgm "
                "ON spare_parts USING GIN (canonical_sku gin_trgm_ops);"
            )
        )
        await conn.execute(
            text(
                "CREATE INDEX IF NOT EXISTS idx_parts_code_norm "
                "ON spare_parts (part_code_normalized);"
            )
        )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session
