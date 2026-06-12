# HomeCore — Описание API и форматов данных

## 1. Назначение документа

Документ описывает интерфейсы взаимодействия хаба HomeCore с внешними системами: браузерным клиентом (ES-3), MQTT-устройствами (ES-2) и BLE-устройствами (ES-1). Содержит спецификацию REST API в формате OpenAPI 3.0, описание MQTT-протокола и формат бинарных пакетов BLE R4S (Redmond SkyKettle).

---

## 2. REST API — OpenAPI 3.0

```yaml
openapi: "3.0.3"
info:
  title: HomeCore Hub API
  version: "1.0.0"
  description: >
    Локальный REST API хаба умного дома HomeCore.
    Все запросы требуют Bearer-токена (ENT-7).
    Базовый URL: http://<hub-ip>:8000/api/v1

servers:
  - url: http://homecore.local:8000/api/v1

security:
  - BearerAuth: []

components:
  securitySchemes:
    BearerAuth:
      type: http
      scheme: bearer

  schemas:
    Device:
      type: object
      description: "ENT-1 Device"
      required: [id, name, type, adapter]
      properties:
        id:
          type: string
          format: uuid
          example: "d1a2b3c4-0001-0001-0001-000000000001"
        name:
          type: string
          example: "Чайник кухня"
        type:
          type: string
          enum: [kettle, lamp, sensor, switch, custom]
          example: "kettle"
        adapter:
          type: string
          enum: [ble_r4s, mqtt, simulator]
          example: "ble_r4s"
        state:
          type: object
          description: >
            Произвольный JSON-объект, специфичный для типа устройства.
            Для чайника: {"power": false, "target_temp": 80, "current_temp": 22}.
            Для лампы: {"power": true, "brightness": 75}.
          additionalProperties: true
          example: {"power": false, "target_temp": 80, "current_temp": 22}
        online:
          type: boolean
          example: true
        last_seen:
          type: string
          format: date-time
          example: "2026-06-12T14:30:00Z"

    DeviceCreate:
      type: object
      required: [name, type, adapter]
      properties:
        name:
          type: string
          example: "Лампа гостиная"
        type:
          type: string
          enum: [kettle, lamp, sensor, switch, custom]
        adapter:
          type: string
          enum: [ble_r4s, mqtt, simulator]
        adapter_config:
          type: object
          description: >
            Параметры, специфичные для адаптера.
            BLE: {"mac_address": "AA:BB:CC:DD:EE:FF"}.
            MQTT: {"topic_prefix": "homecore/lamp01"}.
          additionalProperties: true

    Command:
      type: object
      description: "ENT-5 Action / команда"
      required: [command]
      properties:
        command:
          type: string
          enum: [turn_on, turn_off, set_temperature, set_brightness]
          example: "set_temperature"
        params:
          type: object
          description: >
            Параметры команды.
            set_temperature: {"value": 80} (°C, диапазон 40-100).
            set_brightness: {"value": 75} (%, диапазон 0-100).
          additionalProperties: true
          example: {"value": 80}

    CommandResult:
      type: object
      properties:
        accepted:
          type: boolean
          example: true
        event_id:
          type: string
          format: uuid
        queued_at:
          type: string
          format: date-time

    Rule:
      type: object
      description: "ENT-3 Rule + ENT-4 Trigger + ENT-5 Action"
      required: [id, name, enabled, trigger, action]
      properties:
        id:
          type: string
          format: uuid
        name:
          type: string
          example: "Чайник вскипел → лампа мигает"
        enabled:
          type: boolean
          example: true
        trigger:
          $ref: '#/components/schemas/Trigger'
        action:
          $ref: '#/components/schemas/Action'

    RuleCreate:
      type: object
      required: [name, trigger, action]
      properties:
        name:
          type: string
        enabled:
          type: boolean
          default: true
        trigger:
          $ref: '#/components/schemas/Trigger'
        action:
          $ref: '#/components/schemas/Action'

    Trigger:
      type: object
      description: "ENT-4 Trigger"
      required: [event_type]
      properties:
        event_type:
          type: string
          enum: [device_state_changed, device_offline, device_online, temperature_reached]
          example: "temperature_reached"
        device_id:
          type: string
          format: uuid
          description: "Устройство-источник события; null = любое устройство"
        condition:
          type: object
          description: >
            Опциональное условие сравнения.
            Пример: {"field": "current_temp", "op": ">=", "value": 100}
          additionalProperties: true

    Action:
      type: object
      description: "ENT-5 Action"
      required: [device_id, command]
      properties:
        device_id:
          type: string
          format: uuid
        command:
          type: string
          enum: [turn_on, turn_off, set_temperature, set_brightness]
        params:
          type: object
          additionalProperties: true

    Event:
      type: object
      description: "ENT-6 EventLog"
      required: [id, ts, source, type]
      properties:
        id:
          type: string
          format: uuid
        ts:
          type: string
          format: date-time
          example: "2026-06-12T14:35:22Z"
        source:
          type: string
          enum: [device, api, rule_engine, system]
          example: "device"
        type:
          type: string
          example: "temperature_reached"
        device_id:
          type: string
          format: uuid
          nullable: true
        payload:
          type: object
          additionalProperties: true
          example: {"current_temp": 100, "target_temp": 80}

    Error:
      type: object
      properties:
        code:
          type: string
        message:
          type: string

paths:
  /devices:
    get:
      summary: Получить список всех устройств
      operationId: listDevices
      parameters:
        - name: type
          in: query
          schema:
            type: string
          description: "Фильтр по типу устройства (kettle, lamp, ...)"
        - name: online
          in: query
          schema:
            type: boolean
          description: "Фильтр: только онлайн-устройства"
      responses:
        "200":
          description: Список устройств
          content:
            application/json:
              schema:
                type: array
                items:
                  $ref: '#/components/schemas/Device'
        "401":
          description: Не авторизован
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'

    post:
      summary: Зарегистрировать новое устройство
      operationId: createDevice
      requestBody:
        required: true
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/DeviceCreate'
      responses:
        "201":
          description: Устройство создано
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Device'
        "400":
          description: Некорректные данные
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Error'
        "401":
          description: Не авторизован

  /devices/{id}:
    get:
      summary: Получить устройство по ID
      operationId: getDevice
      parameters:
        - name: id
          in: path
          required: true
          schema:
            type: string
            format: uuid
      responses:
        "200":
          description: Данные устройства
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Device'
        "404":
          description: Устройство не найдено
        "401":
          description: Не авторизован

  /devices/{id}/commands:
    post:
      summary: Отправить команду устройству
      operationId: sendCommand
      parameters:
        - name: id
          in: path
          required: true
          schema:
            type: string
            format: uuid
      requestBody:
        required: true
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/Command'
      responses:
        "202":
          description: Команда принята к исполнению
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/CommandResult'
        "400":
          description: Неизвестная команда или недопустимые параметры
        "404":
          description: Устройство не найдено
        "409":
          description: Устройство недоступно (offline)
        "401":
          description: Не авторизован

  /rules:
    get:
      summary: Получить список правил автоматизации
      operationId: listRules
      responses:
        "200":
          description: Список правил
          content:
            application/json:
              schema:
                type: array
                items:
                  $ref: '#/components/schemas/Rule'
        "401":
          description: Не авторизован

    post:
      summary: Создать новое правило автоматизации
      operationId: createRule
      requestBody:
        required: true
        content:
          application/json:
            schema:
              $ref: '#/components/schemas/RuleCreate'
      responses:
        "201":
          description: Правило создано
          content:
            application/json:
              schema:
                $ref: '#/components/schemas/Rule'
        "400":
          description: Некорректные данные
        "401":
          description: Не авторизован

  /events:
    get:
      summary: Получить журнал событий
      operationId: listEvents
      parameters:
        - name: limit
          in: query
          schema:
            type: integer
            default: 50
            maximum: 500
        - name: since
          in: query
          schema:
            type: string
            format: date-time
          description: "Вернуть события после указанной метки времени"
        - name: source
          in: query
          schema:
            type: string
            enum: [device, api, rule_engine, system]
        - name: device_id
          in: query
          schema:
            type: string
            format: uuid
      responses:
        "200":
          description: Список событий в обратном хронологическом порядке
          content:
            application/json:
              schema:
                type: array
                items:
                  $ref: '#/components/schemas/Event'
        "401":
          description: Не авторизован
```

