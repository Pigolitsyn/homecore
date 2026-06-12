"""
Шина событий и журнал EventLog (ENT-6).

Шина реализована как in-memory pub/sub: подписчики (движок правил, SSE-клиенты)
получают уведомления через asyncio.Queue. Журнал хранит последние MAX_LOG_SIZE записей.
"""

import asyncio
import uuid
from datetime import datetime, timezone
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Coroutine, List, Optional

MAX_LOG_SIZE = 500


@dataclass
class Event:
    """
    ENT-6 EventLog — запись журнала событий.

    Атрибуты:
        id: уникальный идентификатор события
        ts: метка времени UTC
        source: источник (device / api / rule_engine / system)
        type: тип события (command_sent, state_changed, rule_fired, error и т.д.)
        device_id: идентификатор устройства-источника, может быть None
        payload: произвольные данные события
    """
    id: str
    ts: str
    source: str
    type: str
    device_id: Optional[str]
    payload: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        """Сериализация в словарь для JSON-ответа."""
        return asdict(self)


class EventBus:
    """
    In-memory шина событий на базе asyncio.

    Подписчики получают события через asyncio.Queue.
    Дополнительно ведётся кольцевой журнал (EventLog) последних MAX_LOG_SIZE событий.
    """

    def __init__(self):
        self._log: List[Event] = []
        # Очереди SSE-подписчиков (браузерные клиенты)
        self._sse_queues: List[asyncio.Queue] = []
        # Синхронные обработчики (движок правил)
        self._handlers: List[Callable[[Event], Coroutine]] = []

    def subscribe_sse(self) -> asyncio.Queue:
        """
        Зарегистрировать нового SSE-клиента.

        Возвращает asyncio.Queue, в которую будут помещаться события.
        Клиент должен вызвать unsubscribe_sse() при отключении.
        """
        q: asyncio.Queue = asyncio.Queue()
        self._sse_queues.append(q)
        return q

    def unsubscribe_sse(self, q: asyncio.Queue) -> None:
        """Удалить SSE-клиента из списка подписчиков."""
        self._sse_queues.discard(q) if hasattr(self._sse_queues, 'discard') else None
        if q in self._sse_queues:
            self._sse_queues.remove(q)

    def add_handler(self, handler: Callable[[Event], Coroutine]) -> None:
        """Добавить асинхронный обработчик событий (например, движок правил)."""
        self._handlers.append(handler)

    async def publish(
        self,
        source: str,
        type_: str,
        device_id: Optional[str] = None,
        payload: Optional[dict] = None,
    ) -> Event:
        """
        Опубликовать событие в шину.

        Событие добавляется в журнал, рассылается всем SSE-клиентам
        и передаётся всем зарегистрированным обработчикам.

        Аргументы:
            source: источник события (device / api / rule_engine / system)
            type_: тип события
            device_id: идентификатор связанного устройства (опционально)
            payload: дополнительные данные

        Возвращает: созданный объект Event.
        """
        event = Event(
            id=str(uuid.uuid4()),
            ts=datetime.now(timezone.utc).isoformat(),
            source=source,
            type=type_,
            device_id=device_id,
            payload=payload or {},
        )

        # Добавляем в журнал, удаляем старые записи при переполнении
        self._log.append(event)
        if len(self._log) > MAX_LOG_SIZE:
            self._log = self._log[-MAX_LOG_SIZE:]

        # Рассылаем SSE-клиентам
        for q in list(self._sse_queues):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass

        # Вызываем обработчики (движок правил и т.д.)
        for handler in self._handlers:
            try:
                await handler(event)
            except Exception:
                pass

        return event

    def get_log(
        self,
        limit: int = 50,
        source: Optional[str] = None,
        device_id: Optional[str] = None,
    ) -> List[Event]:
        """
        Получить записи журнала событий (ENT-6).

        Аргументы:
            limit: максимальное число записей
            source: фильтр по источнику
            device_id: фильтр по устройству

        Возвращает список событий в обратном хронологическом порядке.
        """
        events = list(reversed(self._log))
        if source:
            events = [e for e in events if e.source == source]
        if device_id:
            events = [e for e in events if e.device_id == device_id]
        return events[:limit]


# Глобальный экземпляр шины событий, используется всеми модулями
bus = EventBus()
