"""Доставка обращения в хаб поддержки.

Хаб — общая для нескольких продуктов служба приёма: он присваивает обращению номер
и кладёт его в очередь. Продукт знает только адрес хаба и свой ключ.
"""

import logging
from typing import Protocol
from urllib.parse import urlsplit

import httpx

from app.config import Settings

logger = logging.getLogger("app.support")


class HubUnavailableError(Exception):
    """Хаб не принял обращение: недоступен, ответил ошибкой или не уложился во время."""


class HubOfflineError(HubUnavailableError):
    """Документ точно не принят: нет соединения или воркер отказал в доступе."""


class Forwarder(Protocol):
    def send(self, ticket: dict) -> str | None:
        """Передаёт обращение; возвращает номер, присвоенный хабом, если он есть."""


class LogOnlyForwarder:
    """Для локальной разработки: хаба нет, обращение никуда не уходит.

    В лог пишутся только служебные сведения — без текста, адреса почты и имени.
    """

    def send(self, ticket: dict) -> str | None:
        intake = ticket["intake"]
        logger.info(
            "Обращение принято без хаба: продукт=%s, вид=%s, длина текста=%d",
            intake["product"]["code"],
            intake["kind_by_user"],
            len(intake["text"]),
        )
        return None


class HttpForwarder:
    def __init__(self, url: str, key: str, timeout: float, transport=None) -> None:
        self._url = url
        self._key = key
        self._timeout = timeout
        self._transport = transport  # подменяется в тестах

    def send(self, ticket: dict) -> str | None:
        try:
            with httpx.Client(
                timeout=self._timeout,
                transport=self._transport,
                trust_env=False,
            ) as client:
                response = client.post(
                    self._url,
                    json=ticket,
                    headers={"Authorization": f"Bearer {self._key}"},
                )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            logger.warning("Ошибка поддержки: %s", type(exc).__name__)
            raise HubOfflineError() from exc
        except httpx.HTTPError as exc:
            logger.warning("Ошибка поддержки: %s", type(exc).__name__)
            raise HubUnavailableError(type(exc).__name__) from exc

        if not 200 <= response.status_code < 300:
            logger.warning("Ошибка поддержки: HTTP %d", response.status_code)
            if response.status_code in (401, 403):
                raise HubOfflineError()
            raise HubUnavailableError(f"хаб ответил {response.status_code}")

        try:
            data = response.json()
            ticket_id = data.get("ticket_id") if isinstance(data, dict) else None
        except ValueError:
            ticket_id = None
        return ticket_id if isinstance(ticket_id, str) else None


def make_forwarder(settings: Settings) -> Forwarder:
    if settings.support_hub_url:
        if not settings.support_hub_key:
            raise RuntimeError("SUPPORT_HUB_URL задан без SUPPORT_HUB_KEY")
        # С обращением уходят ключ продукта и персональные данные: без шифрования — только локально.
        parts = urlsplit(settings.support_hub_url)
        allowed = ("https", "http") if settings.environment == "local" else ("https",)
        if parts.scheme not in allowed or not parts.hostname:
            raise RuntimeError("SUPPORT_HUB_URL должен быть полным адресом https://")
        return HttpForwarder(
            settings.support_hub_url,
            settings.support_hub_key,
            settings.support_hub_timeout_seconds,
        )
    if settings.is_production:
        raise RuntimeError("Поддержка включена в production, но SUPPORT_HUB_URL не задан")
    return LogOnlyForwarder()
