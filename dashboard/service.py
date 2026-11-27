"""Stan i sterowanie lokalnym llama-serverem (``bonsai.service``).

Kontrakt ``GET /api/plugins/bonsai/status``::

    running      unit active + port przyjmuje połączenie
    stopped      unit inactive/dead i port zamknięty
    starting     unit activating/start-pre
    stopping     unit deactivating
    error        failed, albo unit active a port zamknięty
    unavailable  brak systemctl, brak unitu, systemctl nie odpowiedział

Port jest próbkowany TCP, a model/alias czytamy z ``/v1/models`` — token nie jest
potrzebny do żadnego z tych odczytów.
"""

from __future__ import annotations

import importlib.util
import json
import os

import socket
import subprocess
import sys
import threading
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

_HERE = Path(__file__).resolve().parent
_BACKEND_MODULE = "hermes_dashboard_plugin_bonsai_service_backend"
if _BACKEND_MODULE in sys.modules:
    service_backend = sys.modules[_BACKEND_MODULE]
else:
    _spec = importlib.util.spec_from_file_location(_BACKEND_MODULE, _HERE / "service_backend.py")
    if _spec is None or _spec.loader is None:  # pragma: no cover
        raise ImportError(f"nie można załadować {_HERE / 'service_backend.py'}")
    service_backend = importlib.util.module_from_spec(_spec)
    sys.modules[_BACKEND_MODULE] = service_backend
    _spec.loader.exec_module(service_backend)


UNIT_DEFAULT = "bonsai.service"
PORT_DEFAULT = 8081
HOST_DEFAULT = "127.0.0.1"

SHOW_PROPERTIES = (
    "ActiveState",
    "SubState",
    "MainPID",
    "Result",
    "UnitFileState",
    "LoadState",
    "ActiveEnterTimestampMonotonic",
    "NRestarts",
)

_TRANSITIONAL = {"activating": "starting", "reloading": "starting", "deactivating": "stopping"}
_STOPPED_STATES = {"inactive", "dead"}


class Busy(RuntimeError):
    """Inna akcja trzyma blokadę — wołający odpowiada 409."""


@dataclass(frozen=True)
class Settings:
    unit: str = UNIT_DEFAULT
    port: int = PORT_DEFAULT
    host: str = HOST_DEFAULT


def hermes_home() -> Path:
    return Path(os.environ.get("HERMES_HOME") or (Path.home() / ".hermes"))


def load_settings() -> Settings:
    """``plugins.entries.bonsai.settings``; brak pliku/wpisu = wartości domyślne."""

    unit, port = UNIT_DEFAULT, PORT_DEFAULT
    try:
        import yaml

        raw = yaml.safe_load((hermes_home() / "config.yaml").read_text(encoding="utf-8")) or {}
        settings = (((raw.get("plugins") or {}).get("entries") or {}).get("bonsai") or {}).get("settings") or {}
        if isinstance(settings, dict):
            unit = str(settings.get("unit") or unit)
            if settings.get("port") is not None:
                port = int(settings["port"])
    except (OSError, ImportError, ValueError, TypeError):
        pass
    return Settings(unit=unit, port=port)


# --------------------------------------------------------------------------- #
# Cienkie uruchamiacze poleceń
# --------------------------------------------------------------------------- #


