"""vacancies to global schema with matches table

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-30
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

# логика категорий — та же, что в 0007, только теперь на matches
CATEGORY_CASE = """
    UPDATE matches SET match_category = CASE
        WHEN skills_match IS NULL THEN 'pending'
        WHEN skills_match = 0 AND experience_match = 0 THEN 'other'
        WHEN average_match IS NULL THEN
            CASE WHEN (skills_match + experience_match) / 2 >= 70 THEN 'match' ELSE 'weak' END
        WHEN average_match >= 70 THEN 'match'
        ELSE 'weak'
    END
"""

# каноническая вакансия в группе: самая ранняя, остальные — дубликаты.
# Ключ группы совпадает с новым уникальным констрейнтом (source, vacancy_url, content_hash).
CANONICAL = """
    SELECT id,
           FIRST_VALUE(id) OVER (
               PARTITION BY source, vacancy_url, content_hash
               ORDER BY date_created, id
           ) AS canonical_id
    FROM vacancies
"""


def upgrade() -> None:
    # 1. Контакт отправителя сообщения (nullable, старые строки — NULL)
    op.add_column("vacancies", sa.Column("sender_contact", sa.Text(), nullable=True))

    # 2. Таблица matches: скор и статус отклика — свойства пары «запрос × вакансия»
    op.create_table(
        "matches",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("vacancy_id", UUID(as_uuid=True),
                  sa.ForeignKey("vacancies.id", ondelete="CASCADE"), nullable=False),
        sa.Column("search_query_id", UUID(as_uuid=True),
                  sa.ForeignKey("search_queries.id", ondelete="CASCADE")),
        sa.Column("skills_match", sa.SmallInteger()),
        sa.Column("experience_match", sa.SmallInteger()),
        sa.Column("average_match", sa.SmallInteger()),
        sa.Column("query_conflict", sa.Boolean(), nullable=False,
                  server_default=sa.text("false")),
        sa.Column("conflict_reasons", JSONB()),
        sa.Column("match_category", sa.Text(), nullable=False,
                  server_default=sa.text("'pending'")),
        sa.Column("match_summary", sa.Text()),
        sa.Column("low_confidence", sa.Boolean(), nullable=False,
                  server_default=sa.text("false")),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'new'")),
        sa.Column("application_sent", sa.Boolean(), nullable=False,
                  server_default=sa.text("false")),
        sa.Column("date_created", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.text("now()")),
    )
    # одна вакансия один раз на запрос; NULL-запросы не конфликтуют между собой
    op.create_index(
        "uq_match_query_vacancy", "matches",
        ["search_query_id", "vacancy_id"], unique=True,
        postgresql_where=sa.text("search_query_id IS NOT NULL"),
    )
    # вкладки: match / conflict / weak / other / pending
    op.create_index("ix_match_query_category", "matches",
                    ["search_query_id", "match_category"])

    # 3. Перенос данных: каждый старый row создаёт match на каноническую вакансию.
    #    Дубликаты одного текста у разных пользователей указывают на одну вакансию.
    op.execute(f"""
        INSERT INTO matches (id, vacancy_id, search_query_id,
                             skills_match, experience_match, average_match,
                             query_conflict, conflict_reasons, match_category,
                             match_summary, low_confidence, status,
                             application_sent, date_created)
        SELECT gen_random_uuid(), r.canonical_id, v.search_query_id,
               v.skills_match, v.experience_match, v.average_match,
               v.query_conflict, v.conflict_reasons, v.match_category,
               v.match_summary, v.low_confidence, v.status,
               v.application_sent, v.date_created
        FROM vacancies v
        JOIN ({CANONICAL}) r ON r.id = v.id
        WHERE v.search_query_id IS NOT NULL
    """)

    # 4. Строки-дубликаты удаляем: их данные уже в matches.
    #    Строки без search_query_id переносятся только как вакансии
    #    (без match они из выдачи исчезают — пользователь по ним недостижим).
    op.execute(f"""
        DELETE FROM vacancies v
        USING ({CANONICAL}) r
        WHERE v.id = r.id AND v.id <> r.canonical_id
    """)

    # 5. Пересобираем ограничения: глобальный дедуп вместо пользовательского
    op.drop_index("ix_vacancies_user_category", table_name="vacancies")
    op.drop_index("uq_vacancy_source_id", table_name="vacancies")
    op.drop_constraint("uq_vacancy_dedup", "vacancies", type_="unique")
    op.create_unique_constraint("uq_vacancy_dedup", "vacancies",
                                ["source", "vacancy_url", "content_hash"])
    op.create_index(
        "uq_vacancy_source_id", "vacancies", ["source", "source_id"],
        unique=True, postgresql_where=sa.text("source_id IS NOT NULL"),
    )

    # 6. Категории пересчитываются уже в matches
    op.execute(CATEGORY_CASE)

    # 7. Колонки, переехавшие в matches, из vacancies удаляем.
    #    DROP COLUMN в PostgreSQL сам снимает FK и индексы, где участвует колонка.
    for col in ("application_sent", "status", "low_confidence", "match_summary",
                "match_category", "conflict_reasons", "query_conflict",
                "average_match", "experience_match", "skills_match",
                "resume_id", "search_query_id", "user_id"):
        op.drop_column("vacancies", col)


def downgrade() -> None:
    # Восстановление плоской схемы. Известные потери:
    # - слитые дубликаты не разворачиваются: вакансия возвращается
    #   первому пользователю (первый match), остальным — нет;
    # - вакансии без match (сбор без запроса, удаляемые запросы) удалить не из кого — они удаляются.

    # 1. Колонки обратно (user_id пока nullable — заполним до NOT NULL)
    op.add_column("vacancies", sa.Column("user_id", UUID(as_uuid=True)))
    op.add_column("vacancies", sa.Column("search_query_id", UUID(as_uuid=True)))
    op.add_column("vacancies", sa.Column("resume_id", UUID(as_uuid=True)))
    op.add_column("vacancies", sa.Column("skills_match", sa.SmallInteger()))
    op.add_column("vacancies", sa.Column("experience_match", sa.SmallInteger()))
    op.add_column("vacancies", sa.Column("average_match", sa.SmallInteger()))
    op.add_column("vacancies", sa.Column("query_conflict", sa.Boolean(), nullable=False,
                                         server_default=sa.text("false")))
    op.add_column("vacancies", sa.Column("conflict_reasons", JSONB()))
    op.add_column("vacancies", sa.Column("match_category", sa.Text(), nullable=False,
                                         server_default=sa.text("'pending'")))
    op.add_column("vacancies", sa.Column("match_summary", sa.Text()))
    op.add_column("vacancies", sa.Column("low_confidence", sa.Boolean(), nullable=False,
                                         server_default=sa.text("false")))
    op.add_column("vacancies", sa.Column("status", sa.Text(), nullable=False,
                                         server_default=sa.text("'new'")))
    op.add_column("vacancies", sa.Column("application_sent", sa.Boolean(), nullable=False,
                                         server_default=sa.text("false")))

    # 2. Данные обратно: по одному match на вакансию (самый ранний)
    op.execute("""
        UPDATE vacancies v SET
            user_id = sub.user_id,
            search_query_id = sub.search_query_id,
            skills_match = sub.skills_match,
            experience_match = sub.experience_match,
            average_match = sub.average_match,
            query_conflict = sub.query_conflict,
            conflict_reasons = sub.conflict_reasons,
            match_category = sub.match_category,
            match_summary = sub.match_summary,
            low_confidence = sub.low_confidence,
            status = sub.status,
            application_sent = sub.application_sent
        FROM (
            SELECT DISTINCT ON (m.vacancy_id)
                m.vacancy_id, sq.user_id, m.search_query_id,
                m.skills_match, m.experience_match, m.average_match,
                m.query_conflict, m.conflict_reasons, m.match_category,
                m.match_summary, m.low_confidence, m.status, m.application_sent
            FROM matches m
            JOIN search_queries sq ON sq.id = m.search_query_id
            WHERE m.search_query_id IS NOT NULL
            ORDER BY m.vacancy_id, m.date_created
        ) sub
        WHERE v.id = sub.vacancy_id
    """)

    # 3. Вакансии, чей пользователь не восстановился, удаляем
    op.execute("DELETE FROM vacancies WHERE user_id IS NULL")
    op.alter_column("vacancies", "user_id", nullable=False)

    # 4. FK как в исходной схеме
    op.create_foreign_key("fk_vacancies_user_id", "vacancies", "users",
                          ["user_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_vacancies_search_query_id", "vacancies", "search_queries",
                          ["search_query_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_vacancies_resume_id", "vacancies", "resumes",
                          ["resume_id"], ["id"], ondelete="SET NULL")

    # 5. Пользовательские дедуп-ограничения как до миграции
    op.drop_index("uq_vacancy_source_id", table_name="vacancies")
    op.drop_constraint("uq_vacancy_dedup", "vacancies", type_="unique")
    op.create_unique_constraint("uq_vacancy_dedup", "vacancies",
                                ["user_id", "source", "content_hash"])
    op.create_index(
        "uq_vacancy_source_id", "vacancies", ["user_id", "source", "source_id"],
        unique=True, postgresql_where=sa.text("source_id IS NOT NULL"),
    )
    op.create_index("ix_vacancies_user_category", "vacancies",
                    ["user_id", "match_category"])

    # 6. Таблицу matches убираем (индексы удаляются вместе с таблицей)
    op.drop_table("matches")

    # 7. sender_contact тоже откатываем — он добавлен этой миграцией
    op.drop_column("vacancies", "sender_contact")
