"""Схемы обращения в поддержку.

Браузер присылает только то, что знает пользователь и страница (`TicketSubmission`).
Сведения о продукте — код, версию, commit, окружение — подставляет сервер из своих
настроек: клиенту их доверять нельзя, иначе любое обращение можно выдать за чужой продукт.

Итоговый документ (`build_ticket`) соответствует `ticket-schema.json` версии 1.0.
"""

import re
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import SplitResult, urlsplit

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.config import Settings

SCHEMA_VERSION = "1.0"

_ENVIRONMENTS = {"local": "dev", "staging": "stage", "production": "prod"}


# У файлов скриптов сохраняется имя: оно нужно для разбора. Каталоги отбрасываются —
# в адресах CDN среди них бывает подпись или токен.
_SCRIPT_SUFFIXES = (".js", ".mjs")
_URL_IN_TEXT = re.compile(r"https?://[^\s\"'<>()]+", re.IGNORECASE)


def _origin(parts: SplitResult) -> str:
    """Схема, хост и порт. Логин и пароль перед «@» отбрасываются."""
    host = parts.hostname
    if parts.scheme not in ("http", "https") or not host:
        raise ValueError("ожидается адрес http(s)")
    if ":" in host:
        host = f"[{host}]"  # IPv6
    port = f":{parts.port}" if parts.port is not None else ""
    return f"{parts.scheme}://{host}{port}"


def strip_page_url(value: str) -> str:
    """Оставляет от адреса страницы только схему и хост.

    Токены, ключи приглашений и персональные данные встречаются в любой другой части
    адреса — в параметрах, в пути (`/invite/КЛЮЧ`), перед «@», — и надёжно отличить их
    от безобидного пути нельзя.
    """
    return _origin(urlsplit(value))


def strip_source_url(value: str) -> str:
    """Адрес источника ошибки: у файла скрипта остаётся имя, остальной путь отбрасывается.

    У ошибки во встроенном скрипте источник — адрес самой страницы, поэтому для него
    действует то же правило, что и для страницы.
    """
    parts = urlsplit(value)
    origin = _origin(parts)
    name = parts.path.rsplit("/", 1)[-1]
    return f"{origin}/{name}" if name.lower().endswith(_SCRIPT_SUFFIXES) else origin


def strip_urls_in_text(value: str) -> str:
    """Сокращает до хоста адреса внутри сообщения об ошибке."""

    def replace(match: re.Match[str]) -> str:
        try:
            return strip_page_url(match.group())
        except ValueError:
            return "[адрес]"

    return _URL_IN_TEXT.sub(replace, value)


class ClientError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=500)
    source: str | None = Field(default=None, max_length=300)
    line: int | None = Field(default=None, ge=0)
    at: datetime | None = None

    @field_validator("message")
    @classmethod
    def _strip_message(cls, value: str) -> str:
        return strip_urls_in_text(value)

    @field_validator("source")
    @classmethod
    def _strip_source(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return strip_source_url(value)
        except ValueError:
            # Не адрес http(s) — пользы для разбора нет, а содержимое непредсказуемо.
            return None


class TicketSubmission(BaseModel):
    """Что присылает виджет. Лишние поля отклоняются."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind_by_user: Literal["bug", "idea", "question", "other"]
    text: str = Field(min_length=1, max_length=5000)
    page_url: str | None = Field(default=None, max_length=2000)
    locale: str | None = Field(default=None, max_length=16)
    email: EmailStr | None = None
    name: str | None = Field(default=None, max_length=100)
    errors: list[ClientError] = Field(default_factory=list, max_length=20)
    consent_pd: Literal[True]
    # Ловушка для ботов: поле скрыто от человека, заполненное — признак автоматической отправки.
    website: str | None = Field(default=None, max_length=200)

    @field_validator("consent_pd", mode="before")
    @classmethod
    def _explicit_consent(cls, value):
        if value is not True:
            raise ValueError("Требуется явное согласие")
        return value

    @field_validator("page_url")
    @classmethod
    def _strip_page_url(cls, value: str | None) -> str | None:
        return strip_page_url(value) if value else None


class TicketAccepted(BaseModel):
    status: Literal["accepted"] = "accepted"
    ticket_id: str | None = None


def build_ticket(
    submission: TicketSubmission,
    settings: Settings,
    user_agent: str | None,
    now: datetime | None = None,
) -> dict:
    """Собирает документ обращения по контракту ticket-schema 1.0 (блок intake)."""
    now = now or datetime.now(UTC)
    stamp = now.isoformat().replace("+00:00", "Z")

    product: dict = {
        "code": settings.support_product_code,
        "version": settings.support_product_version,
        "environment": _ENVIRONMENTS[settings.environment],
    }
    if settings.support_commit:
        product["commit"] = settings.support_commit

    intake: dict = {
        "product": product,
        "channel": "widget",
        "kind_by_user": submission.kind_by_user,
        "text": submission.text,
        "consent": {
            "pd_processing": True,
            "screenshot": False,
            "policy_version": settings.support_policy_version,
            "given_at": stamp,
        },
        "received_at": stamp,
    }
    if submission.page_url:
        intake["page_url"] = submission.page_url
    if user_agent:
        intake["user_agent"] = user_agent[:400]
    if submission.locale:
        intake["locale"] = submission.locale

    user = {k: v for k, v in (("email", submission.email), ("name", submission.name)) if v}
    if user:
        intake["user"] = user

    if submission.errors:
        intake["context"] = {
            "errors": [e.model_dump(mode="json", exclude_none=True) for e in submission.errors]
        }

    return {"schema_version": SCHEMA_VERSION, "intake": intake}
