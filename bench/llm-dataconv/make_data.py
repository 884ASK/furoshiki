#!/usr/bin/env python3
"""Synthetic test set for the data-conversion LLM bench. Everything here is invented: no customer data.
Task A (columns): column name + sample values -> category and conversion method.
Task B (remarks): free text -> the confidential strings inside it, with their type.
Writes columns.jsonl and remarks.jsonl next to this file. Deterministic (seed 7)."""
import json, random
from pathlib import Path

R = random.Random(7)
HERE = Path(__file__).parent

COMPANIES = ["株式会社三葉精機", "東和金属工業株式会社", "有限会社山岡製作所", "北辰ロジテック株式会社", "株式会社カネタ工業",
             "大和プレス工業株式会社", "株式会社ミナト電装", "丸栄樹脂株式会社", "株式会社白鷺物流", "中部ベアリング販売株式会社",
             "株式会社アサヒ機工", "新光ダイカスト株式会社"]
SHORT_CO = ["三葉精機", "東和金属", "山岡製作所", "北辰ロジテック", "カネタ工業", "大和プレス", "ミナト電装", "丸栄樹脂", "白鷺物流", "中部ベアリング"]
PEOPLE = ["佐々木 健太", "高橋 美咲", "田村 浩二", "中野 由紀", "小林 誠", "森田 彩", "石井 拓也", "藤原 直子", "岡本 翔", "村上 恵"]
SURNAMES = ["佐々木", "高橋", "田村", "中野", "小林", "森田", "石井", "藤原", "岡本", "村上"]
PRODUCTS = ["油圧シリンダ HC-40", "精密ベアリング 6204ZZ", "ステンレスフランジ 50A", "樹脂ギア M1.5", "アルミブラケット L型",
            "防振ゴムマウント", "冷却ファンユニット", "リニアガイド LG-25", "電磁弁 SV-200", "タイミングベルト 3M-450"]
CITIES = ["愛知県豊田市", "静岡県浜松市", "大阪府東大阪市", "新潟県燕市", "岐阜県各務原市", "埼玉県川口市"]

def partno(): return f"{R.choice('ABCDHKMPS')}{R.choice('ABCDEFGHJK')}-{R.randint(1000,9999)}-{R.choice(['A','B','C','00','01'])}"
def date(): return f"2026/{R.randint(1,12):02d}/{R.randint(1,28):02d}"
def phone(): return f"0{R.randint(3,99)}-{R.randint(100,9999)}-{R.randint(1000,9999)}"
def addr(): return f"{R.choice(CITIES)}{R.choice(['本町','栄','港町','緑ヶ丘','西新町'])}{R.randint(1,5)}-{R.randint(1,30)}-{R.randint(1,20)}"
def email(): return f"{R.choice(['sasaki','takahashi','tamura','nakano','info','sales'])}@{R.choice(['mitsuba-seiki','towa-kinzoku','yamaoka-ss','hokushin-lt'])}.co.jp"

# category -> ANON method (the 6 methods of ANON: 形式保持置換/連番ラベル/係数乗算/日付シフト/列削除/変換なし)
CATS = {
    "取引先名": "連番ラベル", "人名": "連番ラベル", "製品名": "連番ラベル", "品番": "形式保持置換",
    "単価": "係数乗算", "数量": "変換なし", "金額": "係数乗算", "日付": "日付シフト",
    "住所": "列削除", "電話番号": "列削除", "メール": "列削除", "区分コード": "変換なし",
    "社内連番": "変換なし", "自由記述": "列削除",
}
GEN = {
    "取引先名": lambda: R.choice(COMPANIES), "人名": lambda: R.choice(PEOPLE), "製品名": lambda: R.choice(PRODUCTS),
    "品番": partno, "単価": lambda: str(R.choice([120, 450, 1280, 3600, 15800, 240, 980])),
    "数量": lambda: str(R.randint(1, 500)), "金額": lambda: str(R.randint(10, 9000) * 100), "日付": date,
    "住所": addr, "電話番号": phone, "メール": email, "区分コード": lambda: R.choice(["01", "02", "03", "10", "99"]),
    "社内連番": lambda: str(R.randint(100000, 100999)),
    "自由記述": lambda: R.choice(["納期厳守でお願いします", "前回と同仕様", "梱包は木箱指定", "図面改訂B版で手配", "検査成績書添付のこと"]),
}
# (column name, category). Plain names, ambiguous names and meaningless names (values must decide).
COLUMNS = [
    ("得意先名", "取引先名"), ("仕入先", "取引先名"), ("名称", "取引先名"), ("col_3", "取引先名"),
    ("担当者", "人名"), ("営業担当", "人名"), ("作成者", "人名"), ("項目7", "人名"),
    ("品名", "製品名"), ("製品", "製品名"), ("名称2", "製品名"),
    ("品番", "品番"), ("部品コード", "品番"), ("型式", "品番"), ("コード", "品番"), ("col_8", "品番"),
    ("単価", "単価"), ("仕切単価", "単価"), ("@", "単価"),
    ("数量", "数量"), ("発注数", "数量"), ("入数", "数量"),
    ("金額", "金額"), ("見積金額", "金額"), ("小計", "金額"), ("col_12", "金額"),
    ("納期", "日付"), ("発注日", "日付"), ("日付", "日付"), ("col_2", "日付"),
    ("住所", "住所"), ("納入先住所", "住所"), ("所在地", "住所"),
    ("TEL", "電話番号"), ("連絡先", "電話番号"), ("電話", "電話番号"),
    ("メールアドレス", "メール"), ("連絡先2", "メール"),
    ("区分", "区分コード"), ("取引区分", "区分コード"), ("税区分", "区分コード"),
    ("No", "社内連番"), ("伝票番号", "社内連番"), ("受注No", "社内連番"),
    ("備考", "自由記述"), ("摘要", "自由記述"), ("特記事項", "自由記述"),
]

