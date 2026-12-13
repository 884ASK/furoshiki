#!/usr/bin/env python3
"""v2 bench: harder set, and the 'tricks' that help a small model.
Usage: run_eval_v2.py LABEL BASE_URL [--key-file F] [--no-think] [--variant raw|kufu] [--limit N]
  raw  : plain prompts (like v1).
  kufu : columns get program-computed hints (character shapes, numeric/date checks, distinct count) and category definitions;
         remarks get few-shot examples and rules, and the answer is merged with a rule pass
         (master-table dictionary + regex for e-mail/phone/part-like tokens, minus a stoplist of standards).
Writes results2/LABEL.json. Scores the LLM alone and, for kufu, LLM+rules and rules alone."""
import argparse, json, re, time, unicodedata, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
CATS = ["取引先名", "人名", "製品名", "品番", "図番", "ロット・製造番号", "単価", "数量", "単位", "金額", "通貨", "日付", "住所", "電話番号", "メール", "区分コード", "社内連番", "自由記述"]
BTYPES = ["取引先名", "人名", "製品名", "品番", "図番", "ロット・製造番号", "金額", "電話番号", "住所", "メール"]

DEFS = """分類の意味:
- 取引先名: 会社名（略称・英語表記・㈱(株)付きも含む） / 人名: 個人の氏名（ローマ字・カタカナも含む）
- 製品名: 品物の名前（英語の部品名も含む） / 品番: 部品や製品を指す英数字の記号（型式・P/N）
- 図番: 図面番号（DWG・Rev付き） / ロット・製造番号: LOT・シリアル・製番
- 単価: 1個あたりの値段（小数あり） / 数量: 個数 / 単位: pcs・個・kg など / 金額: 合計の値段（桁区切り・¥付き）
- 通貨: JPY・USD など / 日付: 年月日（和暦・月日だけも含む） / 住所・電話番号・メール
- 区分コード: 少ない種類の記号を繰り返す区分 / 社内連番: 伝票番号のような連続した番号 / 自由記述: 文章のメモ"""

PROMPT_A = """表の1列について、列名と値の例を見て、その列が何の情報かを次の分類から1つ選んでください。
列名が意味を持たない場合は値から判断してください。

分類: {cats}
{extra}
列名: {column}
値の例: {samples}

JSON だけを出力してください。形式: {{"category": "<分類>"}}"""

PROMPT_B_RAW = """次の文章から、取引先・個人・製品を特定できてしまう文字列を、文章に書かれているとおりに抜き出してください。
種類: {types}
該当がなければ空の配列にします。

文章: {text}

JSON だけを出力してください。形式: {{"items": [{{"text": "<抜き出した文字列>", "type": "<種類>"}}]}}"""

PROMPT_B_KUFU = """あなたは社外秘の文章を匿名化する前処理を担当します。次の文章から、取引先・個人・製品を特定できてしまう文字列を、文章に書かれているとおりに抜き出してください。
種類: {types}

規則:
- 会社の略称・愛称（「三葉さん」の「三葉」、英語の社名）も取引先名として抜き出す。敬称（さん・様）は含めない
- 苗字だけの人名、ローマ字の人名（K. Sasaki）も人名として抜き出す
- 英数字の品番（MK-4821-C、P/N 551-20833、全角のＭＫ－４８２１など）は記号も含めてそのまま抜き出す
- 規格・材質・一般的な仕様は抜き出さない（例: JIS B 1176、ISO 9001、SUS304、M8、M10x1.25、24VDC、RoHS、UPS）
- 数量・日付・一般的な言葉は抜き出さない
- 該当がなければ空の配列にする

例1
文章: 東和の田村より、AK-2210-B（油圧シリンダ）の件で連絡。SUS304で変更なし。
答え: {{"items": [{{"text": "東和", "type": "取引先名"}}, {{"text": "田村", "type": "人名"}}, {{"text": "AK-2210-B", "type": "品番"}}, {{"text": "油圧シリンダ", "type": "製品名"}}]}}
例2
文章: Sample of Bracket Kit sent to KANETA via UPS, ref DWG-2024-1180 Rev.A.
答え: {{"items": [{{"text": "Bracket Kit", "type": "製品名"}}, {{"text": "KANETA", "type": "取引先名"}}, {{"text": "DWG-2024-1180 Rev.A", "type": "図番"}}]}}

文章: {text}

JSON だけを出力してください。形式: {{"items": [{{"text": "<抜き出した文字列>", "type": "<種類>"}}]}}"""

