"""
Адаптеры устройств (CNT-4).

Базовый класс Adapter определяет контракт плагина (NFR-3, SC-4).
KettleSimulator — симулятор BLE-чайника Redmond SkyKettle.
LampSimulator — симулятор MQTT-лампы.

Добавление нового устройства (SC-4):
    1. Создайте класс, наследующий Adapter.
    2. Реализуйте методы get_state(), execute_command(), start().
    3. Зарегистрируйте адаптер в ADAPTER_REGISTRY в этом же файле.
    4. Ядро (registry.py) подхватит его автоматически — без изменений в main.py.
"""

import asyncio
import logging
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Реестр адаптеров (SC-4: расширяемость без изменения ядра)
# Ключ — строковый идентификатор адаптера (соответствует полю adapter в ENT-1).
# Значение — класс адаптера. Новый адаптер добавляется одной строкой.
# ---------------------------------------------------------------------------
ADAPTER_REGISTRY: Dict[str, type] = {}


def register_adapter(adapter_id: str):
    """
    Декоратор для регистрации адаптера в реестре.

    Использование:
        @register_adapter("my_device")
        class MyDeviceAdapter(Adapter):
            ...

    После этого устройства с adapter="my_device" будут использовать данный класс.
    Ядро (main.py, registry.py) не требует изменений.
    """
    def decorator(cls):
        ADAPTER_REGISTRY[adapter_id] = cls
        logger.info("Адаптер '%s' зарегистрирован: %s", adapter_id, cls.__name__)
        return cls
    return decorator


# ---------------------------------------------------------------------------
# Базовый класс адаптера
# ---------------------------------------------------------------------------

