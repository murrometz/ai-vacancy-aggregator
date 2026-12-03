# src/services/rate_limit.py
# Простой sliding-window лимитер неудачных попыток логина.
#
# Принцип: считаем только НЕУДАЧНЫЕ попытки. Успешный вход не считается и
# не блокируется — обычный пользователь, который иногда промахивается
# паролем, упрётся в лимит только после 5 провалов за 15 минут.
# Ключ — пара (IP, email): лимит не даёт ни перебор паролей одного
# аккаунта с одного IP, ни перебор аккаунтов (password spraying) с одного IP.
#
# Счётчик в памяти процесса — для одного контейнера api этого достаточно
# (как раньше было с квотой скоринга). Если api когда-нибудь будет
# масштабироваться на несколько реплик, переносим в БД/Redis — тогда
# справедливость станет честной, но для перебора паролей это чистая опция.
import time
from collections import defaultdict, deque

MAX_FAILURES = 5        # провалов подряд за окно
WINDOW_SECONDS = 15 * 60

# ключ -> моменты неудачных попыток
_failures: dict[str, deque[float]] = defaultdict(deque)


def _prune(dq: deque[float], now: float) -> None:
    while dq and now - dq[0] > WINDOW_SECONDS:
        dq.popleft()


def is_blocked(key: str) -> bool:
    """True, если за окно было MAX_FAILURES провалов — логин стоит отклонить."""
    dq = _failures.get(key)
    if not dq:
        return False
    _prune(dq, time.monotonic())
    return len(dq) >= MAX_FAILURES


def register_failure(key: str) -> None:
    now = time.monotonic()
    dq = _failures[key]
    _prune(dq, now)
    dq.append(now)
    # ленивая чистка пустых ключей, чтобы словарь не рос бесконечно
    if len(_failures) > 10_000:
        for k in [k for k, d in _failures.items() if not d]:
            del _failures[k]


def clear(key: str) -> None:
    """Успешный логин сбрасывает счётчик провалов для этой пары."""
    _failures.pop(key, None)
