import os
from pathlib import Path

from dotenv import load_dotenv

SCRAPER_ROOT = Path(__file__).resolve().parents[1]


def load_environment(env_file: Path | None = None) -> None:
    if env_file is not None:
        load_dotenv(env_file, override=False)
        return

    for path in (
        SCRAPER_ROOT / ".env",
        SCRAPER_ROOT.parent / ".env",
        SCRAPER_ROOT.parent / ".env.local",
        SCRAPER_ROOT.parent.parent / ".env",
    ):
        load_dotenv(path, override=False)


def get_api_key(name: str) -> str | None:
    value = os.getenv(name)
    return value.strip() if value and value.strip() else None


load_environment()
