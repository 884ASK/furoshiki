#!/usr/bin/env python3
"""Does constraining the answer with a JSON schema (response_format json_schema) work with a thinking model
such as LLM-jp-4.1, and does it change accuracy or speed? Uses the v2 set and the 'kufu' prompts.
Runs both modes (free / schema) with N parallel requests (start llama.cpp with -np N).
Usage: check_json_schema.py LABEL BASE_URL [--key-file F] [--parallel 4] [--limit N]
Writes results2/LABEL-json.json."""
import argparse, json, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import run_eval_v2 as v2

HERE = Path(__file__).parent
SCHEMA_A = {"type": "object", "properties": {"category": {"type": "string", "enum": v2.CATS}}, "required": ["category"]}
SCHEMA_B = {"type": "object", "properties": {"items": {"type": "array", "items": {
    "type": "object", "properties": {"text": {"type": "string"}, "type": {"type": "string", "enum": v2.BTYPES}},
    "required": ["text", "type"]}}}, "required": ["items"]}


def call(base, key, prompt, schema):
    body = {"model": "x", "messages": [{"role": "user", "content": prompt}], "temperature": 0, "seed": 1, "max_tokens": 4096}
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema, "strict": True}}
    req = urllib.request.Request(base.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})})
    t = time.time()
    try:
        d = json.load(urllib.request.urlopen(req, timeout=900))
    except Exception as e:  # report, do not stop the run
        return {"error": str(e)[:200], "sec": time.time() - t}
    m = d["choices"][0]["message"]
    return {"content": m.get("content") or "", "thought": len(m.get("reasoning_content") or ""),
            "finish": d["choices"][0].get("finish_reason"), "sec": time.time() - t,
            "out_tokens": d.get("usage", {}).get("completion_tokens")}


def run(mode, a, key, cols, rems, dic):
    use = mode == "schema"
    jobs = [("A", c, v2.PROMPT_A.format(cats="／".join(v2.CATS), extra=v2.DEFS + v2.hints(c["samples"]), column=c["column"],
                                         samples=" | ".join(c["samples"])), SCHEMA_A if use else None) for c in cols]
    jobs += [("B", r, v2.PROMPT_B_KUFU.format(types="／".join(v2.BTYPES), text=r["text"]), SCHEMA_B if use else None) for r in rems]
    t0 = time.time()
    with ThreadPoolExecutor(a.parallel) as ex:
        res = list(ex.map(lambda j: call(a.base, key, j[2], j[3]), jobs))
    wall = time.time() - t0
    acc, bad_json, missed, traps, gold, recs = 0, 0, 0, 0, 0, []
    for (kind, item, _, _), r in zip(jobs, res):
        parsed = None if "error" in r else v2.parse(r["content"])
        bad_json += parsed is None
        rec = {"kind": kind, "id": item["id"], **{k: r.get(k) for k in ("sec", "thought", "finish", "out_tokens", "error")}}
        if kind == "A":
            got = (parsed or {}).get("category"); ok = got == item["category"]; acc += ok
            rec.update(got=got, gold=item["category"], ok=ok)
        else:
            llm = [i for i in ((parsed or {}).get("items") or []) if isinstance(i, dict) and i.get("text")]
            merged = [i for i in llm + v2.rule_items(item["text"], dic) if not v2.STOP.match(v2.nf(i["text"]).strip())]
            m1, _, t1, _ = v2.score(llm, item["gold"], item["traps"]); m2, _, t2, _ = v2.score(merged, item["gold"], item["traps"])
            missed += len(m2); traps += len(t1); gold += len(item["gold"])
            rec.update(llm_missed=m1, llm_traps=t1, merged_missed=m2)
        recs.append(rec)
    n = len(jobs)
    score = {"mode": mode, "parallel": a.parallel, "A_acc": f"{acc}/{len(cols)}", "B_merged_missed": f"{missed}/{gold}",
             "B_llm_traps": traps, "unparsable": bad_json, "errors": sum("error" in r for r in res),
             "avg_thought_chars": round(sum(r.get("thought") or 0 for r in res) / n),
             "sec_per_item_wall": round(wall / n, 2), "sec_per_call": round(sum(r["sec"] for r in res) / n, 2)}
    print("SCORE", json.dumps(score, ensure_ascii=False), flush=True)
    return {"score": score, "items": recs}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("label"); ap.add_argument("base"); ap.add_argument("--key-file")
    ap.add_argument("--parallel", type=int, default=4); ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--modes", default="free,schema")
    a = ap.parse_args()
    key = Path(a.key_file).read_text().strip() if a.key_file else ""
    cols = [json.loads(l) for l in open(HERE / "columns2.jsonl")]; rems = [json.loads(l) for l in open(HERE / "remarks2.jsonl")]
    dic = json.load(open(HERE / "dict2.json"))
    if a.limit: cols, rems = cols[:a.limit], rems[:a.limit]
    out = {m: run(m, a, key, cols, rems, dic) for m in a.modes.split(",")}
    (HERE / "results2").mkdir(exist_ok=True)
    json.dump(out, open(HERE / "results2" / f"{a.label}-json.json", "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
