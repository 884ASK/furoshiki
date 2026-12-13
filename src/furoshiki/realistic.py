"""The optional second stage: labels become realistic made-up values.

社名_0012 -> 株式会社みなと精機, 人名_0007 -> 青山 翔太, 電話番号_0003 -> 052-012-4471 …
Chosen per kind in the policy (realistic: [社名, 人名]). Because a label means one value in the whole project
(state.Mapping numbers labels per format), every place a label appears — columns and free text alike — gets the
same made-up value. The made-up value is fixed per label (SQLite table fakes), never used for two labels, and
never contains a name of the project's originals (checked against the free-text dictionary of every name).
Kinds with a shape (品番, 図番, 番号, ロット) copy the shape of the original with other letters and digits.
"""
from __future__ import annotations

import re
import string
import threading

from .state import Mapping, Project, norm

KANA = ["みなと", "あおば", "さくら", "ひかり", "つばさ", "わかば", "みらい", "はるか", "こだま", "やまと", "ほくと", "あさひ",
        "しらかば", "なぎさ", "すずらん", "かえで", "いずみ", "あかね", "しおかぜ", "ことぶき"]
KANJI = ["東和", "三栄", "光洋", "大成", "協和", "丸栄", "共栄", "昭栄", "北辰", "南陽", "白峰", "青陵", "若葉", "朝霧", "星野",
         "月岡", "桜台", "梅園", "松風", "竹林"]
INDUSTRY = ["精機", "工業", "製作所", "電機", "化成", "金属", "樹脂", "産業", "商事", "技研", "テクノ", "精工"]
SUR1 = list("青赤白黒若早朝春秋冬夏桜梅桃菊星月雪霧柳")
SUR2 = list("川山田野原沢谷村森島井木本岡崎浜")
GIVEN = ["一郎", "健", "翔太", "大輔", "拓海", "蓮", "悠斗", "直樹", "誠", "亮", "花子", "美咲", "陽菜", "結衣", "彩",
         "真由", "沙織", "千尋", "葵", "奈々"]
PREF = ["北海道", "宮城県", "埼玉県", "千葉県", "東京都", "神奈川県", "静岡県", "愛知県", "岐阜県", "三重県", "大阪府",
        "兵庫県", "広島県", "福岡県"]
TOWN = ["中町", "本町", "栄町", "緑町", "旭町", "末広町", "幸町", "東町", "西町", "南町"]
SITE = ["工場", "第二工場", "事業所", "物流センター", "倉庫", "テクニカルセンター"]
AREA = ["03", "06", "011", "022", "045", "052", "054", "078", "082", "092"]

PREFIX = {"社名": "社名", "人名": "人名", "住所": "住所", "電話番号": "電話番号", "メール": "メール", "URL": "URL",
          "郵便番号": "郵便番号", "拠点": "拠点", "品番": "品番", "図番": "図番", "番号": "番号", "ロット・製造番号": "ロット"}
KINDS = list(PREFIX)
EXAMPLES = {"社名": "株式会社みなと精機", "人名": "青山 翔太", "住所": "愛知県あおば市栄町3-12-5", "電話番号": "052-012-4471",
            "メール": "user0012@example.com", "URL": "https://www.example.com/c0003", "郵便番号": "000-4821",
            "拠点": "さくら第二工場", "品番": "HK-2041-B → QZ-7318-K（形をまねる）", "図番": "形をまねる",
            "番号": "形をまねる", "ロット・製造番号": "形をまねる"}
SHAPE_KINDS = {"品番", "図番", "番号", "ロット・製造番号"}
TRIES = 60


def _pick(xs, r: float):
    return xs[min(int(r * len(xs)), len(xs) - 1)]


