# src/services/llm_service.py
# Клиент GigaChat: токен, вызовы, батч- и одиночный скоринг вакансий.
#
# Наблюдаемость (этап 1 ТЗ):
#  - все логи — структурные события structlog (snake_case, первое поле — суть),
#    текстов вакансий/резюме здесь нет: только длины и статусы;
#  - усечённый режим (truncate=True) инкрементирует
#    llm_calls_total{kind="truncated"} + llm_call_seconds{kind="truncated"}
#    и пишет событие llm_truncated_called (vacancy_len, resume_len, outcome);
#  - отклонение response_format (HTTP 400 в _chat_json) — структурный лог
#    response_format_rejected (в event_log не пишется: по решению ТЗ лог обязателен,
#    событие — на усмотрение);
#  - одиночный путь (truncate=False) здесь НЕ инкрементируется: метрики
#    llm_calls_total{kind="single"} и латентность пишет _score_with_retry в
#    vacancy_scoring.py — иначе был бы двойной учёт. Батч-вызовы инкрементируются
#    в _score_chunk по той же причине.
import httpx
import json
import re
import ssl
import uuid
import time
import certifi

from dataclasses import dataclass, field

from src.config import settings
from src.models import SearchQuery
from src.observability import metrics
from src.observability.events import log_event
from src.observability.logging import get_logger

log = get_logger(__name__)

# --- Параметры батч-скоринга ---
BATCH_SIZE = 4            # вакансий за один вызов LLM. На GigaChat-2 (контекст
                          # 8192 токенов: промпт + ответ) батч из 10 не влезал даже
                          # с обрезкой — упирался в контекст и возвращал пустой
                          # content при HTTP 200. 4 × 2000 симв. вакансий + 8000
                          # резюме + скелет промпта ≈ 20k символов ≈ 6-7k токенов.
                          # Если перейдёте на GigaChat-2-Max (128k) — верните 10.

# Обрезка на входе в промпт, ДО первого вызова, а не в фолбэке: 37k-символьное
# резюме выталкивало промпт за контекст GigaChat-2, и модель отвечала пустым
# content при HTTP 200. Скор по усечённым текстам подтверждён логами
# (llm_truncated_start -> успех). Резюме в БД не трогаем — режется только
# на входе в промпт.
VACANCY_CHARS = 2000      # вакансия в промпте (в БД храним до 4000)
RESUME_CHARS = 8000       # резюме в промпте

# max_tokens — страховка, а не ограничитель. Ставим заведомо больше, чем
# вмещает нормальный ответ: модель с temperature=0 и жёстким JSON-форматом
# останавливается сама на закрытии скобки. Потолок нужен только на случай,
# если модель ушла в цикл и генерирует без остановки — тогда вызов оборвётся
# потолком, ответ не распарсится и сработает fallback, вместо бесконечной
# оплаты мусорных токенов.
SINGLE_MAX_TOKENS = 4000   # нормальный одиночный ответ ~700–900 токенов
BATCH_MAX_TOKENS = 8000    # нормальный батч из 4 ~1200–1600 токенов

# Алиасы для совместимости: константы могли импортировать другие модули
# (collect.py и т.п.). Теперь «усечённый уровень» отдельными лимитами не живёт —
# обрезка едина для всех путей.
BATCH_VACANCY_CHARS = VACANCY_CHARS
SINGLE_VACANCY_CHARS = VACANCY_CHARS
FALLBACK_VACANCY_CHARS = VACANCY_CHARS
FALLBACK_RESUME_CHARS = RESUME_CHARS

