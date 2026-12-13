import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from furoshiki.llm import LLM, LLMConfig, discover, parse_json


def test_parse_json_ignores_thinking_and_text():
    assert parse_json('<think>{"x": 1}</think>答え: {"category": "品番"} です') == {"category": "品番"}
    assert parse_json("わかりません") is None
    assert parse_json("[1, 2]") is None


def test_no_endpoint_means_not_available():
    llm = LLM(LLMConfig())
    assert not llm.available
    a = llm.ask("x")
    assert a.data is None and "接続先" in a.error


def test_unreachable_endpoint_falls_back():
    llm = LLM(LLMConfig(base_url="http://127.0.0.1:9/v1", timeout=1))
    assert not llm.available and "つながりません" in llm.last_error


@pytest.fixture
def fake_server():
    seen = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, obj):
            b = json.dumps(obj).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            self._send({"data": [{"id": "fake-8b"}]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            self._send({"choices": [{"message": {"content": '<think>…</think>{"category": "品番"}'}}]})

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1", seen
    srv.shutdown()


def test_ask_with_schema(fake_server):
    url, seen = fake_server
    llm = LLM(LLMConfig(base_url=url))
    assert llm.available and llm.model == "fake-8b"
    answers = llm.ask_many(["a", "b", "c"], schema={"type": "object"})
    assert [a.data for a in answers] == [{"category": "品番"}] * 3
    assert all(b["response_format"]["type"] == "json_schema" and b["temperature"] == 0 for b in seen)


def test_wrong_model_name_is_reported(fake_server):
    url, _ = fake_server
    llm = LLM(LLMConfig(base_url=url, model="other"))
    assert not llm.available and "fake-8b" in llm.last_error


def test_discover(fake_server):
    url, _ = fake_server
    assert discover([url, "http://127.0.0.1:9/v1"]) == [{"base_url": url, "models": ["fake-8b"]}]


def test_ollama_latest_tag(fake_server, monkeypatch):
    url, _ = fake_server
    import furoshiki.llm as m
    llm = LLM(LLMConfig(base_url=url, model="fake-8b"))
    monkeypatch.setattr(llm, "_request", lambda path, body=None, timeout=None: {"data": [{"id": "fake-8b:latest"}]})
    assert llm.check() and llm.model == "fake-8b:latest"


def test_llm_date_answer_needs_date_values():
    from furoshiki import profile
    from furoshiki.packs import PackSet

    class Ans:
        data = {"kind": "日付"}

    class FakeLLM:
        available = True

        def ask_many(self, prompts, schema):
            return [Ans() for _ in prompts]
    p = profile.profile_column("有効期限", ["見積日より30日"], PackSet([]))
    profile.classify([p], FakeLLM())
    assert p.kind != "日付"
