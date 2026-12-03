# src/observability/trace.py
import contextvars
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

from opentelemetry import trace as otel_trace

_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "trace_id", default=None,
)

# get_tracer() из API возвращает ProxyTracer: он корректно подхватит
# реальный TracerProvider после setup_telemetry(), поэтому создавать
# трейсер здесь безопасно и до инициализации.
_TRACER = otel_trace.get_tracer("job-scoring")


def current_trace_id() -> str:
    """hex реального OTel-трейса, если спан активен; иначе uuid-фолбэк."""
    ctx = otel_trace.get_current_span().get_span_context()
    if ctx.is_valid:
        return format(ctx.trace_id, "032x")
    tid = _trace_id.get()
    if tid is None:
        tid = uuid.uuid4().hex
        _trace_id.set(tid)
    return tid


@contextmanager
def start_cycle(name: str = "scoring_cycle") -> Iterator[otel_trace.Span]:
    """Один настоящий спан на весь цикл воркера / прогон collect.

    Всё внутри with — дочерние спаны (httpx-вызовы GigaChat, SQLAlchemy),
    все логи и события получают один trace_id через OTel-контекст.
    До setup_telemetry() спан — NonRecordingSpan: конструкция with
    работает как раньше, а current_trace_id() отдаёт uuid-фолбэк."""
    with _TRACER.start_as_current_span(name):
        yield
