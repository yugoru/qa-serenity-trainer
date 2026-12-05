"""Поддельный OpenAI-совместимый провайдер для тестов коннекторов.

Умеет изображать особенности реальных провайдеров:
- auth: какой заголовок Authorization он ждет (Bearer, ключ без Bearer, токен);
- reject: параметры, на которые он отвечает 400 "Unrecognized request argument";
- usage_chunk_empty_choices: usage в отдельном последнем чанке с пустым choices;
- oauth: эндпоинт /oauth, как у GigaChat (ключ авторизации -> токен).
Записывает все запросы, чтобы тест мог проверить заголовки и тело.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class MockProvider:
    def __init__(self, *, expect_auth: str | None = None, reject: tuple[str, ...] = (),
                 usage_chunk_empty_choices: bool = True, oauth_key: str | None = None,
                 token: str = "tok-123", answer: str = '{"ok": true}',
                 expect_headers: dict[str, str] | None = None):
        self.expect_auth = expect_auth
        self.reject = reject
        self.usage_chunk_empty_choices = usage_chunk_empty_choices
        self.oauth_key = oauth_key
        self.token = token
        self.answer = answer
        self.expect_headers = expect_headers or {}
        self.requests: list[dict] = []
        self.oauth_calls = 0
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # тишина в выводе тестов
                pass

            def _send(self, code: int, body: dict | str, content_type="application/json"):
                data = body if isinstance(body, str) else json.dumps(body)
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data.encode())))
                self.end_headers()
                self.wfile.write(data.encode())

            def _authorized(self) -> bool:
                for name, value in mock.expect_headers.items():
                    if self.headers.get(name) != value:
                        self._send(400, {"error": {"message": f"missing header {name}"}})
                        return False
                auth = self.headers.get("Authorization")
                if mock.expect_auth is not None and auth != mock.expect_auth:
                    self._send(401, {"error": {"message": "invalid api key"}})
                    return False
                return True

            def do_GET(self):  # noqa: N802
                if self.path.endswith("/models") and self._authorized():
                    self._send(200, {"data": [{"id": "mock-model"}, {"id": "mock-big"}]})

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length).decode()
                if self.path.endswith("/oauth"):
                    mock.oauth_calls += 1
                    if self.headers.get("Authorization") != f"Basic {mock.oauth_key}" \
                            or not self.headers.get("RqUID"):
                        self._send(401, {"message": "bad auth key"})
                        return
                    self._send(200, {"access_token": mock.token, "expires_at": 4102444800000})
                    return
                body = json.loads(raw or "{}")
                mock.requests.append({"path": self.path, "headers": dict(self.headers),
                                      "body": body})
                if not self._authorized():
                    return
                for name in mock.reject:
                    if name in body:
                        self._send(400, {"error": {
                            "message": f"Unrecognized request argument supplied: {name}"}})
                        return
                usage = {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10}
                if not body.get("stream"):
                    self._send(200, {"choices": [{"index": 0, "finish_reason": "stop",
                                                  "message": {"role": "assistant",
                                                              "content": mock.answer}}],
                                     "usage": usage, "model": body.get("model")})
                    return
                chunks = [{"choices": [{"index": 0, "delta": {"content": part}}]}
                          for part in ("Раз, ", "два")]
                want_usage = (body.get("stream_options") or {}).get("include_usage")
                if want_usage or mock.usage_chunk_empty_choices:
                    chunks.append({"choices": [], "usage": usage})
                text = "".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n" for c in chunks)
                self._send(200, text + "data: [DONE]\n\n", "text/event-stream")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> MockProvider:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
