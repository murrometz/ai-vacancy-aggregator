import yaml
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Channel:
    username: str
    title: str
    categories: list[str]
    experience: list[str]
    format: str
    default_priority: int = 3
    enabled: bool = True


@lru_cache
def load_catalog() -> list[Channel]:
    path = Path(__file__).parent / "channels.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))["channels"]
    return [
        Channel(
            username=c["username"],
            title=c["title"],
            categories=c.get("categories", []),
            experience=c.get("experience", ["any"]),
            format=c.get("format", "vacancies"),
            default_priority=c.get("default_priority", 3),
            enabled=c.get("enabled", True),
        )
        for c in raw
    ]
