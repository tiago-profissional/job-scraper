"""Token de admin, filtro de segredos e identificação do banco (nunca a senha)."""
import os
import re
from secrets import compare_digest

from fastapi import Header, HTTPException

from scraper.settings import get_api_key
from scraper.storage.mysql_store import database_target

HOST = "127.0.0.1"  # fixo: o painel não aceita outro endereço
DEFAULT_PORT = 8765
ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
MIN_TOKEN_LENGTH = 24
MAX_ERROR_LENGTH = 2000

_SECRET_NAME = re.compile(r"(KEY|TOKEN|PASSWORD|SECRET)", re.IGNORECASE)
_SECRET_QUERY = re.compile(
    r"(?i)\b([\w-]*(?:key|token|password|secret)[\w-]*)=[^&\s'\"]+"
)


class PanelConfigError(RuntimeError):
    pass


def load_admin_token() -> str:
    token = get_api_key("ADMIN_TOKEN")
    if not token or len(token) < MIN_TOKEN_LENGTH:
        raise PanelConfigError(
            f"ADMIN_TOKEN ausente ou curto: defina no .env um valor de pelo menos "
            f"{MIN_TOKEN_LENGTH} caracteres."
        )
    return token


def get_port() -> int:
    raw = os.getenv("PANEL_PORT", "").strip()
    return int(raw) if raw.isdigit() and 1024 <= int(raw) <= 65535 else DEFAULT_PORT


def redact(text: str) -> str:
    """Troca por *** os valores de chaves/senhas do ambiente e `chave=valor` em URLs."""
    for name, value in os.environ.items():
        if _SECRET_NAME.search(name) and len(value) >= 4:
            text = text.replace(value, "***")
    return _SECRET_QUERY.sub(r"\1=***", text)


def safe_error(err: BaseException) -> str:
    message = redact(f"{type(err).__name__}: {err}")
    return message[:MAX_ERROR_LENGTH]


def database_banner() -> str:
    host, port, name = database_target()
    banner = f"banco: {host}:{port}/{name}"
    if host != "127.0.0.1":
        banner += "  (ATENÇÃO: não é um banco local)"
    return banner


def make_token_check(token: str):
    expected = token.encode("utf-8")

    def require_token(authorization: str | None = Header(default=None)) -> None:
        scheme, _, value = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not compare_digest(
            value.strip().encode("utf-8"), expected
        ):
            raise HTTPException(
                status_code=401,
                detail="Token de admin ausente ou inválido.",
                headers={"WWW-Authenticate": "Bearer"},
            )

    return require_token
