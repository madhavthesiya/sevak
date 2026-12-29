"""Settings, read from the environment once at start-up."""

import os
from dataclasses import dataclass, field

LOCAL_DATABASE = "postgresql://sevak_agent:sevak-agent-dev-only@127.0.0.1:5432/sevak_db"


@dataclass(frozen=True)
class Settings:
    sevak_api_url: str
    # repr=False: a settings object that ends up in a log or an error page must not show its secrets.
    database_url: str = field(repr=False)
    model: str
    groq_key: str = field(default="", repr=False)
    gemini_key: str = field(default="", repr=False)
    # Sent to the SEVAK API so each customer gets their own rate limit there.
    agent_secret: str = field(default="", repr=False)
    allowed_origins: tuple[str, ...] = ("http://localhost:5173",)
    # Requests to the AI service per day, for all customers together. Keep it below the free quota.
    daily_requests: int = 400
    messages_per_hour: int = 20

    @staticmethod
    def from_environment() -> "Settings":
        env = os.environ
        origins = env.get("SEVAK_AGENT_ORIGINS", "http://localhost:5173")
        return Settings(
            sevak_api_url=env.get("SEVAK_API_URL", "http://localhost:8080").rstrip("/"),
            database_url=env.get("SEVAK_AGENT_DATABASE_URL", LOCAL_DATABASE),
            model=env.get("SEVAK_AGENT_MODEL", "gemini:gemini-3.5-flash-lite"),
            groq_key=env.get("SEVAK_AGENT_GROQ_KEY", ""),
            gemini_key=env.get("SEVAK_AGENT_GEMINI_KEY", ""),
            agent_secret=env.get("SEVAK_AGENT_SECRET", ""),
            allowed_origins=tuple(o.strip().rstrip("/") for o in origins.split(",") if o.strip()),
            daily_requests=int(env.get("SEVAK_AGENT_DAILY_REQUESTS", "400")),
            messages_per_hour=int(env.get("SEVAK_AGENT_MESSAGES_PER_HOUR", "20")),
        )
