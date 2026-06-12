"""
HomeCore Hub — главный модуль FastAPI-приложения (CNT-2).

Запуск:
    uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000

REST API соответствует спецификации docs/03-api.md.
Фронтенд раздаётся как статика из ../frontend/.
"""

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .adapters import DeviceOfflineError
from .events import bus
from .registry import registry, setup_default_devices
from .rules import setup_rules, engine as rule_engine_ref

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Lifespan: инициализация при старте, очистка при остановке
# ---------------------------------------------------------------------------

_kettle = None
_lamp = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Жизненный цикл приложения.

    При старте:
        1. Создаёт устройства по умолчанию (чайник + лампа).
        2. Инициализирует движок правил с предустановленным правилом SC-2.

    При остановке: штатное завершение (устройства in-memory — очистка не нужна).
    """
    global _kettle, _lamp

    logger.info("HomeCore Hub запускается...")
    _kettle, _lamp = await setup_default_devices()

    # Инициализируем движок правил
    setup_rules(registry, kettle_id=_kettle.id, lamp_id=_lamp.id)

    logger.info(
        "HomeCore готов. Чайник: %s, Лампа: %s", _kettle.id, _lamp.id
    )

    yield  # приложение работает

    logger.info("HomeCore останавливается.")


app = FastAPI(
    title="HomeCore Hub API",
    version="1.0.0",
    description="Локальный хаб умного дома без облака (итерация 6, прототип)",
    lifespan=lifespan,
)

# ---------------------------------------------------------------------------
# Pydantic-модели запросов
# ---------------------------------------------------------------------------


class CommandRequest(BaseModel):
    """Запрос на выполнение команды устройству."""
    command: str
    params: Optional[Dict[str, Any]] = None


class DeviceCreate(BaseModel):
    """Запрос на регистрацию нового устройства (FR-1)."""
    name: str
    type: str
    adapter: str
    adapter_config: Optional[Dict[str, Any]] = None


class RuleCreate(BaseModel):
    """Запрос на создание правила автоматизации (FR-4)."""
    name: str
    enabled: bool = True
    trigger: Dict[str, Any]
    action: Dict[str, Any]


# ---------------------------------------------------------------------------
# Эндпоинты: Устройства
# ---------------------------------------------------------------------------


@app.get("/api/v1/devices", summary="Список устройств")
async def list_devices(
    type: Optional[str] = Query(None, description="Фильтр по типу"),
    online: Optional[bool] = Query(None, description="Только онлайн"),
):
    """
    Получить список всех зарегистрированных устройств (FR-3, FR-6).

    Возвращает массив объектов ENT-1 с текущим состоянием.
    """
    devices = registry.get_all(type_filter=type, online_filter=online)
    return [d.to_dict() for d in devices]


@app.post("/api/v1/devices", status_code=201, summary="Зарегистрировать устройство")
async def create_device(body: DeviceCreate):
    """
    Зарегистрировать новое устройство (FR-1, SC-4).

    Адаптер должен быть предварительно зарегистрирован в ADAPTER_REGISTRY.
    Это демонстрирует расширяемость SC-4: новый тип устройства добавляется
    через регистрацию адаптера без изменений в данном эндпоинте.
    """
    try:
        device = registry.add(
            name=body.name,
            type=body.type,
            adapter_id=body.adapter,
            adapter_config=body.adapter_config,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    await bus.publish(
        source="api",
        type_="device_registered",
        device_id=device.id,
        payload={"name": device.name, "type": device.type, "adapter": device.adapter_id},
    )
    return device.to_dict()


@app.get("/api/v1/devices/{device_id}", summary="Получить устройство по ID")
async def get_device(device_id: str):
    """Получить данные конкретного устройства (ENT-1)."""
    device = registry.get(device_id)
    if not device:
        raise HTTPException(status_code=404, detail=f"Устройство {device_id} не найдено")
    return device.to_dict()


@app.post("/api/v1/devices/{device_id}/commands", status_code=202, summary="Отправить команду")
async def send_command(device_id: str, body: CommandRequest):
    """
    Отправить команду устройству (FR-2, SC-1, SC-3).

    При недоступности устройства выполняет 3 попытки, затем возвращает 409
    и публикует событие type=error в журнал.
    """
    device = registry.get(device_id)
    if not device:
        raise HTTPException(status_code=404, detail=f"Устройство {device_id} не найдено")

    try:
        state = await registry.send_command(
            device_id=device_id,
            command=body.command,
            params=body.params or {},
        )
    except DeviceOfflineError:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "device_unreachable",
                "device_id": device_id,
                "message": "Устройство недоступно после 3 попыток",
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    event_id = str(uuid.uuid4())
    return {
        "accepted": True,
        "event_id": event_id,
        "queued_at": datetime.now(timezone.utc).isoformat(),
        "state": state,
    }


@app.post(
    "/api/v1/devices/{device_id}/simulate_offline",
    summary="Симуляция недоступности устройства (SC-3)",
)
async def simulate_offline(device_id: str, offline: bool = True):
    """
    Переключить флаг offline у симулятора устройства.

    Используется для демонстрации SC-3: команда недоступному устройству
    вызывает 3 retry → событие type=error → статус offline.

    Параметр offline=false возвращает устройство в онлайн.
    """
    device = registry.get(device_id)
    if not device:
        raise HTTPException(status_code=404, detail=f"Устройство {device_id} не найдено")

    device.adapter.offline = offline
    status = "offline" if offline else "online"

    await bus.publish(
        source="system",
        type_="state_changed",
        device_id=device_id,
        payload={"status": status, "simulated": True},
    )

    logger.info("Устройство %s: симуляция offline=%s", device_id, offline)
    return {"device_id": device_id, "offline": offline, "status": status}


# ---------------------------------------------------------------------------
# Эндпоинты: Правила
# ---------------------------------------------------------------------------


@app.get("/api/v1/rules", summary="Список правил автоматизации")
async def list_rules():
    """Получить все правила автоматизации (ENT-3)."""
    from .rules import engine
    if not engine:
        return []
    return [r.to_dict() for r in engine.get_all()]


@app.post("/api/v1/rules", status_code=201, summary="Создать правило")
async def create_rule(body: RuleCreate):
    """
    Создать новое правило автоматизации (FR-4).

    Тело запроса:
        trigger.event_type: тип события (kettle.boiled, state_changed, ...)
        trigger.device_id: UUID устройства-источника (опционально)
        action.device_id: UUID целевого устройства
        action.command: команда
        action.params: параметры команды
    """
    from .rules import engine, Trigger, Action
    if not engine:
        raise HTTPException(status_code=503, detail="Движок правил не инициализирован")

    try:
        trigger = Trigger(
            event_type=body.trigger["event_type"],
            device_id=body.trigger.get("device_id"),
            condition=body.trigger.get("condition"),
        )
        action = Action(
            device_id=body.action["device_id"],
            command=body.action["command"],
            params=body.action.get("params", {}),
        )
        rule = engine.add_rule(
            name=body.name,
            trigger=trigger,
            action=action,
            enabled=body.enabled,
        )
    except (KeyError, TypeError) as e:
        raise HTTPException(status_code=400, detail=f"Некорректные данные правила: {e}")

    await bus.publish(
        source="api",
        type_="rule_created",
        payload={"rule_id": rule.id, "name": rule.name},
    )
    return rule.to_dict()


# ---------------------------------------------------------------------------
# Эндпоинты: События
# ---------------------------------------------------------------------------


@app.get("/api/v1/events", summary="Журнал событий")
async def list_events(
    limit: int = Query(50, le=500),
    source: Optional[str] = Query(None),
    device_id: Optional[str] = Query(None),
):
    """
    Получить журнал событий (ENT-6, FR-7).

    Возвращает события в обратном хронологическом порядке.
    """
    events = bus.get_log(limit=limit, source=source, device_id=device_id)
    return [e.to_dict() for e in events]


@app.get("/api/v1/events/stream", summary="SSE-поток событий (real-time)")
async def events_stream():
    """
    Server-Sent Events поток для real-time обновлений UI (FR-6, SC-3).

    Браузер подписывается на этот эндпоинт и получает события сразу после публикации.
    Используется фронтендом для live-обновления карточек устройств и журнала.
    """
    q = bus.subscribe_sse()

    async def generate():
        try:
            # Отправляем пинг при подключении
            yield "data: {\"type\": \"connected\"}\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=30.0)
                    data = json.dumps(event.to_dict(), ensure_ascii=False)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    # Keepalive для предотвращения разрыва соединения
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            bus.unsubscribe_sse(q)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# Раздача фронтенда
# ---------------------------------------------------------------------------

_frontend_dir = Path(__file__).parent.parent / "frontend"
if _frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(_frontend_dir), html=True), name="frontend")