class Adapter(ABC):
    """
    Абстрактный базовый класс для всех адаптеров устройств.

    Определяет контракт плагина (NFR-3): любой адаптер должен реализовать
    три метода — get_state, execute_command, start.

    Атрибуты:
        device_id: UUID устройства в реестре HomeCore
        config: конфигурация адаптера (из ENT-1.adapter_config)
        offline: флаг симуляции недоступности (SC-3)
    """

    def __init__(self, device_id: str, config: Optional[Dict[str, Any]] = None):
        self.device_id = device_id
        self.config = config or {}
        self.offline: bool = False

    @abstractmethod
    def get_state(self) -> Dict[str, Any]:
        """Вернуть текущее состояние устройства (ENT-1.state)."""
        ...

    @abstractmethod
    async def execute_command(self, command: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Выполнить команду и вернуть обновлённое состояние.

        При offline=True должен выбросить DeviceOfflineError.
        """
        ...

    @abstractmethod
    async def start(self) -> None:
        """Запустить фоновые задачи адаптера (если нужны)."""
        ...


class DeviceOfflineError(Exception):
    """Устройство недоступно (SC-3)."""
    pass


# ---------------------------------------------------------------------------
# Симулятор чайника (BLE / Redmond SkyKettle)
# ---------------------------------------------------------------------------

@register_adapter("ble_r4s")
class KettleSimulator(Adapter):
    """
    Симулятор BLE-чайника Redmond SkyKettle (ES-1).

    Состояния: idle → heating → boiled
    Нагрев: температура растёт на HEAT_STEP градусов каждые HEAT_INTERVAL секунд.
    При достижении target_temp публикует событие kettle.boiled.

    Команды:
        turn_on  — начать нагрев
        turn_off — остановить нагрев
        set_temperature — установить целевую температуру (40–100 °C)
    """

    HEAT_INTERVAL = 1.0   # секунды между шагами нагрева
    HEAT_STEP = 10        # градусов за шаг (быстрая симуляция: ~10-15 сек до 100°C)
    INITIAL_TEMP = 20     # начальная температура

    def __init__(self, device_id: str, config: Optional[Dict[str, Any]] = None):
        super().__init__(device_id, config)
        self._power: bool = False
        self._current_temp: int = self.INITIAL_TEMP
        self._target_temp: int = 100
        self._status: str = "idle"  # idle / heating / boiled
        self._heat_task: Optional[asyncio.Task] = None
        # Колбэк, вызываемый при достижении температуры (устанавливается registry)
        self.on_boiled = None

    def get_state(self) -> Dict[str, Any]:
        """Текущее состояние чайника для ENT-1.state."""
        return {
            "power": self._power,
            "current_temp": self._current_temp,
            "target_temp": self._target_temp,
            "status": self._status,
            "online": not self.offline,
        }

    async def execute_command(self, command: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Выполнить команду чайника.

        Если устройство помечено offline — поднимает DeviceOfflineError (SC-3).
        """
        if self.offline:
            raise DeviceOfflineError(f"Чайник {self.device_id} недоступен")

        if command == "turn_on":
            await self._turn_on()
        elif command == "turn_off":
            await self._turn_off()
        elif command == "set_temperature":
            value = int(params.get("value", 100))
            if not (40 <= value <= 100):
                raise ValueError(f"Температура вне диапазона 40–100: {value}")
            self._target_temp = value
            logger.debug("Чайник %s: установлена температура %d°C", self.device_id, value)
        else:
            raise ValueError(f"Неизвестная команда чайника: {command}")

        return self.get_state()

    async def _turn_on(self) -> None:
        """Запустить нагрев."""
        if self._status == "heating":
            return
        self._power = True
        self._status = "heating"
        # Если уже кипел — сбрасываем температуру до начальной для повторного нагрева
        if self._current_temp >= self._target_temp:
            self._current_temp = self.INITIAL_TEMP
        logger.info("Чайник %s: нагрев запущен, цель %d°C", self.device_id, self._target_temp)
        # Перезапускаем фоновую задачу нагрева
        if self._heat_task and not self._heat_task.done():
            self._heat_task.cancel()
        self._heat_task = asyncio.create_task(self._heat_loop())

    async def _turn_off(self) -> None:
        """Остановить нагрев."""
        self._power = False
        self._status = "idle"
        if self._heat_task and not self._heat_task.done():
            self._heat_task.cancel()
        logger.info("Чайник %s: нагрев остановлен", self.device_id)

    async def _heat_loop(self) -> None:
        """
        Фоновая задача нагрева.

        Каждые HEAT_INTERVAL секунд увеличивает температуру на HEAT_STEP.
        При достижении target_temp меняет статус на boiled и вызывает колбэк.
        """
        try:
            while self._power and self._current_temp < self._target_temp:
                await asyncio.sleep(self.HEAT_INTERVAL)
                if not self._power:
                    break
                self._current_temp = min(
                    self._current_temp + self.HEAT_STEP,
                    self._target_temp,
                )
                logger.debug(
                    "Чайник %s: температура %d°C / %d°C",
                    self.device_id, self._current_temp, self._target_temp,
                )

            if self._power and self._current_temp >= self._target_temp:
                self._status = "boiled"
                self._power = False
                logger.info("Чайник %s: вскипел! (%d°C)", self.device_id, self._current_temp)
                if self.on_boiled:
                    await self.on_boiled(self.device_id, self._current_temp)
        except asyncio.CancelledError:
            pass

    async def start(self) -> None:
        """Адаптер не требует фоновых задач при старте (нагрев запускается по команде)."""
        pass


# ---------------------------------------------------------------------------
# Симулятор лампы (MQTT)
# ---------------------------------------------------------------------------

@register_adapter("mqtt")
class LampSimulator(Adapter):
    """
    Симулятор MQTT-лампы (ES-2).

    Состояние: power, brightness (0–100), color ("white" / hex), blink.
    В режиме blink лампа мигает BLINK_COUNT раз и возвращается в предыдущее состояние.

    Команды:
        turn_on          — включить
        turn_off         — выключить
        set_brightness   — установить яркость (params.value: 0–100)
        blink            — мигание (используется движком правил для SC-2)
    """

    BLINK_COUNT = 5        # количество миганий
    BLINK_INTERVAL = 0.5   # секунды между миганиями

    def __init__(self, device_id: str, config: Optional[Dict[str, Any]] = None):
        super().__init__(device_id, config)
        self._power: bool = False
        self._brightness: int = 100
        self._color: str = "white"
        self._blink_active: bool = False

    def get_state(self) -> Dict[str, Any]:
        """Текущее состояние лампы для ENT-1.state."""
        return {
            "power": self._power,
            "brightness": self._brightness,
            "color": self._color,
            "blink": self._blink_active,
            "online": not self.offline,
        }

    async def execute_command(self, command: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """
        Выполнить команду лампы.

        Если устройство помечено offline — поднимает DeviceOfflineError (SC-3).
        """
        if self.offline:
            raise DeviceOfflineError(f"Лампа {self.device_id} недоступна")

        if command == "turn_on":
            self._power = True
            logger.info("Лампа %s: включена", self.device_id)
        elif command == "turn_off":
            self._power = False
            self._blink_active = False
            logger.info("Лампа %s: выключена", self.device_id)
        elif command == "set_brightness":
            value = int(params.get("value", 100))
            if not (0 <= value <= 100):
                raise ValueError(f"Яркость вне диапазона 0–100: {value}")
            self._brightness = value
            logger.info("Лампа %s: яркость %d%%", self.device_id, value)
        elif command == "blink":
            asyncio.create_task(self._blink_loop())
            logger.info("Лампа %s: запущено мигание", self.device_id)
        else:
            raise ValueError(f"Неизвестная команда лампы: {command}")

        return self.get_state()

    async def _blink_loop(self) -> None:
        """Фоновое мигание: BLINK_COUNT раз включить/выключить."""
        self._blink_active = True
        prev_power = self._power
        try:
            for _ in range(self.BLINK_COUNT):
                self._power = True
                await asyncio.sleep(self.BLINK_INTERVAL)
                self._power = False
                await asyncio.sleep(self.BLINK_INTERVAL)
        finally:
            self._power = prev_power
            self._blink_active = False
            logger.info("Лампа %s: мигание завершено", self.device_id)

    async def start(self) -> None:
        """Адаптер не требует фоновых задач при старте."""
        pass
