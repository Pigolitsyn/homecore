"""
Реестр устройств HomeCore (ENT-1 Device, ENT-2 Capability).

Хранит устройства in-memory. При старте загружает два предустановленных
устройства: чайник (KettleSimulator) и лампу (LampSimulator).

Реестр знает о шине событий и публикует события при изменении состояния устройств.
"""

import uuid
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .adapters import ADAPTER_REGISTRY, Adapter, DeviceOfflineError
from .events import bus

logger = logging.getLogger(__name__)


class Device:
    """
    ENT-1 Device — устройство в реестре HomeCore.

    Атрибуты:
        id: UUID устройства
        name: отображаемое имя
        type: тип (kettle / lamp / sensor / switch / custom)
        adapter_id: строковый идентификатор адаптера (ключ в ADAPTER_REGISTRY)
        adapter: экземпляр адаптера
        capabilities: список возможностей устройства (ENT-2)
        last_seen: время последнего обновления состояния
    """

    def __init__(
        self,
        id: str,
        name: str,
        type: str,
        adapter_id: str,
        adapter: Adapter,
        capabilities: Optional[List[Dict]] = None,
    ):
        self.id = id
        self.name = name
        self.type = type
        self.adapter_id = adapter_id
        self.adapter = adapter
        self.capabilities: List[Dict] = capabilities or []
        self.last_seen: str = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict:
        """Сериализация устройства в словарь для JSON-ответа (ENT-1)."""
        state = self.adapter.get_state()
        return {
            "id": self.id,
            "name": self.name,
            "type": self.type,
            "adapter": self.adapter_id,
            "state": state,
            "online": not self.adapter.offline,
            "last_seen": self.last_seen,
        }


class DeviceRegistry:
    """
    Реестр устройств HomeCore.

    Предоставляет CRUD-операции для устройств (ENT-1),
    делегирует выполнение команд адаптерам (CNT-4),
    публикует события в шину (ENT-6).

    Расширяемость (SC-4, NFR-3):
        Новый адаптер регистрируется в ADAPTER_REGISTRY через декоратор
        @register_adapter("тип"). Реестр создаёт его экземпляры автоматически
        по строке adapter_id — без изменений в этом классе.
    """

    def __init__(self):
        self._devices: Dict[str, Device] = {}

    def get_all(self, type_filter: Optional[str] = None, online_filter: Optional[bool] = None) -> List[Device]:
        """
        Получить все устройства с опциональной фильтрацией.

        Аргументы:
            type_filter: фильтр по полю type (kettle / lamp / ...)
            online_filter: если True — только онлайн-устройства
        """
        devices = list(self._devices.values())
        if type_filter:
            devices = [d for d in devices if d.type == type_filter]
        if online_filter is not None:
            devices = [d for d in devices if (not d.adapter.offline) == online_filter]
        return devices

    def get(self, device_id: str) -> Optional[Device]:
        """Найти устройство по ID. Вернуть None, если не существует."""
        return self._devices.get(device_id)

    def add(self, name: str, type: str, adapter_id: str, adapter_config: Optional[Dict] = None) -> Device:
        """
        Зарегистрировать новое устройство (FR-1).

        Создаёт экземпляр адаптера из ADAPTER_REGISTRY по строке adapter_id.
        Это ключевой механизм расширяемости (SC-4): добавление нового типа устройства
        не требует изменений в данном методе.

        Аргументы:
            name: имя устройства
            type: тип устройства
            adapter_id: идентификатор адаптера (должен быть в ADAPTER_REGISTRY)
            adapter_config: конфигурация адаптера (передаётся в конструктор)

        Исключения:
            ValueError: если адаптер с таким ID не зарегистрирован
        """
        if adapter_id not in ADAPTER_REGISTRY:
            raise ValueError(
                f"Адаптер '{adapter_id}' не зарегистрирован. "
                f"Доступные адаптеры: {list(ADAPTER_REGISTRY.keys())}"
            )

        device_id = str(uuid.uuid4())
        adapter_cls = ADAPTER_REGISTRY[adapter_id]
        adapter = adapter_cls(device_id=device_id, config=adapter_config or {})

        # Назначаем capabilities по типу устройства (ENT-2)
        capabilities = self._default_capabilities(type)

        device = Device(
            id=device_id,
            name=name,
            type=type,
            adapter_id=adapter_id,
            adapter=adapter,
            capabilities=capabilities,
        )
        self._devices[device_id] = device
        logger.info("Устройство зарегистрировано: %s (%s) id=%s", name, type, device_id)
        return device

    def _default_capabilities(self, device_type: str) -> List[Dict]:
        """Вернуть стандартный набор возможностей (ENT-2) для типа устройства."""
        caps_map = {
            "kettle": [
                {"name": "power", "value_type": "bool", "range": None},
                {"name": "current_temp", "value_type": "int", "range": [0, 150]},
                {"name": "target_temp", "value_type": "int", "range": [40, 100]},
            ],
            "lamp": [
                {"name": "power", "value_type": "bool", "range": None},
                {"name": "brightness", "value_type": "int", "range": [0, 100]},
                {"name": "color", "value_type": "str", "range": None},
            ],
        }
        return caps_map.get(device_type, [])

    async def send_command(
        self,
        device_id: str,
        command: str,
        params: Optional[Dict] = None,
        retry_count: int = 3,
    ) -> Dict[str, Any]:
        """
        Отправить команду устройству (FR-2, SC-1, SC-3).

        При DeviceOfflineError выполняет до retry_count повторных попыток.
        После исчерпания попыток переводит устройство в offline и публикует
        событие type=error (SC-3).

        Аргументы:
            device_id: UUID устройства
            command: команда (turn_on / turn_off / set_temperature / set_brightness / blink)
            params: параметры команды
            retry_count: число попыток при недоступности устройства

        Возвращает: обновлённое состояние устройства.

        Исключения:
            KeyError: устройство не найдено
            DeviceOfflineError: устройство недоступно после всех попыток
        """
        device = self._devices.get(device_id)
        if not device:
            raise KeyError(f"Устройство {device_id} не найдено")

        params = params or {}
        last_error = None

        for attempt in range(1, retry_count + 1):
            try:
                state = await device.adapter.execute_command(command, params)
                device.last_seen = datetime.now(timezone.utc).isoformat()

                # Публикуем событие об успешной команде (ENT-6)
                await bus.publish(
                    source="api",
                    type_="command_sent",
                    device_id=device_id,
                    payload={"command": command, "params": params, "state": state},
                )
                return state

            except DeviceOfflineError as e:
                last_error = e
                logger.warning(
                    "Устройство %s недоступно (попытка %d/%d)", device_id, attempt, retry_count
                )
                if attempt < retry_count:
                    import asyncio
                    await asyncio.sleep(0.1)  # короткая пауза между retry в симуляторе

        # Все попытки исчерпаны — переводим в offline, публикуем ошибку (SC-3)
        device.adapter.offline = True
        await bus.publish(
            source="device",
            type_="error",
            device_id=device_id,
            payload={
                "reason": "DEVICE_UNREACHABLE",
                "attempts": retry_count,
                "command": command,
            },
        )
        logger.error(
            "Устройство %s переведено в offline после %d попыток", device_id, retry_count
        )
        raise DeviceOfflineError(str(last_error))


