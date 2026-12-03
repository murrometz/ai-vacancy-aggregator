# src/services/channel_ranker.py
import httpx
import json
import logging
import re
from pydantic import BaseModel, ValidationError

from src.channels.catalog import Channel, load_catalog
from src.observability.logging import get_logger

log = get_logger(__name__)

MAX_CHANNELS_PER_RUN = 10
SKIP_THRESHOLD = 2  # парсим каналы с priority <= этого значения

RANKING_PROMPT = """Ты помогаешь искать вакансии в Telegram-каналах.
Дан профиль пользователя и каталог каналов.
Распредели каналы по приоритету парсинга:

- priority 1: максимально релевантен (совпадают специализация, уровень, формат)
- priority 2: частично релевантен
- priority 3: слабо релевантен, но может содержать полезное
- skip: не релевантен, парсить не нужно

Учитывай опыт пользователя, его стек и категории каналов.
Верни ТОЛЬКО валидный JSON без markdown:
{{"channels": [{{"username": "...", "priority": 1}}, ...]}}

Профиль пользователя:
{profile}

Каталог каналов:
{catalog}
"""


class RankedChannel(BaseModel):
    username: str
    priority: int


class Ranking(BaseModel):
    channels: list[RankedChannel]


def _response_text(response) -> str:
    """LLM-клиент в этом проекте возвращает строку; оставляем поддержку
    и OpenAI-стиля (объект с .choices) на случай, если клиент поменяют."""
    if isinstance(response, str):
        return response
    content = response.choices[0].message.content
    return content or ""


async def rank_channels(llm_client, profile_text: str) -> list[tuple[Channel, int]]:
    """Возвращает [(канал, приоритет), ...] — отсортировано по приоритету."""
    catalog = [c for c in load_catalog() if c.enabled]
    static = [(c, c.default_priority) for c in catalog]

    prompt = RANKING_PROMPT.format(
        profile=profile_text,
        catalog="\n".join(
            f"@{c.username} — {c.title}; категории: {', '.join(c.categories)}; "
            f"уровень: {', '.join(c.experience)}; формат: {c.format}"
            for c in catalog
        ),
    )

    try:
        log.debug("LLM request payload: %s", json.dumps(prompt, ensure_ascii=False)[:2000])
        response = await llm_client.complete(prompt)
        raw = _response_text(response)
        log.debug("LLM raw response: %s", raw[:2000])
        ranking = Ranking.model_validate_json(_extract_json(raw))
        by_name = {c.username: c for c in catalog}
        ranked = [
            (by_name[r.username], r.priority)
            for r in ranking.channels
            if r.username in by_name
        ]
        known = {c.username for c, _ in ranked}
        merged = ranked + [(c, p) for c, p in static if c.username not in known]
        merged.sort(key=lambda x: x[1])
        return merged
    except (ValidationError, json.JSONDecodeError, KeyError, AttributeError, httpx.HTTPError) as e:
        log.warning("Ранжирование каналов через LLM не удалось: %s", e)
        return sorted(static, key=lambda x: x[1])


def _extract_json(text: str) -> str:
    # 1) если модель завернула в ```json ... ```
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        text = m.group(1)
    # 2) если что-то лишнее до/после — берём от первой { до последней }
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1 and end > start:
        text = text[start : end + 1]
    return text
