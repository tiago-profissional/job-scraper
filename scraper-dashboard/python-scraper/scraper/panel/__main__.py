"""python -m scraper.panel — sobe a API do painel em 127.0.0.1."""
import sys

import uvicorn

from scraper.panel.app import create_app
from scraper.panel.security import (
    HOST,
    PanelConfigError,
    database_banner,
    get_port,
    load_admin_token,
)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    try:
        app = create_app(load_admin_token())
    except PanelConfigError as err:
        print(f"Painel não iniciado: {err}")
        return 2

    port = get_port()
    print(f"Painel do scraper | http://{HOST}:{port}/admin | {database_banner()}", flush=True)
    # host fixo: não há opção para expor o painel na rede
    uvicorn.run(app, host=HOST, port=port, log_level="info", server_header=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
