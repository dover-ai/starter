"""Эндпоинты приёма обращений в поддержку.

POST /support/tickets   — обращение из виджета; 202 — принято, номер присваивает хаб
GET  /support/widget.js — сам виджет: кнопка и форма с автосбором контекста

Пока SUPPORT_ENABLED=false, оба эндпоинта отвечают 404 — как будто их нет.
"""

import logging
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse

from app.config import Settings, get_settings
from app.support.forwarder import Forwarder, HubUnavailableError, make_forwarder
from app.support.ratelimit import SlidingWindowLimiter
from app.support.schemas import TicketAccepted, TicketSubmission, build_ticket

logger = logging.getLogger("app.support")

router = APIRouter(prefix="/support", tags=["support"])

WIDGET_PATH = Path(__file__).parent / "static" / "widget.js"

_limiter: SlidingWindowLimiter | None = None


def get_limiter(settings: Annotated[Settings, Depends(get_settings)]) -> SlidingWindowLimiter:
    global _limiter
    if _limiter is None:
        _limiter = SlidingWindowLimiter(
            settings.support_rate_limit, settings.support_rate_window_seconds
        )
    return _limiter


def get_forwarder(settings: Annotated[Settings, Depends(get_settings)]) -> Forwarder:
    return make_forwarder(settings)


def require_enabled(settings: Annotated[Settings, Depends(get_settings)]) -> Settings:
    if not settings.support_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")
    return settings


EnabledSettings = Annotated[Settings, Depends(require_enabled)]


@router.post(
    "/tickets",
    response_model=TicketAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def submit_ticket(
    submission: TicketSubmission,
    request: Request,
    response: Response,
    settings: EnabledSettings,
    limiter: Annotated[SlidingWindowLimiter, Depends(get_limiter)],
    forwarder: Annotated[Forwarder, Depends(get_forwarder)],
) -> TicketAccepted:
    client_ip = request.client.host if request.client else "unknown"
    if not limiter.allow(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Слишком много обращений. Попробуйте позже.",
            headers={"Retry-After": str(settings.support_rate_window_seconds)},
        )

    if submission.website:
        # Ловушка сработала: отвечаем как обычно, чтобы бот не подбирал обход, но никуда не шлём.
        logger.info("Обращение отброшено ловушкой для ботов")
        return TicketAccepted()

    ticket = build_ticket(submission, settings, request.headers.get("user-agent"))
    try:
        ticket_id = forwarder.send(ticket)
    except HubUnavailableError as exc:
        logger.warning("Хаб поддержки не принял обращение: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Поддержка временно недоступна. Попробуйте позже.",
        ) from exc

    return TicketAccepted(ticket_id=ticket_id)


@router.get("/widget.js", include_in_schema=False)
def widget(settings: EnabledSettings) -> FileResponse:
    return FileResponse(
        WIDGET_PATH,
        media_type="text/javascript; charset=utf-8",
        headers={"Cache-Control": "public, max-age=3600"},
    )
