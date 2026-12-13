#!/usr/bin/env python3
"""Harder synthetic set (v2). Everything is invented: no customer data.
Adds: mixed alphanumeric part-number schemes, English part names, drawing/lot numbers, ㈱/(株)/full-width variants,
English company names, names without honorifics / romaji / katakana, nicknames and abbreviations in remarks,
and traps (standards and generic specs such as JIS, SUS304, M8, 24VDC, ISO 9001) that must NOT be extracted.
Writes columns2.jsonl, remarks2.jsonl and dict2.json (what a master table would give: full names only)."""
import json, random, unicodedata
from pathlib import Path

R = random.Random(11)
HERE = Path(__file__).parent

CO = [  # (full name, variants seen in data, short/nickname used in remarks)
    ("株式会社三葉精機", ["㈱三葉精機", "(株)三葉精機", "三葉精機(株)", "Mitsuba Seiki Co., Ltd."], ["三葉さん", "三葉"]),
    ("東和金属工業株式会社", ["東和金属工業㈱", "TOWA METAL IND. CO., LTD."], ["東和", "東和金属"]),
    ("有限会社山岡製作所", ["(有)山岡製作所", "ヤマオカ製作所"], ["山岡", "ヤマオカ"]),
    ("北辰ロジテック株式会社", ["北辰ロジテック㈱", "Hokushin Logitech Corp."], ["北辰", "北辰ロジ"]),
    ("株式会社カネタ工業", ["㈱カネタ工業", "KANETA KOGYO"], ["カネタ"]),
    ("大和プレス工業株式会社", ["大和プレス工業(株)", "YAMATO PRESS"], ["大和プレス", "大和さん"]),
    ("株式会社ミナト電装", ["(株)ミナト電装", "MINATO DENSO INC."], ["ミナト"]),
    ("丸栄樹脂株式会社", ["丸栄樹脂㈱", "MARUEI PLASTICS"], ["丸栄"]),
]
PEOPLE = [("佐々木 健太", ["佐々木健太", "ササキ ケンタ", "K. Sasaki"], ["佐々木"]),
          ("高橋 美咲", ["高橋美咲", "タカハシ ミサキ", "M. Takahashi"], ["高橋"]),
          ("田村 浩二", ["田村浩二", "Koji Tamura"], ["田村"]),
          ("中野 由紀", ["中野由紀", "ナカノ ユキ"], ["中野"]),
          ("小林 誠", ["小林誠", "M. Kobayashi"], ["小林"]),
          ("藤原 直子", ["藤原直子", "N. Fujiwara"], ["藤原"])]
PRODUCTS_JA = ["油圧シリンダ", "精密ベアリングユニット", "ステンレスフランジ", "樹脂ギアボックス", "防振ゴムマウント", "冷却ファンユニット", "リニアガイドブロック"]
PRODUCTS_EN = ["Hex Socket Bolt M8x25 SUS304", "Deep Groove Ball Bearing", "Solenoid Valve 24VDC", "Timing Pulley 3M-20T",
               "Linear Guide Block LGB-25", "Cooling Fan Assy", "Rubber Mount Type-B", "Hydraulic Cylinder HC-40 Kit"]
CITIES = ["愛知県豊田市", "静岡県浜松市", "大阪府東大阪市", "新潟県燕市"]

U, D = "ABCDEFGHJKLMNPRSTUVWXYZ", "0123456789"
def c(s, n): return "".join(R.choice(s) for _ in range(n))
def fw(s): return "".join(chr(ord(ch) + 0xFEE0) if "!" <= ch <= "~" else ch for ch in s)  # to full-width
PART_SCHEMES = [
    lambda: f"{c(U,2)}-{c(D,4)}-{c(U,1)}",            # MK-4821-C
    lambda: f"{c(U,3)}{c(D,3)}{c(U,2)}",              # TSX204ZZ
    lambda: f"{c(U,1)}{c(D,2)}{c(U,1)}-{c(D,4)}-{c(U,1)}{c(D,3)}",  # A12B-3456-C789
    lambda: f"{c(D,4)}-{c(D,4)}",                     # 7731-0042
    lambda: f"{c(U,3)}-{c(D,2)}{c(U,1)}-{c(U,2)}",     # MXW-25H-BK
    lambda: f"P/N {c(D,3)}-{c(D,5)}",                 # P/N 551-20833
    lambda: f"{c(U,2)}{c(D,4)}/{c(D,1)}",              # KX1234/5
    lambda: fw(f"{c(U,2)}-{c(D,4)}"),                 # ＭＫ－４８２１ (full width)
]
def part(): return R.choice(PART_SCHEMES)()
def drawing(): return f"DWG-{R.randint(2019,2026)}-{c(D,4)} Rev.{R.choice('ABCD')}"
def lot(): return R.choice([f"LOT{c(D,6)}", f"L{c(D,2)}{c(U,1)}{c(D,4)}", f"S/N {c(U,2)}{c(D,7)}"])
def date(): return R.choice([f"2026/{R.randint(1,12):02d}/{R.randint(1,28):02d}", f"2026-{R.randint(1,12):02d}-{R.randint(1,28):02d}", f"R8.{R.randint(1,12)}.{R.randint(1,28)}", f"{R.randint(1,12)}月{R.randint(1,28)}日"])
def phone(): return R.choice([f"0{R.randint(3,99)}-{R.randint(100,9999)}-{R.randint(1000,9999)}", f"0{c(D,9)}", f"+81-{R.randint(3,99)}-{c(D,4)}-{c(D,4)}"])
def email(): return f"{R.choice(['k.sasaki','m-takahashi','tamura','info','order'])}@{R.choice(['mitsuba-seiki','towa-metal','hokushin-lt','minato-denso'])}.co.jp"
def addr(): return f"{R.choice(CITIES)}{R.choice(['本町','栄','港町'])}{R.randint(1,5)}丁目{R.randint(1,30)}-{R.randint(1,20)}"

