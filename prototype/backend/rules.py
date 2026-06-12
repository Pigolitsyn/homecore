"""
Движок правил автоматизации (ENT-3 Rule, ENT-4 Trigger, ENT-5 Action, CNT-3).

Правило описывает реакцию системы на событие:
  «если событие типа X от устройства Y → выполнить команду Z на устройстве W»

Движок подписывается на шину событий и проверяет условия триггеров при каждом событии.

Предзагружено правило SC-2: «чайник вскипел (kettle.boiled) → лампа мигает».
"""

import uuid
import logging
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class Trigger:
    """
    ENT-4 Trigger — условие срабатывания правила.

    Атрибуты:
        event_type: тип события из шины (например, kettle.boiled, state_changed)
        device_id: UUID устройства-источника; None = любое устройство
        condition: дополнительное условие сравнения поля payload
                   формат: {"field": "current_temp", "op": ">=", "value": 100}
    """
    event_type: str
    device_id: Optional[str] = None
    condition: Optional[Dict[str, Any]] = None

    def matches(self, event) -> bool:
        """
        Проверить, соответствует ли событие триггеру.

        Аргументы:
            event: объект Event из шины

        Возвращает True, если тип события совпадает, устройство совпадает (или не задано)
        и дополнительное условие выполнено.
        """
        if event.type != self.event_type:
            return False
        if self.device_id and event.device_id != self.device_id:
            return False
        if self.condition:
            field_val = event.payload.get(self.condition.get("field"))
            if field_val is None:
                # Пробуем найти в state внутри payload
                state = event.payload.get("state", {})
                field_val = state.get(self.condition.get("field"))
            if field_val is None:
                return False
            op = self.condition.get("op", "==")
            cmp_val = self.condition.get("value")
            try:
                if op == "==":
                    return field_val == cmp_val
                elif op == "!=":
                    return field_val != cmp_val
                elif op == ">=":
                    return field_val >= cmp_val
                elif op == "<=":
                    return field_val <= cmp_val
                elif op == ">":
                    return field_val > cmp_val
                elif op == "<":
                    return field_val < cmp_val
            except TypeError:
                return False
        return True


@dataclass
class Action:
    """
    ENT-5 Action — действие, выполняемое при срабатывании правила.

    Атрибуты:
        device_id: UUID целевого устройства
        command: команда (turn_on / turn_off / set_brightness / blink / ...)
        params: параметры команды
    """
    device_id: str
    command: str
    params: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Rule:
    """
    ENT-3 Rule — правило автоматизации.

    Атрибуты:
        id: UUID правила
        name: отображаемое имя
        enabled: активно ли правило
        trigger: условие срабатывания (ENT-4)
        action: выполняемое действие (ENT-5)
    """
    id: str
    name: str
    enabled: bool
    trigger: Trigger
    action: Action

    def to_dict(self) -> dict:
        """Сериализация правила в словарь для JSON-ответа."""
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "trigger": asdict(self.trigger),
            "action": asdict(self.action),
        }


class RuleEngine:
    """
    Движок правил автоматизации (CNT-3).

    Подписывается на шину событий при инициализации.
    При каждом событии проверяет все активные правила и исполняет подходящие.

    Атрибуты:
        _rules: словарь {id: Rule}
        _registry: ссылка на DeviceRegistry для диспетчеризации команд
    """

    def __init__(self, registry):
        self._rules: Dict[str, Rule] = {}
        self._registry = registry

    def add_rule(self, name: str, trigger: Trigger, action: Action, enabled: bool = True) -> Rule:
        """
        Создать и зарегистрировать новое правило (FR-4).

        Аргументы:
            name: имя правила
            trigger: триггер срабатывания
            action: выполняемое действие
            enabled: активировать сразу

        Возвращает созданный объект Rule.
        """
        rule = Rule(
            id=str(uuid.uuid4()),
            name=name,
            enabled=enabled,
            trigger=trigger,
            action=action,
        )
        self._rules[rule.id] = rule
        logger.info("Правило добавлено: '%s' id=%s", name, rule.id)
        return rule

    def get_all(self) -> List[Rule]:
        """Получить все правила."""
        return list(self._rules.values())

    def get(self, rule_id: str) -> Optional[Rule]:
        """Найти правило по ID."""
        return self._rules.get(rule_id)

    async def handle_event(self, event) -> None:
        """
        Обработчик событий шины (FR-5).

        Вызывается автоматически при каждом событии через подписку на шину.
        Перебирает активные правила и исполняет те, чей триггер совпадает с событием.

        Аргументы:
            event: объект Event из шины событий
        """
        from .events import bus

        for rule in self._rules.values():
            if not rule.enabled:
                continue
            if rule.trigger.matches(event):
                logger.info(
                    "Правило '%s' сработало на событие '%s'",
                    rule.name, event.type,
                )
                try:
                    await self._registry.send_command(
                        device_id=rule.action.device_id,
                        command=rule.action.command,
                        params=rule.action.params,
                    )
                    # Публикуем событие о срабатывании правила (ENT-6)
                    await bus.publish(
                        source="rule_engine",
                        type_="rule_fired",
                        device_id=rule.action.device_id,
                        payload={
                            "rule_id": rule.id,
                            "rule_name": rule.name,
                            "trigger_event": event.type,
                            "command": rule.action.command,
                        },
                    )
                except Exception as e:
                    logger.error(
                        "Ошибка исполнения правила '%s': %s", rule.name, e
                    )


# Глобальный экземпляр движка правил (инициализируется в main.py после registry)
engine: Optional[RuleEngine] = None


def setup_rules(registry, kettle_id: str, lamp_id: str) -> RuleEngine:
    """
    Инициализировать движок правил и загрузить предустановленные правила.

    Предустановленное правило SC-2:
        «чайник вскипел (kettle.boiled) → лампа мигает»

    Аргументы:
        registry: экземпляр DeviceRegistry
        kettle_id: UUID чайника для триггера
        lamp_id: UUID лампы для действия

    Возвращает инициализированный RuleEngine.
    """
    global engine
    engine = RuleEngine(registry)

    # SC-2: правило «чайник вскипел → лампа мигает»
    engine.add_rule(
        name="Чайник вскипел → лампа мигает",
        trigger=Trigger(
            event_type="kettle.boiled",
            device_id=kettle_id,
        ),
        action=Action(
            device_id=lamp_id,
            command="blink",
            params={},
        ),
        enabled=True,
    )

    # Подписываем движок на шину событий
    from .events import bus
    bus.add_handler(engine.handle_event)

    logger.info(
        "Движок правил инициализирован: %d правило(а), чайник=%s, лампа=%s",
        len(engine.get_all()), kettle_id, lamp_id,
    )
    return engine
