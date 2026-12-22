"""Рабочий HTTP-клиент не должен передавать обращение прокси из окружения."""

from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

from app.support.forwarder import HttpForwarder


def test_no_environment_proxy(monkeypatch):
    # Прямой запрос содержит путь, запрос через прокси содержит абсолютный URL.
    paths = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            paths.append(self.path)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(202)
            self.end_headers()
            self.wfile.write(b'{"ticket_id":"TEST-1"}')

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        address = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setenv("HTTP_PROXY", address)
        monkeypatch.setenv("NO_PROXY", "")
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            client = HttpForwarder(address + "/v1/tickets", "synthetic", 2)
            assert client.send({"demo": True}) == "TEST-1"
            assert paths == ["/v1/tickets"]
        finally:
            server.shutdown()
            thread.join()
