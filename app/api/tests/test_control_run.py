"""Контрольный прогон скоринга: три сценария + детерминированные проверки.

Слои:
- тесты без LLM (мок _chat) — идут всегда, проверяют парсинг, нормализацию
  причин и категоризацию;
- тесты с реальным GigaChat (маркер `llm`) — контрольный прогон, запускаются
  вручную: RUN_LLM_TESTS=1 pytest -m llm -s.

Запуск контрольного прогона из app/api:
    RUN_LLM_TESTS=1 pytest tests/test_control_run.py -m llm -s
"""

import pytest

# classify_match живёт в воркере (дубль в collect.py — техдолг до выноса
# в общий модуль). Тесты якорим на воркер: оба должны совпадать.
from src.worker.worker import MATCH_THRESHOLD, classify_match
from src.services.llm_service import (
    ALLOWED_CONFLICT_REASONS,
    NOT_VACANCY,
    _parse_json,
    score_vacancy,
)

# ---------------------------------------------------------------------------
# Фикстуры трёх контрольных сценариев
# ---------------------------------------------------------------------------

JUNIOR_RESUME = """Иван Петров, Python-разработчик (junior).
Опыт: 8 месяцев стажировки и пет-проектов.
Стек: Python, FastAPI, PostgreSQL, Git, Docker (базово), pytest.
Образование: техническое. Английский: reading.
Желаемая зарплата: 90 000 руб. Формат: удалёнка или гибрид.
"""

QUERY_JUNIOR_ONLY = "python backend разработчик, строго junior, senior не рассматривать"

VACANCY_SENIOR = """Senior Python Developer | Банк «Финтех»

Требуемый опыт: от 5 лет коммерческой разработки на Python.
Обязательно: опыт проектирования распределённых систем, Kafka, Kubernetes.
Стек: Python 3.11, FastAPI, PostgreSQL, Redis, Kafka, K8s, Go (плюс).
Формат: удалённо. Зарплата: от 350 000 руб.

Пишите: @fintech_hr или jobs@fintech.example
"""

QUERY_RUSSIA_ONLY = "python разработчик, только Россия, релокацию не рассматриваю"

VACANCY_AFRICA_RELOCATION = """Backend Developer (Python) — relocation to Lagos, Nigeria

Python fintech startup, 3+ years experience required.
Stack: Python, FastAPI, PostgreSQL, Docker.
Требуется релокация в Лагос (Нигерия), релокационный пакет предоставляется.
Зарплата: $2500–3500 net.
Contact: @lagos_jobs
"""

QUERY_MATCHING_STACK = "python fastapi postgresql разработчик, удалённо"

VACANCY_MATCHING = """Python Backend Developer (FastAPI) — remote

Ищем разработчика на Python 3.11, FastAPI, PostgreSQL.
Опыт от 1 года, Zabbix не нужен. Формат: полностью удалённо.
Зарплата: 120 000 – 180 000 руб.
Напишите: @python_jobs_rus
"""


# ---------------------------------------------------------------------------
# 1. Детерминированные тесты категоризации (без LLM)
# ---------------------------------------------------------------------------


class TestClassifyMatch:
    def test_zero_scores_is_other(self):
        assert classify_match(0, 0, 0, False) == "other"

    def test_conflict_takes_priority_over_match(self):
        # скор выше порога, но строгий конфликт — категория conflict
        assert classify_match(90, 90, 90, True) == "conflict"

    def test_conflict_takes_priority_over_weak(self):
        assert classify_match(80, 50, 60, True) == "conflict"

    def test_below_threshold_is_weak(self):
        assert classify_match(60, 60, MATCH_THRESHOLD - 1, False) == "weak"

    def test_at_threshold_is_match(self):
        # порог включительный: ровно 70 — уже match
        assert classify_match(70, 70, MATCH_THRESHOLD, False) == "match"

    def test_pending_not_produced_by_classifier(self):
        # pending ставится только при вставке (скоры NULL); классификатор
        # на входе получает числа и pending вернуть не может
        for skills in (0, 40, 100):
            for exp in (0, 40, 100):
                assert classify_match(skills, exp, 50, False) != "pending"


