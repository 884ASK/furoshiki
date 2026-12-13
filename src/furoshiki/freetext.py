"""Free text (備考・メモ): design.md 9.

Each distinct text is handled once. Modes:
  mask   the whole text becomes a label (自由記述_0001). Safe; the default without an LLM.
  rules  only what the program finds is replaced: names already replaced in other columns of the project
         (with their variants: surname alone, company name without 株式会社) and the packs' patterns
         (mail, phone, part numbers ...), minus the packs' exclude words (JIS, SUS304 ...).
  llm    rules, plus what the LLM finds (every text with letters; answers are cached).
After replacing, every text gets a leak score (what still looks like a name or a number). Texts over the
threshold are looked at again (the LLM is asked once more, pointed at what looks left); if they still score
high, the whole text is masked. The program does every replacement; the LLM only points at words.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass, field

from .packs import PackSet, nfkc
from .policy import label_format
from .state import Mapping

COMPANY_AFFIX = re.compile(r"^(株式会社|有限会社|合同会社|\(株\)|\(有\)|㈱|㈲)\s*|\s*(株式会社|有限会社|合同会社|\(株\)|\(有\)|㈱|㈲)$")
MIN_LEN = 2
INDUSTRY = re.compile(r"(?:工業|製作所|精機|精密|精工|電装|電機|電子|電工|商事|商会|物産|産業|化成|化学|金属|樹脂|鋼材|鋼業|技研|興業|運輸|"
                      r"ロジテック|ロジスティクス|ダイカスト|スプリング|テクノ|エンジニアリング|システムズ?|ホールディングス|"
                      r"グループ|製薬|食品|建設|工務店|製菓|機械|機工|工機|自動車|重工|ベアリング|精器|化工|製鋼|鉄工所?|工作所|電器|"
                      r"発條|塗装|鍍金|メッキ|産機|機器|技術|部品|工芸|製網|製紙|紡績|通商|貿易|物流"
                      r")$")
KATAKANA_TAIL = re.compile(r"(?<=[一-龥])[ァ-ヶー]{3,}$")    # a katakana word after a kanji name: 日進ベアリング -> 日進


def _stem(core: str) -> str:
    """Take industry words off the end one at a time, keeping at least 2 characters (ミナミ電装 -> ミナミ)."""
    s = core
    while True:
        t = KATAKANA_TAIL.sub("", s)
        if t == s:
            t = INDUSTRY.sub("", s, count=1)
        t = t.strip()
        if t == s or len(t) < MIN_LEN:
            return s
        s = t
REVIEW_AT = 50          # leak score from which a text is looked at again

# what makes a text worth asking the LLM about, and what still looks like a name after replacing
# 様 inside 仕様・同様・模様・多様・異様・様式・様子・様々 and さん in 皆さん are not honorifics
HONORIFIC = re.compile(r"([一-龥ぁ-んァ-ヶーA-Za-z]{1,10})((?<!皆)さん|(?<![仕同模多異])様(?![式子々])|殿|氏|君|ちゃん|課長|部長|係長|主任|社長|専務|常務)")
COMPANY_WORD = re.compile(r"[一-龥ァ-ヶーA-Za-z]{1,12}(株式会社|工業|製作所|精機|精密|電装|電機|電子|商事|商会|物産|産業|化成|金属|樹脂|鋼材|技研|興業|運輸|ロジテック)"
                          r"|\b[A-Z][A-Za-z&.]+\s(?:Co\.|Corp\.?|Inc\.?|Ltd\.?|LLC|GmbH|Industries|Industry)")
PLACE_WORD = re.compile(r"[一-龥ァ-ヶー]{1,8}(工場|事業所|営業所|支店|本社|センター|倉庫)")
LATIN_NAME = re.compile(r"\b[A-Z][a-z]{2,}\b|\b[A-Z]\.\s?[A-Z][a-z]+\b|\b[A-Z]{3,}\b")
LABEL_RE = re.compile(r"[一-龥ァ-ヶーA-Za-z]+_\d{4,}")

TYPES = {"社名": "社名", "取引先名": "社名", "人名": "人名", "製品名": "製品名", "品番": "品番", "図番": "図番",
         "ロット・製造番号": "ロット・製造番号", "拠点": "拠点", "住所": "住所", "電話番号": "電話番号", "メール": "メール", "金額": "金額"}
SCHEMA = {"type": "object", "properties": {"items": {"type": "array", "items": {
    "type": "object", "properties": {"text": {"type": "string"}, "type": {"type": "string", "enum": list(TYPES)}},
    "required": ["text", "type"]}}}, "required": ["items"]}

PROMPT = """あなたは社外秘の文章を匿名化する前処理を担当します。次の文章から、取引先・個人・製品・場所を特定できてしまう文字列を、文章に書かれているとおりに抜き出してください。
種類: {types}

