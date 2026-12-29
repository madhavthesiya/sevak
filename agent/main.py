"""The entry point Vercel and uvicorn look for: `uv run uvicorn main:app --port 8090`."""

from sevak_agent.app import create_app

app = create_app()