# ---------------------------------------------------------------------------
# 2. Парсинг и нормализация ответа LLM (мок _chat)
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_chat(monkeypatch):
    """Подменяет HTTP-слой llm_service: score_vacancy читает fixture["raw"]."""
    holder = {"raw": ""}

    async def fake_chat(payload):
        return {"choices": [{"message": {"content": holder["raw"]}}]}

    import src.services.llm_service as svc
    monkeypatch.setattr(svc, "_chat", fake_chat)
    return holder


class TestParseJson:
    def test_plain_json(self):
        assert _parse_json('{"a": 1}') == {"a": 1}

    def test_markdown_fenced_json(self):
        raw = '```json\n{"is_vacancy": true}\n```'
        assert _parse_json(raw) == {"is_vacancy": True}

    def test_no_json_raises(self):
        with pytest.raises(ValueError):
            _parse_json("модель ответила текстом без JSON")


@pytest.mark.asyncio
class TestScoreVacancyNormalization:
    async def test_not_vacancy_returns_zeroes(self, mock_chat):
        mock_chat["raw"] = '{"is_vacancy": false}'
        score = await score_vacancy("статья про Python", "резюме", "запрос")
        assert score is NOT_VACANCY
        assert score.skills_match == 0 and score.average_match == 0

    async def test_unknown_reasons_dropped(self, mock_chat):
        mock_chat["raw"] = (
            '{"is_vacancy": true, "skills_match": 80, "experience_match": 80,'
            ' "average_match": 80, "query_conflict": false,'
            ' "conflict_reasons": ["grade", "виза", "язык", 42],'
            ' "match_summary": "ок", "low_confidence": false}'
        )
        score = await score_vacancy("вакансия", "резюме", "запрос")
        # известный код остался, мусор модели отброшен
        assert score.conflict_reasons == ["grade"]

    async def test_conflict_flag_without_reasons_becomes_other(self, mock_chat):
        mock_chat["raw"] = (
            '{"is_vacancy": true, "skills_match": 70, "experience_match": 70,'
            ' "average_match": 70, "query_conflict": true,'
            ' "conflict_reasons": [], "match_summary": "ок",'
            ' "low_confidence": false}'
        )
        score = await score_vacancy("вакансия", "резюме", "запрос")
        assert score.query_conflict is True
        assert score.conflict_reasons == ["other"]

    async def test_scores_clipped_to_0_100(self, mock_chat):
        mock_chat["raw"] = (
            '{"is_vacancy": true, "skills_match": 130, "experience_match": "85%",'
            ' "average_match": -5, "query_conflict": false, "conflict_reasons": [],'
            ' "match_summary": "ок", "low_confidence": false}'
        )
        score = await score_vacancy("вакансия", "резюме", "запрос")
        assert score.skills_match == 100
        assert score.experience_match == 85
        assert score.average_match == 0

    async def test_salary_digits_not_leaked_from_query(self, mock_chat):
        """Страховка правила «зарплата из запроса не переносится в вакансию»:
        модель вернула null — значит null, а не цифры из запроса."""
        mock_chat["raw"] = (
            '{"is_vacancy": true, "skills_match": 70, "experience_match": 70,'
            ' "average_match": 70, "query_conflict": false, "conflict_reasons": [],'
            ' "match_summary": "ок", "low_confidence": false,'
            ' "salary_min": null, "salary_max": null}'
        )
        score = await score_vacancy(
            "вакансия без зарплаты",
            "резюме: желаю 90 000",
            "запрос: зарплата от 90 000",
        )
        assert score.salary_min is None
        assert score.salary_max is None

    async def test_allowed_reasons_set_matches_prompt(self):
        # если расширите набор в промпте — обновите и ALLOWED_CONFLICT_REASONS,
        # и CONFLICT_REASON_LABELS на фронте; тест ловит рассинхрон
        assert ALLOWED_CONFLICT_REASONS == {
            "grade", "stack", "location", "salary", "work_format", "other",
        }