_PROMPT_HEAD = """Ты — фильтр и скоринг вакансий. Работай строго по шагам.

ШАГ 1. Классификация — это вообще вакансия? Текст может быть на любом языке.
is_vacancy = true — ТОЛЬКО если в тексте есть предложение работы или заказа:
  конкретная роль, компания/заказчик, требования к кандидату, призыв откликнуться
  («ищем», «требуется», «открыта позиция», «нужен разработчик», «пиши в тг», "we are hiring").
is_vacancy = false — всё остальное, ДАЖЕ если текст про IT и даже если там упоминаются
  навыки кандидата: статьи, новости рынка, разборы зарплат, советы по резюме и карьере,
  курсы, опросы, мемы, обсуждения. Упоминание Python/PHP/Team Lead в статье —
  НЕ повод считать её вакансией.
Если сомневаешься — ставь is_vacancy = false.

ШАГ 2. Если is_vacancy = false — верни ТОЛЬКО {{"is_vacancy": false}}, без остальных полей.

ШАГ 3. Если is_vacancy = true — оцени вакансию относительно запроса и профиля кандидата.

ЗАПРОС ПОЛЬЗОВАТЕЛЯ (это ГЛАВНЫЙ критерий оценки, его явные требования — обязательны):
{query_text}

Профиль кандидата (резюме):
{resume_text}
"""

# Общие правила оценки — одна копия для одиночного и батч-промпта.
# Константа не проходит через .format, поэтому фигурные скобки в ней не экранируются.
_PROMPT_RULES = """

Правила оценки:
- skills_match (0..100): насколько навыки и стек вакансии совпадают с навыками кандидата
  И с технологиями, запрошенными в запросе.
- experience_match (0..100): насколько требуемый опыт/грейд вакансии совпадает с опытом
  кандидата И с уровнем, запрошенным в запросе.
- average_match (0..100): целостная средневзвешенная оценка, которую ВЫЧИСЛЯЕШЬ ТЫ.
  Учитывай skills_match, experience_match, текст запроса и резюме в совокупности.
  Требования запроса (локация, грейд, стек, формат работы, релокация и любые другие)
  оценивай ОТНОСИТЕЛЬНО того, насколько центрально каждое из них для смысла запроса.
  Главное правило: человек ищет РАБОТУ, и его цель — получить максимум подходящих
  предложений, а не отбраковать всё подряд. Отклонение должно влиять на оценку ровно
  настолько, насколько оно реально мешает кандидату: мелкое отклонение при сильном
  совпадении по остальному почти не должно влиять, грубое нарушение главного
  требования запроса — снижать сильно.
  • Чем категоричнее сформулировано требование («только», «исключительно», «не
    рассматривать», «обязательно»), тем существеннее влияние его нарушения.
  • Чем мягче формулировка («в идеале», «предпочтительно», «или похожее», просто
    перечисление), тем мягче влияние: такие требования — приоритет ранжирования,
    а не отсечение. Вакансия с мягким отклонением может набрать высокий score,
    если по остальному совпадение сильное.
  Веса между факторами (насколько локация важнее стека и наоборот), размеры снижений
  и итоговое average_match решай сам по тексту запроса: что в нём звучит как главное —
  то и доминирует.
- query_conflict (bool): true — если вакансия в целом совпадает с кандидатом по навыкам,
  но отклоняется от явного требования запроса, сформулированного СТРОГО. Если требование
  мягкое, а совпадение хорошее — ставь query_conflict = false и обычный average_match:
  пользователь сам решит по карточке, интересно ли ему.
- conflict_reasons (массив строк, ТОЛЬКО из этого набора): перечисли, какому явному
  требованию запроса вакансия противоречит или чего в ней не хватает:
    "grade" — грейд не соответствует запрошенному
    "stack" — нет ключевых технологий из запроса
    "location" — не совпадает локация / не предусмотрена релокация, которую хочет кандидат
    "salary" — зарплата в вакансии явно ниже желаемой (если она указана в вакансии)
    "work_format" — формат работы не тот, что запрошен
    "other" - другая причина
  Не включай причину, если вакансия ей не противоречит.
  Если противоречий нет — верни пустой массив [].
- Если пересечение хоть какое-то — ставь реальную оценку, даже низкую (10-40).
- Если текст вакансии слишком скудный, чтобы судить уверенно, поставь low_confidence=true
  и не занижай оценки из-за скудости текста.
- Вытащи компанию и контакты, если они есть в тексте.
- match_summary всегда пиши на русском, независимо от языка вакансии. Кратко укажи,
  какие факторы запроса учёл и с каким весом.

Правила по зарплате — самые важные:
- salary_min / salary_max — ТОЛЬКО цифры зарплаты, явно написанные в ТЕКСТЕ ВАКАНСИИ.
- Цифры зарплаты из запроса и резюме кандидата — это НЕ зарплата вакансии.
  Переносить их в salary_min/salary_max ЗАПРЕЩЕНО.
- Если в тексте вакансии нет цифр зарплаты — salary_min и salary_max = null.

Ответ — строго JSON в соответствии со схемой структурированного вывода
(response_format). Формат ответа дополнять текстом, markdown или пояснениями нельзя.
"""