def run_command(args: Iterable[str], timeout: float = 15.0) -> tuple[bool, str, str]:
    try:
        proc = subprocess.run(list(args), capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError:
        return False, "", "nie znaleziono polecenia"
    except subprocess.TimeoutExpired:
        return False, "", f"polecenie przekroczyło {timeout:g} s"
    except OSError as exc:  # pragma: no cover
        return False, "", str(exc)
    return proc.returncode == 0, proc.stdout or "", proc.stderr or ""


def systemctl_show(unit: str) -> str | None:
    """Stan unitu z backendu bieżącego systemu, w formacie ``systemctl show``."""

    return service_backend.show(unit, run_command, SHOW_PROPERTIES)


def read_journal(unit: str, lines: int = 4) -> str:
    return service_backend.journal(unit, run_command, lines)


def probe_port(port: int, host: str = HOST_DEFAULT, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def _now_monotonic() -> float:
    try:
        return float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return time.monotonic()


# --------------------------------------------------------------------------- #
# Czyste wyprowadzanie stanu
# --------------------------------------------------------------------------- #


def parse_show(text: str) -> dict[str, Any]:
    props: dict[str, str] = {}
    for line in (text or "").splitlines():
        key, sep, value = line.partition("=")
        if sep:
            props[key.strip()] = value.strip()

    def as_int(key: str) -> int | None:
        try:
            return int(props.get(key) or "")
        except ValueError:
            return None

    return {
        "active": props.get("ActiveState") or None,
        "sub": props.get("SubState") or None,
        "load": props.get("LoadState") or None,
        "pid": as_int("MainPID") or None,
        "result": props.get("Result") or None,
        "enabled": (props.get("UnitFileState") or "") in {"enabled", "enabled-runtime"},
        "active_enter_monotonic": as_int("ActiveEnterTimestampMonotonic") or None,
        "restarts": as_int("NRestarts") or 0,
    }


def uptime_seconds(active_enter_monotonic: int | None, now_monotonic: float | None = None) -> int | None:
    if not active_enter_monotonic or active_enter_monotonic <= 0:
        return None
    delta = (_now_monotonic() if now_monotonic is None else now_monotonic) - active_enter_monotonic / 1_000_000.0
    return int(delta) if delta >= 0 else None


def derive_state(
    info: dict[str, Any] | None, port_listening: bool, port: int = PORT_DEFAULT, unit: str = ""
) -> tuple[str, str | None]:
    if not info or not info.get("active"):
        return "unavailable", "systemctl nie zwrócił stanu unitu"

    load = info.get("load")
    name = unit or "unit"
    if load == "not-found":
        return "unavailable", f"nie ma unitu {name} w systemd użytkownika"
    if load == "masked":
        return "unavailable", f"unit {name} jest zamaskowany — start niemożliwy"
    if load in {"error", "bad-setting"}:
        return "unavailable", f"unit {name} nie załadował się (LoadState={load})"

    active = info["active"]
    if active in _TRANSITIONAL:
        return _TRANSITIONAL[active], None
    if active == "failed":
        return "error", f"unit failed (Result={info.get('result') or 'brak'})"
    if active == "active":
        if port_listening:
            return "running", None
        if info.get("sub") in {"start-pre", "start"}:
            return "starting", None
        pid = info.get("pid")
        owner = f"proces PID {pid}" if pid else "proces"
        return "error", f"{owner} działa, ale port {HOST_DEFAULT}:{port} nie odpowiada"
    if active in _STOPPED_STATES:
        if port_listening:
            return "running", None  # serwer uruchomiony ręcznie, poza usługą
        if info.get("result") and info["result"] != "success":
            return "error", f"unit zakończony z Result={info['result']}"
        return "stopped", None
    return "error", f"nieznany stan unitu: {active}"


def actions_for(state: str) -> list[str]:
    if state == "running":
        return ["stop", "restart"]
    if state == "stopped":
        return ["start"]
    if state == "error":
        return ["start", "restart"]
    return []


def model_info(host: str, port: int, timeout: float = 1.0) -> dict[str, Any] | None:
    """Alias i ścieżka modelu z ``/v1/models`` (bez tokenu). ``None`` gdy nie odpowiada."""
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/v1/models", timeout=timeout) as resp:
            data = json.loads(resp.read())
    except Exception:
        return None
    models = data.get("data") or data.get("models") or []
    if not models or not isinstance(models[0], dict):
        return None
    first = models[0]
    return {"id": first.get("id") or first.get("model") or "", "path": first.get("path") or None}


def _last_meaningful_line(text: str) -> str:
    for line in reversed((text or "").splitlines()):
        if line.strip():
            return line.strip()
    return ""


def status_payload(
    settings: Settings,
    *,
    info: dict[str, Any] | None,
    port_listening: bool,
    journal: str = "",
    checked_at: datetime | None = None,
    now_monotonic: float | None = None,
    unavailable_reason: str | None = None,
    model: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if unavailable_reason:
        state, last_error = "unavailable", unavailable_reason
    else:
        state, last_error = derive_state(info, port_listening, settings.port, settings.unit)
    info = info or {}

    if state == "error" and not unavailable_reason:
        tail = _last_meaningful_line(journal)
        if tail and tail not in (last_error or ""):
            last_error = f"{last_error} · ostatni log: {tail}"
        if int(info.get("restarts") or 0):
            last_error = f"{last_error} · restarty: {info['restarts']}"

    stamp = checked_at or datetime.now().astimezone()
    return {
        "state": state,
        "unit": settings.unit,
        "host": settings.host,
        "port": settings.port,
        "base_url": f"http://{settings.host}:{settings.port}/v1",
        "model": model if state == "running" else None,
        "pid": info.get("pid") if state != "unavailable" else None,
        "uptime_seconds": uptime_seconds(info.get("active_enter_monotonic"), now_monotonic),
        "port_listening": bool(port_listening),
        "unit_state": info.get("active"),
        "unit_substate": info.get("sub"),
        "unit_result": info.get("result"),
        "restarts": info.get("restarts", 0) or 0,
        "enabled": bool(info.get("enabled")),
        "last_error": last_error,
        "checked_at": stamp.isoformat(timespec="seconds"),
        "actions": actions_for(state),
    }


def collect_status(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or load_settings()

    show = systemctl_show(settings.unit)
    if show is None:
        return status_payload(
            settings, info=None, port_listening=False,
            unavailable_reason=f"nie ma usługi {service_backend.label(settings.unit)} ({service_backend.family()})",
        )

    info = parse_show(show)
    listening = probe_port(settings.port, settings.host)
    state, _ = derive_state(info, listening, settings.port, settings.unit)
    journal = read_journal(settings.unit) if state == "error" else ""
    model = model_info(settings.host, settings.port) if state == "running" else None
    return status_payload(settings, info=info, port_listening=listening, journal=journal, model=model)


# --------------------------------------------------------------------------- #
# Akcje
# --------------------------------------------------------------------------- #

_ACTION_LOCK = threading.Lock()


@contextmanager
def _exclusive():
    if not _ACTION_LOCK.acquire(blocking=False):
        raise Busy("inna akcja bonsai jest w toku")
    try:
        yield
    finally:
        _ACTION_LOCK.release()


def _wait_for(settings: Settings, predicate, wait_seconds: float, sleep, clock) -> dict[str, Any]:
    deadline = clock() + wait_seconds
    while True:
        status = collect_status(settings)
        if predicate(status) or clock() >= deadline:
            return status
        sleep(min(0.5, max(0.0, deadline - clock())))


def _start_locked(settings: Settings, wait_seconds: float, sleep, clock) -> dict[str, Any]:
    ok, err = service_backend.action(settings.unit, "start", run_command)
    if not ok:
        status = collect_status(settings)
        status["state"] = "error" if status.get("state") != "unavailable" else status["state"]
        status["actions"] = actions_for(status["state"])
        status["last_error"] = _last_meaningful_line(err) or status.get("last_error") or "start nie powiódł się"
        return {"ok": False, "status": status}

    # Model 27B ładuje się kilkadziesiąt sekund; 120 s to zapas na NVMe + VRAM.
    status = _wait_for(settings, lambda st: st["state"] == "running", wait_seconds, sleep, clock)
    if status["state"] == "running":
        return {"ok": True, "status": status}
    status["state"] = "error"
    status["actions"] = actions_for("error")
    status["last_error"] = status.get("last_error") or f"nie wystartowało w {wait_seconds:g} s — sprawdź log"
    return {"ok": False, "status": status}


def _stop_locked(settings: Settings, wait_seconds: float, sleep, clock) -> dict[str, Any]:
    ok, err = service_backend.action(settings.unit, "stop", run_command)
    if not ok:
        status = collect_status(settings)
        status["state"] = "error" if status.get("state") != "unavailable" else status["state"]
        status["actions"] = actions_for(status["state"])
        status["last_error"] = _last_meaningful_line(err) or status.get("last_error") or "stop nie powiódł się"
        return {"ok": False, "status": status}

    def stopped(st: dict[str, Any]) -> bool:
        return st["state"] == "stopped" and not st["port_listening"]

    status = _wait_for(settings, stopped, wait_seconds, sleep, clock)
    if stopped(status):
        return {"ok": True, "status": status}
    if status["state"] == "running" and status.get("port_listening"):
        status["last_error"] = f"usługa zatrzymana, ale port {settings.port} nadal otwarty — serwer działa poza usługą"
    else:
        status["last_error"] = status.get("last_error") or "usługa nie potwierdziła zatrzymania"
    return {"ok": False, "status": status}


def start(settings: Settings | None = None, *, wait_seconds: float = 120.0, sleep=time.sleep, clock=time.monotonic):
    with _exclusive():
        return _start_locked(settings or load_settings(), wait_seconds, sleep, clock)


def stop(settings: Settings | None = None, *, wait_seconds: float = 15.0, sleep=time.sleep, clock=time.monotonic):
    with _exclusive():
        return _stop_locked(settings or load_settings(), wait_seconds, sleep, clock)


def restart(
    settings: Settings | None = None,
    *,
    wait_seconds: float = 120.0,
    sleep=time.sleep,
    clock=time.monotonic,
):
    settings = settings or load_settings()
    with _exclusive():
        _stop_locked(settings, 15.0, sleep, clock)  # nieudany stop nie blokuje startu
        return _start_locked(settings, wait_seconds, sleep, clock)