---

## 3. MQTT-протокол взаимодействия с устройствами (ES-2)

HomeCore использует брокер Mosquitto, работающий на порту 1883 в локальной сети. Аутентификация между хабом и брокером — через локальный пароль (конфигурируется при установке). Устройства в сети квартиры подключаются к брокеру напрямую.

### 3.1 Топики

| Топик | Направление | Назначение |
|-------|-------------|-----------|
| `homecore/{device_id}/state` | Устройство → Хаб | Устройство публикует своё текущее состояние |
| `homecore/{device_id}/command` | Хаб → Устройство | Хаб публикует команду для устройства |
| `homecore/{device_id}/ack` | Устройство → Хаб | Подтверждение выполнения команды (опционально) |
| `homecore/system/online` | Хаб → Все | Широковещательное сообщение при старте хаба |

`{device_id}` — строка UUID устройства, соответствующая ENT-1.id.

### 3.2 Формат сообщений

Все сообщения — JSON, кодировка UTF-8. QoS = 1. Retain = true для топика `/state`.

**Публикация состояния устройством (`/state`)**

Лампа:
```json
{
  "ts": "2026-06-12T14:35:00Z",
  "device_id": "d1a2b3c4-0002-0001-0001-000000000002",
  "state": {
    "power": true,
    "brightness": 75,
    "color_temp": 4000
  }
}
```

