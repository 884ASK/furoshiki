#!/usr/bin/env python3
"""Run task A (column category) and task B (confidential strings in remarks) against one OpenAI-compatible endpoint.
Usage: run_eval.py LABEL BASE_URL [--key-file F] [--no-think] [--limit N]
Writes results/LABEL.json (per-item outputs, scores, timings)."""
import argparse, json, re, time, urllib.request
from pathlib import Path

HERE = Path(__file__).parent
CATS = ["取引先名", "人名", "製品名", "品番", "単価", "数量", "金額", "日付", "住所", "電話番号", "メール", "区分コード", "社内連番", "自由記述"]
BTYPES = ["取引先名", "人名", "製品名", "品番", "金額", "電話番号", "住所"]

PROMPT_A = """あなたは表データの匿名化を手伝います。表の1列について、列名と値の例を見て、その列が何の情報かを次の分類から1つ選んでください。
列名が意味を持たない場合（col_3 など）は値から判断してください。

分類: {cats}

列名: {column}
値の例: {samples}

JSON だけを出力してください。形式: {{"category": "<分類>"}}"""

PROMPT_B = """あなたは社外秘の文章を匿名化する前処理を担当します。次の文章から、取引先や個人や製品を特定できてしまう文字列を、文章に書かれているとおりに抜き出してください。
種類: {types}
金額は数字の部分だけを抜き出してください。日付・一般的な言葉（納期・梱包・検査など）は抜き出しません。該当がなければ空の配列にします。

文章: {text}

JSON だけを出力してください。形式: {{"items": [{{"text": "<抜き出した文字列>", "type": "<種類>"}}]}}"""


def call(base, key, prompt, no_think, max_tokens):
    body = {"model": "x", "messages": [{"role": "user", "content": prompt}], "temperature": 0, "seed": 1, "max_tokens": max_tokens}
    if no_think:
        body["chat_template_kwargs"] = {"enable_thinking": False}
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
    t = time.time()
    d = json.load(urllib.request.urlopen(req, timeout=900))
    msg = d["choices"][0]["message"]
    return (msg.get("content") or ""), time.time() - t, d.get("usage", {}), d.get("model")


def parse(text):
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def norm(s):
    s = re.sub(r"[\s,、円様]|さん$", "", str(s))
    s = re.sub(r"(さん|様)", "", s)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("label"); ap.add_argument("base")
    ap.add_argument("--key-file"); ap.add_argument("--no-think", action="store_true")
    ap.add_argument("--limit", type=int, default=0); ap.add_argument("--max-tokens", type=int, default=4096)
    a = ap.parse_args()
    key = Path(a.key_file).read_text().strip() if a.key_file else ""
    cols = [json.loads(l) for l in open(HERE / "columns.jsonl")]
    rems = [json.loads(l) for l in open(HERE / "remarks.jsonl")]
    if a.limit:
        cols, rems = cols[:a.limit], rems[:a.limit]
    out = {"label": a.label, "A": [], "B": []}
    tot_time = tot_tok = 0
    for c in cols:
        txt, dt, u, model = call(a.base, key, PROMPT_A.format(cats="／".join(CATS), column=c["column"], samples=" | ".join(c["samples"])), a.no_think, a.max_tokens)
        p = parse(txt); got = (p or {}).get("category")
        out["A"].append({"id": c["id"], "column": c["column"], "gold": c["category"], "got": got, "ok": got == c["category"], "parse_ok": p is not None, "sec": round(dt, 2)})
        tot_time += dt; tot_tok += u.get("completion_tokens", 0)
        print(f"A {c['id']} {c['column']}: {got} ({'OK' if got == c['category'] else 'NG ' + c['category']}) {dt:.1f}s", flush=True)
    tp = fp = fn = typed = 0
    for r in rems:
        txt, dt, u, model = call(a.base, key, PROMPT_B.format(types="／".join(BTYPES), text=r["text"]), a.no_think, a.max_tokens)
        p = parse(txt); items = (p or {}).get("items") or []
        items = [i for i in items if isinstance(i, dict) and i.get("text")]
        gold = [dict(g, hit=False) for g in r["gold"]]
        extra = []
        for it in items:
            n = norm(it["text"])
            match = next((g for g in gold if not g["hit"] and n and (norm(g["text"]) in n or n in norm(g["text"])) and len(n) >= 2), None)
            if match:
                match["hit"] = True; tp += 1; typed += it.get("type") == match["type"]
            else:
                fp += 1; extra.append(it["text"])
        missed = [g["text"] for g in gold if not g["hit"]]
        fn += len(missed)
        out["B"].append({"id": r["id"], "text": r["text"], "missed": missed, "extra": extra, "parse_ok": p is not None, "sec": round(dt, 2)})
        tot_time += dt; tot_tok += u.get("completion_tokens", 0)
        print(f"B {r['id']}: missed={missed} extra={extra} {dt:.1f}s", flush=True)
    accA = sum(x["ok"] for x in out["A"]) / len(out["A"])
    rec = tp / max(tp + fn, 1); prec = tp / max(tp + fp, 1)
    out["score"] = {"model": model, "A_acc": round(accA, 3), "A_parse_fail": sum(not x["parse_ok"] for x in out["A"]),
                    "B_recall": round(rec, 3), "B_precision": round(prec, 3), "B_type_acc": round(typed / max(tp, 1), 3),
                    "B_parse_fail": sum(not x["parse_ok"] for x in out["B"]),
                    "sec_total": round(tot_time, 1), "sec_per_item": round(tot_time / (len(cols) + len(rems)), 2), "completion_tokens": tot_tok}
    (HERE / "results").mkdir(exist_ok=True)
    json.dump(out, open(HERE / "results" / f"{a.label}.json", "w"), ensure_ascii=False, indent=1)
    print("SCORE", json.dumps(out["score"], ensure_ascii=False))


main()
