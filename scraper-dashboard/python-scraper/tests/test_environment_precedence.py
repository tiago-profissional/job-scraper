import importlib
import os

import scraper.fetching.adzuna_client as adzuna_client
import scraper.settings as settings


def test_adzuna_client_uses_project_env_before_parent_env(tmp_path, monkeypatch):
    scraper_root = tmp_path / "python-scraper"
    scraper_root.mkdir()
    (scraper_root / ".env").write_text(
        "GEMINI_API_KEY=project-key\n",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text(
        "GEMINI_API_KEY=parent-key\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(settings, "SCRAPER_ROOT", scraper_root)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    importlib.reload(adzuna_client)

    assert os.environ["GEMINI_API_KEY"] == "project-key"
