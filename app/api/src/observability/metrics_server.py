# src/observability/metrics_server.py
# HTTP /metrics для воркера (фонового процесса без FastAPI).
#
# РЕШЕНИЕ: используется встроенный сервер prometheus_client (start_http_server),
# а не aiohttp/uvicorn. Обоснования:
#  - это отдельный поток со своим HTTP-сервером, он НЕ трогает asyncio-цикл
#    и не нарушает правило «никаких синхронных блокирующих вызовов в async-коде»;
#  - отдаёт ровно /metrics, ничего больше — минимальность как в ТЗ;
#  - ноль дополнительных зависимостей.
# В api-процессе (uvicorn) метрики монтируются в FastAPI напрямую
# (prometheus_client.make_asgi_app), см. src/main.py.
from prometheus_client import start_http_server


def start_metrics_server(port: int) -> None:
    start_http_server(port)
