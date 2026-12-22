"""Settings, read from environment variables (see .env.example)."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from twiggy.genie.settings import GenieSettings


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///twiggy.db"
    public_url: str = "http://localhost:8000"
    allowed_hosts: tuple[str, ...] = ()
    # True only behind a proxy that overwrites X-Forwarded-For (Vercel does).
    # Otherwise a caller could fake its IP and skip the rate limit.
    trust_proxy: bool = False
    # Seconds after placing: accepted, preparing, out for delivery, delivered.
    order_thresholds: tuple[int, ...] = (20, 60, 150, 270)
    # The built web app. Pages are served only if it has an index.html.
    web_dist: str = str(Path(__file__).parent.parent / "web" / "dist")
    genie: GenieSettings = field(default_factory=GenieSettings)

    @classmethod
    def from_env(cls) -> "Settings":
        hosts = os.getenv("ALLOWED_HOSTS", "")
        thresholds = os.getenv("ORDER_STATUS_SECONDS")
        # Vercel's own variables, never anything a request says. VERCEL_URL is this deployment;
        # in production, people use the project's production domain.
        vercel = {}
        if os.getenv("VERCEL"):
            names = ("VERCEL_PROJECT_PRODUCTION_URL", "VERCEL_BRANCH_URL", "VERCEL_URL")
            vercel = {name: os.environ[name] for name in names if os.getenv(name)}
        main = "VERCEL_PROJECT_PRODUCTION_URL" if os.getenv("VERCEL_ENV") == "production" else "VERCEL_URL"
        public_url = os.getenv("PUBLIC_URL") or (f"https://{vercel[main]}" if main in vercel else cls.public_url)
        allowed = [h.strip() for h in hosts.split(",") if h.strip()] + list(vercel.values())
        return cls(
            database_url=os.getenv("DATABASE_URL") or cls.database_url,
            public_url=public_url.rstrip("/"),
            allowed_hosts=tuple(dict.fromkeys(allowed)),
            trust_proxy=bool(os.getenv("VERCEL") or os.getenv("TRUST_PROXY")),
            order_thresholds=(
                tuple(int(s) for s in thresholds.split(",")) if thresholds else cls.order_thresholds
            ),
            genie=GenieSettings.from_env(),
        )

    def mcp_hosts(self) -> list[str]:
        """Host headers /mcp accepts. Anything else gets 421."""
        public = urlsplit(self.public_url).netloc
        local = ["localhost", "localhost:*", "127.0.0.1", "127.0.0.1:*"]
        return local + [public, *self.allowed_hosts]

    def mcp_origins(self) -> list[str]:
        local = ["http://localhost", "http://localhost:*", "http://127.0.0.1", "http://127.0.0.1:*"]
        return local + [self.public_url] + [f"https://{h}" for h in self.allowed_hosts]
