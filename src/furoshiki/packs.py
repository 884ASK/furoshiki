"""Packs: add-on knowledge (words to hide, words never to hide, patterns, column-name hints, LLM rules).

A pack is a folder packs/<name>/ holding plain text files; every file is optional:
  pack.yaml      name, title, description, always (used in every project)
  names.txt      words to hide when found (one per line; '#' starts a comment)
  exclude.txt    words never to hide; a line 're:<regex>' is a regular expression (full match)
  patterns.yaml  [{kind, regex}] shapes to find and hide
  columns.yaml   [{kind, words}] column-name hints; a word ending in '$' matches only at the end of the name
  prompt.md      rules and examples added to LLM prompts
No code is needed to add a pack. All matching is done on NFKC-normalized text.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import yaml


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s)


def _lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def _yaml(path: Path, default):
    if not path.exists():
        return default
    return yaml.safe_load(path.read_text(encoding="utf-8")) or default


@dataclass
class Pattern:
    kind: str
    regex: re.Pattern
    pack: str


@dataclass
class ColumnHint:
    kind: str
    words: list[str]
    pack: str


@dataclass
class Pack:
    name: str
    title: str = ""
    description: str = ""
    always: bool = False
    names: list[str] = field(default_factory=list)
    exclude_words: set[str] = field(default_factory=set)
    exclude_res: list[re.Pattern] = field(default_factory=list)
    patterns: list[Pattern] = field(default_factory=list)
    column_hints: list[ColumnHint] = field(default_factory=list)
    prompt: str = ""

    @classmethod
    def load(cls, folder: Path) -> "Pack":
        meta = _yaml(folder / "pack.yaml", {})
        name = str(meta.get("name") or folder.name)
        p = cls(name=name, title=str(meta.get("title", name)), description=str(meta.get("description", "")),
                always=bool(meta.get("always", False)))
        p.names = [nfkc(x) for x in _lines(folder / "names.txt")]
        for line in _lines(folder / "exclude.txt"):
            if line.startswith("re:"):
                p.exclude_res.append(re.compile(nfkc(line[3:]), re.I))
            else:
                p.exclude_words.add(nfkc(line).casefold())
        for i, item in enumerate(_yaml(folder / "patterns.yaml", [])):
            try:
                p.patterns.append(Pattern(str(item["kind"]), re.compile(item["regex"]), name))
            except (KeyError, TypeError, re.error) as e:
                raise ValueError(f"{folder}/patterns.yaml の {i + 1} 件目が読めません: {e}") from e
        for item in _yaml(folder / "columns.yaml", []):
            p.column_hints.append(ColumnHint(str(item["kind"]), [nfkc(str(w)).casefold() for w in item.get("words", [])], name))
        if (folder / "prompt.md").exists():
            p.prompt = (folder / "prompt.md").read_text(encoding="utf-8").strip()
        return p


@dataclass
class PackSet:
    """The packs used by one project, merged."""
    packs: list[Pack]

    def is_excluded(self, text: str) -> bool:
        t = nfkc(text).strip()
        if t.casefold() in {w for p in self.packs for w in p.exclude_words}:
            return True
        return any(r.fullmatch(t) for p in self.packs for r in p.exclude_res)

    def find(self, text: str) -> list[tuple[str, str, int, int]]:
        """Find words to hide in text by names and patterns, minus excluded words.
        Returns (kind, matched text, start, end) on the NFKC-normalized text."""
        t = nfkc(text)
        found = []
        for p in self.packs:
            for n in p.names:
                start = 0
                while (i := t.find(n, start)) >= 0:
                    found.append(("名前", n, i, i + len(n)))
                    start = i + len(n)
            for pat in p.patterns:
                for m in pat.regex.finditer(t):
                    if m.group(0).strip() and not self.is_excluded(m.group(0)):
                        found.append((pat.kind, m.group(0), m.start(), m.end()))
        return sorted(set(found), key=lambda x: (x[2], -x[3]))

    def column_kinds(self, column_name: str) -> list[str]:
        """Kinds whose hint words appear in the column name. The word nearest the end of the name comes first
        (in Japanese the last word decides: 得意先担当 is a person), then the longer word (郵便番号 over 番号)."""
        c = nfkc(column_name).casefold().strip()
        hits = []
        for p in self.packs:
            for h in p.column_hints:
                for w in h.words:
                    if w.endswith("$") and len(w) > 1:      # 'no$': only at the end of the name
                        if c.endswith(w[:-1]):
                            hits.append(((len(c), len(w) - 1), h.kind))
                    elif w and w in c:
                        hits.append(((c.rfind(w) + len(w), len(w)), h.kind))
        out = []
        for _, k in sorted(hits, reverse=True):
            if k not in out:
                out.append(k)
        return out

    @property
    def prompt(self) -> str:
        return "\n\n".join(p.prompt for p in self.packs if p.prompt)


def available(root: Path) -> dict[str, Pack]:
    """All packs under root (one folder each)."""
    return {p.name: p for p in (Pack.load(d) for d in sorted(root.iterdir()) if d.is_dir())} if root.exists() else {}


def load(root: Path, names: list[str] | None = None) -> PackSet:
    """The packs marked 'always' plus the named ones (tests and tools that want a fixed set)."""
    allp = available(root)
    missing = [n for n in (names or []) if n not in allp]
    if missing:
        raise ValueError(f"パックが見つかりません: {', '.join(missing)}（{root} にフォルダを置いてください）")
    return PackSet([p for p in allp.values() if p.always or p.name in (names or [])])


def load_all(root: Path, off: list[str] | None = None) -> PackSet:
    """Every pack under root, except those a policy leaves out (packs_off; 'always' packs stay).
    Projects use this: a person is not asked to pick packs, since a pack mostly adds what to hide
    and the words never to hide in its field."""
    allp = available(root)
    missing = [n for n in (off or []) if n not in allp]
    if missing:
        raise ValueError(f"packs_off のパックが見つかりません: {', '.join(missing)}")
    return PackSet([p for p in allp.values() if p.always or p.name not in (off or [])])