GEN = {
    "取引先名": lambda: R.choice(R.choice(CO)[1] + [R.choice(CO)[0]]),
    "人名": lambda: R.choice(R.choice(PEOPLE)[1]),
    "製品名": lambda: R.choice(PRODUCTS_JA + PRODUCTS_EN),
    "品番": part, "図番": drawing, "ロット・製造番号": lot,
    "単価": lambda: R.choice(["12.50", "1,280", "¥3,600", "980", "0.85", "15800"]),
    "数量": lambda: str(R.randint(1, 2000)), "単位": lambda: R.choice(["pcs", "個", "SET", "本", "kg", "EA"]),
    "金額": lambda: R.choice([f"{R.randint(10,9000)*100:,}", str(R.randint(10, 9000) * 100), f"¥{R.randint(10,900)*1000:,}"]),
    "通貨": lambda: R.choice(["JPY", "USD", "EUR", "円"]), "日付": date,
    "住所": addr, "電話番号": phone, "メール": email,
    "区分コード": lambda: R.choice(["A", "B", "C", "01", "02", "Z9"]), "社内連番": lambda: str(R.randint(240000, 240999)),
    "自由記述": lambda: R.choice(["納期厳守", "前回同仕様", "木箱梱包", "図面改訂B版で手配", "検査成績書添付", "Rush order", "Same as last lot"]),
}
CATS = list(GEN)
COLUMNS = [
    ("Supplier", "取引先名"), ("得意先", "取引先名"), ("相手先名称", "取引先名"), ("col_A", "取引先名"),
    ("担当", "人名"), ("Created By", "人名"), ("承認者", "人名"), ("F7", "人名"),
    ("品名", "製品名"), ("Description", "製品名"), ("Item Name", "製品名"), ("名称", "製品名"),
    ("品番", "品番"), ("P/N", "品番"), ("Part No.", "品番"), ("型式", "品番"), ("CODE", "品番"), ("col_C", "品番"), ("部品ｺｰﾄﾞ", "品番"),
    ("図番", "図番"), ("Drawing", "図番"), ("col_D", "図番"),
    ("ロットNo", "ロット・製造番号"), ("Serial", "ロット・製造番号"), ("製番", "ロット・製造番号"),
    ("単価", "単価"), ("Unit Price", "単価"), ("@", "単価"), ("U/P", "単価"),
    ("数量", "数量"), ("Qty", "数量"), ("入数", "数量"),
    ("単位", "単位"), ("UOM", "単位"),
    ("金額", "金額"), ("Amount", "金額"), ("小計", "金額"), ("col_K", "金額"),
    ("通貨", "通貨"), ("CUR", "通貨"),
    ("納期", "日付"), ("Order Date", "日付"), ("col_B", "日付"),
    ("住所", "住所"), ("Ship To", "住所"),
    ("TEL", "電話番号"), ("連絡先", "電話番号"),
    ("E-mail", "メール"), ("連絡先2", "メール"),
    ("区分", "区分コード"), ("Type", "区分コード"), ("税区分", "区分コード"),
    ("No.", "社内連番"), ("伝票No", "社内連番"),
    ("備考", "自由記述"), ("Remarks", "自由記述"), ("摘要", "自由記述"),
]
with open(HERE / "columns2.jsonl", "w") as f:
    for i, (name, cat) in enumerate(COLUMNS):
        f.write(json.dumps({"id": f"c{i:02d}", "column": name, "samples": [GEN[cat]() for _ in range(8)], "category": cat}, ensure_ascii=False) + "\n")