def make(kind: str, n: int, original: str, rand) -> str:
    """One candidate value; rand(i) gives the i-th number in [0, 1) for this label and attempt."""
    if kind == "社名":
        word = _pick(KANA, rand(1)) if rand(0) < 0.5 else _pick(KANJI, rand(1))
        body = word + _pick(INDUSTRY, rand(2))
        return f"株式会社{body}" if rand(3) < 0.7 else f"{body}株式会社"
    if kind == "人名":
        return f"{_pick(SUR1, rand(0))}{_pick(SUR2, rand(1))} {_pick(GIVEN, rand(2))}"
    if kind == "住所":
        return (f"{_pick(PREF, rand(0))}{_pick(KANA, rand(1))}市{_pick(TOWN, rand(2))}"
                f"{1 + int(rand(3) * 5)}-{1 + int(rand(4) * 30)}-{1 + int(rand(5) * 20)}")
    if kind == "電話番号":
        area = _pick(AREA, rand(0))           # 10 digits; exchanges starting with 0 are not in use
        mid = "0" + "".join(str(int(rand(1 + i) * 10)) for i in range(5 - len(area)))
        return f"{area}-{mid}-{int(rand(9) * 10000):04d}"
    if kind == "メール":
        return f"user{n:04d}@example.com"                           # reserved for examples (RFC 2606)
    if kind == "URL":
        return f"https://www.example.com/c{n:04d}"
    if kind == "郵便番号":
        return f"000-{int(rand(0) * 10000):04d}"                    # codes starting with 000 are not in use
    if kind == "拠点":
        return f"{_pick(KANA, rand(0))}{_pick(SITE, rand(1))}"
    if kind in SHAPE_KINDS:
        out = []
        for i, ch in enumerate(original):
            r = rand(10 + i)
            if ch.isdigit() and ch.isascii():
                out.append(str(int(r * 10)))
            elif ch.isascii() and ch.isupper():
                out.append(_pick(string.ascii_uppercase, r))
            elif ch.isascii() and ch.islower():
                out.append(_pick(string.ascii_lowercase, r))
            else:
                out.append(ch)
        return "".join(out)
    raise ValueError(kind)


class Realistic:
    """Replaces the labels of the chosen kinds inside any text with their made-up values."""

    def __init__(self, project: Project, mapping: Mapping, kinds: list[str], dictionary=None):
        self.project, self.mapping = project, mapping
        self.kinds = [k for k in kinds if k in PREFIX]
        self.by_prefix = {PREFIX[k]: k for k in self.kinds}
        self.dictionary = dictionary          # freetext.Dictionary of every original name (collision check)
        self.lock = threading.Lock()
        self.cache: dict[str, str] = dict(mapping.con.execute("SELECT label, fake FROM fakes").fetchall())
        self.used = set(self.cache.values())
        self.originals = {norm(o) for _, o, _, _ in mapping.all_originals()} if self.kinds else set()
        alt = "|".join(sorted(map(re.escape, self.by_prefix), key=len, reverse=True))
        self.regex = re.compile(rf"(?<![一-龥ァ-ヶーA-Za-z])({alt})_(\d{{4,}})(?!\d)") if alt else None
        self.made = 0

    @property
    def on(self) -> bool:
        return self.regex is not None

    def fake(self, label: str, prefix: str, n: int) -> str:
        with self.lock:
            if label in self.cache:
                return self.cache[label]
            kind = self.by_prefix[prefix]
            orig = ""
            if kind in SHAPE_KINDS:
                o = self.mapping.original_of(label)
                orig = o[0] if o else label
            value = label                       # kept when no free value is found
            for attempt in range(TRIES):
                v = make(kind, n, orig, lambda i, a=attempt: self.project.rand("fake", label, a, i))
                if v in self.used or norm(v) in self.originals or v == orig:
                    continue
                if self.dictionary is not None and self.dictionary.regex is not None and \
                        self.dictionary.regex.search(norm(v)):
                    continue                    # would contain a real name of this project
                value = v
                break
            self.cache[label] = value
            if value != label:
                self.used.add(value)
                self.made += 1
                with self.mapping.con:
                    self.mapping.con.execute("INSERT OR IGNORE INTO fakes VALUES (?,?)", (label, value))
            return value

    def sub(self, text: str | None) -> str | None:
        if not text or self.regex is None:
            return text
        return self.regex.sub(lambda m: self.fake(m.group(0), m.group(1), int(m.group(2))), text)

    def values(self, mp: dict[str, str]) -> dict[str, str]:
        """A replacement map (original -> label or converted text) with the labels made realistic."""
        return {k: self.sub(v) for k, v in mp.items()} if self.on else mp
