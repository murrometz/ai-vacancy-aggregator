# # src/services/collect.py
# # Сбор вакансий из HH API по запросу пользователя: вставка сырья + скоринг
# # недоскоренного. Вызывается из api-процесса (кнопка «Собрать»).
# #
# # Наблюдаемость (этапы 1–2 ТЗ):
# #  - start_cycle() — теперь контекстный менеджер: span "scoring_cycle" живёт
# #    на весь прогон collect; httpx-вызовы GigaChat внутри (инструментация из
# #    telemetry.py) автоматически становятся его дочерними спанами;
# #  - событие scoring_cycle_started в начале прогона (source="hh");
# #  - cycle_summary в finally — один раз на прогон, при любом исходе; пишется
# #    ДО закрытия спана, так что все записи прогона имеют один trace_id;
# #  - quota_precheck_empty пишется здесь: collect обрезает rows и возвращается
# #    до вызова score_matches_batch, так что предпроверка внутри батч-конвейера
# #    для hh-пути не срабатывает — событие дублируем на этом уровне;
# #  - все логи — структурные события structlog (snake_case, первое поле — суть).
# import logging
#
# from sqlalchemy import select
# from sqlalchemy.dialects.postgresql import insert as pg_insert
# from sqlalchemy.ext.asyncio import AsyncSession
#
# from src.models import Match, Resume, SearchQuery, Vacancy
# from src.observability import metrics
# from src.observability.events import log_event
# from src.observability.logging import get_logger
# from src.observability.trace import start_cycle
# from src.services import hh_service
# from src.services.scoring_quota import quota_left
# from src.services.vacancy_scoring import SCORE_OK, score_matches_batch
# from src.observability.logging import get_logger
#
# log = get_logger(__name__)
#
#
# async def insert_hh_vacancy(db: AsyncSession, item: dict) -> object:
#     """Глобальная вставка вакансии HH. Возвращает id вакансии независимо от того,
#     вставилась строка сейчас или уже существует (другой запрос успел раньше).
#     Паспортные поля из API пишем сразу: salary/location — данные самого источника,
#     не результат скоринга, поэтому в вакансии они допустимы."""
#     stmt = (
#         pg_insert(Vacancy)
#         .values(
#             title=item["title"],
#             company_name=item["company_name"],
#             company_url=item["company_url"],
#             vacancy_url=item["vacancy_url"],
#             source=item["source"],
#             source_id=item["source_id"],
#             raw_text=item["raw_text"],
#             content_hash=hh_service.content_hash(
#                 item["title"], item["company_name"], item["vacancy_url"]
#             ),
#             salary_min=item["salary_min"],
#             salary_max=item["salary_max"],
#             salary_currency=item["salary_currency"],
#             location=item["location"],
#             date_posted=item["date_posted"],
#         )
#         .returning(Vacancy.id)
#         .on_conflict_do_nothing()  # покрывает оба уникальных ограничения
#     )
#     result = await db.execute(stmt)
#     if result.rowcount:  # только что вставили — id из RETURNING
#         return result.scalar_one()
#     # вакансия уже есть — достаём id по source_id
#     return await db.scalar(
#         select(Vacancy.id).where(
#             Vacancy.source == item["source"], Vacancy.source_id == item["source_id"]
#         )
#     )
#
#
# async def attach_match(db: AsyncSession, vacancy_id, sq: SearchQuery) -> bool:
#     """Создаёт Match «запрос × вакансия», если пары ещё нет. Вакансия может быть
#     старой — Match нужен всегда, иначе этот запрос никогда не увидит вакансию."""
#     stmt = (
#         pg_insert(Match)
#         .values(
#             vacancy_id=vacancy_id,
#             search_query_id=sq.id,
#             match_category="pending",
#         )
#         .on_conflict_do_nothing(
#             index_elements=["search_query_id", "vacancy_id"],
#             index_where=Match.search_query_id.is_not(None),  # частичный индекс
#         )
#     )
#     result = await db.execute(stmt)
#     return bool(result.rowcount)
#
#
# async def collect_for_query(db: AsyncSession, sq: SearchQuery) -> int:
#     """Обёртка для span прогона: span "scoring_cycle" живёт на всё тело,
#     включая finally с cycle_summary. Тело вынесено в _collect_for_query."""
#     with start_cycle("scoring_cycle"):
#         return await _collect_for_query(db, sq)
#
#
# async def _collect_for_query(db: AsyncSession, sq: SearchQuery) -> int:
#     metrics.cycle_reset()
#     metrics.cycle_set_queries(1)
#     try:
#         resume = await db.scalar(select(Resume).where(Resume.id == sq.resume_id)) if sq.resume_id else None
#         resume_text = resume.content if resume else "резюме не задано"
#         filters = f"пожелания кандидата — формат: {sq.work_format or 'любой'}; желаемая зарплата: {sq.salary_min or 'не указана'}"
#
#         await log_event("scoring_cycle_started", user_id=sq.user_id,
#                         queries_count=1, source="hh")
#
#         items = await hh_service.search_hh(sq.query_text, salary_min=sq.salary_min)
#         if not items:
#             return 0
#
#         # --- Этап 1: сохраняем ВСЕ найденные вакансии без скоринга (сырьё) ---
#         # Дёшево, идемпотентно: конфликт по любому из двух уникальных ограничений
#         # молча пропускается, повторное «Собрать» не создаёт дублей.
#         # Match создаём всегда, независимо от новизны вакансии.
#         inserted = 0
#         created_count = 0
#         for item in items:
#             vacancy_id = await insert_hh_vacancy(db, item)
#             if vacancy_id is None:
#                 continue
#             inserted += 1  # грубая оценка: включает и уже существующие
#             if await attach_match(db, vacancy_id, sq):
#                 created_count += 1
#         await db.commit()
#         if created_count:
#             metrics.record_match("created", created_count)
#         log.info("collected", search_id=str(sq.id), vacancies=inserted)
#
#         # --- Этап 2: скорим всё недоскоренное: и новые, и упавшие в прошлый раз ---
#         # Выборка идёт по Match: скоры и категория — свойства пары «запрос × вакансия»,
#         # а не вакансии. Забракованные не теряются: у них сохранится скор 0, и больше
#         # они в LLM не пойдут никогда.
#         ids = [item["source_id"] for item in items]
#         rows = (
#             await db.execute(
#                 select(Match, Vacancy)
#                 .join(Vacancy, Vacancy.id == Match.vacancy_id)
#                 .where(
#                     Match.search_query_id == sq.id,
#                     Vacancy.source == "hh",
#                     Vacancy.source_id.in_(ids),
#                     Match.skills_match.is_(None),
#                 )
#             )
#         ).all()
#
#         left = await quota_left(db, sq.user_id)
#         if left <= 0:
#             # предпроверка квоты живёт здесь: до score_matches_batch мы уже
#             # вернёмся, а событие quota_precheck_empty нужно и для hh-пути
#             log.info("quota_precheck_empty", search_id=str(sq.id),
#                      user_id=str(sq.user_id), pending_count=len(rows))
#             await log_event("quota_precheck_empty", user_id=sq.user_id,
#                             pending_count=len(rows))
#             return 0
#         rows = rows[:left]
#
#         statuses = await score_matches_batch(
#             db, sq.user_id, rows,
#             resume_text, f"{sq.query_text}. {filters}",
#             prefer_existing=True,  # паспорт из API не затираем пустотой от LLM
#         )
#         scored = sum(1 for status in statuses.values() if status == SCORE_OK)
#         await db.commit()
#         return scored
#     finally:
#         # сводка за прогон — ровно один раз, при любом исходе (исключение,
#         # ранний return: пустая выдача HH, исчерпание квоты).
#         # Выполняется до выхода из with — сводка ещё внутри span.
#         log.info("cycle_summary", source="hh",
#                  **metrics.cycle_summary(queries_count=metrics.CYCLE.queries))
#         metrics.cycle_reset()
