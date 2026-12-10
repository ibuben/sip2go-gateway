# Протокол SIP2GO: TLS + Opus over WebSocket

Транспорт: **WebSocket over TLS** (WSS). Android инициирует исходящее TCP-соединение к серверу — NAT не мешает.

URL: `wss://calltg.c1.uz/ws/device`

## Подключение

1. Открыть WebSocket на `/ws/device`
2. Первое сообщение — JSON `register`:

```json
{
  "type": "register",
  "device_id": "uuid-from-web-configurator",
  "token": "secret-token-from-web-configurator",
  "fcm_token": "optional-firebase-token-for-push-wake"
}
```

3. Ответ сервера:

```json
{"type": "registered", "device_id": "...", "ok": true, "reconnect_grace_sec": 30}
```

Если при регистрации на устройстве уже есть активный звонок (WebSocket переподключился), сервер отправит:

```json
{
  "type": "call_resync",
  "call_id": "uuid",
  "caller": "1001",
  "called": "60",
  "outgoing": false,
  "state": "active"
}
```

`state`: `active` | `incoming` | `outgoing` | `ringing`

При ошибке:

```json
{"type": "error", "message": "invalid credentials"}
```

## Управляющие сообщения (JSON text frames)

### Сервер → клиент

**Входящий звонок:**
```json
{
  "type": "incoming_call",
  "call_id": "uuid",
  "caller": "1001",
  "called": "60"
}
```

**Звонок принят (медиа активно):**
```json
{"type": "call_accepted", "call_id": "uuid"}
```

**Звонок завершён:**
```json
{"type": "call_ended", "call_id": "uuid", "reason": "remote_hangup"}
```

`reason` может быть `reconnect_timeout` — WebSocket не восстановился в течение `CALL_RECONNECT_SECONDS`, SIP завершён сервером.

### Клиент → сервер

**Принять:**
```json
{"type": "accept", "call_id": "uuid"}
```

**Отклонить:**
```json
{"type": "reject", "call_id": "uuid"}
```

**Завершить:**
```json
{"type": "hangup", "call_id": "uuid"}
```

**Исходящий звонок (Android → SIP-сервер):**
```json
{"type": "dial", "number": "41"}
```

Ответ сервера:
```json
{"type": "dialing", "call_id": "uuid", "number": "41", "caller": "701"}
```

При гудках:
```json
{"type": "call_ringing", "call_id": "uuid"}
```

При ответе абонента — тот же `call_accepted`, что и для входящих.

**Keepalive:**
```json
{"type": "ping"}
```
→ `{"type": "pong"}`

**DTMF (IVR-меню во время активного звонка):**
```json
{"type": "dtmf", "call_id": "uuid", "digit": "1"}
```

`digit`: одна цифра `0`–`9`, `*` или `#`. Сервер передаёт тон в SIP через RFC2833.

## Аудио (binary frames)

Формат пакета:

```
[1 byte: 0x01][16 bytes: call_id UUID][N bytes: Opus payload]
```

- Кодек: **Opus**, mono, 8 kHz, VOIP mode
- Фрейм: 20 ms (160 samples PCM ↔ 1 Opus packet)
- Направление: двунаправленное во время активного звонка

### Задержка и джиттер

Аудио идёт по TCP: пакеты не теряются, но после каждой сетевой паузы приходят
пачкой. Чтобы задержка не накапливалась за звонок, обе стороны:

- **на приёме** держат адаптивный джиттер-буфер (`app/jitter_buffer.py`,
  `AdaptiveJitterBuffer.kt`): целевая глубина 40–200 мс по измеренному
  джиттеру, излишек сбрасывается пропуском кадров (сначала тихих, с
  кроссфейдом), при опустошении — Opus PLC; жёсткий потолок 400 мс;
- **в сокетах** обе стороны включают `TCP_NODELAY` и `TCP_NOTSENT_LOWAT`
  (4 КБ), шлюз ещё снижает порог буфера записи asyncio до 2 КБ, чтобы при
  зависании сети звук копился не в ядре, а в очередях приложения, где его
  можно выбросить;
