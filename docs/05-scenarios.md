# HomeCore — Ключевые сценарии

**Версия:** 1.0  
**Статус:** черновик  
**Связанные документы:** 00-canon.md, 05-data-model.md

---

## 1. Введение

Ключевые сценарии — это конкретные истории взаимодействия, в которых прослеживается, как архитектурные компоненты (CNT-1..CNT-5), модель данных (ENT-1..ENT-7) и требования (FR, NFR) работают совместно. Сценарии не заменяют пользовательские истории, но дополняют их: они показывают поток управления на уровне контейнеров C4 и позволяют верифицировать достижимость нефункциональных характеристик.

В документе рассмотрены четыре сценария из канона (00-canon.md):

| ID | Название | Характер |
|---|---|---|
| SC-1 | Включение чайника через web-панель | Номинальный путь управления |
| SC-2 | Правило «чайник вскипел → лампа мигает» | Автоматическое исполнение правила |
| SC-3 | Устройство недоступно | Ошибочный путь, обработка отказа |
| SC-4 | Подключение нового типа устройства | Сценарий развития (расширяемость) |

---

## 2. SC-1 — Включение чайника через web-панель

### 2.1 Описание и участники

Пользователь-житель квартиры (ST-1) открывает web-панель в браузере, находит устройство «Чайник» и нажимает кнопку «Включить». Система отправляет команду через адаптер на физическое устройство и подтверждает исполнение.

**Участники:**

| Участник | Роль |
|---|---|
| ST-1 (Житель квартиры) | Инициирует действие |
| ES-3 (Браузер) | Среда исполнения web-панели |
| CNT-1 (Web-панель) | Пользовательский интерфейс (SPA) |
| CNT-2 (API-ядро) | Маршрутизация команды, авторизация |
| CNT-4 (BLE-адаптер) | Передача команды по протоколу R4S |
| ES-1 (Чайник Redmond SkyKettle) | Физическое устройство |
| CNT-5 (Хранилище) | Сохранение нового состояния и записи журнала |

### 2.2 Предусловия

- Чайник зарегистрирован в хабе (ENT-1, `adapter = "ble_r4s"`).
- Пользователь прошёл авторизацию: браузер хранит Bearer-токен (ENT-7).
- BLE-адаптер активен и устройство в зоне приёма.

### 2.3 Диаграмма последовательности

```mermaid
sequenceDiagram
    actor User as ST-1 Пользователь
    participant UI as CNT-1 Web-панель
    participant API as CNT-2 API-ядро
    participant Adapter as CNT-4 BLE-адаптер
    participant Device as ES-1 Чайник SkyKettle
    participant DB as CNT-5 Хранилище

    User->>UI: Нажимает «Включить чайник»
    UI->>API: POST /devices/{id}/commands\n{command: "set_power", value: "on"}\nAuthorization: Bearer <token>
    API->>API: Проверка токена (ENT-7)
    API->>DB: SELECT Device WHERE id=? (ENT-1)
    DB-->>API: Device {adapter: "ble_r4s", state: {...}}
    API->>Adapter: dispatch_command(device_id, "set_power", {"value": "on"})
    Adapter->>Device: BLE GATT Write (R4S-протокол)
    Device-->>Adapter: ACK / новое состояние
    Adapter-->>API: CommandResult {success: true, new_state: {"power": "on"}}
    API->>DB: UPDATE Device.state (ENT-1)
    API->>DB: INSERT EventLog {source: "user:<id>", type: "command_sent"} (ENT-6)
    API-->>UI: HTTP 200 {status: "ok", state: {"power": "on"}}
    UI-->>User: Кнопка переключается в «ON», иконка активна
```

### 2.4 Постусловия

- `Device.state` в ENT-1 обновлён: `{"power": "on"}`.
- В ENT-6 зафиксирована запись с `type = "command_sent"`, `source = "user:<id>"`.
- Web-панель отображает актуальное состояние устройства.

### 2.5 Задействованные элементы

| Категория | Элементы |
|---|---|
| Сущности модели данных | ENT-1 (Device), ENT-2 (Capability), ENT-6 (EventLog), ENT-7 (User) |
| Функциональные требования | FR-2 (отправка команды), FR-3 (хранение состояния), FR-6 (web-панель), FR-7 (журнал), FR-8 (REST API) |
| Нефункциональные требования | NFR-1 (≤ 500 мс), NFR-4 (токен авторизации) |
| Архитектурные компоненты | CNT-1, CNT-2, CNT-4, CNT-5 |

