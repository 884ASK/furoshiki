"""Where things live: the data root, projects (folder, key, mapping table) and settings.

data/                       FUROSHIKI_DATA (default ./data; /data in Docker). Never committed.
  in/                       files a person puts in
  out/<project>/            the exit: only files a person approved in the report
  settings.yaml             LLM endpoint etc.
  projects/<name>/
    policy.yaml             the conversion policy
    key                     random project key (hex). Same key + same policy = same result
    state.sqlite            mapping (original -> label), LLM answer cache, runs
    work/                   intermediate and converted files before approval
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import yaml


def data_root() -> Path:
    return Path(os.environ.get("FUROSHIKI_DATA", "data")).resolve()


def packs_root() -> Path:
    return Path(os.environ.get("FUROSHIKI_PACKS", Path(__file__).resolve().parents[2] / "packs")).resolve()


def norm(s: str) -> str:
    """The form values are matched in: NFKC, outer spaces removed, inner spaces collapsed."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s)).strip()


NAME_RE = re.compile(r"^[\w\-.]{1,64}$")   # \w includes Japanese letters


def check_name(name: str) -> str:
    if not NAME_RE.match(name) or name.startswith("."):
        raise ValueError("案件名には文字・数字・ - _ . だけを使ってください（64 文字まで）")
    return name


# ---- settings ----------------------------------------------------------------------------------
def load_settings() -> dict:
    p = data_root() / "settings.yaml"
    s = (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}
    if "llm" not in s and os.environ.get("FUROSHIKI_LLM_URL"):
        # the LLM started with docker compose (--profile llm), until the settings screen saves another one
        s["llm"] = {"base_url": os.environ["FUROSHIKI_LLM_URL"], "model": os.environ.get("FUROSHIKI_LLM_MODEL", ""),
                    "parallel": 4, "enabled": True}
    return s


def save_settings(s: dict) -> None:
    p = data_root() / "settings.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(s, allow_unicode=True, sort_keys=False), encoding="utf-8")
    os.chmod(p, 0o600)


# ---- projects ----------------------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS mapping (
  scope TEXT NOT NULL, original TEXT NOT NULL, label TEXT NOT NULL, kind TEXT,
  PRIMARY KEY (scope, original));
CREATE TABLE IF NOT EXISTS counters (scope TEXT PRIMARY KEY, n INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS llm_cache (prompt_hash TEXT PRIMARY KEY, answer TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fakes (label TEXT PRIMARY KEY, fake TEXT NOT NULL UNIQUE);
"""


@dataclass
class Project:
    name: str
    root: Path

    @classmethod
    def create(cls, name: str) -> "Project":
        root = data_root() / "projects" / check_name(name)
        if root.exists():
            raise ValueError(f"案件「{name}」はもうあります")
        (root / "work").mkdir(parents=True)
        (root / "key").write_text(secrets.token_hex(32), encoding="ascii")
        os.chmod(root / "key", 0o600)
        p = cls(name, root)
        p.db().close()
        return p

    @classmethod
    def open(cls, name: str) -> "Project":
        root = data_root() / "projects" / check_name(name)
        if not (root / "key").exists():
            raise ValueError(f"案件「{name}」がありません")
        return cls(name, root)

    @staticmethod
    def all() -> list[str]:
        d = data_root() / "projects"
        return sorted(p.name for p in d.iterdir() if (p / "key").exists()) if d.exists() else []

    @property
    def key(self) -> bytes:
        return bytes.fromhex((self.root / "key").read_text(encoding="ascii").strip())

    @property
    def policy_path(self) -> Path:
        return self.root / "policy.yaml"

    @property
    def work(self) -> Path:
        return self.root / "work"

    @property
    def out_dir(self) -> Path:
        return self.work / "out"

    @property
    def exit_dir(self) -> Path:
        return data_root() / "out" / self.name

    def db(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.root / "state.sqlite", check_same_thread=False)
        con.executescript(SCHEMA)
        return con

    def rand(self, *parts: object) -> float:
        """A number in [0, 1) fixed by the project key and the parts (same input, same number)."""
        msg = "\x1f".join(map(str, parts)).encode("utf-8")
        return int.from_bytes(hmac.new(self.key, msg, hashlib.sha256).digest()[:8], "big") / 2**64


class Mapping:
    """Original value -> label, per scope, kept in the project's SQLite. Thread-safe for one process."""

    def __init__(self, project: Project):
        self.con = project.db()
        self.lock = threading.Lock()

    def labels(self, scope: str, originals: list[str], kind: str, fmt: str) -> dict[str, str]:
        """Labels for the originals (normalized), giving new numbers to values not seen before in this scope."""
        with self.lock, self.con:
            keys = list(dict.fromkeys(norm(o) for o in originals if o is not None and norm(o)))
            known: dict[str, str] = {}
            for i in range(0, len(keys), 500):
                chunk = keys[i:i + 500]
                q = f"SELECT original, label FROM mapping WHERE scope=? AND original IN ({','.join('?' * len(chunk))})"
                known.update(self.con.execute(q, [scope, *chunk]).fetchall())
            new = [k for k in keys if k not in known]
            if new:
                # numbered per label format, not per scope: a label means one value in the whole project
                # (the same company in two files still gets two labels), so the second stage can find it anywhere
                row = self.con.execute("SELECT n FROM counters WHERE scope=?", (fmt,)).fetchone()
                n = row[0] if row else 0
                rows = []
                for k in new:
                    n += 1
                    lab = fmt.format(n=n)
                    known[k] = lab
                    rows.append((scope, k, lab, kind))
                self.con.executemany("INSERT INTO mapping VALUES (?,?,?,?)", rows)
                self.con.execute("INSERT INTO counters VALUES (?,?) ON CONFLICT(scope) DO UPDATE SET n=excluded.n", (fmt, n))
            return {o: known[norm(o)] for o in originals if o is not None and norm(o)}

    def all_originals(self, scopes: list[str] | None = None) -> list[tuple[str, str, str, str]]:
        """(scope, original, label, kind), for dictionaries and leak checks."""
        with self.lock:
            if scopes is None:
                return self.con.execute("SELECT scope, original, label, kind FROM mapping").fetchall()
            q = f"SELECT scope, original, label, kind FROM mapping WHERE scope IN ({','.join('?' * len(scopes))})"
            return self.con.execute(q, scopes).fetchall()

    def original_of(self, label: str) -> tuple[str, str] | None:
        """(original, kind) of a label."""
        with self.lock:
            return self.con.execute("SELECT original, kind FROM mapping WHERE label=? LIMIT 1", (label,)).fetchone()

    def count(self) -> int:
        with self.lock:
            return self.con.execute("SELECT COUNT(*) FROM mapping").fetchone()[0]
