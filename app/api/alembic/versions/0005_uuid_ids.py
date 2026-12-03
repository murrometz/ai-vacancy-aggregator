"""convert all integer ids to uuid

Revision ID: 0005
Revises: 0004
Create Date: 2026-01-01 00:00:00

"""
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Снимаем внешние ключи: столбцы с FK пересоздаются с новым типом
    op.execute("ALTER TABLE resumes DROP CONSTRAINT IF EXISTS resumes_user_id_fkey")
    op.execute("ALTER TABLE cover_letter_templates DROP CONSTRAINT IF EXISTS cover_letter_templates_user_id_fkey")
    op.execute("ALTER TABLE search_queries DROP CONSTRAINT IF EXISTS search_queries_user_id_fkey")
    op.execute("ALTER TABLE search_queries DROP CONSTRAINT IF EXISTS search_queries_resume_id_fkey")
    op.execute("ALTER TABLE search_queries DROP CONSTRAINT IF EXISTS search_queries_cover_letter_id_fkey")
    op.execute("ALTER TABLE vacancies DROP CONSTRAINT IF EXISTS vacancies_user_id_fkey")
    op.execute("ALTER TABLE vacancies DROP CONSTRAINT IF EXISTS vacancies_resume_id_fkey")
    op.execute("ALTER TABLE vacancies DROP CONSTRAINT IF EXISTS fk_vacancies_search_query_id")

    # 2. Добавляем UUID-замены рядом со старыми столбцами.
    #    id_uuid: gen_random_uuid() волатилен, поэтому при ADD COLUMN Postgres
    #    перепишет таблицу и выдаст каждой строке свой UUID.
    for t in ("users", "resumes", "cover_letter_templates", "search_queries", "vacancies"):
        op.execute(f"ALTER TABLE {t} ADD COLUMN id_uuid uuid NOT NULL DEFAULT gen_random_uuid()")

    # FK-столбцы: заполняем по старым int-значениям через joins
    op.execute("ALTER TABLE resumes ADD COLUMN user_id_uuid uuid")
    op.execute("UPDATE resumes r SET user_id_uuid = u.id_uuid FROM users u WHERE r.user_id = u.id")
    op.execute("ALTER TABLE cover_letter_templates ADD COLUMN user_id_uuid uuid")
    op.execute("UPDATE cover_letter_templates r SET user_id_uuid = u.id_uuid FROM users u WHERE r.user_id = u.id")
    op.execute("ALTER TABLE search_queries ADD COLUMN user_id_uuid uuid, ADD COLUMN resume_id_uuid uuid, ADD COLUMN cover_letter_id_uuid uuid")
    op.execute("UPDATE search_queries s SET user_id_uuid = u.id_uuid FROM users u WHERE s.user_id = u.id")
    op.execute("UPDATE search_queries s SET resume_id_uuid = r.id_uuid FROM resumes r WHERE s.resume_id = r.id")
    op.execute("UPDATE search_queries s SET cover_letter_id_uuid = c.id_uuid FROM cover_letter_templates c WHERE s.cover_letter_id = c.id")
    op.execute("ALTER TABLE vacancies ADD COLUMN user_id_uuid uuid, ADD COLUMN resume_id_uuid uuid, ADD COLUMN search_query_id_uuid uuid")
    op.execute("UPDATE vacancies v SET user_id_uuid = u.id_uuid FROM users u WHERE v.user_id = u.id")
    op.execute("UPDATE vacancies v SET resume_id_uuid = r.id_uuid FROM resumes r WHERE v.resume_id = r.id")
    op.execute("UPDATE vacancies v SET search_query_id_uuid = s.id_uuid FROM search_queries s WHERE v.search_query_id = s.id")

    # 3. Подменяем старые столбцы новыми. Уникальные индексы вакансий,
    #    содержавшие int user_id, удалятся вместе со столбцом — пересоздаём в шаге 4.
    op.execute("ALTER TABLE users DROP CONSTRAINT users_pkey")
    op.execute("ALTER TABLE users DROP COLUMN id")
    op.execute("ALTER TABLE users RENAME COLUMN id_uuid TO id")
    op.execute("ALTER TABLE users ADD PRIMARY KEY (id)")

    op.execute("ALTER TABLE resumes DROP CONSTRAINT resumes_pkey")
    op.execute("ALTER TABLE resumes DROP COLUMN id, DROP COLUMN user_id")
    op.execute("ALTER TABLE resumes RENAME COLUMN id_uuid TO id")
    op.execute("ALTER TABLE resumes RENAME COLUMN user_id_uuid TO user_id")
    op.execute("ALTER TABLE resumes ADD PRIMARY KEY (id)")
    op.execute("ALTER TABLE resumes ADD CONSTRAINT resumes_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE")

    op.execute("ALTER TABLE cover_letter_templates DROP CONSTRAINT cover_letter_templates_pkey")
    op.execute("ALTER TABLE cover_letter_templates DROP COLUMN id, DROP COLUMN user_id")
    op.execute("ALTER TABLE cover_letter_templates RENAME COLUMN id_uuid TO id")
    op.execute("ALTER TABLE cover_letter_templates RENAME COLUMN user_id_uuid TO user_id")
    op.execute("ALTER TABLE cover_letter_templates ADD PRIMARY KEY (id)")
    op.execute("ALTER TABLE cover_letter_templates ADD CONSTRAINT cover_letter_templates_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE")

    op.execute("ALTER TABLE search_queries DROP CONSTRAINT search_queries_pkey")
    op.execute("ALTER TABLE search_queries DROP COLUMN id, DROP COLUMN user_id, DROP COLUMN resume_id, DROP COLUMN cover_letter_id")
    op.execute("ALTER TABLE search_queries RENAME COLUMN id_uuid TO id")
    op.execute("ALTER TABLE search_queries RENAME COLUMN user_id_uuid TO user_id")
    op.execute("ALTER TABLE search_queries RENAME COLUMN resume_id_uuid TO resume_id")
    op.execute("ALTER TABLE search_queries RENAME COLUMN cover_letter_id_uuid TO cover_letter_id")
    op.execute("ALTER TABLE search_queries ADD PRIMARY KEY (id)")
    op.execute("ALTER TABLE search_queries ADD CONSTRAINT search_queries_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE")
    op.execute("ALTER TABLE search_queries ADD CONSTRAINT search_queries_resume_id_fkey FOREIGN KEY (resume_id) REFERENCES resumes(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE search_queries ADD CONSTRAINT search_queries_cover_letter_id_fkey FOREIGN KEY (cover_letter_id) REFERENCES cover_letter_templates(id) ON DELETE SET NULL")

    op.execute("ALTER TABLE vacancies DROP CONSTRAINT vacancies_pkey")
    op.execute("ALTER TABLE vacancies DROP COLUMN id, DROP COLUMN user_id, DROP COLUMN resume_id, DROP COLUMN search_query_id")
    op.execute("ALTER TABLE vacancies RENAME COLUMN id_uuid TO id")
    op.execute("ALTER TABLE vacancies RENAME COLUMN user_id_uuid TO user_id")
    op.execute("ALTER TABLE vacancies RENAME COLUMN resume_id_uuid TO resume_id")
    op.execute("ALTER TABLE vacancies RENAME COLUMN search_query_id_uuid TO search_query_id")
    op.execute("ALTER TABLE vacancies ADD PRIMARY KEY (id)")
    op.execute("ALTER TABLE vacancies ADD CONSTRAINT vacancies_user_id_fkey FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE")
    op.execute("ALTER TABLE vacancies ADD CONSTRAINT vacancies_resume_id_fkey FOREIGN KEY (resume_id) REFERENCES resumes(id) ON DELETE SET NULL")
    op.execute("ALTER TABLE vacancies ADD CONSTRAINT fk_vacancies_search_query_id FOREIGN KEY (search_query_id) REFERENCES search_queries(id) ON DELETE SET NULL")

    # 4. Восстанавливаем индексы и дедуп-ограничения (услышаны со старыми int-столбцами)
    op.execute("ALTER TABLE vacancies ADD CONSTRAINT uq_vacancy_dedup UNIQUE (user_id, source, content_hash)")
    op.execute("CREATE UNIQUE INDEX uq_vacancy_source_id ON vacancies (user_id, source, source_id) WHERE source_id IS NOT NULL")
    op.execute("CREATE INDEX idx_vacancies_user_score ON vacancies (user_id, skills_match, experience_match)")
    op.execute("CREATE INDEX ix_vacancies_search_query_id ON vacancies (search_query_id)")


def downgrade() -> None:
    raise NotImplementedError(
        "Обратный переход UUID -> int без потери данных невозможен: "
        "старые int-значения не сохранялись. Для отката — make clean и повторный прогон миграций."
    )
