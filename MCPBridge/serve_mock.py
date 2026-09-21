# serve_mock.py — http.server с честным charset и без кэширования
# Запуск: .venv\Scripts\python serve_mock.py
import functools
import http.server


class Handler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".html": "text/html; charset=utf-8",
    }

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


if __name__ == "__main__":
    handler = functools.partial(Handler, directory="ext")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 8123), handler) as srv:
        print("mock server: http://127.0.0.1:8123/")
        srv.serve_forever()