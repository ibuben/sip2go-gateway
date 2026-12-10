# sip2go-gateway

Шлюз **SIP-сервер → мобильное приложение**: SIP/RTP на стороне SIP-сервера, дальше — **WSS (TLS) + Opus**.

Со стороны SIP-сервера SIP2GO выглядит как обычный SIP-узел. Приложение само держит исходящее WebSocket-соединение — NAT на стороне телефона не мешает. Подойдёт любой совместимый SIP-сервер; конкретные настройки зависят от вашей платформы и чаще всего задаются в её веб-интерфейсе.

[English](README.md)

```
SIP-сервер ──SIP/RTP──► SIP2GO ──WSS + Opus──► мобильное приложение
                              ▲
                        Web-конфигуратор
```

## Требования

- Linux (Debian/Ubuntu)
- Python 3.11+
- `libopus` (для кодека)
- Собранный **PJSIP / pjsua2** (скрипт ниже)
- Reverse proxy с TLS перед Web UI и WebSocket (nginx/Caddy и т.п.)

## Установка

```bash
apt install libopus0 libopus-dev python3-venv
cd /opt/sip2go   # или другой каталог

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
bash scripts/install-pjsua2.sh   # если pjsua2 ещё не собран

cp .env.example .env
# задайте ADMIN_PASSWORD и SECRET_KEY, при необходимости PUBLIC_URL
```

Запуск вручную (проверка):

```bash
./start.sh
```

### systemd

```bash
sudo bash scripts/install-service.sh
systemctl status sip2go
journalctl -u sip2go -f
```

## Обновление

Настройки (`.env`), база (`data/`), `venv/` и `firebase-service-account.json`
не входят в git, обновление их не трогает. Команды ниже — для установки в
`/opt/sip2go`, которая является git-клоном репозитория.

1. Резервная копия (на случай отката):

   ```bash
   tar czf /root/sip2go-backup-$(date +%F).tgz -C /opt sip2go --exclude=sip2go/venv
   ```

2. Проверьте, что код на сервере не правили вручную — `git status` должен
   быть пустым (иначе сохраните правки: `git stash`):

   ```bash
   cd /opt/sip2go && git status
   ```

3. Заберите обновления:

   ```bash
   cd /opt/sip2go && git pull --ff-only
   ```

   Чтобы поставить конкретную ветку (например, для проверки до слияния):

   ```bash
   cd /opt/sip2go && git fetch origin ИМЯ_ВЕТКИ && git checkout -B ИМЯ_ВЕТКИ FETCH_HEAD
   ```

4. Обновите зависимости — безопасно запускать всегда, без изменений в
   `requirements.txt` ничего не произойдёт (собранный pjsua2 не затрагивается):

   ```bash
   cd /opt/sip2go && ./venv/bin/pip install -r requirements.txt
   ```

5. Если в обновлении менялся `sip2go.service`, переустановите unit-файл:

   ```bash
   sudo bash /opt/sip2go/scripts/install-service.sh
   ```

6. Перезапустите и проверьте:

   ```bash
   systemctl restart sip2go
   journalctl -u sip2go -n 50 | grep -i "version\|error\|traceback"
   ```

   В логе должна быть строка `SIP2GO version …`; та же версия видна в подвале
   Web UI и в `/api/version`. Пометка **modified** означает, что код на
   сервере отличается от коммита.

Активные звонки при перезапуске обрываются, а приложения переподключаются
сами — обновляйте в спокойное время.

**Откат** — вернуться на предыдущий коммит или ветку и перезапустить:

```bash
cd /opt/sip2go && git log --oneline -5
```

```bash
cd /opt/sip2go && git checkout ПРЕДЫДУЩИЙ_КОММИТ && systemctl restart sip2go
```

**Установка без git** (файлы скопированы вручную): скачайте архив ветки и
разверните поверх — `.env`, `data/` и `venv/` в архив не входят и не
затрутся. Затем шаги 4–6.

```bash
curl -L -o /tmp/sip2go.tgz https://github.com/ibuben/sip2go-gateway/archive/refs/heads/main.tar.gz
```

```bash
tar xzf /tmp/sip2go.tgz -C /opt/sip2go --strip-components=1
```

## Настройка

Большинство параметров задаётся в **Web UI** (Basic Auth из `.env`: `ADMIN_USERNAME` / `ADMIN_PASSWORD`).

1. Укажите публичный HTTPS-URL шлюза (`PUBLIC_URL`) — от него строится `wss://…` для приложения.
2. Настройте SIP в Web UI и на своём SIP-сервере (см. ниже).
3. Создайте устройство (mapping) на нужный номер/endpoint.
4. Выдайте приложению `device_id` и `device_token` (или QR из конфигуратора).
5. На SIP-сервере направьте нужные вызовы на SIP2GO.

Bootstrap-переменные — в [`.env.example`](.env.example). Каталог `data/` и SQLite-база создаются при первом запуске автоматически и в git не входят.

### Подключение к SIP-серверу

Выберите удобный вам способ — оба настраиваются в Web UI шлюза и на стороне SIP-сервера:

| Способ | Когда удобен |
|--------|----------------|
| **Транк с доверием по IP** (`auth_mode=ip`, без REGISTER) | Маршрутизация целого пула номеров на шлюз; SIP-сервер доверяет IP SIP2GO |
| **Endpoint с регистрацией** (`auth_mode=password` + SIP REGISTER) | Классический SIP-аккаунт: шлюз регистрируется на SIP-сервере логином/паролем |

Как именно завести транк или endpoint на вашем SIP-сервере — решает администратор платформы (часто через её веб-интерфейс). Готовых конфигов под конкретный сервер в репозитории нет.

## Push (пробуждение приложения)

Чтобы входящий звонок разбудил телефон в фоне, шлюз отправляет push через **Push Relay**.

- URL по умолчанию: `https://my.s2g.uz`
- API key выдаёт поставщик — вставьте в Web UI (или `PUSH_RELAY_API_KEY` в `.env`)

Без API key push не работает; само приложение при открытом WebSocket звонки принимает и так.

## Полезные команды

```bash
systemctl restart sip2go
systemctl status sip2go
journalctl -u sip2go -f
```

## Лицензия

Copyright (C) 2026 eXUnity LAB.

Разработано в **eXUnity LAB** в 2026 году.

Репозиторий исходников: [github.com/ibuben/sip2go-gateway](https://github.com/ibuben/sip2go-gateway)

Эта программа — свободное ПО: вы можете распространять и/или изменять её на условиях [GNU Affero General Public License](LICENSE) версии 3 (или любой более поздней), опубликованной Free Software Foundation.

Программа распространяется в надежде, что она будет полезна, но БЕЗ КАКИХ-ЛИБО ГАРАНТИЙ; даже без подразумеваемых гарантий КОММЕРЧЕСКОЙ ЦЕННОСТИ или ПРИГОДНОСТИ ДЛЯ КОНКРЕТНОЙ ЦЕЛИ. Подробности — в тексте GNU Affero General Public License.
