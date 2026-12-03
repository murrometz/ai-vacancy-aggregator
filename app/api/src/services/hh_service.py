import hashlib

import httpx

HH_API = "https://api.hh.ru/vacancies"


def content_hash(title: str, company: str | None, url: str) -> str:
    key = f"{title.strip().lower()}|{(company or '').strip().lower()}|{url.strip()}"
    return hashlib.sha256(key.encode()).hexdigest()[:40]


async def search_hh(query: str, salary_min: int | None = None, per_page: int = 20) -> list[dict]:
    params: dict = {"text": query, "per_page": per_page, "search_field": "name"}
    if salary_min:
        params["salary"] = salary_min
    async with httpx.AsyncClient(timeout=30, headers={"User-Agent": "vacancy-parser/0.1"}) as client:
        resp = await client.get(HH_API, params=params)
        resp.raise_for_status()
        data = resp.json()
    results = []
    for item in data.get("items", []):
        salary = item.get("salary")
        snippet = item.get("snippet") or {}
        results.append({
            "source": "hh",
            "source_id": str(item.get("id")),
            "title": item.get("name") or "Без названия",
            "company_name": (item.get("employer") or {}).get("name"),
            "company_url": (item.get("employer") or {}).get("alternate_url"),
            "vacancy_url": item.get("alternate_url") or "",
            "raw_text": f"{item.get('name')}\n{snippet.get('requirement') or ''}\n{snippet.get('responsibility') or ''}".strip(),
            "salary_min": salary.get("from") if salary else None,
            "salary_max": salary.get("to") if salary else None,
            "salary_currency": salary.get("currency") if salary else None,
            "location": (item.get("area") or {}).get("name"),
            "date_posted": item.get("published_at"),
        })
    return results