with open(HERE / "columns.jsonl", "w") as f:
    for i, (name, cat) in enumerate(COLUMNS):
        vals = [GEN[cat]() for _ in range(8)]
        f.write(json.dumps({"id": f"c{i:02d}", "column": name, "samples": vals, "category": cat, "method": CATS[cat]}, ensure_ascii=False) + "\n")

# Task B: remarks with known confidential strings. Types: 取引先名 / 人名 / 製品名 / 品番 / 金額 / 電話番号 / 住所
TEMPLATES = [
    ("{co}の{person}様より、{part}の納期を{date}に前倒しできないかと連絡あり。", ["co", "person", "part"]),
    ("{product}について{co}から値下げ要請。現行単価{price}円を{price2}円にしたいとのこと。", ["product", "co", "price", "price2"]),
    ("{sur}さん（{co_s}）の話では、来月から{product}の発注が月{n}個に増える見込み。", ["sur", "co_s", "product"]),
    ("不具合品{part}を{co}へ返送。窓口は品質保証課の{person}さん、TEL {phone}。", ["part", "co", "person", "phone"]),
    ("{co_s}向けの見積は総額{amount}円で提出済み。競合は{co_s2}らしい。", ["co_s", "amount", "co_s2"]),
    ("納入先が{addr}に変更。{person}さんに確認済み。", ["addr", "person"]),
    ("前回と同仕様で手配。検査成績書を添付すること。", []),
    ("{part}と{part2}は互換品。在庫は{co_s}側で持つ。", ["part", "part2", "co_s"]),
    ("社長の{sur}さんが{date}に来社予定。{product}のサンプルを用意。", ["sur", "product"]),
    ("梱包は木箱指定。運送は{co}を使う。", ["co"]),
]
TYPE_OF = {"co": "取引先名", "co_s": "取引先名", "co_s2": "取引先名", "person": "人名", "sur": "人名", "product": "製品名",
           "part": "品番", "part2": "品番", "price": "金額", "price2": "金額", "amount": "金額", "phone": "電話番号", "addr": "住所"}

with open(HERE / "remarks.jsonl", "w") as f:
    k = 0
    for rep in range(3):
        for tpl, keys in TEMPLATES:
            co_s = R.sample(SHORT_CO, 2)
            v = {"co": R.choice(COMPANIES), "co_s": co_s[0], "co_s2": co_s[1], "person": R.choice(PEOPLE), "sur": R.choice(SURNAMES),
                 "product": R.choice(PRODUCTS), "part": partno(), "part2": partno(), "date": date(),
                 "price": str(R.choice([1280, 3600, 980])), "price2": str(R.choice([1150, 3300, 900])),
                 "amount": f"{R.randint(100, 9000) * 1000:,}", "phone": phone(), "addr": addr(), "n": R.randint(100, 900)}
            text = tpl.format(**v)
            gold = [{"text": v[key], "type": TYPE_OF[key]} for key in keys]
            f.write(json.dumps({"id": f"r{k:02d}", "text": text, "gold": gold}, ensure_ascii=False) + "\n")
            k += 1
print("columns", len(COLUMNS), "remarks", k)