{rules}

文章: {text}

JSON だけを出力してください。形式: {{"items": [{{"text": "<抜き出した文字列>", "type": "<種類>"}}]}}"""

PROMPT_REVIEW = """次の文章は、社外秘の名前や番号を「社名_0001」「人名_0002」のようなラベルに置き換えた後のものです。
まだ置き換わっていない、取引先・個人・製品・場所を特定できてしまう文字列が残っていれば、文章に書かれているとおりに抜き出してください。
ラベル（「〇〇_数字」の形）は抜き出しません。残っていなければ空の配列にします。
特に次の部分が疑わしいと、プログラムが見ています: {suspects}
種類: {types}

{rules}

文章: {text}

JSON だけを出力してください。形式: {{"items": [{{"text": "<抜き出した文字列>", "type": "<種類>"}}]}}"""

DEFAULT_RULES = """規則:
- 会社の略称・愛称・英語の社名も社名として抜き出す。敬称（さん・様）は含めない
- 苗字だけの人名、ローマ字の人名も人名として抜き出す
- 品番・図番・ロット番号は記号も含めてそのまま抜き出す
- 規格・材質・一般的な仕様・単位・一般的な言葉は抜き出さない"""


def variants(original: str, kind: str) -> list[str]:
    """Other ways the same name is written in sentences."""
    out = []
    if kind == "人名" and " " in original:
        family, _ = original.split(" ", 1)
        out += [original.replace(" ", ""), family]
    if kind == "社名":
        core = COMPANY_AFFIX.sub("", original).strip()
        if core != original:
            out.append(core)
        stem = _stem(core)                         # 北斗精密 -> 北斗, 丸和工業 -> 丸和 (how people shorten them)
        if stem != core and len(stem) >= MIN_LEN:
            out.append(stem)
    return [v for v in out if len(v) >= MIN_LEN]


@dataclass
class Found:
    start: int
    end: int
    text: str
    kind: str
    label: str
    by: str          # dictionary | pattern | llm | review


@dataclass
class Result:
    text: str
    found: list[Found] = field(default_factory=list)
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    asked: bool = False
    reviewed: bool = False
    masked: bool = False         # masked whole after review
    llm_unplaced: int = 0        # LLM items not found in the text (ignored)


# names that are written inside sentences. Row-unique codes (伝票番号, シリアル) are left to the patterns:
# hundreds of thousands of them would make the dictionary slow and they are rarely written in remarks.
DICT_KINDS = {"社名", "人名", "部署", "住所", "拠点", "製品名", "品番", "図番", "設備", "メール", "電話番号", "その他"}
MAX_ENTRIES = 200_000


class Dictionary:
    """Names already replaced in this project -> their labels, for finding them inside sentences."""

    def __init__(self, mapping: Mapping, packs: PackSet, prefer_scope_prefix: str = ""):
        entries: dict[str, tuple[str, str, int]] = {}   # text -> (label, kind, priority)
        self.skipped = 0
        for scope, original, label, kind in mapping.all_originals():
            if kind not in DICT_KINDS or scope.endswith(":自由記述"):
                continue
            if len(entries) >= MAX_ENTRIES:
                self.skipped += 1
                continue
            pri = 0 if scope.startswith(prefer_scope_prefix) or scope.startswith("key:") else 1
            for t, p in [(original, pri)] + [(v, pri + 2) for v in variants(original, kind)]:
                if len(t) < MIN_LEN or (t.isdigit() and len(t) < 4) or packs.is_excluded(t):
                    continue
                if t not in entries or p < entries[t][2]:
                    entries[t] = (label, kind, p)
        self.entries = entries
        words = sorted(entries, key=len, reverse=True)
        self.regex = re.compile("|".join(map(re.escape, words))) if words else None

    def find(self, text: str) -> list[Found]:
        if not self.regex:
            return []
        return [Found(m.start(), m.end(), m.group(0), self.entries[m.group(0)][1], self.entries[m.group(0)][0], "dictionary")
                for m in self.regex.finditer(text)]


def suspicion(text: str, packs: PackSet) -> list[str]:
    """What in a (converted or original) text still looks like a name, place or code. Labels are ignored."""
    t = LABEL_RE.sub(" ", text)
    out = []
    for rx in (HONORIFIC, COMPANY_WORD, PLACE_WORD):
        for m in rx.finditer(t):
            w = m.group(1) if rx is HONORIFIC else m.group(0)
            if w and not packs.is_excluded(w) and not LABEL_RE.fullmatch(w):
                out.append(m.group(0))
    for m in LATIN_NAME.finditer(t):
        if not packs.is_excluded(m.group(0)):
            out.append(m.group(0))
    for kind, word, _, _ in packs.find(t):
        out.append(word)
    return list(dict.fromkeys(out))


def score(text: str, packs: PackSet, dictionary: Dictionary | None) -> tuple[int, list[str]]:
    """Leak score 0..100 of a converted text, and why."""
    reasons, s = [], 0
    t = LABEL_RE.sub(" ", text)
    if dictionary and dictionary.regex:
        left = {m.group(0) for m in dictionary.regex.finditer(t)}
        if left:
            s += 100
            reasons.append(f"置き換えたはずの名前が残っている: {', '.join(sorted(left))}")
    pats = [w for _, w, _, _ in packs.find(t)]
    if pats:
        s += 80
        reasons.append(f"番号・連絡先の形が残っている: {', '.join(dict.fromkeys(pats))}")
    hon = [m.group(0) for m in HONORIFIC.finditer(t) if not packs.is_excluded(m.group(1))]
    if hon:
        s += 60
        reasons.append(f"敬称つきの名前らしいもの: {', '.join(dict.fromkeys(hon))}")
    comp = [m.group(0) for m in COMPANY_WORD.finditer(t)] + [m.group(0) for m in PLACE_WORD.finditer(t)]
    if comp:
        s += 50
        reasons.append(f"会社名・場所らしいもの: {', '.join(dict.fromkeys(comp))}")
    lat = [m.group(0) for m in LATIN_NAME.finditer(t) if not packs.is_excluded(m.group(0))]
    if lat:
        # inside a Japanese sentence a capitalized Latin word is most likely a name (Tamura, KANETA)
        jp = len(re.findall(r"[ぁ-んァ-ヶ一-龥]", t))
        latin = len(re.findall(r"[A-Za-z]", t))
        s += 50 if jp >= latin else 30
        reasons.append(f"英字の名前らしいもの: {', '.join(dict.fromkeys(lat))}")
    return min(s, 100), reasons


class FreeText:
    def __init__(self, mapping: Mapping, packs: PackSet, table_id: str, mode: str, llm=None, cache=None,
                 dictionary: Dictionary | None = None):
        self.mapping, self.packs, self.table_id, self.mode = mapping, packs, table_id, mode
        self.llm = llm if (llm is not None and mode == "llm" and llm.available) else None
        self.cache = cache   # sqlite connection with llm_cache, or None
        self.dictionary = None if mode == "mask" else (dictionary or Dictionary(mapping, packs, f"{table_id}:"))
        self.rules = packs.prompt or DEFAULT_RULES

    def scope(self, kind: str) -> str:
        return f"{self.table_id}:{kind}"

    # ---- LLM with a cache (same question next month: no need to ask again) --------------------
    def _ask(self, prompts: list[str], progress=lambda msg: None, what: str = "") -> list[dict | None]:
        keys = [hashlib.sha256(p.encode("utf-8")).hexdigest() for p in prompts]
        answers: list[dict | None] = [None] * len(prompts)
        todo = []
        for i, k in enumerate(keys):
            row = self.cache.execute("SELECT answer FROM llm_cache WHERE prompt_hash=?", (k,)).fetchone() if self.cache else None
            if row:
                answers[i] = json.loads(row[0])
            else:
                todo.append(i)
        done = [len(prompts) - len(todo)]
        lock = threading.Lock()

        def on_answer(j, a):
            i = todo[j]
            answers[i] = a.data
            with lock:
                done[0] += 1
                if a.data is not None and self.cache:
                    with self.cache:
                        self.cache.execute("INSERT OR REPLACE INTO llm_cache VALUES (?,?)",
                                           (keys[i], json.dumps(a.data, ensure_ascii=False)))
                progress(f"{what} {done[0]}/{len(prompts)}")

        self.llm.ask_many([prompts[i] for i in todo], SCHEMA, on_answer)
        return answers

    def _llm_found(self, text: str, data: dict | None, by: str) -> tuple[list[Found], int]:
        found, unplaced = [], 0
        for it in (data or {}).get("items") or []:
            if not isinstance(it, dict):
                continue
            w = nfkc(str(it.get("text", ""))).strip()
            kind = TYPES.get(str(it.get("type", "")), "その他")
            w = re.sub(r"(さん|様|殿|氏)$", "", w).strip()
            if len(w) < MIN_LEN or self.packs.is_excluded(w) or LABEL_RE.fullmatch(w):
                continue
            hits = [m.start() for m in re.finditer(re.escape(w), text)]
            if not hits:
                unplaced += 1        # the LLM named something that is not in the text: ignore it
                continue
            found += [Found(i, i + len(w), w, kind, "", by) for i in hits]
        return found, unplaced

    # ---- main --------------------------------------------------------------------------------
    def convert(self, texts: list[str], progress=lambda msg: None) -> dict[str, Result]:
        uniq = list(dict.fromkeys(t for t in texts if t and t.strip()))
        if self.mode == "mask":
            labels = self.mapping.labels(self.scope("自由記述"), uniq, "自由記述", label_format("自由記述"))
            return {t: Result(labels[t]) for t in uniq if t in labels}
        norm = {t: nfkc(t) for t in uniq}
        found = {t: self.dictionary.find(norm[t]) + [Found(s, e, w, k, "", "pattern") for k, w, s, e in self.packs.find(norm[t])]
                 for t in uniq}
        results: dict[str, Result] = {}
        asked = set()
        if self.llm:
            # every text with letters in it: a bare short name (東邦向け) has no shape the program can see
            ask = [t for t in uniq if len(norm[t]) >= 6 and re.search(r"[一-龥ァ-ヶA-Za-z]", norm[t])]
            answers = self._ask([PROMPT.format(types="／".join(TYPES), rules=self.rules, text=norm[t]) for t in ask],
                                progress, f"自由記述を LLM に聞いています（{len(uniq)} 種類のうち）")
            for t, a in zip(ask, answers):
                f, un = self._llm_found(norm[t], a, "llm")
                found[t] += f
                asked.add(t)
                results[t] = Result("", asked=True, llm_unplaced=un)
        for t in uniq:
            r = results.get(t) or Result("")
            r.text, r.found = self._apply(norm[t], found[t])
            r.score, r.reasons = score(r.text, self.packs, self.dictionary)
            results[t] = r
        # look again at texts that still score high
        again = [t for t in uniq if results[t].score >= REVIEW_AT]
        if again and self.llm:
            prompts = [PROMPT_REVIEW.format(suspects="、".join(suspicion(results[t].text, self.packs)) or "なし",
                                            types="／".join(TYPES), rules=self.rules, text=results[t].text) for t in again]
            for t, a in zip(again, self._ask(prompts, progress, "漏れの疑いが高い文を見直しています")):
                r = results[t]
                f, un = self._llm_found(r.text, a, "review")
                r.reviewed, r.llm_unplaced = True, r.llm_unplaced + un
                if f:
                    r.text, more = self._apply(r.text, f)
                    r.found += more
                r.score, r.reasons = score(r.text, self.packs, self.dictionary)
        for t in uniq:
            r = results[t]
            if r.score >= REVIEW_AT:          # still suspicious: mask the whole text (safe side)
                r.masked = True
                r.text = self.mapping.labels(self.scope("自由記述"), [t], "自由記述", label_format("自由記述"))[t]
        return results

    def _apply(self, text: str, found: list[Found]) -> tuple[str, list[Found]]:
        # keep the longest of overlapping finds; earlier wins on ties
        found = sorted(found, key=lambda f: (f.start, -(f.end - f.start)))
        kept: list[Found] = []
        for f in found:
            if kept and f.start < kept[-1].end:
                if (f.end - f.start) > (kept[-1].end - kept[-1].start):
                    kept[-1] = f
                continue
            kept.append(f)
        for f in kept:
            if not f.label:
                f.label = self.mapping.labels(self.scope(f.kind), [f.text], f.kind, label_format(f.kind)).get(f.text, "")
        parts, pos = [], 0
        for f in kept:
            parts += [text[pos:f.start], f.label]
            pos = f.end
        parts.append(text[pos:])
        return "".join(parts), kept
