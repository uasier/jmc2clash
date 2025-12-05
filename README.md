# Just My Socks to Clash Converter

This repo contains a lightweight Flask service that converts a Just My Socks (JMS) subscription (supporting both `ss://` and `vmess://` nodes) into a Clash-compatible YAML configuration.

## Setup

This project tracks dependencies in `pyproject.toml` and relies on [uv](https://docs.astral.sh/uv/) for Python version management and installation speed.

```bash
# Install (or update) a compatible Python version (>=3.9)
uv python install 3.11

# Create/update the local virtual environment and install dependencies
uv sync

# (Optional) activate the environment for an interactive shell
source .venv/bin/activate
```

## Usage

Start the service locally:

```bash
FLASK_APP=app.py uv run flask run --host=0.0.0.0 --port=5000
```

Then invoke the `/convert` endpoint with your JMS subscription URL as a query parameter:


If you cannot easily URL-encode, temporarily replace `&` with `|` before sending (the service converts `|` back to `&`).

```bash
https://localhost:5000/convert?url=https://jmssub.net/members/getsub.php?service=xxxxxx|id=xxxxxxxxxx
```

The endpoint responds with Clash YAML (including both Shadowsocks and VMess proxies) that can be imported directly or hosted as a Clash subscription URL.
