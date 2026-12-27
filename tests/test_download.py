import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from app.download import DownloadError, download_stream, fmt_bytes

PAYLOAD = bytes((i * 37 + (i // 251)) % 256 for i in range(300_000))


class Handler(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        rng = self.headers.get("Range")
        Handler.requests.append(rng)
        if self.path == "/missing":
            self.send_response(404); self.end_headers(); return
        start = 0
        if rng:
            start = int(rng.replace("bytes=", "").split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(PAYLOAD)-1}/{len(PAYLOAD)}")
        else:
            self.send_response(200)
        body = PAYLOAD[start:]
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def server():
    Handler.requests = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


def test_download_stream_resumes_partial_with_range(tmp_path: Path, server):
    dl = tmp_path / "dl"; dl.mkdir()
    part = dl / "42.source.mp4.part"
    part.write_bytes(PAYLOAD[:123_456])
    seen = []
    res = download_stream(server + "/movie", dl, 42, "mp4", progress=lambda d, t, s: seen.append((d, t)))
    assert res["resumed_bytes"] == 123_456 and res["size"] == len(PAYLOAD)
    assert Path(res["path"]).read_bytes() == PAYLOAD
    assert Handler.requests == ["bytes=123456-"]
    assert not part.exists()
    assert seen and seen[-1][0] == len(PAYLOAD)
    # deuxieme appel : fichier complet reutilise sans reseau
    res2 = download_stream(server + "/movie", dl, 42, "mp4")
    assert res2["already_complete"] is True and len(Handler.requests) == 1


def test_download_stream_http_error_is_sanitized(tmp_path: Path, server):
    with pytest.raises(DownloadError) as exc:
        download_stream(server + "/missing", tmp_path, 7, "mp4")
    assert "HTTP 404" in str(exc.value)
    assert "127.0.0.1" not in str(exc.value)


def test_fmt_bytes():
    assert fmt_bytes(0) == "0 o"
    assert fmt_bytes(1536).startswith("1.5")
    assert "Go" in fmt_bytes(3 * 1024 ** 3)
