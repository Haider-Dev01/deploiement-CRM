"""Propagation du contexte de trace W3C (traceparent) entre la requête entrante et les appels Dapr sortants."""
from contextvars import ContextVar

_ctx: ContextVar[dict] = ContextVar("trace_ctx", default={})
HEADERS = ("traceparent", "tracestate")


def set_from_headers(headers) -> None:
    _ctx.set({h: headers[h] for h in HEADERS if h in headers})


def trace_headers() -> dict:
    return dict(_ctx.get())


def current_trace_id() -> str | None:
    tp = _ctx.get().get("traceparent")
    return tp.split("-")[1] if tp else None
