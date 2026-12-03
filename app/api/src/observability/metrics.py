# src/observability/metrics.py
# Метрики на prometheus_client + дублирующие счётчики текущего цикла.
#
# Метрики иммутабельны к фазе 2: тот же модуль в фазе 2 просто скрейпится
# Prometheus'ом через /metrics — ничего переписывать не нужно.
#
# Счётчики цикла (CYCLE) — по принципу ТЗ «дублирующие инкременты»: снимать
# значения через prometheus_client .collect() за цикл хрупко (счётчики
# кумулятивные с момента старта процесса), поэтому сводка за цикл собирается
# из простых Python-счётчиков, инкрементируемых в тех же точках, что и метрики.
from enum import StrEnum
from prometheus_client import Counter, Histogram

LLM_CALLS = Counter("llm_calls_total", "LLM вызовы", ["kind", "outcome"])
# kind: batch | single | truncated
# outcome: ok | fallback | error

CYCLES = Counter("scoring_cycles_total", "Запуски цикла скоринга воркером")

LLM_LATENCY = Histogram(
    "llm_call_seconds", "Длительность вызова LLM", ["kind"],
    buckets=(1, 2, 5, 10, 20, 60, 120),
)

BATCH_FALLBACK = Counter(
    "batch_fallback_vacancies_total", "Вакансий ушло в одиночный фолбэк",
)

SCORES = Counter("scores_total", "Скоринги пар", ["status"])
# status: done | rejected | quota | error

QUOTA_SPENT = Counter("quota_spent_total", "Списания квоты", ["kind"])
# kind: batch | single

LLM_TOKENS = Counter(
    "llm_tokens_total", "Токены LLM (prompt + completion)", ["direction"],
)  # direction: prompt | completion

class MatchAction(StrEnum):
    """Тип события над парой «запрос × вакансия»."""
    CREATED = "created"   # INSERT пары (attach_match, после commit)
    UPDATED = "updated"   # UPDATE пары (_apply_score, после commit)

MATCHES = Counter(
    "scoring_matches_total", "Совпадения по итогам скоринга", ["action"],
)  # action: created | updated


class CycleCounters:
    """Счётчики за один цикл воркера (или прогона collect). Обнуляются в
    начале цикла и читаются в конце — сводка cycle_summary в логах."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.queries = 0
        self.batches = 0
        self.batch_fallback = 0
        self.llm_errors = 0
        self.truncated_calls = 0
        self.quota_spent = 0
        self.scores: dict[str, int] = {}
        self.tokens = 0
        self.matches: dict[str, int] = {}

    def snapshot(self) -> dict:
        return {
            "batches_called": self.batches,
            "batch_fallback_vacancies": self.batch_fallback,
            "llm_errors": self.llm_errors,
            "truncated_calls": self.truncated_calls,
            "quota_spent": self.quota_spent,
            "scores": dict(self.scores),
            "tokens": self.tokens,
            "matches": dict(self.matches),
        }


CYCLE = CycleCounters()


# --- точки записи: метрика + счётчик цикла в одном вызове -------------------

def cycle_set_queries(count: int) -> None:
    CYCLE.queries = count


def record_llm_call(kind: str, outcome: str, latency_s: float | None = None) -> None:
    LLM_CALLS.labels(kind=kind, outcome=outcome).inc()
    if kind == "batch":
        CYCLE.batches += 1
    if kind == "truncated":
        CYCLE.truncated_calls += 1
    if outcome == "error":
        CYCLE.llm_errors += 1
    if latency_s is not None:
        LLM_LATENCY.labels(kind=kind).observe(latency_s)


def record_cycle() -> None:
    """Инкремент в начале каждого цикла воркера. Для Prometheus-счётчика
    кумулятивность — норма: rate() в дашбордах сам считает за окно."""
    CYCLES.inc()


def record_fallback(count: int) -> None:
    BATCH_FALLBACK.inc(count)
    CYCLE.batch_fallback += count


def record_score(status: str) -> None:
    SCORES.labels(status=status).inc()
    CYCLE.scores[status] = CYCLE.scores.get(status, 0) + 1


def record_quota(kind: str, units: int = 1) -> None:
    QUOTA_SPENT.labels(kind=kind).inc(units)
    CYCLE.quota_spent += units


def cycle_summary(queries_count: int | None = None) -> dict:
    """Payload для лога cycle_summary — замена «регэкспа из логов»."""
    data = CYCLE.snapshot()
    if queries_count is not None:
        data["cycles_queries"] = queries_count
    return data


def cycle_reset() -> None:
    CYCLE.reset()


def record_tokens(prompt: int, completion: int) -> None:
    """Вызывается после каждого ответа LLM с usage из ответа.
    Если API не вернул usage — просто не вызывается, ошибка не нужна."""
    if prompt:
        LLM_TOKENS.labels(direction="prompt").inc(prompt)
    if completion:
        LLM_TOKENS.labels(direction="completion").inc(completion)
    CYCLE.tokens += prompt + completion


def record_match(action: MatchAction, count: int = 1) -> None:
    MATCHES.labels(action=action.value).inc(count)
    CYCLE.matches[action.value] = CYCLE.matches.get(action.value, 0) + count