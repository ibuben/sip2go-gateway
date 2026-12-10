# sip2go-gateway

**SIP server → mobile app** gateway: SIP/RTP toward the SIP server, then **WSS (TLS) + Opus** to the phone.

To the SIP server, SIP2GO looks like a normal SIP peer. The app keeps an outbound WebSocket connection, so phone-side NAT is not an issue. Any compatible SIP server can be used — how you configure it depends on your platform and is often done in its own web UI.

[Русский](README_ru.md)

```
SIP server ──SIP/RTP──► SIP2GO ──WSS + Opus──► mobile app
                              ▲
                         Web configurator
```

## Requirements

- Linux (Debian/Ubuntu)
- Python 3.11+
- `libopus` (codec)
- Built **PJSIP / pjsua2** (script below)
- TLS reverse proxy in front of the Web UI and WebSocket (nginx, Caddy, etc.)

## Install

```bash
apt install libopus0 libopus-dev python3-venv
cd /opt/sip2go   # or another directory

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
bash scripts/install-pjsua2.sh   # if pjsua2 is not built yet

cp .env.example .env
# set ADMIN_PASSWORD and SECRET_KEY; set PUBLIC_URL if needed
```

Manual run (smoke test):

```bash
./start.sh
```

### systemd

```bash
sudo bash scripts/install-service.sh
systemctl status sip2go
journalctl -u sip2go -f
```

## Updating

Settings (`.env`), the database (`data/`), `venv/` and
`firebase-service-account.json` are not in git, so updating leaves them alone.
The commands assume `/opt/sip2go` is a git clone of this repository.

1. Back up (for rollback):

   ```bash
   tar czf /root/sip2go-backup-$(date +%F).tgz -C /opt sip2go --exclude=sip2go/venv
   ```

2. Make sure nobody edited code on the server — `git status` should be clean
   (otherwise keep the edits with `git stash`):

   ```bash
   cd /opt/sip2go && git status
   ```

3. Pull the update:

   ```bash
   cd /opt/sip2go && git pull --ff-only
   ```

   To install a specific branch (e.g. to test it before merging):

   ```bash
   cd /opt/sip2go && git fetch origin BRANCH && git checkout -B BRANCH FETCH_HEAD
   ```

4. Update dependencies — always safe; a no-op if `requirements.txt` did not
   change (the built pjsua2 is not touched):

   ```bash
   cd /opt/sip2go && ./venv/bin/pip install -r requirements.txt
   ```

5. If the update changed `sip2go.service`, reinstall the unit:

   ```bash
   sudo bash /opt/sip2go/scripts/install-service.sh
   ```

6. Restart and check:

   ```bash
   systemctl restart sip2go
   journalctl -u sip2go -n 50 | grep -i "version\|error\|traceback"
   ```

   The log should show `SIP2GO version …`; the same version is in the Web UI
   footer and at `/api/version`. **modified** means the code on the server
   differs from the commit.

A restart drops active calls; the apps reconnect on their own — update at a
quiet time.

**Rollback** — go back to the previous commit or branch and restart:

```bash
cd /opt/sip2go && git log --oneline -5
```

```bash
cd /opt/sip2go && git checkout PREVIOUS_COMMIT && systemctl restart sip2go
```

**Install without git** (files copied by hand): download the branch archive
and unpack it over the install — `.env`, `data/` and `venv/` are not in the
archive and are not overwritten. Then steps 4–6.

```bash
curl -L -o /tmp/sip2go.tgz https://github.com/ibuben/sip2go-gateway/archive/refs/heads/main.tar.gz
```

```bash
tar xzf /tmp/sip2go.tgz -C /opt/sip2go --strip-components=1
```

## Configuration

Most settings are managed in the **Web UI** (Basic Auth from `.env`: `ADMIN_USERNAME` / `ADMIN_PASSWORD`).

1. Set the gateway public HTTPS URL (`PUBLIC_URL`) — the app WebSocket URL (`wss://…`) is derived from it.
2. Configure SIP in the Web UI and on your SIP server (see below).
3. Create a device mapping for the target number/endpoint.
4. Give the app `device_id` and `device_token` (or the QR from the configurator).
5. Route the desired calls on the SIP server toward SIP2GO.

Bootstrap variables are listed in [`.env.example`](.env.example). The `data/` directory and SQLite database are created on first start and are not tracked in git.

### Connecting to the SIP server

Pick whichever mode fits your setup — both are configured in the gateway Web UI and on the SIP server side:

| Mode | Typical use |
|------|-------------|
| **IP-trusted trunk** (`auth_mode=ip`, no REGISTER) | Route a whole number pool to the gateway; the SIP server trusts SIP2GO by IP |
| **Registered endpoint** (`auth_mode=password` + SIP REGISTER) | Classic SIP account: the gateway registers to the SIP server with username/password |

How you create that trunk or endpoint on your SIP server is up to the platform admin (often via its web UI). This repository does not ship server-specific sample configs.

## Push (waking the app)

To wake the phone for an incoming call while the app is in the background, the gateway sends a push via **Push Relay**.

- Default URL: `https://my.s2g.uz`
- The vendor provides the API key — paste it in the Web UI (or set `PUSH_RELAY_API_KEY` in `.env`)

Without an API key, push is disabled; the app still receives calls when its WebSocket is already connected.

## Useful commands

```bash
systemctl restart sip2go
systemctl status sip2go
journalctl -u sip2go -f
```

## License

Copyright (C) 2026 eXUnity LAB.

Developed by **eXUnity LAB** in 2026.

Source repository: [github.com/ibuben/sip2go-gateway](https://github.com/ibuben/sip2go-gateway)

This program is free software: you can redistribute it and/or modify it under the terms of the [GNU Affero General Public License](LICENSE) as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.

This program is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General Public License for more details.
