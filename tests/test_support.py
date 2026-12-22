"""Support-kit: приём обращений, контракт ticket-schema 1.0, лимиты и защита данных."""

import json
import logging
import re
import time
import tomllib
from pathlib import Path

import httpx
import jsonschema
import pytest

from app.config import Settings, get_settings
from app.main import app
from app.support import router as support_router
from app.support.forwarder import (
    HttpForwarder,
    HubUnavailableError,
    LogOnlyForwarder,
    make_forwarder,
)
from app.support.ratelimit import SlidingWindowLimiter

SCHEMA = json.loads(
    (Path(__file__).parents[1] / "app" / "support" / "ticket-schema.json").read_text("utf-8")
)
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())

SECRET = "test-secret-key-32-bytes-minimum-length"


def make_settings(**overrides) -> Settings:
    values = {
        "secret_key": SECRET,
        "database_url": "sqlite://",
        "support_enabled": True,
        "support_product_code": "CHAMP",
        "support_product_version": "1.2.3",
        "support_commit": "9075a17",
        "support_rate_limit": 3,
    }
    values.update(overrides)
    return Settings(**values)


class RecordingForwarder:
    def __init__(self, ticket_id: str | None = "CHAMP-1", fail: bool = False) -> None:
        self.sent: list[dict] = []
        self.ticket_id = ticket_id
        self.fail = fail

    def send(self, ticket: dict) -> str | None:
        if self.fail:
            raise HubUnavailableError("хаб недоступен")
        self.sent.append(ticket)
        return self.ticket_id


@pytest.fixture
def forwarder() -> RecordingForwarder:
    return RecordingForwarder()


@pytest.fixture
def support_client(client, forwarder):
    settings = make_settings()
    support_router._limiter = None
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[support_router.get_forwarder] = lambda: forwarder
    yield client
    support_router._limiter = None
    app.dependency_overrides.pop(get_settings, None)
    app.dependency_overrides.pop(support_router.get_forwarder, None)


def valid_body(**overrides) -> dict:
    body = {
        "kind_by_user": "bug",
        "text": "Не сохраняется профиль",
        "page_url": "https://champ.example.ru/profile?invite=SECRET#tab",
        "locale": "ru-RU",
        "email": "user@example.com",
        "errors": [
            {
                "message": "TypeError: x is undefined",
                "source": "https://champ.example.ru/app.js?v=42&token=abc",
                "line": 10,
            }
        ],
        "consent_pd": True,
    }
    body.update(overrides)
    return body


def test_accepted_ticket_matches_contract(support_client, forwarder):
    response = support_client.post("/support/tickets", json=valid_body())

    assert response.status_code == 202
    assert response.json() == {"status": "accepted", "ticket_id": "CHAMP-1"}
    ticket = forwarder.sent[0]
    assert list(VALIDATOR.iter_errors(ticket)) == []
    product = ticket["intake"]["product"]
    assert product == {
        "code": "CHAMP",
        "version": "1.2.3",
        "commit": "9075a17",
        "environment": "dev",
    }
    assert ticket["intake"]["channel"] == "widget"
    assert ticket["intake"]["consent"]["policy_version"] == "1.0"


def test_url_query_and_fragment_never_leave(support_client, forwarder):
    support_client.post("/support/tickets", json=valid_body())

    raw = json.dumps(forwarder.sent[0])
    assert "SECRET" not in raw
    assert "token=abc" not in raw
    assert forwarder.sent[0]["intake"]["page_url"] == "https://champ.example.ru"
    assert forwarder.sent[0]["intake"]["context"]["errors"][0]["source"] == (
        "https://champ.example.ru/app.js"
    )


def test_minimal_ticket_without_optional_fields(support_client, forwarder):
    body = {"kind_by_user": "question", "text": "Как выгрузить отчёт?", "consent_pd": True}
    response = support_client.post("/support/tickets", json=body)

    assert response.status_code == 202
    ticket = forwarder.sent[0]
    assert list(VALIDATOR.iter_errors(ticket)) == []
    assert "user" not in ticket["intake"]
    assert "context" not in ticket["intake"]


def test_client_cannot_set_product(support_client, forwarder):
    """Сведения о продукте задаёт только сервер: иначе обращение можно выдать за чужой продукт."""
    body = valid_body(product={"code": "OTHER", "version": "x", "environment": "prod"})
    response = support_client.post("/support/tickets", json=body)

    assert response.status_code == 422
    assert forwarder.sent == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"consent_pd": False},
        {"consent_pd": None},
        {"text": ""},
        {"text": "x" * 5001},
        {"kind_by_user": "urgent"},
        {"email": "not-an-email"},
        {"page_url": "javascript:alert(1)"},
        {"errors": [{"message": "e"}] * 21},
    ],
)
def test_invalid_submissions_rejected(support_client, forwarder, overrides):
    response = support_client.post("/support/tickets", json=valid_body(**overrides))

    assert response.status_code == 422
    assert forwarder.sent == []


