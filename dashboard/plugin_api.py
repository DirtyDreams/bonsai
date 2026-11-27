"""Warstwa HTTP wtyczki ``bonsai`` — ``/api/plugins/bonsai``.

    GET  /status                    stan usługi + model + base_url
    POST /start|/stop|/restart      ``{ok, status}``; równoległa akcja → 409

Import ``service`` jest jednoznaczny przez ścieżkę pliku: każda wtyczka ma własny
``dashboard/service.py``, a płaski ``import service`` trafia w ``sys.modules`` do
modułu tej wtyczki, która załadowała się pierwsza.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
_MODULE_NAME = "hermes_dashboard_plugin_bonsai_service"

if _MODULE_NAME in sys.modules:
    service = sys.modules[_MODULE_NAME]
else:
    _spec = importlib.util.spec_from_file_location(_MODULE_NAME, _HERE / "service.py")
    if _spec is None or _spec.loader is None:  # pragma: no cover
        raise ImportError(f"nie można załadować {_HERE / 'service.py'}")
    service = importlib.util.module_from_spec(_spec)
    sys.modules[_MODULE_NAME] = service
    _spec.loader.exec_module(service)

try:
    from fastapi import APIRouter, HTTPException
    from fastapi.concurrency import run_in_threadpool
except ImportError:  # testy logiki nie potrzebują FastAPI
    APIRouter = None  # type: ignore[assignment]
    HTTPException = None  # type: ignore[assignment]
    run_in_threadpool = None  # type: ignore[assignment]

router = APIRouter() if APIRouter is not None else None


def _action(fn, settings: Any, **kwargs: Any) -> dict[str, Any]:
    try:
        return fn(settings, **kwargs)
    except service.Busy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


if router is not None:

    @router.get("/status")
    def status() -> dict[str, Any]:
        return service.collect_status()

    @router.post("/start")
    async def start() -> dict[str, Any]:
        return await run_in_threadpool(_action, service.start, service.load_settings())

    @router.post("/stop")
    async def stop() -> dict[str, Any]:
        return await run_in_threadpool(_action, service.stop, service.load_settings())

    @router.post("/restart")
    async def restart() -> dict[str, Any]:
        return await run_in_threadpool(_action, service.restart, service.load_settings())
