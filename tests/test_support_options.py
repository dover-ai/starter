"""Настройки публичной формы и ограничения на сервере."""
import logging

import httpx

from app.support.forwarder import HttpForwarder
from tests.test_support import (  # noqa: F401
    app,
    forwarder,
    get_settings,
    make_settings,
    support_client,
    valid_body,
)


def test_options(support_client, forwarder):  # noqa: F811
    original = support_client.get("/support/widget.js").text
    assert '"email": true' in original and '"diagnostics": true' in original
    settings = make_settings(support_email=False, support_diagnostics=False,
                             support_warning="warning-text", support_success="ok-{id}",
                             support_consent_label="consent-text", support_require_id=True)
    app.dependency_overrides[get_settings] = lambda: settings
    js = support_client.get("/support/widget.js").text
    assert all(value in js for value in ['"email": false', '"diagnostics": false',
                                         "warning-text", "ok-{id}", "consent-text"])
    minimal = dict(kind_by_user="bug", text="demo", consent_pd=True)
    for field in ("email", "name", "page_url", "errors", "locale"):
        payload = minimal | {field: valid_body().get(field)}
        assert support_client.post("/support/tickets", json=payload).status_code == 422
    assert support_client.post("/support/tickets", json=minimal).status_code == 202
    assert "user_agent" not in forwarder.sent[0]["intake"]
    forwarder.ticket_id = None
    r = support_client.post("/support/tickets", json=minimal)
    assert r.status_code == 503 and r.json()["code"] == "unconfirmed"


def test_hub_address_not_logged(caplog):
    transport = httpx.MockTransport(lambda _: httpx.Response(202, json={"ticket_id": "T-1"}))
    with caplog.at_level(logging.INFO):
        hub = HttpForwarder("https://hub.example/v1/tickets", "synthetic", 1, transport)
        assert hub.send({"demo": True}) == "T-1"
    assert "hub.example" not in caplog.text