_SCORE_PROMPT_BODY = (
        _PROMPT_HEAD
        + "\nТекст вакансии/поста:\n{vacancy_text}\n"
        + _PROMPT_RULES
)

_BATCH_PROMPT_BODY = (
        _PROMPT_HEAD
        + """
Тексты вакансий/постов. Каждая пронумерована — по этому номеру отвечай в "id".
Нужно оценить КАЖДУЮ вакансию, ни одну не пропускать и не выдумывать id,
которых не было в списке:

{vacancies_block}
"""
        + _PROMPT_RULES
)

# коды причин противоречия запросу — всё, что вернёт LLM вне набора, отбрасываем
ALLOWED_CONFLICT_REASONS = {"grade", "stack", "location", "salary", "work_format", "other"}

# --- response_format: схемы структурированного вывода GigaChat ---
# Формат GigaChat: {"type": "json_schema", "schema": {...}} — схема в поле
# "schema", не в "json_schema", как у OpenAI. strict НЕ включаем: поддержка
# nullable-типов ("type": ["integer", "null"]) в strict-режиме не подтверждена
# документацией, а включать strict — значит заставлять модель заполнять
# обязательные поля даже там, где в вакансии нет зарплаты → риск галлюцинаций.
# Без strict: required — мягкое руководство, отсутствие поля ловится
# нормализацией (_score_from_data), зарплатные и контактные поля вообще вне
# required — модели незачем их выдумывать.
_SCORE_PROPERTIES = {
    "is_vacancy": {"type": "boolean"},
    "skills_match": {"type": "integer"},
    "experience_match": {"type": "integer"},
    "average_match": {"type": "integer"},
    "query_conflict": {"type": "boolean"},
    "conflict_reasons": {
        "type": "array",
        "items": {"type": "string", "enum": sorted(ALLOWED_CONFLICT_REASONS)},
    },
    "match_summary": {"type": "string"},
    "low_confidence": {"type": "boolean"},
    "company_name": {"type": ["string", "null"]},
    "company_url": {"type": ["string", "null"]},
    "telegram": {"type": ["string", "null"]},
    "email": {"type": ["string", "null"]},
    "other_contacts": {"type": ["string", "null"]},
    "work_format": {"type": ["string", "null"], "enum": ["remote", "office", "hybrid", None]},
    "salary_min": {"type": ["integer", "null"]},
    "salary_max": {"type": ["integer", "null"]},
    "salary_currency": {"type": ["string", "null"]},
}
_SCORE_REQUIRED = [
    "is_vacancy", "skills_match", "experience_match", "average_match",
    "query_conflict", "conflict_reasons", "match_summary", "low_confidence",
]

_SINGLE_RESPONSE_FORMAT = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": _SCORE_PROPERTIES,
        "required": _SCORE_REQUIRED,
        "additionalProperties": True,
    },
}

_BATCH_RESPONSE_FORMAT = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                # потолок на декодере: больше BATCH_SIZE объектов модель
                # физически не выдаст — ещё один щит от галлюцинированных id
                "maxItems": BATCH_SIZE,
                "items": {
                    "type": "object",
                    "properties": {"id": {"type": "integer"}, **_SCORE_PROPERTIES},
                    "required": ["id", *_SCORE_REQUIRED],
                    "additionalProperties": True,
                },
            },
        },
        "required": ["items"],
        "additionalProperties": True,
    },
}

