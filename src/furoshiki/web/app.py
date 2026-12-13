"""The screen: one person, on this PC, in a browser.

Flow: put files and press convert (/) -> the policy, in plain words; OK converts (person confirms ①)
-> the result; use it as is (exit, person confirms ②) or fix the policy. Each conversion is a project,
named from the date and the first file. Settings for the LLM.
Long work (proposing, converting) runs in a background thread; the page polls /p/<name>/job.
Only requests for this PC are accepted: the Host must be a local name and a POST must come from this page
(Origin check), so another web site open in the same browser cannot drive it.
"""
from __future__ import annotations

import datetime
import json
import os
import random
import re
import shutil
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import llm as llm_mod
from .. import pipeline, policy, profile, realistic, review, tables
from ..freetext import REVIEW_AT
from ..state import Project, data_root, load_settings, save_settings

HERE = Path(__file__).parent
app = FastAPI(title="furoshiki", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")
ALLOWED_HOSTS = {h.strip() for h in os.environ.get("FUROSHIKI_ALLOWED_HOSTS", "localhost,127.0.0.1,::1").split(",") if h.strip()}

JOBS: dict[str, dict] = {}
LOCK = threading.Lock()


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = urlparse("//" + (request.headers.get("host") or "")).hostname or ""
    if host not in ALLOWED_HOSTS:
        return PlainTextResponse("この画面は、この PC からだけ開けます", status_code=403)
    if request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        if origin and urlparse(origin).netloc != request.headers.get("host"):
            return PlainTextResponse("ほかのページからの操作は受け付けません", status_code=403)
    return await call_next(request)


def render(request: Request, template: str, **ctx):
    llm_s = load_settings().get("llm") or {}
    ctx.setdefault("llm_label", llm_s.get("model") or llm_s.get("base_url") or "")
    ctx.setdefault("llm_on", bool(llm_s.get("base_url")) and llm_s.get("enabled", True))
    return templates.TemplateResponse(request, template, ctx)


def back(url: str, msg: str = "", error: str = "") -> RedirectResponse:
    q = f"?msg={quote(msg)}" if msg else f"?error={quote(error)}" if error else ""
    return RedirectResponse(url + q, status_code=303)


# ---- jobs --------------------------------------------------------------------------------------
def start_job(name: str, kind: str, fn) -> bool:
    with LOCK:
        j = JOBS.get(name)
        if j and j["state"] == "running":
            return False
        job = {"kind": kind, "state": "running", "msg": "始めています", "frac": 0.0, "started": time.time(), "error": ""}
        JOBS[name] = job

    def progress(msg, frac=None):
        job["msg"] = msg
        if frac is not None:
            job["frac"] = float(frac)

    def run():
        try:
            fn(progress)
            job.update(state="done", msg="終わりました", frac=1.0)
        except ValueError as e:
            job.update(state="error", error=str(e))
        except Exception as e:   # show it on the page; details in the server log
            traceback.print_exc()
            job.update(state="error", error=f"思わぬエラー: {type(e).__name__}: {e}")
        job["ended"] = time.time()

    threading.Thread(target=run, daemon=True).start()
    return True


@app.get("/p/{name}/job")
def job_status(name: str):
    j = JOBS.get(name) or {"state": "none"}
    return JSONResponse({k: v for k, v in j.items() if k in ("kind", "state", "msg", "frac", "error", "started", "ended")})


# ---- start: put files, press convert ------------------------------------------------------------
def inbox_files() -> list[dict]:
    root = pipeline.inbox()
    out = []
    for f in sorted(root.rglob("*")):
        if f.is_file() and not f.name.startswith(".") and f.suffix.lower() in tables.TEXT_EXT | tables.XLSX_EXT:
            out.append({"name": str(f.relative_to(root)), "size": f.stat().st_size})
    return out


def project_state(p: Project, pol: dict | None) -> str:
    if p.exit_dir.exists():
        return "出力済み"
    if p.out_dir.exists():
        return "変換済み"
    return "方針を確認中" if pol else "作りかけ"


@app.get("/", response_class=HTMLResponse)
def home(request: Request, msg: str = "", error: str = "", new: str = ""):
    projects = []
    for n in Project.all():
        p = Project.open(n)
        pol = policy.load(p)
        projects.append({"name": n, "inputs": (pol or {}).get("inputs", []), "state": project_state(p, pol),
                         "time": p.root.stat().st_mtime})
    projects.sort(key=lambda x: -x["time"])
    files = inbox_files()
    fresh = [x for x in new.split("\n") if x]
    return render(request, "home.html", projects=projects, files=files, fresh=fresh, msg=msg, error=error)


@app.post("/upload")
async def upload(files: list[UploadFile] = File(...)):
    root = pipeline.inbox()
    saved = []
    for f in files:
        fn = Path(f.filename or "").name
        if not fn or fn.startswith(".") or Path(fn).suffix.lower() not in tables.TEXT_EXT | tables.XLSX_EXT:
            return back("/", error=f"{fn or '名前のないファイル'}: CSV・TSV・xlsx だけを入れられます")
        with open(root / fn, "wb") as out:
            shutil.copyfileobj(f.file, out, 1 << 20)
        saved.append(fn)
    return RedirectResponse("/?new=" + quote("\n".join(saved)), status_code=303)


def new_project_name(inputs: list[str]) -> str:
    stem = re.sub(r"[^\w.-]", "_", Path(inputs[0]).stem)[:40] or "data"
    base = f"{datetime.date.today():%Y-%m-%d}_{stem}" + (f"_ほか{len(inputs) - 1}" if len(inputs) > 1 else "")
    name, i = base, 2
    while name in Project.all():
        name, i = f"{base}_{i}", i + 1
    return name


def _start_propose(p: Project, inputs: list[str]):
    llm = pipeline.make_llm()        # used when set; the policy screen shows which columns it decided

    def work(progress):
        pol = pipeline.propose(p, inputs, llm, progress)
        _save_samples(p, pol)

    return start_job(p.name, "propose", work)


@app.post("/start")
def start(inputs: list[str] = Form(default=[])):
    if not inputs:
        return back("/", error="変換するファイルを1つ以上選んでください")
    p = Project.create(new_project_name(inputs))
    _start_propose(p, inputs)
    return back(f"/p/{quote(p.name)}/wait")


@app.get("/p/{name}")
def project_page(name: str):
    try:
        p = Project.open(name)
    except ValueError as e:
        return back("/", error=str(e))
    if JOBS.get(name, {}).get("state") == "running":
        return back(f"/p/{quote(name)}/wait")
    if p.out_dir.exists():
        return back(f"/p/{quote(name)}/result")
    return back(f"/p/{quote(name)}/policy" if policy.load(p) else "/")


@app.post("/p/{name}/propose")
def propose(name: str):
    """Make the policy again from the same files (what a person changed goes back to the proposal)."""
    p = Project.open(name)
    pol = policy.load(p) or {}
    if not pol.get("inputs"):
        return back("/", error="ファイルを選んでください")
    if not _start_propose(p, pol["inputs"]):
        return back(f"/p/{quote(name)}/policy", error="いま別の作業が動いています")
    return back(f"/p/{quote(name)}/wait")


def _save_samples(p: Project, pol: dict) -> None:
    """Value examples for the policy screen (kept in work/, next to the data, never in the policy)."""
    samples: dict[str, dict[str, list[str]]] = {}
    for src in pipeline.sources_of(pol):
        entry = policy.entry_for(pol, src)
        key = entry["match"] if entry else src.id          # forms of one template share an entry
        df = tables.sample_frame(src, p.work, 2000)
        got = samples.setdefault(key, {})
        for c in df.columns:
            vals = profile.profile_column(c, df[c].to_list(), pipeline.pack_set(pol)).samples[:6]
            got[c] = list(dict.fromkeys(got.get(c, []) + vals))[:6]
    (p.work / "samples.json").write_text(json.dumps(samples, ensure_ascii=False), encoding="utf-8")


@app.get("/p/{name}/wait", response_class=HTMLResponse)
def wait(request: Request, name: str):
    return render(request, "wait.html", p=Project.open(name), job=JOBS.get(name))


# ---- policy ------------------------------------------------------------------------------------
@app.get("/p/{name}/policy", response_class=HTMLResponse)
def policy_page(request: Request, name: str, msg: str = "", error: str = ""):
    p = Project.open(name)
    pol = policy.load(p)
    if pol is None:
        return back(f"/p/{quote(name)}", error="まだ方針がありません。ファイルを選んで方針の案を作ってください")
    sp = p.work / "samples.json"
    samples = json.loads(sp.read_text(encoding="utf-8")) if sp.exists() else {}
    looks, previews = _looks(pol, samples)
    unsure = sum(1 for f in pol["files"] for c in f["columns"].values() if c.get("by") == "default")
    return render(request, "policy.html", p=p, pol=pol, samples=samples, kinds=profile.KINDS, methods=policy.METHODS,
                  modes=policy.FREETEXT_MODES, msg=msg, error=error, looks=looks, previews=previews,
                  unsure=unsure, job=JOBS.get(name))


def _looks(pol: dict, samples: dict) -> tuple[list[dict], dict]:
    """What converted values will look like: per label kind (label or realistic value, with an example made
    from a real sample when the kind keeps the shape), and per column a short 'after' text."""
    rnd = random.Random(7)
    kinds: dict[str, str] = {}
    for f in pol["files"]:
        for col, c in f["columns"].items():
            if c["method"] in ("label", "key") and c.get("kind") in realistic.PREFIX:
                ex = (samples.get(f["match"], {}).get(col) or [""])[0]
                kinds.setdefault(c["kind"], ex)
    chosen = set(pol.get("realistic") or [])
    looks = []
    for k in realistic.KINDS:
        if k not in kinds and k not in chosen:
            continue
        ex = kinds.get(k, "")
        if k in realistic.SHAPE_KINDS:
            fake = realistic.make(k, 1, ex, lambda i: rnd.random()) if ex else "（形をまねた値）"
        else:
            fake = realistic.EXAMPLES.get(k, "")
        looks.append({"kind": k, "label": f"{realistic.PREFIX[k]}_0001", "fake": fake, "original": ex,
                      "shape": k in realistic.SHAPE_KINDS, "on": k in chosen})
    fake_of = {x["kind"]: x["fake"] for x in looks}
    mode = pol["freetext"].get("mode", "mask")
    previews = {}
    for f in pol["files"]:
        for col, c in f["columns"].items():
            m, k = c["method"], c.get("kind", "")
            ex = (samples.get(f["match"], {}).get(col) or [""])[0]
            if m in ("label", "key"):
                lab = (c.get("key") if m == "key" else None) or policy.LABEL_PREFIX.get(k, k)
                after = {"label": f"{lab}_0001", "fake": fake_of.get(k)}
            elif m == "freetext":
                after = {"text": "自由記述_0001（丸ごと）" if mode == "mask" else "名前・番号などだけ伏せた文"}
            else:
                after = {"text": {"replace": "別の数値（同じくらいの範囲）", "compute": f"＝ {c.get('formula', '')}（計算し直す）",
                                  "monotone": "大小の順だけ保った数値", "date_shift": "日付を一律にずらす",
                                  "keep": ex or "（そのまま）", "drop": "（列ごと消す）"}.get(m, policy.METHODS.get(m, m))}
            previews[(f["match"], col)] = {"kind": k, **after}
    return looks, previews


@app.post("/p/{name}/policy")
async def save_policy(request: Request, name: str):
    p = Project.open(name)
    pol = policy.load(p)
    form = await request.form()
    pol["freetext"]["mode"] = form.get("freetext_mode", pol["freetext"].get("mode", "mask"))
    if form.get("realistic_shown"):
        pol["realistic"] = [k for k in realistic.KINDS if form.get(f"real|{k}")]
    # columns: fields named  f<i>|<column>|<field>
    for i, f in enumerate(pol["files"]):
        for col, c in f["columns"].items():
            def get(field, default=None):
                return form.get(f"f{i}|{col}|{field}", default)
            kind, method = get("kind", c["kind"]), get("method", c["method"])
            if kind != c["kind"] or method != c["method"]:
                c["by"], c["why"] = "person", "人が変更"
            c["kind"], c["method"] = kind, method
            for field in ("formula", "link", "key", "format"):
                v = (get(field) or "").strip()
                if v:
                    c[field] = v
                elif field in c and method != c.get("method"):
                    c.pop(field)
            c["jitter"] = bool(get("jitter"))
            if not c["jitter"]:
                c.pop("jitter")
            if method == "key" and c.get("key"):
                pol["keys"].setdefault(c["key"], {"label": policy.label_format(c["key"])})
            if method == "replace":
                c.setdefault("scope", col)
                if c["scope"] not in pol["numbers"]:
                    return back(f"/p/{quote(name)}/policy", error=f"{f['match']} の {col}: 数値の範囲がまだありません。"
                                "数値の列を「数値を置き換える」にするときは、方針の案を作り直してください")
            if method == "monotone" and c.get("link") and c["link"] not in pol["links"]:
                return back(f"/p/{quote(name)}/policy", error=f"{f['match']} の {col}: 「{c['link']}」の範囲がまだありません。方針の案を作り直してください")
    # key candidates: checkbox cand<i> with name candname<i>
    for i, cand in enumerate(pol.get("key_candidates", [])):
        if form.get(f"cand{i}"):
            policy.set_key(pol, (form.get(f"candname{i}") or cand["name"]).strip(), cand["columns"])
    try:
        policy.save(p, pol)
    except ValueError as e:
        return back(f"/p/{quote(name)}/policy", error=str(e))
    if form.get("then") == "run":
        return run(name)
    return back(f"/p/{quote(name)}/policy", msg="保存しました")


@app.get("/p/{name}/policy.yaml", response_class=PlainTextResponse)
def policy_yaml(name: str):
    return Project.open(name).policy_path.read_text(encoding="utf-8")


# ---- run, result, exit -------------------------------------------------------------------------
@app.post("/p/{name}/run")
def run(name: str):
    p = Project.open(name)
    pol = policy.load(p) or {}
    llm = pipeline.make_llm() if pol.get("freetext", {}).get("mode") == "llm" else None
    if not start_job(name, "convert", lambda progress: pipeline.run(p, llm, progress)):
        return back(f"/p/{quote(name)}/policy", error="いま別の作業が動いています")
    return back(f"/p/{quote(name)}/wait")


@app.get("/p/{name}/result", response_class=HTMLResponse)
def result(request: Request, name: str, msg: str = "", error: str = "", show: str = ""):
    p = Project.open(name)
    runs = pipeline.last_run(p)
    previews = {}
    pol = policy.load(p) or {}
    for r in runs:
        out = p.out_dir / r["output"]
        if not out.exists():
            continue
        src = next((s for s in tables.sources(out) if s.id == r["table"] or s.format == "csv"), None)
        if src is None:
            continue
        df = tables.sample_frame(src, p.work / "preview", 15)
        previews[r["table"]] = {"columns": df.columns, "rows": df.rows()}
    originals = {}
    try:
        for src in pipeline.sources_of(pol):
            if src.id in previews:
                df = tables.sample_frame(src, p.work / "preview-in", 15)
                originals[src.id] = {"columns": df.columns, "rows": df.rows()}
    except (ValueError, OSError):       # the input files were moved: show the converted side only
        pass
    return render(request, "result.html", p=p, runs=runs, previews=previews, originals=originals, pol=pol,
                  msg=msg, error=error, job=JOBS.get(name),
                  rep=review.load(p), review_at=REVIEW_AT,
                  approved=p.exit_dir.exists(),
                  exit_dir=(os.environ.get("FUROSHIKI_EXIT_LABEL", "") + "/" + p.name) if os.environ.get("FUROSHIKI_EXIT_LABEL")
                  else str(p.exit_dir))


@app.post("/p/{name}/approve")
def approve(name: str, confirm_review: str = Form("")):
    rep = review.load(Project.open(name)) or {}
    if (rep.get("summary") or {}).get("to_review") and not confirm_review:
        return back(f"/p/{quote(name)}/result", error="「確かめてほしい所を見ました」にチェックを入れてください")
    try:
        pipeline.approve(Project.open(name))
    except ValueError as e:
        return back(f"/p/{quote(name)}/result", error=str(e))
    return back(f"/p/{quote(name)}/result")


# ---- settings ----------------------------------------------------------------------------------
@app.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, msg: str = "", error: str = "", found: str = ""):
    s = load_settings().get("llm") or {}
    return render(request, "settings.html", s=s, msg=msg, error=error,
                  found=json.loads(found) if found else None)