### 2.6 Примечание о NFR-1

Сценарий SC-1 является основным кандидатом для измерения задержки end-to-end (NFR-1: ≤ 500 мс). Критический путь: `UI → API → Adapter → Device → Adapter → API → DB → UI`. Бюджет распределяется: сеть LAN (~5 мс), обработка API (~10 мс), BLE GATT Write (~150–300 мс для протокола R4S), запись в SQLite (~5 мс). Итого ожидаемо ~200–350 мс — в пределах NFR-1.

---

## 3. SC-2 — Правило «чайник вскипел → лампа мигает»

### 3.1 Описание и участники

Когда чайник достигает 100°C (событие телеметрии), движок правил автоматически включает мигание умной лампы. Пользователь не совершает никаких действий; автоматизация исполняется целиком внутри хаба.

**Участники:**

| Участник | Роль |
|---|---|
| ES-1 (Чайник SkyKettle) | Источник телеметрии |
| CNT-4 (BLE-адаптер) | Получение телеметрии от устройства |
| CNT-2 (API-ядро) | Публикация события в шину |
| CNT-3 (Движок правил) | Подписка на события, вычисление триггеров |
| CNT-4 (MQTT-адаптер) | Отправка команды лампе |
| ES-2 (Умная лампа Wi-Fi/MQTT) | Получает команду мигания |
| CNT-5 (Хранилище) | Хранение ENT-3..ENT-6 |

### 3.2 Предусловия

- Правило «Чайник вскипел → лампа мигает» создано (ENT-3, `enabled = true`).
- Триггер настроен: `event_type = "telemetry_received"`, `condition = {"device_id": "<kettle_id>", "field": "temp", "op": "gte", "value": 100}` (ENT-4).
- Действие: `command = "set_brightness"`, `params = {"value": "blink", "duration": 3}`, адресовано лампе (ENT-5).
- Оба устройства зарегистрированы и оба адаптера активны.

### 3.3 Диаграмма последовательности

```mermaid
sequenceDiagram
    participant Device as ES-1 Чайник SkyKettle
    participant BLEAdapter as CNT-4 BLE-адаптер
    participant API as CNT-2 API-ядро
    participant RuleEngine as CNT-3 Движок правил
    participant MQTTAdapter as CNT-4 MQTT-адаптер
    participant Lamp as ES-2 Умная лампа
    participant DB as CNT-5 Хранилище

    Device->>BLEAdapter: Нотификация BLE (temp=100°C)
    BLEAdapter->>API: telemetry_event {device_id, temp: 100}
    API->>DB: UPDATE Device.state {temp: 100} (ENT-1)
    API->>DB: INSERT EventLog {type: "state_changed"} (ENT-6)
    API->>RuleEngine: publish_event("telemetry_received", {device_id, temp: 100})

    RuleEngine->>DB: SELECT Rules WHERE enabled=true (ENT-3)
    DB-->>RuleEngine: [Rule: "Чайник вскипел → лампа мигает"]
    RuleEngine->>DB: SELECT Triggers WHERE rule_id=? (ENT-4)
    DB-->>RuleEngine: [Trigger: condition {temp >= 100}]
    RuleEngine->>RuleEngine: Вычисление условия: 100 >= 100 → true

    RuleEngine->>DB: SELECT Actions WHERE rule_id=? (ENT-5)
    DB-->>RuleEngine: [Action: {device_id: lamp_id, command: "set_brightness", params: {value: "blink"}}]
    RuleEngine->>API: dispatch_command(lamp_id, "set_brightness", {value: "blink", duration: 3})
    API->>MQTTAdapter: dispatch_command(lamp_id, ...)
    MQTTAdapter->>Lamp: MQTT publish topic "homecore/lamp_id/cmd" {brightness: "blink"}
    Lamp-->>MQTTAdapter: ACK
    MQTTAdapter-->>API: CommandResult {success: true}
    API->>DB: UPDATE Device.state lamp (ENT-1)
    API->>DB: INSERT EventLog {source: "rule:<id>", type: "rule_fired"} (ENT-6)
    RuleEngine-->>API: RuleFired {rule_id, result: ok}
```