# Schema-текст для ретрая БЕЗ response_format: если модель или эндпоинт
# отклонили схему (400), формат ответа модели всё равно нужно задать —
# поэтому в этом ретрае описание формата прицепляется к промпту текстом.
_SINGLE_SCHEMA_TEXT = """

Ответ — строго JSON без markdown:
{
  "is_vacancy": bool,
  "skills_match": int, "experience_match": int, "average_match": int,
  "query_conflict": bool, "conflict_reasons": [str],
  "match_summary": str,
  "low_confidence": bool,
  "company_name": str|null, "company_url": str|null,
  "telegram": str|null, "email": str|null, "other_contacts": str|null,
  "work_format": "remote"|"office"|"hybrid"|null,
  "salary_min": int|null, "salary_max": int|null, "salary_currency": str|null
}
"""

_BATCH_SCHEMA_TEXT = """

Ответ — строго JSON без markdown: объект {"items": [...]} — массив из ровно одного
объекта на каждую вакансию, обязательно с полем "id" (номер вакансии из блока выше).
Формат элемента массива:
{
  "id": int,
  "is_vacancy": bool,
  "skills_match": int, "experience_match": int, "average_match": int,
  "query_conflict": bool, "conflict_reasons": [str],
  "match_summary": str,
  "low_confidence": bool,
  "company_name": str|null, "company_url": str|null,
  "telegram": str|null, "email": str|null, "other_contacts": str|null,
  "work_format": "remote"|"office"|"hybrid"|null,
  "salary_min": int|null, "salary_max": int|null, "salary_currency": str|null
}
"""


def _ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context(cafile=certifi.where())
    ctx.load_verify_locations("/app/certs/russian_trusted_root_ca_pem.crt")
    ctx.load_verify_locations("/app/certs/russian_trusted_sub_ca_pem.crt")
    return ctx


# --- Access-токен GigaChat: живёт ~30 минут, кешируем до истечения ---
_access_token: str | None = None
_token_exp: float = 0.0


def _api_base() -> str:
    return settings.llm_base_url.rstrip("/")


def _oauth_url() -> str:
    return "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"


async def get_access_token() -> str:
    global _access_token, _token_exp
    if _access_token and time.time() < _token_exp - 60:
        return _access_token
    async with httpx.AsyncClient(verify=_ssl_context(), timeout=30) as client:
        resp = await client.post(
            _oauth_url(),
            headers={
                # settings.llm_api_key — это «ключ авторизации» из проекта
                "Authorization": f"Basic {settings.llm_api_key}",
                "RqUID": str(uuid.uuid4()),
            },
            data={"scope": "GIGACHAT_API_PERS"},
        )
        if resp.status_code >= 400:
            log.error("llm_oauth_failed", status_code=resp.status_code,
                      url=_oauth_url(), response=resp.text[:1000])
        resp.raise_for_status()
        data = resp.json()
    _access_token = data["access_token"]
    exp = data.get("expires_at")
    if isinstance(exp, (int, float)):
        _token_exp = exp / 1000 if exp > 1e12 else float(exp)
    else:
        _token_exp = time.time() + 1800
    return _access_token


@dataclass
class ScoreResult:
    skills_match: int
    experience_match: int
    average_match: int
    match_summary: str
    low_confidence: bool
    query_conflict: bool = False
    conflict_reasons: list[str] = field(default_factory=list)
    company_name: str | None = None
    company_url: str | None = None
    telegram: str | None = None
    email: str | None = None
    other_contacts: str | None = None
    work_format: str | None = None
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str | None = None


def extract_contacts(text: str) -> dict[str, str | None]:
    tg = re.search(r"(?:@([A-Za-z0-9_]{4,32})|t\.me/([A-Za-z0-9_]{3,64}))", text)
    email = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    return {
        "telegram": ("@" + (tg.group(1) or tg.group(2))) if tg else None,
        "email": email.group(0) if email else None,
    }


