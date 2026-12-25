"""Local source configuration and disease terms only. No external calls."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

from migrations.rbac_20261222 import require_empty

revision = "20261224_01"
down_revision = "20261222_02"
branch_labels = None
depends_on = None

_OPTIONS = {"mysql_charset": "utf8mb4", "mysql_collate": "utf8mb4_bin", "mysql_engine": "InnoDB"}
_SOURCE = {
    "id": 1,
    "source_type": "europe_pmc",
    "enabled": 0,
    "config": {
        "name": "Europe PMC",
        "website": "https://europepmc.org",
        "api_base_url": "https://www.ebi.ac.uk/europepmc/webservices/rest",
        "timeout_seconds": 10,
        "requests_per_second": 1,
        "remark": "",
    },
}
_DISEASES = [
    dict(
        id=1,
        name_zh="慢性阻塞性肺疾病",
        name_en="Chronic Obstructive Pulmonary Disease",
        aliases={"zh": ["慢阻肺"], "en": ["COPD"]},
        keywords=["chronic obstructive pulmonary disease", "COPD"],
        enabled=1,
    ),
    dict(
        id=2,
        name_zh="心力衰竭",
        name_en="Heart Failure",
        aliases={"zh": ["心衰"], "en": []},
        keywords=["heart failure"],
        enabled=1,
    ),
    dict(
        id=3,
        name_zh="冠心病",
        name_en="Coronary Heart Disease",
        aliases={"zh": ["冠心病"], "en": ["CHD", "Coronary Artery Disease", "CAD"]},
        keywords=["coronary heart disease", "coronary artery disease"],
        enabled=1,
    ),
]


def _columns():
    return (
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_by", sa.BigInteger()),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("(UTC_TIMESTAMP(6))"),
        ),
        sa.Column(
            "updated_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("(UTC_TIMESTAMP(6))"),
        ),
    )


def upgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("Literature seed data requires an online migration")
    db = op.get_bind()
    if {"literature_source", "literature_disease"} & set(sa.inspect(db).get_table_names()):
        raise RuntimeError("Unexpected literature tables. Inspect partial migration before retry.")
    source = op.create_table(
        "literature_source",
        *_columns(),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("enabled", mysql.TINYINT(1), nullable=False, server_default="0"),
        sa.Column("config", mysql.JSON(), nullable=False),
        sa.UniqueConstraint("source_type", name="uq_literature_source_type"),
        sa.CheckConstraint("enabled IN (0,1)", name="ck_literature_source_enabled"),
        sa.CheckConstraint("JSON_TYPE(config) = 'OBJECT'", name="ck_literature_source_config"),
        **_OPTIONS,
    )
    disease = op.create_table(
        "literature_disease",
        *_columns(),
        sa.Column("name_zh", sa.String(100, collation="utf8mb4_0900_as_ci"), nullable=False),
        sa.Column("name_en", sa.String(255)),
        sa.Column("aliases", mysql.JSON(), nullable=False),
        sa.Column("keywords", mysql.JSON(), nullable=False),
        sa.Column("enabled", mysql.TINYINT(1), nullable=False, server_default="1"),
        sa.UniqueConstraint("name_zh", name="uq_literature_disease_name"),
        sa.CheckConstraint("enabled IN (0,1)", name="ck_literature_disease_enabled"),
        sa.CheckConstraint("JSON_TYPE(aliases) = 'OBJECT'", name="ck_literature_aliases"),
        sa.CheckConstraint(
            "JSON_TYPE(keywords) = 'ARRAY' AND JSON_LENGTH(keywords) > 0",
            name="ck_literature_keywords",
        ),
        **_OPTIONS,
    )
    op.bulk_insert(source, [_SOURCE])
    op.bulk_insert(disease, _DISEASES)


def downgrade() -> None:
    # Offline or partial checks cannot authorize implicit-commit DDL.
    if op.get_context().as_sql:
        raise RuntimeError("Verify literature data online before downgrade")
    db = op.get_bind()
    for name, seeds in (("literature_source", [_SOURCE]), ("literature_disease", _DISEASES)):
        table = sa.Table(name, sa.MetaData(), autoload_with=db)
        expected = [dict(row, version=1, updated_by=None) for row in seeds]
        fields = [table.c[key] for key in expected[0]]
        query = sa.select(*fields).order_by(table.c.id).limit(len(seeds) + 1).with_for_update()
        if db.execute(query).mappings().all() != expected:
            raise RuntimeError("Refusing to discard modified literature data")
    # Preserve the previous head's refusal before either table is removed.
    require_empty()
    op.drop_table("literature_disease")
    op.drop_table("literature_source")