### 3.4 Постусловия

- `Device.state` лампы обновлён.
- В ENT-6 добавлены две записи: `state_changed` (телеметрия чайника) и `rule_fired` (срабатывание правила).
- Лампа мигает физически.

### 3.5 Задействованные элементы

| Категория | Элементы |
|---|---|
| Сущности модели данных | ENT-1 (Device), ENT-3 (Rule), ENT-4 (Trigger), ENT-5 (Action), ENT-6 (EventLog) |
| Функциональные требования | FR-3 (хранение состояния), FR-4 (создание правил), FR-5 (исполнение правил), FR-7 (журнал) |
| Нефункциональные требования | NFR-1 (≤ 500 мс), NFR-2 (работа без интернета) |
| Архитектурные компоненты | CNT-2, CNT-3, CNT-4, CNT-5 |

### 3.6 Примечание о NFR-2

Весь сценарий SC-2 исполняется исключительно внутри локальной сети: ни один шаг не требует выхода в интернет. Это напрямую демонстрирует выполнение NFR-2 и бизнес-цели BG-4.

---

## 4. SC-3 — Устройство недоступно: обработка ошибки

### 4.1 Описание и участники

Пользователь отдаёт команду устройству, однако адаптер не может установить соединение (BLE out of range, Wi-Fi offline, таймаут). Система фиксирует ошибку, выполняет повторные попытки и информирует пользователя через web-панель.

**Участники:**

| Участник | Роль |
|---|---|
| ST-1 (Пользователь) | Инициирует команду |
| CNT-1 (Web-панель) | Отображает статус и ошибку |
| CNT-2 (API-ядро) | Управляет retry-логикой |
| CNT-4 (Адаптер) | Пытается подключиться к устройству |
| ES-1 / ES-2 (Устройство) | Недоступно |
| CNT-5 (Хранилище) | Запись ошибки в EventLog |

### 4.2 Предусловия

- Устройство зарегистрировано (ENT-1).
- Пользователь авторизован (ENT-7).
- Устройство физически недоступно (нет BLE-сигнала или MQTT-брокер не отвечает).

### 4.3 Диаграмма последовательности

```mermaid
sequenceDiagram
    actor User as ST-1 Пользователь
    participant UI as CNT-1 Web-панель
    participant API as CNT-2 API-ядро
    participant Adapter as CNT-4 Адаптер
    participant Device as Устройство (недоступно)
    participant DB as CNT-5 Хранилище

    User->>UI: Нажимает «Включить»
    UI->>API: POST /devices/{id}/commands {command: "set_power", value: "on"}
    API->>DB: SELECT Device (ENT-1)
    DB-->>API: Device {adapter: "ble_r4s", state: {...}}
    API->>Adapter: dispatch_command(device_id, "set_power", {"value": "on"})

    loop Retry (попытка 1..3, интервал 1 с)
        Adapter->>Device: BLE GATT Connect attempt
        Device--xAdapter: Таймаут / нет ответа (3 с)
    end

    Adapter-->>API: CommandError {code: "DEVICE_UNREACHABLE", attempts: 3}
    API->>DB: UPDATE Device.state {status: "offline"} (ENT-1)
    API->>DB: INSERT EventLog {source: "device:<id>", type: "error",\n payload: {reason: "DEVICE_UNREACHABLE", attempts: 3}} (ENT-6)
    API-->>UI: HTTP 503 {error: "device_unreachable", device_id: "<id>"}
    UI-->>User: Показывает плашку «Устройство недоступно», иконка серая
    UI->>UI: Запускает периодический опрос (polling каждые 10 с)

    Note over UI,Device: Позже — устройство появляется в сети
    Adapter->>Device: BLE GATT Connect attempt (polling)
    Device-->>Adapter: Соединение установлено
    Adapter-->>API: DeviceOnline {device_id}
    API->>DB: UPDATE Device.state {status: "online"} (ENT-1)
    API->>DB: INSERT EventLog {type: "state_changed", payload: {status: "online"}} (ENT-6)
    API-->>UI: WebSocket / SSE: device_online event
    UI-->>User: Иконка становится активной
```

### 4.4 Постусловия (после ошибки)

- `Device.state` содержит `status: "offline"`.
- В ENT-6 зафиксирована запись `type = "error"` с деталями отказа.
- Web-панель информирует пользователя визуально.

