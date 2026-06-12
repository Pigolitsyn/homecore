# HomeCore — Прототип (Итерация 6)

Локальный хаб умного дома. In-memory, один процесс, без внешних зависимостей.

![Демо прототипа](demo/demo.gif)

## Быстрый старт

```bash
cd /home/pigolitsyn/Projects/galiaskarov-iterations/homecore/prototype

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

Откройте браузер: http://localhost:8000

API Swagger: http://localhost:8000/docs

---

## Демонстрация сценариев

### SC-1 — Включение чайника через web-панель

1. Откройте http://localhost:8000
2. Нажмите кнопку «Вскипятить» на карточке чайника.
3. Наблюдайте: статус меняется на `heating`, температура растёт каждую секунду (+10°C).
4. Через ~10–15 сек чайник достигает 100°C, статус — `boiled`.
5. В журнале событий появляются записи `command_sent` и `kettle.boiled`.

**Через API:**
```bash
# Получить список устройств и узнать ID чайника
curl -s http://localhost:8000/api/v1/devices | python3 -m json.tool

# Включить чайник (подставьте KETTLE_ID из предыдущего запроса)
curl -s -X POST http://localhost:8000/api/v1/devices/KETTLE_ID/commands \
  -H "Content-Type: application/json" \
  -d '{"command": "turn_on"}' | python3 -m json.tool
```

---

### SC-2 — Правило «чайник вскипел → лампа мигает»

Правило предзагружено автоматически при старте.

1. Включите чайник (SC-1).
2. Когда температура достигнет 100°C — лампа начнёт мигать автоматически.
3. В журнале: `kettle.boiled` → `rule_fired` (источник `rule_engine`) → `blink`.
4. В UI: на карточке правила на 4 секунды появится индикатор «⚡ сработало».

**Проверка через API:**
```bash
# Список правил
curl -s http://localhost:8000/api/v1/rules | python3 -m json.tool

# Журнал событий (последние 20)
curl -s "http://localhost:8000/api/v1/events?limit=20" | python3 -m json.tool
```

---

### SC-3 — Устройство недоступно

1. Симулируйте недоступность устройства:
```bash
curl -s -X POST "http://localhost:8000/api/v1/devices/KETTLE_ID/simulate_offline?offline=true"
```
2. Попробуйте отправить команду:
```bash
curl -s -X POST http://localhost:8000/api/v1/devices/KETTLE_ID/commands \
  -H "Content-Type: application/json" \
  -d '{"command": "turn_on"}'
# Ответ: 409 {"error": "device_unreachable", ...}
```
3. В журнале событий появится запись с `type=error`, `reason=DEVICE_UNREACHABLE`, `attempts=3`.
4. Верните устройство онлайн:
```bash
curl -s -X POST "http://localhost:8000/api/v1/devices/KETTLE_ID/simulate_offline?offline=false"
```

---

### SC-4 — Расширяемость: добавление нового адаптера

Добавление нового типа устройства **не требует изменений в ядре** (main.py, registry.py, rules.py).

**Шаги:**

1. Создайте класс в `backend/adapters.py` (или в отдельном файле, импортированном в `__init__.py`):

```python
from .adapters import Adapter, register_adapter

@register_adapter("http_esp32")     # <-- одна строка регистрации
class ESP32HttpAdapter(Adapter):
    """Адаптер для ESP32 с HTTP API."""

    def get_state(self):
        return {"sensor": "co2", "value": 412}

    async def execute_command(self, command, params):
        # import httpx; await httpx.AsyncClient().get(f"http://{self.config['ip']}/{command}")
        return self.get_state()

    async def start(self):
        pass
```

2. Зарегистрируйте устройство через API:
```bash
curl -s -X POST http://localhost:8000/api/v1/devices \
  -H "Content-Type: application/json" \
  -d '{
    "name": "ESP32 датчик CO2",
    "type": "sensor",
    "adapter": "http_esp32",
    "adapter_config": {"ip": "192.168.1.50"}
  }'
```

3. Устройство появится в списке и будет доступно для управления и правил.
   Ядро не перезапускается, файл main.py не изменяется.

**Механизм:** `ADAPTER_REGISTRY` в `adapters.py` — обычный словарь `{adapter_id: class}`.
Декоратор `@register_adapter("...")` добавляет класс в словарь при импорте модуля.
`DeviceRegistry.add()` создаёт экземпляр через `ADAPTER_REGISTRY[adapter_id](...)`.

---

## Структура проекта

```
prototype/
├── backend/
│   ├── __init__.py
│   ├── main.py        # FastAPI-приложение, REST API, SSE
│   ├── registry.py    # Реестр устройств (ENT-1, ENT-2)
│   ├── adapters.py    # Базовый адаптер + KettleSimulator + LampSimulator
│   ├── rules.py       # Движок правил (ENT-3, ENT-4, ENT-5)
│   └── events.py      # Шина событий + EventLog (ENT-6)
├── frontend/
│   └── index.html     # SPA: карточки устройств, правила, журнал
├── requirements.txt
└── README.md
```