def _parse_json(raw: str) -> dict:
    # LLM иногда оборачивает JSON в ```json ... ```
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise ValueError("LLM response contains no JSON object")
    return json.loads(match.group(0))


def _parse_json_array(raw: str) -> list:
    """Парсинг батч-ответа. Порядок попыток:
    1) объект с массивом под ключом "items" — то, что навязывает response_format;
    2) голый массив — если модель проигнорировала обёртку;
    3) объект с любым массивом внутри — модель «уточнила» ответ другим ключом.
    В остальных случаях — ValueError → fallback наверху."""
    obj_match = re.search(r"\{.*\}", raw, re.DOTALL)
    if obj_match:
        try:
            obj = json.loads(obj_match.group(0))
        except (ValueError, json.JSONDecodeError):
            obj = None
        if isinstance(obj, dict) and isinstance(obj.get("items"), list):
            return obj["items"]
    match = re.search(r"\[.*\]", raw, re.DOTALL)
    if match:
        parsed = json.loads(match.group(0))
        if isinstance(parsed, list):
            return parsed
        raise ValueError("LLM batch response is not a JSON array")
    if isinstance(obj, dict):
        for value in obj.values():
            if isinstance(value, list):
                return value
    raise ValueError("LLM batch response contains no JSON array")


def _int_or_none(value) -> int | None:
    if value in (None, "", "null"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _clip_score(value, default: int = 0) -> int:
    """Скор только 0..100: модель иногда выдаёт 0-1, '85%' или лишние символы."""
    if isinstance(value, str):
        match = re.search(r"-?\d+", value)
        if not match:
            return default
        value = match.group(0)
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(0, min(100, n))


async def _chat(payload: dict) -> dict:
    token = await get_access_token()
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(timeout=120, verify=_ssl_context()) as client:
        resp = await client.post(f"{_api_base()}/chat/completions", json=payload, headers=headers)
        if resp.status_code >= 400:
            log.error("llm_http_error", status_code=resp.status_code,
                      url=f"{_api_base()}/chat/completions", response=resp.text[:1000])
        resp.raise_for_status()
        data = resp.json()
        # usage учитываем на уровне транспортного слоя: один вызов — один
        # учёт, ни один путь (single/batch/truncated/ретрай) не остаётся
        # без счёта и не считается дважды
        usage = data.get("usage") or {}
        if usage:
            metrics.record_tokens(int(usage.get("prompt_tokens") or 0),
                                  int(usage.get("completion_tokens") or 0))
        # диагностика пустых ответов: finish_reason=stop и пустой content —
        # упор в контекст или срабатывание фильтра; usage покажет, какой из них
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            content = None
        if not content:
            log.warning("llm_empty_content",
                        finish_reason=(data.get("choices") or [{}])[0].get("finish_reason"),
                        usage=usage or None)
        return data


async def _chat_json(payload: dict, response_format: dict | None,
                     fallback_schema_text: str | None = None) -> dict:
    """Вызов со схемой структурированного вывода. Если схема не принята
    (400 — старая модель или неверный формат поля), ретраем тот же вызов
    БЕЗ response_format, но с описанием формата текстом в конце промпта:
    без response_format модель осталась бы без указания формата ответа.
    ВАЖНО: рассчитано на v1-эндпоинт (/chat/completions). Если settings.llm_base_url
    укажет на /v2 — response_format нужно переносить в model_options."""
    if response_format is None:
        return await _chat(payload)
    try:
        return await _chat({**payload, "response_format": response_format})
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code == 400:
            # по ТЗ: лог обязателен, событие в event_log — на усмотрение
            log.warning("response_format_rejected", status_code=400,
                        response=exc.response.text[:300])
            if fallback_schema_text:
                messages = [{**m, "content": m["content"] + fallback_schema_text}
                            if m["role"] == "user" else m
                            for m in payload["messages"]]
                return await _chat({**payload, "messages": messages})
            return await _chat(payload)
        raise


NOT_VACANCY = ScoreResult(
    skills_match=0, experience_match=0, average_match=0,
    match_summary="Не вакансия: статья/новость/реклама",
    low_confidence=False,
)


def _score_from_data(data: dict, vacancy_text: str) -> ScoreResult:
    """Нормализация ответа LLM — ЕДИНАЯ для одиночного и батч-вызовов.
    Раньше эта логика жила внутри score_vacancy; при батче дублировать нельзя."""
    # страховка от галлюцинаций: не вакансия — нули, отсеется порогом min_score
    if not bool(data.get("is_vacancy", False)):
        return NOT_VACANCY

    # нормализация причин: оставляем только известные коды (enum в схеме —
    # первая линия обороны, фильтр здесь — вторая)
    conflict_reasons = [r for r in (data.get("conflict_reasons") or [])
                        if isinstance(r, str) and r in ALLOWED_CONFLICT_REASONS]
    query_conflict = bool(data.get("query_conflict", False))
    # консистентность: флаг есть, а причин нет — фиксируем как «прочее»
    if query_conflict and not conflict_reasons:
        conflict_reasons = ["other"]

    contacts = extract_contacts(vacancy_text)
    return ScoreResult(
        skills_match=_clip_score(data.get("skills_match", 0)),
        experience_match=_clip_score(data.get("experience_match", 0)),
        average_match=_clip_score(data.get("average_match", 0)),
        match_summary=str(data.get("match_summary", ""))[:500],
        low_confidence=bool(data.get("low_confidence", False)),
        query_conflict=query_conflict,
        conflict_reasons=conflict_reasons,
        company_name=data.get("company_name") or contacts.get("telegram"),
        company_url=data.get("company_url"),
        telegram=data.get("telegram") or contacts.get("telegram"),
        email=data.get("email") or contacts.get("email"),
        other_contacts=data.get("other_contacts"),
        work_format=data.get("work_format"),
        salary_min=_int_or_none(data.get("salary_min")),
        salary_max=_int_or_none(data.get("salary_max")),
        salary_currency=data.get("salary_currency"),
    )


async def score_vacancy(vacancy_text: str, resume_text: str, query_text: str,
                        truncate: bool = False) -> ScoreResult:
    """Одиночный скоринг. Оба текста усекаются до промпт-лимитов ДО первой
    попытки — усечение больше не фолбэк-уровень: падать по длине стало нечему.
    Параметр truncate оставлен для совместимости вызовов: при True пишутся
    метрики kind="truncated" и событие llm_truncated_called (тексты при этом
    те же, что и в обычном пути)."""
    used_resume = resume_text[:RESUME_CHARS]
    used_vacancy = vacancy_text[:VACANCY_CHARS]
    if truncate:
        # длины, не тексты (анти-цель ТЗ: не логировать ПДн)
        log.info("llm_truncated_start",
                 vacancy_len=len(vacancy_text), used_vacancy_len=len(used_vacancy),
                 resume_len=len(resume_text), used_resume_len=len(used_resume))

    prompt = _SCORE_PROMPT_BODY.format(resume_text=used_resume,
                                       query_text=query_text[:1000],
                                       vacancy_text=used_vacancy)
    payload = {
        "model": settings.llm_model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": SINGLE_MAX_TOKENS,
    }

    if not truncate:
        raw = (await _chat_json(payload, _SINGLE_RESPONSE_FORMAT,
                                fallback_schema_text=_SINGLE_SCHEMA_TEXT)
               )["choices"][0]["message"]["content"]
        return _score_from_data(_parse_json(raw), used_vacancy)

    # усечённый режим: только здесь метрики kind="truncated" и событие
    # llm_truncated_called — по исходу вызова (ok/error), без двойного учёта
    t0 = time.perf_counter()
    try:
        raw = (await _chat_json(payload, _SINGLE_RESPONSE_FORMAT,
                                fallback_schema_text=_SINGLE_SCHEMA_TEXT)
               )["choices"][0]["message"]["content"]
        score = _score_from_data(_parse_json(raw), used_vacancy)
    except Exception:
        metrics.record_llm_call("truncated", "error", time.perf_counter() - t0)
        await log_event("llm_truncated_called",
                        vacancy_len=len(vacancy_text), resume_len=len(resume_text),
                        outcome="error")
        raise
    metrics.record_llm_call("truncated", "ok", time.perf_counter() - t0)
    await log_event("llm_truncated_called",
                    vacancy_len=len(vacancy_text), resume_len=len(resume_text),
                    outcome="ok")
    return score


async def score_vacancies_batch(vacancy_texts: list[str], resume_text: str, query_text: str) -> dict[int, ScoreResult]:
    """Скорит пачку вакансий одним вызовом LLM.

    Возвращает результаты ТОЛЬКО по вакансиям, чей ответ распарсился и чей id
    есть в пачке (dict: индекс в vacancy_texts -> ScoreResult). Про вакансии,
    которых модель не коснулась или по которым вернула мусор, вызывающий код
    решает сам: у нас это fallback на одиночные вызовы в vacancy_scoring.
    """
    if not vacancy_texts:
        return {}

    # нумеруем блоки с 1 и требуем этот же id в ответе: галлюцинированный id
    # отбрасывается валидацией, а не парсится «по остаточному принципу»
    blocks = []
    for i, text in enumerate(vacancy_texts, start=1):
        blocks.append(f"### Вакансия {i}\n{text[:BATCH_VACANCY_CHARS]}")
    vacancies_block = "\n\n".join(blocks)

    prompt = _BATCH_PROMPT_BODY.format(resume_text=resume_text[:RESUME_CHARS],
                                       query_text=query_text[:1000],
                                       vacancies_block=vacancies_block)
    payload = {
        "model": settings.llm_model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0,
        "max_tokens": BATCH_MAX_TOKENS,
    }
    raw = (await _chat_json(payload, _BATCH_RESPONSE_FORMAT,
                            fallback_schema_text=_BATCH_SCHEMA_TEXT)
           )["choices"][0]["message"]["content"]

    items = _parse_json_array(raw)  # мусор/обрезка → ValueError → fallback наверху
    results: dict[int, ScoreResult] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        idx = _int_or_none(item.get("id"))
        # только валидные id этой пачки: лишние/выдуманные — выкидываем
        if idx is None or not (1 <= idx <= len(vacancy_texts)):
            continue
        if idx in results:  # модель ответила дважды про один id — берём первый
            continue
        results[idx] = _score_from_data(item, vacancy_texts[idx - 1])
    return results


async def build_profile_text(sq: SearchQuery, resume_text: str) -> str:
    return (
        f"Запрос: {sq.query_text}\n"
        f"Формат работы: {sq.work_format or 'любой'}\n"
        f"Зарплата: от {sq.salary_min or 'не указана'} до {sq.salary_max or 'не ограничена'}\n"
        f"Резюме: {resume_text[:3000]}"
    )


class LLMClient:
    async def complete(
            self,
            prompt: str,
            system: str | None = None,
            temperature: float = 0.2,
            json_mode: bool = False,
            response_format: dict | None = None,
    ) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        payload = {
            "model": settings.llm_model,
            "messages": messages,
            "temperature": temperature,
        }
        # json_mode у GigaChat не существует как отдельного режима — это всегда
        # json_schema. Общий объект без required ≈ «просто верни JSON».
        # Для channel_ranker конкретной схемы у нас нет; если появится —
        # передавайте её вторым аргументом response_format.
        rf = response_format
        if rf is None and json_mode:
            rf = {
                "type": "json_schema",
                "schema": {"type": "object", "properties": {}, "additionalProperties": True},
            }
        return (await _chat_json(payload, rf))["choices"][0]["message"]["content"]


llm_client = LLMClient()