### 4.5 Постусловия (после восстановления)

- `Device.state` возвращается в `status: "online"`.
- В ENT-6 добавлена запись `type = "state_changed"`.
- UI обновляется в реальном времени (SSE/WebSocket).

### 4.6 Задействованные элементы

| Категория | Элементы |
|---|---|
| Сущности модели данных | ENT-1 (Device), ENT-6 (EventLog), ENT-7 (User) |
| Функциональные требования | FR-2 (команда), FR-6 (отображение статуса в UI), FR-7 (журнал ошибок), FR-8 (REST) |
| Нефункциональные требования | NFR-1 (ограничение времени ожидания), NFR-2 (работоспособность без интернета) |
| Архитектурные компоненты | CNT-1, CNT-2, CNT-4, CNT-5 |

### 4.7 Анализ сценария

SC-3 выявляет ряд архитектурных решений, которые необходимо принять при реализации:

1. **Число попыток и таймаут**: рекомендуется 3 попытки с таймаутом 3 с каждая — итого не более 9 с до ответа API. Это нарушает NFR-1 в части latency, но NFR-1 применяется только к успешным командам; для ошибочных сценариев допускается превышение.
2. **Статус `offline`**: поле `state` ENT-1 должно поддерживать ключ `status`, что необходимо зафиксировать как соглашение о схеме.
3. **Пуш-уведомление**: восстановление устройства должно доставляться в UI через Server-Sent Events или WebSocket, не требуя действий пользователя.

---

## 5. SC-4 — Подключение нового типа устройства через плагин

### 5.1 Описание и участники

Гик-энтузиаст (ST-2) хочет подключить самодельное устройство на ESP32 с HTTP API. В системе нет встроенного адаптера для такого устройства. Пользователь создаёт Python-плагин, помещает его в директорию адаптеров, и хаб подхватывает его без перезапуска ядра. Сценарий демонстрирует выполнение NFR-3.

**Участники:**

| Участник | Роль |
|---|---|
| ST-2 (Гик-энтузиаст) | Разрабатывает и устанавливает плагин |
| CNT-4 (Новый HTTP-адаптер) | Новый плагин, созданный пользователем |
| CNT-2 (API-ядро) | Реестр адаптеров, hot-reload |
| CNT-5 (Хранилище) | Регистрация нового устройства |
| ES-3 (Браузер) | Регистрация устройства через REST API |

### 5.2 Предусловия

- Хаб работает; ядро CNT-2 активно.
- Плагин-интерфейс адаптера документирован (FR-8).
- Директория `adapters/` доступна для записи.
- ESP32-устройство доступно по локальной сети.

### 5.3 Диаграмма последовательности

```mermaid
sequenceDiagram
    actor Dev as ST-2 Гик-энтузиаст
    participant FS as Файловая система
    participant API as CNT-2 API-ядро
    participant NewAdapter as CNT-4 HTTP-адаптер (новый)
    participant ESP as ESP32-устройство
    participant DB as CNT-5 Хранилище

    Dev->>FS: Копирует esp32_http_adapter.py\nв директорию adapters/
    Note over FS,API: Файловый watcher обнаруживает новый файл

    API->>FS: Обнаружен новый модуль esp32_http_adapter
    API->>NewAdapter: import esp32_http_adapter\nvalidate_interface()
    NewAdapter-->>API: InterfaceOK {adapter_id: "esp32_http", capabilities: ["power","sensor"]}
    API->>API: Регистрирует адаптер в реестре (в памяти)
    Note over API: Ядро не перезапускается

    Dev->>API: POST /devices\n{name: "ESP32 датчик CO2",\n adapter: "esp32_http",\n config: {ip: "192.168.1.50"}}
    API->>DB: INSERT Device {adapter: "esp32_http", ...} (ENT-1)
    API->>DB: INSERT Capability [power, sensor_co2] (ENT-2)
    API->>DB: INSERT EventLog {type: "device_registered"} (ENT-6)
    API-->>Dev: HTTP 201 {device_id: "abc123"}

    Dev->>API: POST /devices/abc123/commands\n{command: "get_sensor", value: "co2"}
    API->>NewAdapter: dispatch_command("abc123", "get_sensor", {value: "co2"})
    NewAdapter->>ESP: GET http://192.168.1.50/sensor/co2
    ESP-->>NewAdapter: {co2: 412, unit: "ppm"}
    NewAdapter-->>API: CommandResult {success: true, data: {co2: 412}}
    API->>DB: UPDATE Device.state {co2: 412} (ENT-1)
    API-->>Dev: HTTP 200 {co2: 412, unit: "ppm"}
```