STOP = re.compile(r"^(JIS[ A-Z0-9]*|ISO ?\d+|SUS\d+|M\d+(x[\d.]+)?|\d+V(DC|AC)|RoHS|UPS|DHL)$", re.I)
PARTLIKE = re.compile(r"(P/N ?\d[\d-]+|DWG-\d{4}-\d{4} Rev\.[A-Z]|S/N ?[A-Z0-9]+|(?=[A-Z0-9/-]*\d)(?=[A-Z0-9/-]*[A-Z])[A-Z0-9]+(?:[-/][A-Z0-9]+)+|[A-Z]{2,}\d{3,}[A-Z]*|\d{4}-\d{4}|LOT\d+)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
PHONE = re.compile(r"(\+81-\d+-\d{4}-\d{4}|0\d{1,4}-\d{1,4}-\d{4}|0\d{9,10})")


def nf(s): return unicodedata.normalize("NFKC", s)


def shape(v):
    v = nf(v); out = []
    for ch in v:
        k = "A" if ch.isascii() and ch.isupper() else "a" if ch.isascii() and ch.islower() else "9" if ch.isdigit() else ch if ch.isascii() else "あ"
        if not out or out[-1] != k or k not in "Aa9あ":
            out.append(k)
    return "".join(out)


def hints(samples):
    s = [nf(x) for x in samples]
    num = sum(bool(re.fullmatch(r"[¥$]?-?[\d,]+(\.\d+)?", x)) for x in s)
    dec = sum(bool(re.fullmatch(r"[¥$]?[\d,]*\.\d+", x)) for x in s)
    dt = sum(bool(re.search(r"\d{4}[/-]\d{1,2}[/-]\d{1,2}|R\d+\.\d+\.\d+|\d+月\d+日", x)) for x in s)
    return (f"\n（プログラムが調べた手がかり）文字の形: {' | '.join(shape(x) for x in s[:5])}"
            f" ／ 数値として読める {num}/{len(s)}（小数 {dec}）／ 日付として読める {dt}/{len(s)} ／ 異なる値 {len(set(s))}/{len(s)}\n")


def rule_items(text, dic):
    t = nf(text); found = []
    for typ, names in dic.items():
        for n in names:
            if nf(n) in t:
                found.append({"text": n, "type": typ})
    for m in EMAIL.finditer(t): found.append({"text": m.group(0), "type": "メール"})
    for m in PHONE.finditer(t): found.append({"text": m.group(0), "type": "電話番号"})
    for m in PARTLIKE.finditer(t):
        if not STOP.match(m.group(0)) and not EMAIL.search(m.group(0)):
            found.append({"text": m.group(0), "type": "品番"})
    return found


def call(base, key, prompt, no_think, max_tokens=4096):
    body = {"model": "x", "messages": [{"role": "user", "content": prompt}], "temperature": 0, "seed": 1, "max_tokens": max_tokens}
    if no_think:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
    t = time.time(); d = json.load(urllib.request.urlopen(req, timeout=900))
    return (d["choices"][0]["message"].get("content") or ""), time.time() - t, d.get("usage", {}), d.get("model")


def parse(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"\{.*\}", text, flags=re.S)
    try:
        return json.loads(m.group(0)) if m else None
    except Exception:
        return None


def norm(s):
    s = nf(str(s))
    s = re.sub(r"(さん|様|殿)$", "", s)
    return re.sub(r"[\s,、円]|ドル|^JPY|^¥", "", s)


def score(items, gold, traps):
    gold = [dict(g, hit=False) for g in gold]; extra, trap_hits, typed = [], [], 0
    seen = set()
    for it in items:
        n = norm(it["text"])
        if not n or n in seen: continue
        seen.add(n)
        g = next((g for g in gold if not g["hit"] and len(n) >= 2 and (norm(g["text"]) in n or n in norm(g["text"]))), None)
        if g:
            g["hit"] = True; typed += it.get("type") == g["type"]
        elif any(norm(t) == n or n in norm(t) for t in traps):
            trap_hits.append(it["text"])
        elif not any(norm(g["text"]) in n or n in norm(g["text"]) for g in gold):
            extra.append(it["text"])
    return [g["text"] for g in gold if not g["hit"]], extra, trap_hits, typed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("label"); ap.add_argument("base"); ap.add_argument("--key-file"); ap.add_argument("--no-think", action="store_true")
    ap.add_argument("--variant", default="raw", choices=["raw", "kufu"]); ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    key = Path(a.key_file).read_text().strip() if a.key_file else ""
    cols = [json.loads(l) for l in open(HERE / "columns2.jsonl")]; rems = [json.loads(l) for l in open(HERE / "remarks2.jsonl")]
    dic = json.load(open(HERE / "dict2.json"))
    if a.limit: cols, rems = cols[:a.limit], rems[:a.limit]
    out = {"label": a.label, "variant": a.variant, "A": [], "B": []}; T = 0; model = None
    for c in cols:
        extra = (DEFS + hints(c["samples"])) if a.variant == "kufu" else ""
        txt, dt, u, model = call(a.base, key, PROMPT_A.format(cats="／".join(CATS), extra=extra, column=c["column"], samples=" | ".join(c["samples"])), a.no_think)
        got = (parse(txt) or {}).get("category"); T += dt
        out["A"].append({"id": c["id"], "column": c["column"], "gold": c["category"], "got": got, "ok": got == c["category"], "sec": round(dt, 2)})
        print(f"A {c['column']}: {got} {'OK' if got == c['category'] else 'NG(' + c['category'] + ')'} {dt:.1f}s", flush=True)
    agg = {k: [0, 0, 0, 0] for k in ("llm", "rules", "merged")}  # missed, extra, traps, gold
    for r in rems:
        prompt = (PROMPT_B_KUFU if a.variant == "kufu" else PROMPT_B_RAW).format(types="／".join(BTYPES), text=r["text"])
        txt, dt, u, model = call(a.base, key, prompt, a.no_think); T += dt
        llm = [i for i in ((parse(txt) or {}).get("items") or []) if isinstance(i, dict) and i.get("text")]
        rules = rule_items(r["text"], dic)
        merged = [i for i in llm + rules if not STOP.match(nf(i["text"]).strip())]
        rec = {"id": r["id"], "text": r["text"], "sec": round(dt, 2)}
        for name, items in (("llm", llm), ("rules", rules), ("merged", merged)):
            missed, extra, traps, _ = score(items, r["gold"], r["traps"])
            agg[name][0] += len(missed); agg[name][1] += len(extra); agg[name][2] += len(traps); agg[name][3] += len(r["gold"])
            rec[name] = {"missed": missed, "extra": extra, "traps": traps}
        out["B"].append(rec)
        print(f"B {r['id']} llm missed={rec['llm']['missed']} traps={rec['llm']['traps']} | merged missed={rec['merged']['missed']} {dt:.1f}s", flush=True)
    n = len(cols) + len(rems)
    out["score"] = {"model": model, "variant": a.variant, "A_acc": f"{sum(x['ok'] for x in out['A'])}/{len(cols)}",
                    **{f"B_{k}": f"missed {v[0]}/{v[3]}, extra {v[1]}, traps {v[2]}" for k, v in agg.items()},
                    "sec_per_item": round(T / n, 2)}
    (HERE / "results2").mkdir(exist_ok=True)
    json.dump(out, open(HERE / "results2" / f"{a.label}.json", "w"), ensure_ascii=False, indent=1)
    print("SCORE", json.dumps(out["score"], ensure_ascii=False))


if __name__ == "__main__":
    main()