def test_missing_consent_rejected(support_client, forwarder):
    body = valid_body()
    del body["consent_pd"]
    assert support_client.post("/support/tickets", json=body).status_code == 422
    assert forwarder.sent == []


def test_rate_limit_per_address(support_client, forwarder):
    codes = [
        support_client.post("/support/tickets", json=valid_body()).status_code for _ in range(4)
    ]

    assert codes == [202, 202, 202, 429]
    assert len(forwarder.sent) == 3


def test_honeypot_answers_normally_but_drops(support_client, forwarder):
    response = support_client.post("/support/tickets", json=valid_body(website="http://spam"))

    assert response.status_code == 202
    assert response.json()["ticket_id"] is None
    assert forwarder.sent == []


def test_hub_failure_gives_503(support_client):
    app.dependency_overrides[support_router.get_forwarder] = lambda: RecordingForwarder(fail=True)
    response = support_client.post("/support/tickets", json=valid_body())

    assert response.status_code == 503


def test_personal_data_not_logged(support_client, caplog):
    app.dependency_overrides[support_router.get_forwarder] = lambda: LogOnlyForwarder()
    secret_text = "мой телефон 89991234567"
    with caplog.at_level(logging.INFO):
        response = support_client.post(
            "/support/tickets", json=valid_body(text=secret_text, email="private@example.com")
        )

    assert response.status_code == 202
    assert "89991234567" not in caplog.text
    assert "private@example.com" not in caplog.text
    assert "длина текста" in caplog.text


def test_disabled_support_is_invisible(client):
    settings = make_settings(support_enabled=False)
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        assert client.post("/support/tickets", json=valid_body()).status_code == 404
        assert client.get("/support/widget.js").status_code == 404
    finally:
        app.dependency_overrides.pop(get_settings, None)


def test_widget_served_as_javascript(support_client):
    response = support_client.get("/support/widget.js")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert "DoverSupport" in response.text
    # Ввод пользователя выводится только через textContent.
    assert ".innerHTML" not in response.text
    assert "insertAdjacentHTML" not in response.text
    assert "document.write" not in response.text


def test_environment_mapping():
    from app.support.schemas import TicketSubmission, build_ticket

    sub = TicketSubmission(kind_by_user="other", text="t", consent_pd=True)
    for env, expected in (("local", "dev"), ("staging", "stage"), ("production", "prod")):
        ticket = build_ticket(sub, make_settings(environment=env, support_commit=""), None)
        assert ticket["intake"]["product"]["environment"] == expected
        assert "commit" not in ticket["intake"]["product"]


# --- доставка в хаб ---


def _ticket() -> dict:
    return {"schema_version": "1.0", "intake": {"product": {"code": "CHAMP"}}}


def test_http_forwarder_sends_key_and_returns_id():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"ticket_id": "CHAMP-7"})

    fwd = HttpForwarder("https://hub.test/v1/tickets", "k3y", 1, httpx.MockTransport(handler))

    assert fwd.send(_ticket()) == "CHAMP-7"
    assert seen["auth"] == "Bearer k3y"
    assert seen["body"]["schema_version"] == "1.0"


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(500),
        lambda r: httpx.Response(401, json={"detail": "bad key"}),
    ],
)
def test_http_forwarder_errors(handler):
    fwd = HttpForwarder("https://hub.test/v1/tickets", "k", 1, httpx.MockTransport(handler))
    with pytest.raises(HubUnavailableError):
        fwd.send(_ticket())


def test_http_forwarder_network_error():
    def handler(request):
        raise httpx.ConnectError("нет связи")

    fwd = HttpForwarder("https://hub.test/v1/tickets", "k", 1, httpx.MockTransport(handler))
    with pytest.raises(HubUnavailableError):
        fwd.send(_ticket())


def test_http_forwarder_tolerates_non_json_answer():
    fwd = HttpForwarder(
        "https://hub.test/v1/tickets",
        "k",
        1,
        httpx.MockTransport(lambda r: httpx.Response(202, text="ok")),
    )
    assert fwd.send(_ticket()) is None


def test_make_forwarder_choices():
    assert isinstance(make_forwarder(make_settings()), LogOnlyForwarder)
    assert isinstance(
        make_forwarder(make_settings(support_hub_url="https://hub.test", support_hub_key="k")),
        HttpForwarder,
    )
    with pytest.raises(RuntimeError):
        make_forwarder(make_settings(support_hub_url="https://hub.test"))
    with pytest.raises(RuntimeError):
        make_forwarder(make_settings(environment="production"))


def test_limiter_window_expires():
    now = [0.0]
    limiter = SlidingWindowLimiter(2, 10, clock=lambda: now[0])

    assert limiter.allow("a") and limiter.allow("a")
    assert not limiter.allow("a")
    assert limiter.allow("b")
    now[0] = 10.5
    assert limiter.allow("a")
    limiter.reset()
    assert limiter.allow("a")


