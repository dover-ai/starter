"""Точка входа приложения."""

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.routers import auth, health, items
from app.security import warm_placeholder_hash
from app.support import router as support
from app.support.forwarder import make_forwarder

logging.basicConfig(
    level=logging.INFO,
    format='{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}',
)
# httpx на уровне INFO пишет полный адрес каждого запроса, в том числе адрес хаба поддержки.
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    # Заглушка для выравнивания времени считается заранее: иначе первый запрос
    # с незнакомым адресом отработает вдвое дольше обычного и будет выделяться.
    warm_placeholder_hash()
    if settings.support_enabled:
        # Ошибка настройки поддержки должна остановить запуск, а не всплыть на первом обращении.
        make_forwarder(settings)
    logger.info("Запуск %s в окружении %s", settings.app_name, settings.environment)
    yield
    logger.info("Остановка приложения")


settings = get_settings()

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    lifespan=lifespan,
    # В production интерактивная документация закрыта: схема API не публикуется.
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None,
    openapi_url=None if settings.is_production else "/openapi.json",
)

if settings.cors_origin_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )


@app.middleware("http")
async def add_security_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Заголовки, ограничивающие поведение браузера при работе с ответами API."""
    response = await call_next(request)

    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")

    if settings.is_production:
        # HSTS имеет смысл только поверх HTTPS, который терминируется на прокси.
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
        # Строгая политика применима, потому что в production документация закрыта:
        # своего интерфейса, которому нужны скрипты и стили, у сервиса нет.
        response.headers.setdefault(
            "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
        )

    return response


@app.middleware("http")
async def add_request_context(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Сквозной идентификатор запроса и время обработки — для разбора инцидентов."""
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    started = time.perf_counter()

    response = await call_next(request)

    duration_ms = (time.perf_counter() - started) * 1000
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "%s %s -> %s за %.1f мс (request_id=%s)",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
        request_id,
    )
    return response


app.include_router(health.router)
app.include_router(auth.router)
app.include_router(items.router)
app.include_router(support.router)


@app.get("/", tags=["meta"])
def root() -> dict[str, str]:
    return {"service": settings.app_name, "version": "0.1.0"}