@app.post("/settings")
def save_llm(base_url: str = Form(""), model: str = Form(""), api_key: str = Form(""), parallel: int = Form(4),
             enabled: str = Form(""), keep_key: str = Form(""), no_think: str = Form("")):
    s = load_settings()
    old = s.get("llm") or {}
    s["llm"] = {"base_url": base_url.strip(), "model": model.strip(),
                "api_key": api_key.strip() or (old.get("api_key", "") if keep_key else ""),
                "parallel": max(1, min(int(parallel), 16)), "enabled": bool(enabled), "no_think": bool(no_think)}
    save_settings(s)
    return back("/settings", msg="保存しました")


@app.post("/settings/test")
def test_llm():
    llm = pipeline.make_llm()
    if llm is None:
        return back("/settings", error="接続先が設定されていないか、使わない設定になっています")
    if not llm.check():
        return back("/settings", error=llm.last_error)
    a = llm.ask('「OK」とだけ JSON で答えてください。形式: {"answer": "OK"}',
                {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]})
    if a.data is None:
        return back("/settings", error=f"つながりましたが、答えを読めませんでした: {a.error}")
    return back("/settings", msg=f"つながりました（モデル: {llm.model}、{a.seconds:.1f} 秒）")


@app.post("/settings/discover")
def discover():
    found = llm_mod.discover()
    return RedirectResponse(f"/settings?found={quote(json.dumps(found, ensure_ascii=False))}", status_code=303)


@app.get("/health", response_class=PlainTextResponse)
def health():
    return "ok " + str(data_root())
