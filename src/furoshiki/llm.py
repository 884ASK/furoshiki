"""Optional LLM over an OpenAI-compatible API (bundled llama.cpp, Ollama, LM Studio ...).

The LLM only judges and writes; it never runs code and never rewrites data in bulk.
Everything works without it: when no endpoint is set or it cannot be reached, `available` is False
and callers fall back to rules. Answers are constrained by a JSON schema when the server supports it
(llama.cpp does, also with thinking models such as LLM-jp-4.1); otherwise the JSON is parsed from the text.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

# Ports where local LLM servers usually listen: bundled llama.cpp (compose), LM Studio, Ollama, llama.cpp default.
LOCAL_CANDIDATES = ["http://llm:11434/v1", "http://llm:8080/v1", "http://127.0.0.1:1234/v1", "http://127.0.0.1:11434/v1",
                    "http://127.0.0.1:8080/v1", "http://host.docker.internal:11434/v1", "http://host.docker.internal:1234/v1"]


@dataclass
class LLMConfig:
    base_url: str = ""
    model: str = ""          # empty: the first model the server lists
    api_key: str = ""
    parallel: int = 4        # requests at once (start llama.cpp with -np of the same number)
    timeout: float = 900
    max_tokens: int = 4096
    use_schema: bool = True
    no_think: bool = False   # ask the model to answer without thinking (Qwen and others; LLM-jp-4.1 ignores it)


@dataclass
class Answer:
    data: dict | None
    seconds: float
    error: str = ""
    raw: str = ""


@dataclass
class LLM:
    config: LLMConfig
    _model: str = field(default="", init=False)
    _checked: bool = field(default=False, init=False)
    _ok: bool = field(default=False, init=False)
    last_error: str = field(default="", init=False)

    # ---- connection -------------------------------------------------------
    def _request(self, path: str, body: dict | None = None, timeout: float | None = None) -> dict:
        url = self.config.base_url.rstrip("/") + path
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data, headers, method="POST" if body is not None else "GET")
        with urllib.request.urlopen(req, timeout=timeout or self.config.timeout) as r:
            return json.load(r)

    def check(self) -> bool:
        """Try the endpoint once; remember the result. Returns whether the LLM can be used."""
        self._checked = True
        self._ok = False
        if not self.config.base_url:
            self.last_error = "接続先が設定されていません"
            return False
        try:
            models = [m.get("id") for m in self._request("/models", timeout=5).get("data", [])]
        except (urllib.error.URLError, OSError, ValueError) as e:
            self.last_error = f"つながりません: {e}"
            return False
        model = self.config.model
        if model and model not in models:
            # Ollama lists 'name:latest'; a name without a tag means ':latest'
            same = [m for m in models if str(m).split(":")[0] == model.split(":")[0] and str(m).endswith(":latest")]
            if not same:
                self.last_error = f"モデル {model} がありません（あるもの: {', '.join(map(str, models))}）"
                return False
            model = same[0]
        self._model = model or (models[0] if models else "")
        self._ok = True
        self.last_error = ""
        return True

    @property
    def available(self) -> bool:
        if not self._checked:
            self.check()
        return self._ok

    @property
    def model(self) -> str:
        return self._model

    # ---- asking -----------------------------------------------------------
    def ask(self, prompt: str, schema: dict | None = None) -> Answer:
        """One question; the answer is a JSON object (or None with an error)."""
        if not self.available:
            return Answer(None, 0.0, self.last_error or "LLM が使えません")
        body = {"model": self._model, "messages": [{"role": "user", "content": prompt}],
                "temperature": 0, "seed": 1, "max_tokens": self.config.max_tokens}
        if self.config.no_think:
            body["chat_template_kwargs"] = {"enable_thinking": False}
        if schema and self.config.use_schema:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema, "strict": True}}
        t = time.time()
        try:
            d = self._request("/chat/completions", body)
        except (urllib.error.URLError, OSError, ValueError) as e:
            return Answer(None, time.time() - t, f"問い合わせに失敗: {e}")
        text = d["choices"][0]["message"].get("content") or ""
        data = parse_json(text)
        return Answer(data, time.time() - t, "" if data is not None else "答えを JSON として読めません", text)

    def ask_many(self, prompts: list[str], schema: dict | None = None, on_answer=None) -> list[Answer]:
        """Many questions, `parallel` at a time, answers in the same order.
        on_answer(i, answer) is called as each answer arrives (to save it and show progress)."""
        if not prompts:
            return []

        def one(i):
            a = self.ask(prompts[i], schema)
            if on_answer:
                on_answer(i, a)
            return a

        with ThreadPoolExecutor(max(1, self.config.parallel)) as ex:
            return list(ex.map(one, range(len(prompts))))


def parse_json(text: str) -> dict | None:
    """The JSON object in a model's answer, ignoring a <think> block and text around it."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        return None
    try:
        v = json.loads(m.group(0))
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def discover(candidates: list[str] | None = None) -> list[dict]:
    """Local LLM servers that answer, with their models (for the settings screen)."""
    found = []
    for url in candidates or LOCAL_CANDIDATES:
        llm = LLM(LLMConfig(base_url=url, timeout=3))
        try:
            models = [m.get("id") for m in llm._request("/models", timeout=2).get("data", [])]
        except (urllib.error.URLError, OSError, ValueError):
            continue
        found.append({"base_url": url, "models": models})
    return found