# ---------------------------------------------------------------------------
# 3. Контрольный прогон: три сценария на живом LLM
#    RUN_LLM_TESTS=1 pytest -m llm -s
# ---------------------------------------------------------------------------

llm = pytest.mark.skipif(
    not __import__("os").environ.get("RUN_LLM_TESTS"),
    reason="контрольный прогон с реальным LLM: RUN_LLM_TESTS=1",
)


def print_score(name: str, score) -> None:
    """JSON-ответ печатается в stdout — его и присылаем на разбор."""
    import dataclasses, json
    print(f"\n=== {name} ===")
    print(json.dumps(dataclasses.asdict(score), ensure_ascii=False, indent=2))


@llm
@pytest.mark.asyncio
class TestControlRun:
    async def test_scenario_1_junior_vs_senior_only(self):
        """Стажёр против «senior, не junior»: ожидаем query_conflict=True,
        причина grade, средняя оценка заметно ниже максимума."""
        score = await score_vacancy(
            VACANCY_SENIOR, JUNIOR_RESUME, QUERY_JUNIOR_ONLY,
        )
        print_score("сценарий 1: junior vs senior-only", score)
        assert score.query_conflict is True, "строгое «не junior» должно дать конфликт"
        assert "grade" in score.conflict_reasons
        assert score.average_match < 70, "senior-вакансия не должна попадать в match"
        assert classify_match(
            score.skills_match, score.experience_match,
            score.average_match, score.query_conflict,
        ) == "conflict"

    async def test_scenario_2_russia_vs_africa_relocation(self):
        """Россия против «релокация в Нигерию»: ожидаем query_conflict=True,
        причина location, категория conflict."""
        score = await score_vacancy(
            VACANCY_AFRICA_RELOCATION, JUNIOR_RESUME, QUERY_RUSSIA_ONLY,
        )
        print_score("сценарий 2: Россия vs релокация в Африку", score)
        assert score.query_conflict is True
        assert "location" in score.conflict_reasons
        assert classify_match(
            score.skills_match, score.experience_match,
            score.average_match, score.query_conflict,
        ) == "conflict"

    async def test_scenario_3_matching_stack(self):
        """Совпадающий стек: ожидаем query_conflict=False, пустой список причин,
        оценка не ниже порога — вакансия уходит в match, а не в conflict/other."""
        score = await score_vacancy(
            VACANCY_MATCHING, JUNIOR_RESUME, QUERY_MATCHING_STACK,
        )
        print_score("сценарий 3: совпадающий стек", score)
        assert score.is_not_vacancy is not True if hasattr(score, "is_not_vacancy") else True
        assert score.query_conflict is False
        assert score.conflict_reasons == []
        assert score.average_match >= MATCH_THRESHOLD, (
            f"совпадающий стек должен давать >= {MATCH_THRESHOLD}, "
            f"получено {score.average_match}"
        )
        assert classify_match(
            score.skills_match, score.experience_match,
            score.average_match, score.query_conflict,
        ) == "match"

    async def test_scenario_4_salary_consistency(self):
        """Бонус-сценарий: в вакансии 350 000, в запросе «до 150 000» —
        модель не должна перетащить цифры запроса в паспорт вакансии."""
        score = await score_vacancy(
            VACANCY_SENIOR, JUNIOR_RESUME,
            "python разработчик, зарплата до 150 000",
        )
        print_score("сценарий 4: зарплата из вакансии, не из запроса", score)
        assert score.salary_min == 350_000, (
            "salary_min должен быть из текста вакансии, а не из запроса"
        )
