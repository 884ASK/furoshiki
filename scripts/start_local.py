"""Start furoshiki without Docker on Windows: furoshiki.bat runs this (Mac / Linux use furoshiki-local).

The first run makes .venv/ and installs the libraries (needs the internet once). Data lives in ./data.
The screen listens on this PC only (127.0.0.1) and opens in the browser. If it is already running, only the
browser opens. If Ollama on this PC has the model llm-jp-4.1-8b, the screen uses it until another LLM is saved.
`furoshiki.bat setup-llm FILE.gguf` registers LLM-jp in the Ollama app on this PC (once).
Stdlib only: it runs on the Python that starts it, before .venv exists.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
PY = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
MODEL = os.environ.get("FUROSHIKI_LLM_MODEL") or "llm-jp-4.1-8b"
PORT = os.environ.get("FUROSHIKI_PORT") or "8765"
URL = f"http://127.0.0.1:{PORT}"


def get(url: str, timeout: float) -> str:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return ""


def prepare() -> bool:
    if PY.exists():
        return True
    print(f"準備：Python {sys.version.split()[0]} で .venv を作り、ライブラリを入れます（初回だけ）", flush=True)
    try:
        subprocess.run([sys.executable, "-m", "venv", str(VENV)], check=True)
        subprocess.run([str(PY), "-m", "pip", "install", "-q", "--upgrade", "pip"], check=True)
        subprocess.run([str(PY), "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements.txt")], check=True)
    except (subprocess.CalledProcessError, OSError):
        shutil.rmtree(VENV, ignore_errors=True)
        print("準備に失敗しました。インターネットにつながっているか確かめてください。")
        return False
    return True


def ollama_has_model() -> bool:
    try:
        ids = [m.get("id") for m in json.loads(get("http://127.0.0.1:11434/v1/models", 2) or "{}").get("data", [])]
    except ValueError:
        return False
    return MODEL in ids or f"{MODEL}:latest" in ids


def open_when_ready() -> None:
    for _ in range(60):
        if "furoshiki" in get(URL + "/", 1):
            webbrowser.open(URL)
            return
        time.sleep(0.5)


def setup_llm(gguf: str) -> int:
    if not shutil.which("ollama"):
        print("Ollama が見つかりません。https://ollama.com から入れてください。")
        return 1
    lines = (ROOT / "deploy/ollama/Modelfile").read_text(encoding="utf-8").splitlines()
    mf = ROOT / "data" / "Modelfile"
    mf.parent.mkdir(parents=True, exist_ok=True)
    mf.write_text("\n".join(f"FROM {Path(gguf).resolve()}" if x.startswith("FROM ") else x for x in lines) + "\n",
                  encoding="utf-8")
    code = subprocess.call(["ollama", "create", MODEL, "-f", str(mf)])
    mf.unlink(missing_ok=True)
    if code == 0:
        print(f"登録しました：{MODEL}。速くするには Ollama を OLLAMA_NUM_PARALLEL=4 で動かしてください（docs/local.md）。")
    return code


def main() -> int:
    if sys.version_info < (3, 11):
        print("Python 3.11 以上が要ります。")
        return 1
    if sys.argv[1:2] == ["setup-llm"]:
        if len(sys.argv) < 3:
            print("使い方: furoshiki.bat setup-llm C:\\path\\llm-jp-4.1-8b-thinking-Q4_K_M.gguf")
            return 1
        return setup_llm(sys.argv[2])
    if "furoshiki" in get(URL + "/", 1):
        print(f"もう動いています：{URL}")
        webbrowser.open(URL)
        return 0
    if not prepare():
        return 1
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1")
    env.setdefault("FUROSHIKI_DATA", str(ROOT / "data"))
    Path(env["FUROSHIKI_DATA"], "in").mkdir(parents=True, exist_ok=True)
    if "FUROSHIKI_LLM_URL" not in env and ollama_has_model():
        env.update(FUROSHIKI_LLM_URL="http://127.0.0.1:11434/v1", FUROSHIKI_LLM_MODEL=MODEL)
        print(f"LLM：この PC の Ollama（{MODEL}）を使います")
    if not env.get("NO_BROWSER"):
        threading.Thread(target=open_when_ready, daemon=True).start()
    print(f"画面：{URL} （止めるときは、このウィンドウを閉じる）", flush=True)
    try:
        return subprocess.call([str(PY), "-m", "furoshiki", "serve", "--host", "127.0.0.1", "--port", PORT],
                               env=env, cwd=ROOT)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
