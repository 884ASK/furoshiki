# furoshiki

客先のデータを手元の PC の中だけで変換し、クラウドの AI や開発の関係者に渡しても中身が分からない「開発用のデータ」を作る仕組み。

- 設計：`docs/design.md`
- できること：表・自由記述・帳票（見積書などの xlsx）の変換、漏れの検査と報告、本物らしい値への置き換え、ブラウザの画面、Ollama ＋ LLM-jp の同梱

## 使い方

```sh
docker compose up -d --build        # 画面： http://localhost:8765 （この PC からだけ開ける）
```

Docker を使わないなら、`furoshiki.command`（Mac）か `furoshiki.bat`（Windows）をダブルクリック。ターミナルからは `./furoshiki-local`（Python 3.11 以上。`docs/local.md`）。画面も使い方も同じ。

1. 変換するファイル（CSV・TSV・xlsx。見積書のような帳票の xlsx も）を画面にドラッグして「変換する」（大きなファイルは `data/in` に置く）
2. 出てきた方針（列ごとに「元の例 → 変換後」）を確かめて「OK」。直したいところは「細かく直す」から
3. 結果を見て「フォルダに出力」→ `data/out/<名前>/` を開発に使う。気になれば「方針からやり直す」

## LLM（任意）

LLM はなくても動く（自由記述は丸ごと伏せる）。あると、自由記述の中の名前だけを伏せたり、迷う列の意味を決めたりできる。
本番の想定は **Ollama ＋ LLM-jp-4.1 8B**。どれも OpenAI 互換の口でつなぐ。

| 使い方 | すること |
|---|---|
| 同梱の LLM（NVIDIA の GPU） | `models/` に `llm-jp-4.1-8b-thinking-Q4_K_M.gguf` を置き、`docker compose --profile llm up -d`。最初の1回だけ、Ollama にモデルを登録する（`deploy/ollama/`、ダウンロードはしない）。画面は最初からこの LLM につながる |
| 同梱の LLM（GPU なし） | 同じファイルを置き、`docker compose --profile llm-cpu up -d`。1問 15 秒ほどかかるので、列の判断向き |
| Docker なしで、この PC の Ollama | `./furoshiki-local setup-llm <gguf>` で登録すると、`./furoshiki-local` が自動でつなぐ（`docs/local.md`） |
| この PC の Ollama（Mac など） | Ollama を Docker の外で動かす（Mac の GPU を使える）。モデルは `ollama create llm-jp-4.1-8b -f deploy/ollama/Modelfile`（`FROM` の行をファイルの場所に直す）。画面の「LLM の設定」で `http://host.docker.internal:11434/v1` |
| ほかの LLM（LM Studio・llama.cpp など） | 画面の「LLM の設定」で接続先を入れる（「探す」で、この PC で動いているものを見つけられる） |

LLM を使わないときは `FUROSHIKI_LLM_URL= docker compose up -d`（画面の設定で「使わない」にしてもよい）。

コマンドでも同じことができる：`python -m furoshiki new|propose|convert|approve`（`src/furoshiki/__main__.py`）。

## 開発のしかた

ホストに Python の部品を入れず、Docker の中で動かす（Python 3.12）。

```sh
docker build --target dev -t furoshiki-dev .     # 開発用の入れ物を作る（部品を変えたときも）
./dev pytest -q                                   # テスト
./dev python bench/samples/make_samples.py        # 架空のサンプルを作る（bench/README.md）
```

クローンしたら最初に1回、コミット前の検査を有効にする：

```sh
git config core.hooksPath .githooks
```

`data/` の中、`bench/` の外のデータのファイル、鍵らしい文字列、案件の対応表にある本物の値が入ったコミットを止める（`scripts/check_commit.py`）。

## 中身

| 場所 | 中身 |
|---|---|
| `src/furoshiki/profile.py`・`policy.py` | 列の意味（プログラムが先、迷う列だけ LLM）と変換の方針の案 |
| `src/furoshiki/numbers.py`・`relations.py` | 数値の置き換え・単調な変換・日付のずらし、計算の関係の発見 |
| `src/furoshiki/convert.py`・`freetext.py` | 変換の本体（大きな CSV は少しずつ）、自由記述 |
| `src/furoshiki/forms.py` | 帳票（見積書など）の読み取りと、形と式を保った書き出し。画像・コメント・作成者・隠しシートなどを消す |
| `src/furoshiki/review.py` | 変換後の漏れの検査と報告書 |
| `src/furoshiki/web/` | 画面（唐草の模様は `scripts/make_karakusa.py` で描く） |
| `furoshiki-local` | Docker なしで動かす入口 |
| `furoshiki.command`・`furoshiki.bat` | ダブルクリックで起動（Mac・Windows。Windows は `scripts/start_local.py` を使う） |
| `src/furoshiki/packs.py` | 追加部品（パック）の読み込み。`packs/<名前>/` にファイルを置くだけで足せる |
| `src/furoshiki/llm.py` | LLM（任意）。OpenAI 互換。つながらなければ LLM なしで動く |
| `packs/base` | 業種を問わない形（メール・電話・郵便番号・URL）と列名の手がかり。いつも使う |
| `packs/manufacturing` | 製造業：品番・図番・ロットの形、規格・材質など伏せない言葉、列名の手がかり、LLM への規則と例 |
| `bench/` | 架空のデータと評価（`bench/README.md`） |
| `scripts/check_commit.py` | コミット前の検査 |

## ライセンス

Apache License 2.0（`LICENSE`）