def test_misconfigured_support_stops_startup(monkeypatch):
    """Поддержка включена в production без хаба — приложение не должно запуститься."""
    from fastapi.testclient import TestClient

    import app.main as main_module

    bad = make_settings(environment="production")
    monkeypatch.setattr(main_module, "get_settings", lambda: bad)
    with pytest.raises(RuntimeError, match="SUPPORT_HUB_URL"), TestClient(main_module.app):
        pass


# --- находки ревизии безопасности 21.12.2026 ---


@pytest.mark.parametrize(
    "url",
    [
        "https://invite-SECRET@champ.example.ru/profile",
        "https://user:SECRET@champ.example.ru/",
        "https://champ.example.ru/invite/SECRET",
        "https://champ.example.ru/invite/SECRET?x=SECRET#SECRET",
    ],
)
def test_secret_in_any_part_of_address_never_leaves(support_client, forwarder, url):
    errors = [{"message": f"Failed to fetch {url}", "source": url, "line": 1}]
    response = support_client.post("/support/tickets", json=valid_body(page_url=url, errors=errors))

    assert response.status_code == 202
    ticket = forwarder.sent[0]
    assert "SECRET" not in json.dumps(ticket)
    assert ticket["intake"]["page_url"] == "https://champ.example.ru"
    assert ticket["intake"]["context"]["errors"][0]["message"] == (
        "Failed to fetch https://champ.example.ru"
    )
    assert list(VALIDATOR.iter_errors(ticket)) == []


def test_script_source_keeps_only_file_name(support_client, forwarder):
    errors = [{"message": "e", "source": "https://cdn.example.ru/s/SECRET/app.js?sig=SECRET"}]
    support_client.post("/support/tickets", json=valid_body(errors=errors))

    source = forwarder.sent[0]["intake"]["context"]["errors"][0]["source"]
    assert source == "https://cdn.example.ru/app.js"


def test_address_keeps_port_and_ipv6_host(support_client, forwarder):
    support_client.post("/support/tickets", json=valid_body(page_url="http://[::1]:8011/a"))

    assert forwarder.sent[0]["intake"]["page_url"] == "http://[::1]:8011"


def test_malformed_addresses_do_not_break_intake(support_client, forwarder):
    errors = [{"message": "GET http://host:99999/SECRET", "source": "blob:SECRET"}]
    response = support_client.post("/support/tickets", json=valid_body(errors=errors))

    assert response.status_code == 202
    assert "SECRET" not in json.dumps(forwarder.sent[0])
    bad_port = valid_body(page_url="http://host:99999/")
    assert support_client.post("/support/tickets", json=bad_port).status_code == 422


@pytest.mark.parametrize("url", ["http://hub.test/v1", "hub.test/v1", "ftp://hub.test", "https://"])
def test_hub_address_must_be_https(url):
    for environment in ("staging", "production"):
        with pytest.raises(RuntimeError, match="https"):
            make_forwarder(
                make_settings(environment=environment, support_hub_url=url, support_hub_key="k")
            )


def test_plain_http_hub_allowed_only_locally():
    settings = make_settings(support_hub_url="http://127.0.0.1:9000/v1", support_hub_key="k")
    assert isinstance(make_forwarder(settings), HttpForwarder)


def test_limiter_stays_fast_with_many_addresses():
    """До исправления 40 000 адресов занимали 272 с; порог взят с большим запасом."""
    limiter = SlidingWindowLimiter(5, 600)
    started = time.perf_counter()
    assert all(limiter.allow(str(i)) for i in range(40_000))
    assert time.perf_counter() - started < 5


def test_limiter_bounds_number_of_addresses():
    now = [0.0]
    limiter = SlidingWindowLimiter(2, 10, clock=lambda: now[0], max_keys=3)

    assert all(limiter.allow(k) for k in "abc")
    assert not limiter.allow("d")
    assert limiter.allow("a")  # известный адрес обслуживается и при заполненной таблице
    now[0] = 10.0  # истекли все первые обращения; «a» отмечался тогда же
    assert limiter.allow("d")
    assert len(limiter._hits) == 1


def test_limiter_keeps_recently_active_address():
    now = [0.0]
    limiter = SlidingWindowLimiter(2, 10, clock=lambda: now[0])
    limiter.allow("a")
    limiter.allow("b")
    now[0] = 6
    assert limiter.allow("a")
    now[0] = 11  # «b» устарел целиком, у «a» осталось обращение на 6-й секунде
    assert limiter.allow("a")
    assert not limiter.allow("a")
    assert "b" not in limiter._hits


def test_docker_image_installs_all_dependencies():
    """Список пакетов в Dockerfile задан вручную и не должен отставать от pyproject.toml."""
    root = Path(__file__).parents[1]
    declared = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))["project"]
    installed = set(re.findall(r'"([^"\s]+>=[^"\s]+)"', (root / "Dockerfile").read_text("utf-8")))

    assert set(declared["dependencies"]) <= installed
