# Hermes Session Manager

Web UI for browsing, searching, trimming, and saving Hermes Agent session chats.

Reads session data directly from `~/.hermes/sessions/` on the local machine.

## Quick Start

```bash
python3 server.py
```

Then open **http://localhost:3015** in your browser.

Or use the launcher script:

```bash
./launch.sh
```

## Features

- Browse all Hermes Agent sessions
- Search by session name or model
- Sort by date, name, or model
- Inspect full conversation history
- Trim sessions (remove messages)
- Save trimmed sessions

## Requirements

- Python 3.8+
- No external dependencies (stdlib only)
- Hermes Agent installed (reads from `~/.hermes/sessions/`)

## Port

Default: **3015**. Edit `PORT` in `server.py` to change.
