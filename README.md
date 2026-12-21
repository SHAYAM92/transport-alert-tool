# Tambaram ↔ Srivilliputhur Special Transport Alerts

This free-stack tool checks official Southern Railway, Tamil Nadu government,
TNSTC and SETC pages for special train/bus announcements. It saves alerts in
SQLite, shows them on a local web dashboard and can send them through a
Telegram bot.

## Requirements

- Python 3.10 or newer
- A Telegram bot token and target chat ID for optional notifications

## Dashboard setup

```powershell
cd transport-alert-tool
py -m venv .venv
.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
Copy-Item .env.example .env
```

The dashboard works without Telegram credentials. Keep the optional Telegram
variables commented in `.env` for now.

Start the tool:

```powershell
py app.py
```

Open `http://127.0.0.1:5000`. The monitor checks every 15 minutes by default.
Use **Check announcements now** for an immediate check.

## GitHub Actions automation

The included workflow runs the monitor twice daily at 04:00 and 16:00 UTC and
also supports manual runs from the repository's **Actions** tab. It generates
the dashboard from the SQLite database and deploys it to GitHub Pages.

For Telegram delivery, add these repository secrets under **Settings →
Secrets and variables → Actions**:

- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

The workflow caches the SQLite alert database so duplicate announcements are
not re-sent between runs. If Telegram secrets are not added, the workflow still
runs but notification status remains `Not configured`.

## Optional Telegram notifications

Create a Telegram bot with BotFather, then uncomment and set
`TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in `.env`. `TELEGRAM_CHAT_ID` can be
a user chat ID or a group chat ID. For multiple destinations, separate IDs with
commas.

Without Telegram credentials, the dashboard still records alerts; its
`Telegram` field shows `Not configured`.

## Source configuration

The default official pages are in `monitor.py`. To replace them, set
`SOURCES_JSON` to a JSON array:

```json
[{"name":"Southern Railway","url":"https://example.gov.in/"}]
```

The monitor reports source errors in the dashboard. It only records
announcements that contain a route endpoint, a transport type and a special
event/travel keyword.