# Remarks. {x} = gold (type), [[x]] = trap that must not be extracted (kept in text as is).
def co_any(): co = R.choice(CO); return co, R.choice([co[0]] + co[1])
T = [
    lambda: ("{{co}}の{{person}}より、{{part}}（{{prod}}）の納期を前倒しできないか打診あり。", {}),
    lambda: ("{{nick}}から{{part}}の値下げ要請。現行@{{price}}を{{price2}}にしたいとのこと。[[JIS B 1176]]準拠品で可。", {}),
    lambda: ("{{sur}}さん曰く、来月から{{prod}}が月{{n}}個に増える見込み。[[SUS304]]、[[M8]]ねじで変更なし。", {}),
    lambda: ("不具合品 {{part}} / {{lot}} を{{co}}へ返送。窓口は品証の{{person}}、TEL {{phone}}。", {}),
    lambda: ("Quote to {{co_en}} submitted, total {{amount}}. Competitor seems to be {{nick2}}.", {}),
    lambda: ("納入先が{{addr}}に変更。{{sur}}確認済。", {}),
    lambda: ("前回同仕様。[[ISO 9001]]の検査成績書を添付。[[UPS]]で発送。", {}),
    lambda: ("{{part}} と {{part2}} は互換。図面は {{dwg}} を参照。", {}),
    lambda: ("{{person_en}} from {{nick}} called re: {{prod_en}}, needs [[24VDC]] version by {{date}}.", {}),
    lambda: ("{{nick}}の豊田工場向け。{{prod}}は{{part}}に切替（旧品番{{part2}}は廃番）。", {}),
    lambda: ("担当{{sur}}→{{sur2}}へ引継ぎ。メールは{{email}}宛。", {}),
    lambda: ("[[RoHS]]対応品。[[M10x1.25]]の細目ねじ。{{part}}で手配。", {}),
]
TYPES = {"co": "取引先名", "nick": "取引先名", "nick2": "取引先名", "co_en": "取引先名", "person": "人名", "person_en": "人名",
         "sur": "人名", "sur2": "人名", "prod": "製品名", "prod_en": "製品名", "part": "品番", "part2": "品番", "dwg": "図番",
         "lot": "ロット・製造番号", "price": "金額", "price2": "金額", "amount": "金額", "phone": "電話番号", "addr": "住所", "email": "メール"}
import re
rows = []
for rep in range(4):
    for t in T:
        tpl, _ = t()
        (co, co_txt), (co2, _) = co_any(), co_any()
        while co2 is co: co2 = R.choice(CO)
        p = R.choice(PEOPLE); p2 = R.choice([x for x in PEOPLE if x is not p])
        v = {"co": co_txt, "nick": R.choice(co[2]), "nick2": R.choice(co2[2]), "co_en": next((x for x in co[1] if x.isascii()), co[1][-1]),
             "person": R.choice([p[0]] + [x for x in p[1] if not x.isascii()]), "person_en": next((x for x in p[1] if x.isascii()), p[0]),
             "sur": p[2][0], "sur2": p2[2][0], "prod": R.choice(PRODUCTS_JA), "prod_en": R.choice(PRODUCTS_EN), "part": part(), "part2": part(),
             "dwg": drawing(), "lot": lot(), "price": R.choice(["1,280円", "3600円", "12.50ドル"]), "price2": R.choice(["1,150円", "3300円", "11.80ドル"]),
             "amount": f"JPY {R.randint(100,9000)*1000:,}", "phone": phone(), "addr": addr(), "email": email(), "n": R.randint(100, 900), "date": date()}
        keys = re.findall(r"\{\{(\w+)\}\}", tpl)
        traps = re.findall(r"\[\[(.+?)\]\]", tpl)
        text = tpl.replace("[[", "").replace("]]", "")
        for k in keys:
            text = text.replace("{{" + k + "}}", str(v[k]), 1)
        rows.append({"text": text, "gold": [{"text": str(v[k]), "type": TYPES[k]} for k in keys if k in TYPES], "traps": traps})
with open(HERE / "remarks2.jsonl", "w") as f:
    for i, r in enumerate(rows):
        f.write(json.dumps({"id": f"r{i:02d}", **r}, ensure_ascii=False) + "\n")
# What a master table would provide: full and listed variants, not the nicknames used in remarks.
json.dump({"取引先名": [x for co in CO for x in [co[0]] + co[1]], "人名": [x for p in PEOPLE for x in [p[0]] + p[1]],
           "製品名": PRODUCTS_JA + PRODUCTS_EN}, open(HERE / "dict2.json", "w"), ensure_ascii=False, indent=1)
print("columns", len(COLUMNS), "remarks", len(rows), "gold", sum(len(r["gold"]) for r in rows), "traps", sum(len(r["traps"]) for r in rows))
