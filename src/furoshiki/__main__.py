"""Command line: python -m furoshiki <command> ...

  new NAME                                     make a project
  propose NAME FILE... [--keys auto]            look at the files and write a first policy (data/projects/NAME/policy.yaml)
  convert NAME                                  convert with the policy (into data/projects/NAME/work/out)
  approve NAME                                  copy the converted files to the exit (data/out/NAME)
  serve [--host 127.0.0.1] [--port 8765]        the screen
FILE is relative to data/in, or an absolute path.
"""
from __future__ import annotations

import argparse
import sys

from . import pipeline, policy
from .state import Project


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="furoshiki")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("new"); a.add_argument("name")
    a = sub.add_parser("propose"); a.add_argument("name"); a.add_argument("files", nargs="+")
    a.add_argument("--keys", choices=["none", "auto"], default="none", help="auto: make every key candidate a key")
    a.add_argument("--no-llm", action="store_true")
    a = sub.add_parser("convert"); a.add_argument("name"); a.add_argument("--no-llm", action="store_true")
    a = sub.add_parser("approve"); a.add_argument("name")
    a = sub.add_parser("serve"); a.add_argument("--host", default="127.0.0.1"); a.add_argument("--port", type=int, default=8765)
    args = ap.parse_args(argv)

    def say(msg, frac=None):
        print(f"[{'' if frac is None else f'{frac:4.0%}'}] {msg}", file=sys.stderr)

    try:
        if args.cmd == "new":
            print(Project.create(args.name).root)
        elif args.cmd == "propose":
            p = Project.open(args.name)
            llm = None if args.no_llm else pipeline.make_llm()
            pol = pipeline.propose(p, args.files, llm, say)
            if args.keys == "auto":
                for cand in pol["key_candidates"]:
                    policy.set_key(pol, cand["name"], cand["columns"])
                policy.save(p, pol)
            print(p.policy_path)
        elif args.cmd == "convert":
            p = Project.open(args.name)
            for r in pipeline.run(p, None if args.no_llm else pipeline.make_llm(), say):
                print(f"{r.table}: {r.rows} 行, {r.seconds} 秒 -> {p.out_dir / r.output}")
        elif args.cmd == "approve":
            print(pipeline.approve(Project.open(args.name)))
        elif args.cmd == "serve":
            import uvicorn
            from .web.app import app
            uvicorn.run(app, host=args.host, port=args.port)
    except ValueError as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