Датчик температуры (ESP32):
```json
{
  "ts": "2026-06-12T14:35:05Z",
  "device_id": "d1a2b3c4-0003-0001-0001-000000000003",
  "state": {
    "temperature": 23.4,
    "humidity": 58.2,
    "battery_pct": 87
  }
}
```

**Команда от хаба устройству (`/command`)**

```json
{
  "command_id": "c9f1e2a3-aaaa-bbbb-cccc-000000000001",
  "command": "set_brightness",
  "params": {
    "value": 50
  },
  "ts": "2026-06-12T14:35:10Z"
}
```

**Подтверждение от устройства (`/ack`)**

```json
{
  "command_id": "c9f1e2a3-aaaa-bbbb-cccc-000000000001",
  "status": "ok",
  "ts": "2026-06-12T14:35:10Z"
}
```

При ошибке поле `status` принимает значение `"error"` и добавляется поле `"message"` с описанием.

### 3.3 Обнаружение устройств

Устройство при первом подключении публикует в топик `homecore/discovery` сообщение:

```json
{
  "name": "Лампа кухня",
  "type": "lamp",
  "adapter": "mqtt",
  "adapter_config": {
    "topic_prefix": "homecore/d1a2b3c4-0002-0001-0001-000000000002"
  }
}
```

Хаб автоматически регистрирует устройство (FR-1), если не существует записи с таким `device_id`.

---

## 4. BLE R4S — протокол Redmond SkyKettle (ES-1)

Чайник Redmond SkyKettle G200S использует BLE 4.0. Протокол R4S публично задокументирован сообществом (реверс-инжиниринг). Взаимодействие происходит через GATT-характеристику с UUID `fe50` (сервис) / `fe51` (write) / `fe52` (notify).

### 4.1 Общий формат пакета

| Байт | Назначение |
|------|-----------|
| 0 | Magic byte: всегда `0x55` |
| 1 | Длина полезной нагрузки (payload) |
| 2 | Тип команды |
| 3..N | Параметры (зависят от команды) |
| N+1 | CRC8 (XOR всех предыдущих байт) |

Ответное уведомление имеет тот же формат; байт 2 повторяет тип команды, байты 3..N содержат текущее состояние устройства.

### 4.2 Ключевые команды

| Код | Команда | Параметры (байты 3..) | Примечание |
|-----|---------|----------------------|-----------|
| `0x03` | Включить нагрев | — | Чайник начинает нагрев до ранее установленной температуры |
| `0x04` | Выключить / стоп | — | Прекращает нагрев, не сбрасывает настройки |
| `0x05` | Установить целевую температуру | `[temp]` — 1 байт, °C (40–100) | Отдельно от команды включения; применяется при следующем `0x03` |
| `0x06` | Запрос состояния | — | Ответ содержит: power (1 байт), current_temp (1 байт °C), target_temp (1 байт °C), mode (1 байт) |
| `0x0F` | Установить яркость подсветки | `[brightness]` — 1 байт, 0–100 | |
| `0xFF` | Авторизация | `[8 байт ключа]` | Должна выполняться при каждом BLE-соединении; ключ задаётся при первичном сопряжении |

### 4.3 Пример сеанса «включить нагрев до 80 °C»

```
→  55 03 FF <8-байт-ключа> CRC       # авторизация
←  55 01 FF 00 CRC                    # авторизация OK (0x00 = success)
→  55 02 05 50 CRC                    # установить температуру 0x50 = 80 °C
←  55 02 05 50 CRC                    # подтверждение
→  55 01 03 CRC                       # включить нагрев
←  55 01 03 CRC                       # подтверждение
...
←  notify: 55 04 06 01 17 50 00 CRC  # состояние: power=1, current=23°C, target=80°C, mode=0
```

### 4.4 Маппинг R4S → HomeCore API

| BLE-команда | HomeCore command | params |
|-------------|-----------------|--------|
| `0x03` | `turn_on` | — |
| `0x04` | `turn_off` | — |
| `0x05` + value | `set_temperature` | `{"value": <°C>}` |
| `0x06` notify | FR-3 (обновление state) | `{"power": bool, "current_temp": int, "target_temp": int}` |

BLE-адаптер (CNT-4) хранит MAC-адрес устройства и ключ авторизации в `adapter_config` записи ENT-1. Переподключение при разрыве BLE-сессии выполняется адаптером автоматически.
