# Ψ Psi Switch

A tiny multi-exit IP rotator with a Telegram control panel, built for a
1-core / 1 GB VPS.


## What it does

- Pools several SOCKS5 exits (e.g. Psiphon tunnels via
  [PsiRoute](https://github.com/icubaby/PsiRoute), one per country) behind a
  single local SOCKS5 endpoint.
- **Sticky rotation:** every new connection uses one exit for a fixed window
  (default 3 minutes), then the pool moves to the next country. Open
  connections are never cut.
- **Pre-test before switching:** the candidate exit must pass a real, timed
  connection test (< 3s) before the switch happens. Failures are skipped; if
  no exit passes, it stays put and retries in 30s.
- **Retry on refusal:** if an exit refuses a destination, the connection is
  silently retried through the other exits (two rounds) before failing.
- **Fail-closed:** if every exit is down, connections fail — traffic never
  falls back to the server's own IP.
- **Telegram control panel:** switch now, jump to a country, status card with
  timer bar, rotation interval (1/2/3/5 min), pause/resume, test-all-exits
  latency with fastest-exit jump, exit-IP lookup. Allowlisted users only.
  Colored inline buttons and animated-emoji capture included.

## Architecture

```
client ──▶ Xray/3x-ui inbound ──▶ psi_rotator (127.0.0.1:10809, SOCKS5)
                                      │  one exit per time window
                                      ├─▶ DE exit (127.0.0.1:42101)
                                      ├─▶ GB exit (127.0.0.1:42104)
                                      ├─▶ NL exit (127.0.0.1:42102)
                                      ├─▶ FR exit (127.0.0.1:42105)
                                      ├─▶ CH exit (127.0.0.1:42107)
                                      └─▶ SE exit (127.0.0.1:42108)

Telegram ──▶ psi_bot ──▶ control API (127.0.0.1:10812)
```

Any SOCKS5 exits work — edit `UPSTREAMS` in `psi_rotator.py`. Point an
Xray outbound (`protocol: socks`, `127.0.0.1:10809`) at the rotator and route
your inbound to it.

## Install

```bash
sudo install -m 755 psi_rotator.py psi_bot.py /usr/local/bin/
sudo cp systemd/*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now psi-rotator
```

Telegram bot (create one with @BotFather first):

```bash
printf 'BOT_TOKEN=%s\nALLOWED_IDS=\n' 'YOUR_TOKEN' | sudo tee /etc/psi-bot.env
sudo chmod 600 /etc/psi-bot.env
sudo systemctl enable --now psi-bot
```

Send `/start` to the bot — it replies with your Telegram ID. Put that ID in
`ALLOWED_IDS` in `/etc/psi-bot.env` and restart `psi-bot`. Only allowlisted
IDs can command it.

## Control API (loopback only)

| Endpoint | Effect |
|---|---|
| `GET /status` | current/next exit, timer, health |
| `POST /switch` | pre-test + jump to next exit |
| `POST /goto?cc=FR` | pre-test + jump to a country |
| `POST /interval?seconds=180` | set rotation interval |
| `POST /pause` / `POST /resume` | pause/resume auto-rotation |
| `POST /testall` | latency-test every exit |

`SIGUSR1` to the rotator also triggers a switch.

## Notes

- Python 3 standard library only. ~15 MB RAM per service.
- The control API and SOCKS endpoint bind to loopback only. Keep them there.
- Never commit a real bot token — `.env.example` shows the shape only.

## License

MIT
