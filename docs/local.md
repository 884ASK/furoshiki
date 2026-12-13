# Docker なしで動かす（Mac・Windows・Linux）

Docker を入れずに、この PC の Python で動かす。中身は Docker 版と同じで、画面も同じ。

## 用意

- Python 3.11 以上（3.11〜3.14 で確かめた）
  - Mac：`brew install python@3.12`
  - Windows：https://www.python.org から。入れるときに「Add python.exe to PATH」にチェック
- LLM を使うなら Ollama（https://ollama.com のアプリ）と、LLM-jp のファイル `llm-jp-4.1-8b-thinking-Q4_K_M.gguf`

## 動かす

**ダブルクリック**：furoshiki のフォルダの中の、次のファイルを開く。

- Mac：`furoshiki.command`（ターミナルが開いて起動する）
- Windows：`furoshiki.bat`（黒いウィンドウが開いて起動する）

初回だけ準備に数分かかる（ライブラリを入れる。ここだけインターネットを使う）。終わるとブラウザで画面が開く。
止めるときは、開いたウィンドウを閉じる。動いているときにもう一度開くと、画面だけが開く。

Mac で「開発元を確認できない」と出て開けないとき（zip でダウンロードした場合に出る）は、`furoshiki.command` を右クリックして「開く」を選ぶ（1回だけ）。

**ターミナルから**（Mac・Linux）：

```sh
cd furoshiki
./furoshiki-local            # 初回だけ .venv/ を作ってライブラリを入れる（ここだけインターネットを使う）
```

ブラウザで http://127.0.0.1:8765 が開く。止めるときは Ctrl+C。

- データは `./data`（`data/in` に変換するファイルを置く、出口は `data/out/<名前>/`）
- 画面はこの PC からだけ開ける（127.0.0.1 で待ち受ける）
- 別のポートにするなら `FUROSHIKI_PORT=8770 ./furoshiki-local`

## LLM-jp をつなぐ（Mac の GPU、Windows の NVIDIA の GPU を使える）

Ollama のアプリを入れてから、LLM-jp を Ollama に登録する（1回だけ）。

```sh
./furoshiki-local setup-llm ~/Downloads/llm-jp-4.1-8b-thinking-Q4_K_M.gguf          # Mac・Linux
furoshiki.bat setup-llm C:\Users\me\Downloads\llm-jp-4.1-8b-thinking-Q4_K_M.gguf     # Windows（コマンドプロンプトで、furoshiki のフォルダから）
```

Ollama が動いていて、このモデルがあれば、起動したときに自動でそれを使う（画面右上に「LLM：llm-jp-4.1-8b」と出る）。
画面の「LLM の設定」で別の LLM を保存したら、そちらが優先される。

自由記述を速く処理するには、Ollama が4つ同時に答えるようにする。

```sh
launchctl setenv OLLAMA_NUM_PARALLEL 4    # Mac のアプリ版。設定したら Ollama を一度終了して開き直す
setx OLLAMA_NUM_PARALLEL 4                # Windows。設定したら Ollama を一度終了して開き直す
```

## そのほか

- コマンドでも使える：`./furoshiki-local new 案件名`、`./furoshiki-local convert 案件名` など（`src/furoshiki/__main__.py`）
- テスト：`./furoshiki-local test`（Mac・Linux）
- ライブラリを入れ直すときは `.venv/` を消して `./furoshiki-local`

## Docker 版との違い

| | Docker 版 | Docker なし |
|---|---|---|
| 入れるもの | Docker Desktop | Python（と Ollama） |
| LLM-jp | 同梱できる（NVIDIA の GPU か CPU） | この PC の Ollama。Mac では GPU を使えるので速い |
| 外への通信を止める | 配るときに入れ物の単位で止める予定 | PC の設定に任せる（furoshiki 自身は、LLM の接続先のほかには通信しない） |