# Глобальный экземпляр реестра
registry = DeviceRegistry()


async def setup_default_devices() -> None:
    """
    Создать предустановленные устройства и настроить колбэки.

    Вызывается при старте приложения (lifespan в main.py).
    Создаёт чайник и лампу, подключает колбэк on_boiled к движку правил.
    """
    # Регистрируем чайник
    kettle = registry.add(
        name="Чайник кухня",
        type="kettle",
        adapter_id="ble_r4s",
        adapter_config={"mac": "AA:BB:CC:DD:EE:01"},
    )

    # Регистрируем лампу
    lamp = registry.add(
        name="Лампа гостиная",
        type="lamp",
        adapter_id="mqtt",
        adapter_config={},
    )

    # Колбэк чайника: при закипании публикует событие kettle.boiled (SC-2)
    async def on_kettle_boiled(device_id: str, temp: int) -> None:
        state = kettle.adapter.get_state()
        kettle.last_seen = datetime.now(timezone.utc).isoformat()
        await bus.publish(
            source="device",
            type_="kettle.boiled",
            device_id=device_id,
            payload={"current_temp": temp, "state": state},
        )
        # Также публикуем state_changed
        await bus.publish(
            source="device",
            type_="state_changed",
            device_id=device_id,
            payload={"state": state},
        )

    kettle.adapter.on_boiled = on_kettle_boiled

    # Запускаем адаптеры
    await kettle.adapter.start()
    await lamp.adapter.start()

    logger.info(
        "Устройства по умолчанию созданы: чайник=%s, лампа=%s",
        kettle.id, lamp.id,
    )

    # Публикуем начальное системное событие
    await bus.publish(source="system", type_="system_start", payload={"devices": 2})

    return kettle, lamp
