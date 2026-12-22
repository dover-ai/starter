"""Эндпоинты приёма обращений в поддержку.

POST /support/tickets   — обращение из виджета; 202 — принято, номер присваивает хаб
GET  /support/widget.js — сам виджет: кнопка и форма с автосбором контекста

Пока SUPPORT_ENABLED=false, оба эндпоинта отвечают 404 — как будто их нет.
"""

import json
import logging
import re
from pathlib import Path
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from app.config import Settings, get_settings
from app.support.forwarder import Forwarder, HubOfflineError, HubUnavailableError, make_forwarder
from app.support.ratelimit import SlidingWindowLimiter
from app.support.schemas import TicketAccepted, TicketSubmission, build_ticket

logger = logging.getLogger("app.support")

router = APIRouter(prefix="/support", tags=["support"])

WIDGET_PATH = Path(__file__).parent / "static" / "widget.js"

_lock = Lock()
_limiter: SlidingWindowLimiter | None = None


def get_limiter(settings: Annotated[Settings, Depends(get_settings)]) -> SlidingWindowLimiter:
    with _lock:
        return _get_limiter(settings)


def _get_limiter(settings: Settings) -> SlidingWindowLimiter:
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
) -> TicketAccepted | JSONResponse:
    fields = submission.model_fields_set
    if not settings.support_email and fields & {"email", "name"}:
        raise HTTPException(422)
    if not settings.support_diagnostics and fields & {"page_url", "locale", "errors"}:
        raise HTTPException(422)
    identity = getattr(request.state, "support_subject", None)
    if identity is None:
        identity = request.client.host if request.client else "unknown"
    if not limiter.allow(identity):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Слишком много обращений. Попробуйте позже.",
            headers={"Retry-After": str(settings.support_rate_window_seconds)},
        )

    if submission.website:
        # Ловушка сработала: отвечаем как обычно, чтобы бот не подбирал обход, но никуда не шлём.
        logger.info("Обращение отброшено ловушкой для ботов")
        if settings.support_require_id:
            raise HTTPException(422)
        return TicketAccepted()

    agent = request.headers.get("user-agent") if settings.support_diagnostics else None
    ticket = build_ticket(submission, settings, agent)
    try:
        ticket_id = forwarder.send(ticket)
    except HubOfflineError:
        return JSONResponse({"code": "unavailable"}, status_code=503)
    except HubUnavailableError:
        return JSONResponse({"code": "unconfirmed"}, status_code=503)
    if settings.support_require_id and not re.fullmatch(
        re.escape(settings.support_product_code) + r"-[0-9]{1,8}", ticket_id or ""
    ):
        logger.warning("Ошибка поддержки: InvalidTicketID")
        return JSONResponse({"code": "unconfirmed"}, status_code=503)

    return TicketAccepted(ticket_id=ticket_id)


@router.get("/widget.js", include_in_schema=False)
def widget(settings: EnabledSettings) -> Response:
    # Только публичные поля. Никогда не сериализовать объект настроек целиком.
    options = {
        "email": settings.support_email,
        "diagnostics": settings.support_diagnostics,
        "warning": settings.support_warning,
        "consent": settings.support_consent_label,
        "success": settings.support_success,
        "requireId": settings.support_require_id,
    }
    source = WIDGET_PATH.read_text("utf-8").replace("/*options*/{}", json.dumps(options), 1)
    return Response(source, media_type="text/javascript", headers={"Cache-Control": "no-store"})