- **на передаче** не копят устаревший звук: шлюз держит не больше 160 мс
  очереди на устройство, приложение не отправляет кадры, если в очереди
  OkHttp больше ~200 мс.

Формат пакетов не менялся: обновлённые шлюз и приложение совместимы со старыми версиями.

### Android (Kotlin) — декодирование

```kotlin
// header: type(1) + callId(16) + opus
val callId = UUID.nameUUIDFromBytes(payload.copyOfRange(1, 17))
val opus = payload.copyOfRange(17, payload.size)
```

## Nginx

```nginx
location /ws/device {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_set_header Host $host;
    proxy_read_timeout 86400;
    tcp_nodelay on;          # по умолчанию включено; не выключать
}
```

### Задержка на прокси

Между шлюзом и прокси соединение локальное, там шлюз сам выставляет
`TCP_NODELAY`, `TCP_NOTSENT_LOWAT` и маленький буфер записи. Но к телефону
данные отправляет уже nginx, и при зависании сети звук может скапливаться в
буфере ядра его сокета. nginx не умеет задавать `TCP_NOTSENT_LOWAT` на сокет,
поэтому рекомендуется включить его на сервере глобально:

```bash
echo 'net.ipv4.tcp_notsent_lowat = 16384' > /etc/sysctl.d/90-sip2go-latency.conf
sysctl --system
```

Это ограничивает только объём ещё *не отправленных* данных в каждом
TCP-сокете (16 КБ) и не уменьшает пропускную способность, поэтому безопасно и
для остальных сайтов на сервере.

#### Прокси в LXC-контейнере (Proxmox и др.)

У контейнера своё сетевое пространство имён, и `tcp_notsent_lowat` в нём
отдельный (ядро 4.15+). Настройка на хосте на nginx в контейнере **не влияет**,
задавать её нужно для самого контейнера. Исключение — контейнер без своей сети
(`lxc.net.0.type = none`): тогда настраивается хост.

Внутри контейнера `systemd-sysctl` при загрузке часто не срабатывает, и файл из
`/etc/sysctl.d/` может не примениться после перезапуска. Надёжнее задать
параметр в конфиге контейнера на хосте — LXC выставит его при каждом старте.

Proxmox — `/etc/pve/lxc/<ID>.conf` на хосте; обычный LXC —
`/var/lib/lxc/<имя>/config`:

```
lxc.sysctl.net.ipv4.tcp_notsent_lowat = 16384
```

Перезапустите контейнер и проверьте внутри него (должно быть `16384`):

```bash
sysctl net.ipv4.tcp_notsent_lowat
```

Применить сразу, без перезапуска, можно изнутри контейнера (root может менять
параметры `net.*` своего пространства имён даже в непривилегированном
контейнере):

```bash
sysctl -w net.ipv4.tcp_notsent_lowat=16384
```

## Push wake (battery saving)

Приложение может **не держать WebSocket постоянно**. Для входящих звонков:

1. Android регистрирует FCM-токен: `POST /api/device/push-token`
2. SIP-сервер → INVITE → шлюз отвечает **SIP 180 Ringing** и ждёт до **10 секунд**
3. Сервер шлёт **FCM high-priority data** → приложение просыпается и подключает WSS
4. После `register` сервер отправляет `incoming_call`
5. Если устройство не подключилось за 10 с — звонок отклоняется (480)

Переменные сервера (`.env`):

```
FIREBASE_CREDENTIALS_FILE=/path/to/service-account.json
CALL_HOLD_SECONDS=10
CALL_RECONNECT_SECONDS=10
```

## Поток звонка (push wake)

```
SIP server --SIP INVITE--> SIP2GO
              |-- SIP 180 (hold up to 10s)
              |-- FCM push --> Android wake
              |-- WSS register
              |-- incoming_call (JSON)
         Android accept
              |-- SIP 200 + Opus audio
```

## Поток звонка (always online)

```
SIP server --SIP/RTP--> SIP2GO (PJSIP endpoint)
                         |
                    incoming_call (JSON)
                         |
                    Android app
                         |
                    accept (JSON)
                         |
              Opus audio (binary) ↔ SIP/RTP
```

## Зависимости сервера

```bash
apt install libopus0 libopus-dev
pip install opuslib
```
