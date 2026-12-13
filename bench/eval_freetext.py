#!/usr/bin/env python3
"""Free text, the hard way: furoshiki's own free-text step on the v2 remarks (bench/llm-dataconv).

48 remarks with 136 words that must be hidden (abbreviations, nicknames, surnames alone, romaji names,
English company and part names, full-width part numbers) and 32 traps that must stay (JIS, SUS304, M8 ...).
The names of dict2.json are put in the project's mapping first, as if other columns had already replaced them.
Usage: eval_freetext.py MODE [--llm URL] [--model M] [--key-file F] [--parallel 4] [--no-think] [--label L]
  MODE: rules | llm
Counts: missed  gold words still in the output; traps lost  traps no longer in the output (over-hiding);
masked  remarks masked whole because they still looked suspicious after review.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import os  # noqa: E402

from furoshiki import packs  # noqa: E402
from furoshiki.freetext import FreeText  # noqa: E402
from furoshiki.llm import LLM, LLMConfig  # noqa: E402

BENCH = ROOT / "bench" / "llm-dataconv"
KIND = {"取引先名": "社名", "人名": "人名", "製品名": "製品名", "品番": "品番"}


def nf(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["rules", "llm"])
    ap.add_argument("--llm"); ap.add_argument("--model", default=""); ap.add_argument("--key-file")
    ap.add_argument("--parallel", type=int, default=4); ap.add_argument("--no-think", action="store_true")
    ap.add_argument("--no-schema", action="store_true")
    ap.add_argument("--label", default="")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        os.environ["FUROSHIKI_DATA"] = d
        from furoshiki.state import Mapping, Project
        p = Project.create("ft")
        m = Mapping(p)
        for typ, names in json.loads((BENCH / "dict2.json").read_text(encoding="utf-8")).items():
            if typ in KIND:
                m.labels(f"master.csv:{KIND[typ]}", names, KIND[typ], f"{KIND[typ]}_{{n:04d}}")
        ps = packs.load(ROOT / "packs", ["manufacturing"])
        llm = None
        if a.mode == "llm":
            key = Path(a.key_file).read_text().strip() if a.key_file else ""
            llm = LLM(LLMConfig(base_url=a.llm, model=a.model, api_key=key, parallel=a.parallel, no_think=a.no_think,
                                    use_schema=not a.no_schema))
            if not llm.available:
                sys.exit(f"LLM に接続できません: {llm.last_error}")
        rems = [json.loads(line) for line in open(BENCH / "remarks2.jsonl", encoding="utf-8")]
        t0 = time.time()
        res = FreeText(m, ps, "remarks.csv", a.mode, llm, cache=None).convert([r["text"] for r in rems])
        secs = time.time() - t0
    missed, lost, masked, rows = 0, 0, 0, []
    gold_n = sum(len(r["gold"]) for r in rems)
    trap_n = sum(len(r["traps"]) for r in rems)
    for r in rems:
        out = res[r["text"]]
        o = nf(out.text)
        miss = [g["text"] for g in r["gold"] if re.sub(r"(さん|様)$", "", nf(g["text"])) in o]
        lost_t = [t for t in r["traps"] if nf(t) not in o]
        missed += len(miss); lost += len(lost_t); masked += out.masked
        rows.append({"id": r["id"], "out": out.text, "missed": miss, "traps_lost": lost_t, "masked": out.masked,
                     "reviewed": out.reviewed, "score": out.score, "why": out.reasons})
    score = {"mode": a.mode, "model": llm.model if llm else None, "missed": f"{missed}/{gold_n}",
             "traps_lost": f"{lost}/{trap_n}", "masked": f"{masked}/{len(rems)}",
             "reviewed": sum(x["reviewed"] for x in rows), "seconds": round(secs, 1), "sec_per_text": round(secs / len(rems), 2)}
    print("SCORE", json.dumps(score, ensure_ascii=False))
    for x in rows:
        if x["missed"] or x["traps_lost"]:
            print(f"  {x['id']} missed={x['missed']} traps_lost={x['traps_lost']} masked={x['masked']} -> {x['out'][:90]}")
    if a.label:
        out = BENCH / "results2" / f"furoshiki-ft-{a.label}.json"
        out.write_text(json.dumps({"score": score, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
