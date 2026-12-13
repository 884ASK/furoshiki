"""The steps the screen and the command line share: open a project's inputs, propose, convert, approve."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from . import convert, packs, policy, review
from .llm import LLM, LLMConfig
from .state import Project, data_root, load_settings, packs_root
from .tables import Source


def inbox() -> Path:
    d = data_root() / "in"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resolve_inputs(names: list[str]) -> list[Path]:
    """Input names are relative to data/in (or absolute paths, for tests and the command line)."""
    out = []
    for n in names:
        p = Path(n)
        if p.is_absolute():
            full = p.resolve()
        else:
            full = (inbox() / p).resolve()
            if not full.is_relative_to(inbox().resolve()):
                raise ValueError(f"data/in の外のファイルは使えません: {n}")
        if not full.is_file():
            raise ValueError(f"ファイルがありません: {n}")
        out.append(full)
    return out


def make_llm() -> LLM | None:
    s = load_settings().get("llm") or {}
    if not s.get("base_url") or s.get("enabled") is False:
        return None
    return LLM(LLMConfig(base_url=s["base_url"], model=s.get("model", ""), api_key=s.get("api_key", ""),
                         parallel=int(s.get("parallel", 4)), no_think=bool(s.get("no_think", False))))


def pack_set(pol: dict | None = None) -> packs.PackSet:
    """All packs, minus the policy's packs_off (an older policy's 'packs' list is ignored: all are used)."""
    return packs.load_all(packs_root(), (pol or {}).get("packs_off") or [])


def propose(project: Project, inputs: list[str], llm: LLM | None, progress=lambda *a: None) -> dict:
    paths = resolve_inputs(inputs)
    srcs = policy.sources_in(paths)
    ps = pack_set()
    pol = policy.propose(project, srcs, ps, [p.name for p in ps.packs], llm, lambda m: progress(m, None))
    pol["inputs"] = inputs
    policy.save(project, pol)
    return pol


def sources_of(pol: dict) -> list[Source]:
    return policy.sources_in(resolve_inputs(pol.get("inputs", [])))


def run(project: Project, llm: LLM | None, progress=lambda *a: None) -> list[convert.TableResult]:
    pol = policy.load(project)
    if pol is None:
        raise ValueError("方針がまだありません")
    policy.validate(pol)
    srcs = sources_of(pol)
    packs_ = pack_set(pol)
    results = convert.run(project, pol, srcs, packs_, llm, progress)
    progress("漏れの検査をしています", 0.99)
    review.build(project, pol, srcs, results, packs_, llm.model if llm is not None and llm.available else None)
    (project.work / "last_run.json").write_text(json.dumps([r.__dict__ for r in results], ensure_ascii=False, indent=1),
                                                encoding="utf-8")
    return results


def last_run(project: Project) -> list[dict]:
    p = project.work / "last_run.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def approve(project: Project) -> Path:
    """Copy the converted files to the exit folder (after a person read the report)."""
    if not project.out_dir.exists() or not any(project.out_dir.iterdir()):
        raise ValueError("出力する変換結果がありません")
    rep = review.load(project)
    if rep is None:
        raise ValueError("報告がありません。変換し直してください")
    dst = project.exit_dir
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(project.out_dir, dst)
    review.write_exit_copy(rep, dst)
    return dst