### 5.4 Постусловия

- Новый адаптер зарегистрирован в реестре CNT-2 без перезапуска ядра.
- ESP32-устройство зарегистрировано: ENT-1 содержит запись с `adapter = "esp32_http"`.
- Возможности устройства описаны в ENT-2.
- Журнал ENT-6 содержит запись `type = "device_registered"`.
- Устройство доступно для управления и автоматизации через стандартный API.

### 5.5 Задействованные элементы

| Категория | Элементы |
|---|---|
| Сущности модели данных | ENT-1 (Device), ENT-2 (Capability), ENT-6 (EventLog) |
| Функциональные требования | FR-1 (регистрация устройства), FR-2 (команда), FR-8 (REST API) |
| Нефункциональные требования | **NFR-3** (расширяемость без изменения ядра), NFR-5 (простота установки) |
| Архитектурные компоненты | CNT-2, CNT-4, CNT-5 |

### 5.6 Ключевое наблюдение

Сценарий SC-4 является архитектурным доказательством NFR-3: новый тип устройства подключается исключительно через создание нового файла плагина. Ядро (CNT-2) не изменяется и не перезапускается. Это возможно при условии, что CNT-2 реализует реестр адаптеров с горячей загрузкой и строгим интерфейсом. Формализация этого интерфейса — обязательный элемент архитектурного дизайна.

---

## 6. Сводный анализ: сценарии и характеристики системы

### 6.1 Матрица покрытия

| ID | Название | FR | NFR | CNT |
|---|---|---|---|---|
| SC-1 | Включение чайника | FR-2, FR-3, FR-6, FR-7, FR-8 | NFR-1, NFR-4 | CNT-1, CNT-2, CNT-4, CNT-5 |
| SC-2 | Правило автоматизации | FR-3, FR-4, FR-5, FR-7 | NFR-1, NFR-2 | CNT-2, CNT-3, CNT-4, CNT-5 |
| SC-3 | Устройство недоступно | FR-2, FR-6, FR-7, FR-8 | NFR-1, NFR-2 | CNT-1, CNT-2, CNT-4, CNT-5 |
| SC-4 | Новый плагин-адаптер | FR-1, FR-2, FR-8 | NFR-3, NFR-5 | CNT-2, CNT-4, CNT-5 |

### 6.2 Выводы

**Производительность (NFR-1, BG-2).** SC-1 — основной измерительный сценарий. Анализ критического пути (BLE GATT Write — самый долгий шаг, ~200–300 мс) показывает, что при нормальных условиях NFR-1 выполнимо. SC-3 выявляет необходимость исключить сценарии с retry из числа измеряемых для NFR-1.

**Автономность (NFR-2, BG-4).** SC-2 полностью подтверждает автономную работу: весь цикл телеметрия → движок правил → команда не требует внешней сети. SC-3 дополнительно показывает, что даже при отказе устройства система продолжает работать и корректно ведёт журнал.

**Расширяемость (NFR-3).** SC-4 — единственный сценарий, покрывающий NFR-3. Он определяет конкретный контракт: наличие реестра адаптеров с hot-reload и формализованного интерфейса плагина. Без этих элементов NFR-3 недостижимо.

**Безопасность (NFR-4).** SC-1 и SC-3 показывают, что авторизация через Bearer-токен (ENT-7) применяется на всех входящих запросах к CNT-2. Движок правил (CNT-3) и SC-2 работают внутри хаба и не проходят через внешний API — это снижает поверхность атаки для автоматических действий.

**Журнал событий (FR-7).** Все четыре сценария порождают записи в ENT-6. Это подтверждает центральную роль EventLog как сквозной функции системы и обосновывает требования к его объёму и индексированию, выявленные в документе 05-data-model.md.

**FR-не покрытые сценариями.** FR-1 (регистрация устройства) покрыт только в SC-4 косвенно; FR-6 (полный список устройств в web-панели) покрыт частично в SC-1 и SC-3. Рекомендуется добавить SC-5 «Первый запуск: регистрация устройства» на следующей итерации.
