"""Конфигурация приложения.

Все настройки читаются из переменных окружения — в коде нет ни одного секрета.
См. .env.example и docs/SECURITY.md.
"""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Значение-заглушка для локальной разработки. В production запрещено (см. get_settings).
INSECURE_DEFAULT_SECRET = "dev-only-insecure-secret-change-me-before-deploy"  # noqa: S105

# RFC 7518 §3.2: для HMAC-SHA256 ключ должен быть не короче длины хеша, то есть 32 байта.
MIN_SECRET_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "DoverAI Starter"
    environment: Literal["local", "staging", "production"] = "local"
    debug: bool = False

    # База данных. В тестах подменяется на SQLite (см. tests/conftest.py).
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/app"

    # Секрет для подписи JWT. Значение по умолчанию работает только локально:
    # в production приложение не стартует, пока не задан настоящий SECRET_KEY.
    secret_key: str = Field(default=INSECURE_DEFAULT_SECRET, min_length=MIN_SECRET_LENGTH)
    access_token_ttl_minutes: int = 60

    # CORS: список источников через запятую, пусто — запросы с других origin запрещены.
    cors_origins: str = ""

    # Поддержка (support-kit, см. docs/SUPPORT.md). Выключена, пока продукт не подключён.
    support_email: bool = True
    support_diagnostics: bool = True
    support_warning: str = ""
    support_consent_label: str = "Согласен на обработку данных обращения"
    support_success: str = "Обращение принято, номер {id}. Ответим на почту."
    support_require_id: bool = False
    support_enabled: bool = False
    # Код продукта по конвенции студии (UPPER-CASE); версия и commit подставляются при сборке.
    support_product_code: str = Field(default="STARTER", pattern=r"^[A-Z][A-Z0-9-]{1,23}$")
    support_product_version: str = "0.1.0"
    support_commit: str = ""
    # Хаб поддержки. Пусто — обращения только пишутся в лог без содержимого (локальная разработка).
    support_hub_url: str = ""
    support_hub_key: str = ""
    support_hub_timeout_seconds: float = 5.0
    # Лимит обращений с одного адреса: не больше N за окно в секундах.
    support_rate_limit: int = 5
    support_rate_window_seconds: int = 600
    # Версия политики данных, на которую пользователь даёт согласие.
    support_policy_version: str = "1.0"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    """Настройки кешируются: файл окружения читается один раз за процесс."""
    settings = Settings()
    if settings.is_production and settings.secret_key == INSECURE_DEFAULT_SECRET:
        raise RuntimeError(
            "SECRET_KEY не задан в production. Установите переменную окружения SECRET_KEY."
        )
    return settings
