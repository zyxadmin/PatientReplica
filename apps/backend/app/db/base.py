from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Metadata shared by the application's mapped entities and Alembic."""
