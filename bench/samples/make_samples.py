#!/usr/bin/env python3
"""Synthetic (fictional) sample data for furoshiki: six kinds of manufacturing / sales data, with the answers.

All companies, people, addresses, phone numbers and part numbers are made up.
Writes into OUT (default bench/samples/out, not committed; run again to recreate — same seed, same files):
  orders.csv        受注明細（Shift_JIS）: 数量×単価＝金額、原価、粗利、自由記述の備考
  quote_*.xlsx      見積書の帳票 3 枚: 宛先・担当・明細・式・隠しシート（原価）・コメント・作成者・社印の画像
  bom.csv           部品表（UTF-8 BOM 付き）: 親子・員数・材質・仕入先・図番
  bop.csv           工程表: 工程・工場・設備・時間・作業者
  inspection.csv    検査データ: 測定値と規格の上限・下限、判定
  customers.xlsx    営業の顧客リスト: 連絡先・住所・売上見込・メモ
  truth.json        答え: 列の種類、伏せるべき文字列（重さ付き）、計算の関係、隠すべき比、単調にそろえる組
Usage: make_samples.py [--out DIR] [--scale N]   (--scale multiplies the row counts, for speed tests)
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import random
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, Side

SEED = 20261212


def fmt(x: float) -> str:
    """A number as plain text: integers without '.0', never in exponent form."""
    return str(int(x)) if float(x).is_integer() else repr(float(x))

# ---- fictional master data ------------------------------------------------------------------
# (正式名, 略称, 英語名)
CUSTOMERS = [
    ("株式会社北斗精密", "北斗", "Hokuto Precision Co., Ltd."),
    ("丸和工業株式会社", "丸和", "MARUWA INDUSTRIES"),
    ("有限会社さくら金型", "さくら金型", "Sakura Mold Ltd."),
    ("東邦ダイカスト株式会社", "東邦", "Toho Diecast Corp."),
    ("株式会社ミナミ電装", "ミナミ", "Minami Denso Inc."),
    ("大成ロジテック株式会社", "大成", "Taisei Logitech Corp."),
    ("株式会社青葉樹脂", "青葉", "Aoba Plastics Co., Ltd."),
    ("協和スプリング株式会社", "協和", "KYOWA SPRING CO., LTD."),
]
SUPPLIERS = [
    ("株式会社竹中鋼材", "竹中", "Takenaka Steel"),
    ("日進ベアリング株式会社", "日進", "Nisshin Bearing Co."),
    ("有限会社やまと化成", "やまと", "Yamato Kasei"),
    ("株式会社光輪電子", "光輪", "Korin Electronics"),
]
OWN_COMPANY = ("株式会社サンプル製作所", "愛知県豊明市栄町南舘3-17", "0562-97-1234", "info@sample-ss.example")
SURNAMES = ["佐藤", "鈴木", "高橋", "田村", "伊藤", "渡辺", "山本", "中村", "小林", "加藤", "吉田", "山田", "松本", "井上", "木村", "清水"]
GIVEN = ["健太", "美咲", "大輔", "由美", "翔", "直子", "拓也", "恵", "誠", "彩", "隆", "真理"]
ROMAJI = {"佐藤": "Sato", "鈴木": "Suzuki", "高橋": "Takahashi", "田村": "Tamura", "伊藤": "Ito", "渡辺": "Watanabe",
          "山本": "Yamamoto", "中村": "Nakamura", "小林": "Kobayashi", "加藤": "Kato", "吉田": "Yoshida", "山田": "Yamada",
          "松本": "Matsumoto", "井上": "Inoue", "木村": "Kimura", "清水": "Shimizu"}
FACTORIES = ["刈谷工場", "豊川工場", "幸田工場", "北九州工場"]
PREFS = [("愛知県", ["刈谷市相生町", "豊川市白鳥町", "安城市今池町", "岡崎市羽根町"]), ("静岡県", ["浜松市中央区高塚町", "磐田市見付"]),
         ("岐阜県", ["各務原市蘇原新生町", "大垣市南頬町"]), ("三重県", ["四日市市日永", "鈴鹿市白子町"])]
# (品番, 品名) with several numbering systems
PARTS = [
    ("HK-2041-A", "ステンレスフランジ"), ("HK-2041-B", "ステンレスフランジ（薄肉）"), ("MW3302B", "油圧シリンダ"),
    ("TB-1150/R", "タイミングプーリ"), ("551-20833", "Bracket Kit"), ("551-20847", "Bearing Housing"),
    ("AQ-77-0912", "Shaft Collar"), ("RX4410C", "リニアガイド"), ("KS-0664", "皿ばね"), ("ZP-8801-S", "Gear Motor Mount"),
    ("CN-3300-02", "コネクタハウジング"), ("FD12-450", "フランジ付きブッシュ"),
]
CHILD_PARTS = [("RM-1001", "丸棒 φ40", "SUS304"), ("RM-1002", "角材 50×50", "S45C"), ("PL-2201", "鋼板 t3.2", "SPCC"),
               ("BR-6204", "Ball Bearing 6204", "SUJ2"), ("SC-0820", "六角ボルト M8×20", "SCM435"),
               ("OR-0350", "Oリング P35", "NBR"), ("CS-1100", "樹脂カバー", "PA66"), ("WR-0075", "ハーネス 750mm", "PVC")]
TRAPS = ["JIS B 1176", "ISO 9001", "SUS304", "M8", "M10x1.25", "24VDC", "RoHS", "UPS", "S45C", "IP67"]
PROCESSES = ["切断", "旋盤", "マシニング", "穴あけ", "熱処理", "研削", "表面処理", "洗浄", "組立", "検査"]
MACHINES = ["NL-2500", "DMU50", "VF-2SS", "LB3000", "GR-08", "HT-炉2", "AS-ライン3"]
INSPECTION_ITEMS = [("外径", 40.0, 0.05), ("長さ", 120.0, 0.2), ("硬度", 45.0, 3.0)]


class Gen:
    def __init__(self, seed: int, scale: int):
        self.r = random.Random(seed)
        self.scale = scale
        self.secrets: list[dict] = []   # {text, kind, tier, file}
        self._seen: set[tuple[str, str]] = set()
        self.files: dict[str, dict] = {}

    # tier "must": identifies a company, person, contact, place or numbered thing; "should": product names
    def secret(self, text, kind, tier, file):
        text = str(text)
        if text and (text, file) not in self._seen:
            self._seen.add((text, file))
            self.secrets.append({"text": text, "kind": kind, "tier": tier, "file": file})
        return text

    def person(self):
        return self.r.choice(SURNAMES), self.r.choice(GIVEN)

    def address(self):
        pref, towns = self.r.choice(PREFS)
        return f"{pref}{self.r.choice(towns)}{self.r.randint(1, 9)}-{self.r.randint(1, 30)}-{self.r.randint(1, 20)}"

    def phone(self):
        return f"0{self.r.choice(['52', '53', '54', '566', '564', '58'])}-{self.r.randint(100, 999)}-{self.r.randint(1000, 9999)}"

    # ---- 1. orders.csv --------------------------------------------------------------------------
    def orders(self, out: Path):
        f = "orders.csv"
        reps = {c[0]: [self.person() for _ in range(2)] for c in CUSTOMERS}
        sales = [self.person() for _ in range(4)]
        cost_rate = {p: self.r.uniform(0.55, 0.85) for p, _ in PARTS}   # per part: margins differ
        base_price = {p: self.r.choice([380, 1150, 2400, 3600, 8800, 12500, 46000]) for p, _ in PARTS}
        rows = []
        d0 = date(2026, 4, 1)
        for i in range(300 * self.scale):
            cust = self.r.choice(CUSTOMERS)
            name_form = self.r.choices([cust[0], cust[0].replace("株式会社", "(株)"), cust[2]], [6, 2, 1])[0]
            rep = self.r.choice(reps[cust[0]])
            sales_rep = self.r.choice(sales)
            part, pname = self.r.choice(PARTS)
            qty = self.r.choice([1, 2, 5, 10, 20, 50, 100, 200, 500])
            price = round(base_price[part] * self.r.uniform(0.9, 1.1), -1 if base_price[part] > 1000 else 0)
            cost = round(price * cost_rate[part], 1)
            amount = qty * price
            cost_amount = int((Decimal(qty) * Decimal(str(cost))).quantize(Decimal(1), ROUND_HALF_UP))   # as Excel's ROUND
            od = d0 + timedelta(days=self.r.randint(0, 240))
            remark = ""
            if self.r.random() < 0.35:
                remark = self.remark(f, cust, rep, part, pname)
            for t, k in [(cust[0], "社名"), (name_form, "社名"), (f"C{CUSTOMERS.index(cust) + 1:04d}", "取引先コード"),
                         (rep[0] + " " + rep[1], "人名"), (sales_rep[0] + " " + sales_rep[1], "人名"), (part, "品番")]:
                self.secret(t, k, "must", f)
            self.secret(pname, "製品名", "should", f)
            factory = self.r.choice(FACTORIES)
            self.secret(factory, "拠点", "should", f)
            self.secret(cust[1], "社名", "must", f)
            so = self.secret(f"SO-{2026}{i + 1:05d}", "番号", "must", f)
            rows.append({"受注番号": so, "受注日": od.strftime("%Y/%m/%d"), "得意先コード": f"C{CUSTOMERS.index(cust) + 1:04d}",
                         "得意先名": name_form, "得意先担当": f"{rep[0]} {rep[1]}", "営業担当": f"{sales_rep[0]} {sales_rep[1]}",
                         "品番": part, "品名": pname, "数量": qty, "単価": fmt(price), "金額": fmt(amount),
                         "原価単価": f"{cost:.1f}", "原価金額": cost_amount, "粗利": fmt(amount - cost_amount),
                         "納期": (od + timedelta(days=self.r.choice([7, 14, 21, 30, 45]))).strftime("%Y/%m/%d"),
                         "納入先": f"{cust[1]} {factory}", "区分": self.r.choice(["通常", "通常", "通常", "特急", "試作"]),
                         "備考": remark})
        with open(out / f, "w", encoding="cp932", newline="") as fh:
            w = csv.DictWriter(fh, list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        self.files[f] = {
            "format": "csv", "encoding": "cp932", "rows": len(rows),
            "columns": {"受注番号": "番号", "受注日": "日付", "得意先コード": "取引先コード", "得意先名": "社名", "得意先担当": "人名",
                        "営業担当": "人名", "品番": "品番", "品名": "製品名", "数量": "数量", "単価": "単価", "金額": "金額",
                        "原価単価": "単価", "原価金額": "金額", "粗利": "金額", "納期": "日付", "納入先": "拠点", "区分": "区分",
                        "備考": "自由記述"},
            "keys": ["受注番号", "得意先コード", "品番"],
            "relations": [{"formula": "金額 = 数量 * 単価"}, {"formula": "原価金額 = round(数量 * 原価単価)"},
                          {"formula": "粗利 = 金額 - 原価金額"}],
            "hide_ratios": [["原価単価", "単価"], ["粗利", "金額"], ["原価金額", "金額"]],
            "numeric_secret": ["単価", "金額", "原価単価", "原価金額", "粗利"],
        }

    def remark(self, f, cust, rep, part, pname):
        r = self.r
        nick = cust[1]
        other = self.person()
        trap = r.choice(TRAPS)
        fw = part.translate(str.maketrans("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ-/", "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ－／"))
        price = r.choice([1150, 3600, 8800, 420])
        templates = [
            (f"{nick}さんの{rep[0]}様より{part}（{pname}）の納期前倒し依頼あり。{trap}準拠で変更なし。",
             [(nick, "社名", "must"), (rep[0], "人名", "must"), (part, "品番", "must"), (pname, "製品名", "should")]),
            (f"{cust[0]} {other[0]}課長から{fw}の値下げ要請。現行@{price}円→{price - 100}円希望。",
             [(cust[0], "社名", "must"), (other[0], "人名", "must"), (fw, "品番", "must"), (f"{price}", "金額", "should")]),
            (f"Sample of {pname} sent to {cust[2]} via UPS. Contact: {ROMAJI[rep[0]]} ({rep[0]}).",
             [(pname, "製品名", "should"), (cust[2], "社名", "must"), (ROMAJI[rep[0]], "人名", "must"), (rep[0], "人名", "must")]),
            (f"{r.choice(FACTORIES)}への直送。担当{other[0]}{other[1]}（{self.phone()}）へ事前連絡のこと。",
             [(None, "拠点", "should"), (f"{other[0]}{other[1]}", "人名", "must"), (None, "電話番号", "must")]),
            (f"{nick}向け{pname}、{trap}の材料証明添付。前回ロットLOT{r.randint(2400, 2499)}{r.choice('ABC')}で寸法不良あり。",
             [(nick, "社名", "must"), (pname, "製品名", "should"), (None, "ロット", "must")]),
        ]
        text, ents = r.choice(templates)
        for t, k, tier in ents:
            if t is None:   # value only known after formatting: pick it from the text
                if k == "拠点":
                    t = next(x for x in FACTORIES if x in text)
                elif k == "電話番号":
                    t = text.split("（")[1].split("）")[0]
                elif k == "ロット":
                    t = text[text.index("LOT"):text.index("LOT") + 8]
            self.secret(t, k, tier, f)
        return text

    # ---- 2. quote_*.xlsx (帳票) -------------------------------------------------------------------
    def quotes(self, out: Path):
        thin = Side(style="thin")
        for n in range(3):
            cust = CUSTOMERS[n * 2]
            f = f"quote_Q2026-{n + 31:04d}.xlsx"
            rep = self.person(); own = self.person()
            wb = Workbook()
            ws = wb.active
            ws.title = "御見積書"
            wb.properties.creator = f"{own[0]} {own[1]}"
            wb.properties.lastModifiedBy = f"{own[0]} {own[1]}"
            ws.column_dimensions["A"].width = 5
            for c, wdt in zip("BCDEFG", [16, 26, 8, 6, 12, 14]):
                ws.column_dimensions[c].width = wdt
            ws.merge_cells("B2:G2")
            ws["B2"] = "御 見 積 書"; ws["B2"].font = Font(size=18, bold=True); ws["B2"].alignment = Alignment(horizontal="center")
            ws["B4"] = f"{cust[0]} 御中"; ws["B4"].font = Font(size=13, bold=True)
            ws["B5"] = f"{rep[0]} {rep[1]} 様"
            ws["F4"] = "見積番号"; ws["G4"] = f"Q2026-{n + 31:04d}"
            ws["F5"] = "見積日"; ws["G5"] = datetime(2026, 11, 4 + n * 7); ws["G5"].number_format = "yyyy/mm/dd"
            ws["F6"] = "有効期限"; ws["G6"] = "見積日より30日"
            ws["B7"] = "件名"; ws["C7"] = f"{cust[1]}様向け 量産部品 御見積"
            ws["E8"] = OWN_COMPANY[0]; ws["E9"] = OWN_COMPANY[1]; ws["E10"] = f"TEL {OWN_COMPANY[2]}"
            ws["E11"] = f"担当：{own[0]} {own[1]}"
            ws["B13"] = "下記の通り御見積申し上げます。"
            heads = ["No", "品番", "品名", "数量", "単位", "単価", "金額"]
            for j, h in enumerate(heads):
                c = ws.cell(row=15, column=1 + j, value=h); c.font = Font(bold=True); c.border = Border(bottom=thin)
            items = self.r.sample(PARTS, 4)
            cost_sheet = []
            for k, (part, pname) in enumerate(items):
                row = 16 + k
                qty = self.r.choice([10, 50, 100, 300]); price = self.r.choice([420, 1180, 2650, 3900, 9800])
                ws.cell(row=row, column=1, value=k + 1); ws.cell(row=row, column=2, value=part); ws.cell(row=row, column=3, value=pname)
                ws.cell(row=row, column=4, value=qty); ws.cell(row=row, column=5, value="個"); ws.cell(row=row, column=6, value=price)
                ws.cell(row=row, column=7, value=f"=D{row}*F{row}")
                self.secret(part, "品番", "must", f); self.secret(pname, "製品名", "should", f)
                cost_sheet.append((part, round(price * self.r.uniform(0.5, 0.8), 1), row))
            last = 16 + len(items) - 1
            ws["F21"] = "小計"; ws["G21"] = f"=SUM(G16:G{last})"
            ws["F22"] = "消費税(10%)"; ws["G22"] = "=ROUNDDOWN(G21*0.1,0)"
            ws["F23"] = "合計"; ws["G23"] = "=G21+G22"; ws["G23"].font = Font(bold=True)
            ws["B25"] = "備考"
            note = f"納入場所：{cust[1]} {FACTORIES[n]}。{rep[0]}様ご指示の{items[0][0]}は{TRAPS[n]}対応品となります。"
            ws.merge_cells("C25:G26"); ws["C25"] = note
            ws["G4"].comment = Comment(f"{cust[1]}の購買 {rep[0]}さんに口頭で値引き 5% まで可と伝達済み", own[0])
            # hidden sheet with costs: a typical leak in real quotation files
            hs = wb.create_sheet("原価計算")
            hs.sheet_state = "hidden"
            hs.append(["品番", "原価単価", "見積単価", "粗利率"])
            for part, cost, row in cost_sheet:
                hs.append([part, cost, f"='御見積書'!F{row}", f"=1-B{hs.max_row + 1}/C{hs.max_row + 1}"])
            self.add_stamp(ws, own[0])
            wb.save(out / f)
            for t, k in [(cust[0], "社名"), (cust[1], "社名"), (f"{rep[0]} {rep[1]}", "人名"), (rep[0], "人名"),
                         (f"{own[0]} {own[1]}", "人名"), (OWN_COMPANY[0], "社名"), (OWN_COMPANY[1], "住所"),
                         (OWN_COMPANY[2], "電話番号"), (f"Q2026-{n + 31:04d}", "番号")]:
                self.secret(t, k, "must", f)
            self.secret(FACTORIES[n], "拠点", "should", f)
            self.files[f] = {"format": "xlsx-form", "sheets": ["御見積書", "原価計算(隠し)"],
                             "formulas": ["G16:G19 = D*F", "G21 = SUM", "G22 = ROUNDDOWN(G21*0.1)", "G23 = G21+G22"],
                             "outside_values": ["comment G4", "creator", "lastModifiedBy", "hidden sheet 原価計算", "image (stamp)"],
                             "hide_ratios_note": "原価計算 sheet holds 原価単価 vs 見積単価"}

    def add_stamp(self, ws, name):
        """A small red 'company stamp' image (needs Pillow; skipped without it)."""
        try:
            from PIL import Image, ImageDraw
            from openpyxl.drawing.image import Image as XLImage
        except ImportError:
            return
        img = Image.new("RGBA", (80, 80), (255, 255, 255, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 76, 76), outline=(200, 30, 30, 255), width=4)
        d.text((22, 32), "SAMPLE", fill=(200, 30, 30, 255))
        buf = io.BytesIO(); img.save(buf, "PNG"); buf.seek(0)
        ws.add_image(XLImage(buf), "G9")

    # ---- 3. bom.csv ------------------------------------------------------------------------------
    def bom(self, out: Path):
        f = "bom.csv"
        rows = []
        for parent, pname in PARTS:
            for child, cname, mat in self.r.sample(CHILD_PARTS, self.r.randint(2, 5)):
                sup = self.r.choice(SUPPLIERS)
                dwg = f"DWG-{self.r.randint(2019, 2026)}-{self.r.randint(1000, 9999)} Rev.{self.r.choice('ABC')}"
                rows.append({"親品番": parent, "親品名": pname, "子品番": child, "子品名": cname, "員数": self.r.choice([1, 2, 4, 6, 8]),
                             "単位": "個", "材質": mat, "仕入先": sup[0], "仕入単価": f"{self.r.choice([35, 120, 480, 1250, 3300]) * 1.0:.1f}",
                             "図番": dwg})
                for t, k in [(parent, "品番"), (child, "品番"), (sup[0], "社名"), (dwg, "図番")]:
                    self.secret(t, k, "must", f)
        rows = rows * self.scale
        with open(out / f, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, list(rows[0])); w.writeheader(); w.writerows(rows)
        self.files[f] = {"format": "csv", "encoding": "utf-8-sig", "rows": len(rows),
                         "columns": {"親品番": "品番", "親品名": "製品名", "子品番": "品番", "子品名": "製品名", "員数": "数量", "単位": "単位",
                                     "材質": "材質", "仕入先": "社名", "仕入単価": "単価", "図番": "図番"},
                         "keys": ["親品番", "子品番"], "numeric_secret": ["仕入単価"],
                         "not_secret": ["材質（SUS304 などは伏せない）", "単位"]}

    # ---- 4. bop.csv ------------------------------------------------------------------------------
    def bop(self, out: Path):
        f = "bop.csv"
        rows = []
        for part, _ in PARTS:
            factory = self.r.choice(FACTORIES)
            for no, proc in enumerate(self.r.sample(PROCESSES, self.r.randint(3, 6)), 1):
                op = self.person()
                rows.append({"品番": part, "工程No": no * 10, "工程名": proc, "工場": factory, "設備": self.r.choice(MACHINES),
                             "段取時間_分": self.r.choice([5, 10, 15, 30, 45]), "加工時間_秒": round(self.r.uniform(8, 600), 1),
                             "作業者": f"{op[0]} {op[1]}"})
                self.secret(f"{op[0]} {op[1]}", "人名", "must", f)
            self.secret(part, "品番", "must", f); self.secret(factory, "拠点", "should", f)
        rows = rows * self.scale
        with open(out / f, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, list(rows[0])); w.writeheader(); w.writerows(rows)
        self.files[f] = {"format": "csv", "encoding": "utf-8", "rows": len(rows),
                         "columns": {"品番": "品番", "工程No": "区分", "工程名": "区分", "工場": "拠点", "設備": "設備",
                                     "段取時間_分": "数量", "加工時間_秒": "数量", "作業者": "人名"},
                         "keys": ["品番"], "numeric_secret": ["加工時間_秒"]}

    # ---- 5. inspection.csv -----------------------------------------------------------------------
    def inspection(self, out: Path):
        f = "inspection.csv"
        rows = []
        inspectors = [self.person() for _ in range(3)]
        t0 = datetime(2026, 10, 1, 8, 0)
        for i in range(400 * self.scale):
            part = self.r.choice(PARTS[:4])[0]
            lot = f"L{26}{self.r.randint(100, 140)}-{self.r.choice('ABCD')}"
            sn = f"SN{self.r.randint(10_000_000, 99_999_999)}"
            insp = self.r.choice(inspectors)
            row = {"検査日時": (t0 + timedelta(minutes=7 * i)).strftime("%Y-%m-%d %H:%M"), "品番": part, "ロット": lot,
                   "シリアル": sn, "検査員": f"{insp[0]} {insp[1]}"}
            ok = True
            for name, nominal, tol in INSPECTION_ITEMS:
                m = round(self.r.gauss(nominal, tol / 2.2), 3)
                row[f"{name}_測定"] = m; row[f"{name}_上限"] = nominal + tol; row[f"{name}_下限"] = nominal - tol
                ok &= nominal - tol <= m <= nominal + tol
            row["判定"] = "OK" if ok else "NG"
            rows.append(row)
            for t, k in [(part, "品番"), (lot, "ロット"), (sn, "シリアル"), (f"{insp[0]} {insp[1]}", "人名")]:
                self.secret(t, k, "must", f)
        with open(out / f, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, list(rows[0])); w.writeheader(); w.writerows(rows)
        cols = {"検査日時": "日付", "品番": "品番", "ロット": "ロット・製造番号", "シリアル": "ロット・製造番号", "検査員": "人名", "判定": "区分"}
        for name, _, _ in INSPECTION_ITEMS:
            cols |= {f"{name}_測定": "測定値", f"{name}_上限": "規格値", f"{name}_下限": "規格値"}
        self.files[f] = {"format": "csv", "encoding": "utf-8", "rows": len(rows), "columns": cols, "keys": ["品番", "ロット"],
                         "monotone": [[f"{n}_測定", f"{n}_下限", f"{n}_上限"] for n, _, _ in INSPECTION_ITEMS],
                         "judge": {"column": "判定", "ok": "OK", "ng": "NG"},
                         "numeric_secret": [],   # by design the order inside an item is kept (pass/fail); checked by "monotone"
                         "monotone_changed": [f"{n}_測定" for n, _, _ in INSPECTION_ITEMS]}

    # ---- 6. customers.xlsx -----------------------------------------------------------------------
    def customers(self, out: Path):
        f = "customers.xlsx"
        wb = Workbook(); ws = wb.active; ws.title = "顧客一覧"
        heads = ["会社名", "部署", "担当者", "メール", "電話", "郵便番号", "住所", "ランク", "年間売上見込(円)", "最終訪問日", "メモ"]
        ws.append(heads)
        n = 0
        for _ in range(self.scale):
            for cust in CUSTOMERS:
                for _ in range(self.r.randint(1, 3)):
                    p = self.person()
                    mail = f"{ROMAJI[p[0]].lower()}.{self.r.randint(10, 99)}@{cust[2].split()[0].lower().strip(',')}.example.co.jp"
                    tel, addr = self.phone(), self.address()
                    zipc = f"{self.r.randint(400, 519)}-{self.r.randint(1000, 9999)}"
                    sales = self.r.choice([1.2e6, 4.8e6, 1.5e7, 3.2e7, 8.0e7, 2.4e8])
                    memo = self.r.choice([
                        f"{p[0]}さんは来期から購買課長。{cust[1]}の{self.r.choice(FACTORIES)}立ち上げ案件あり。",
                        f"競合は{self.r.choice(SUPPLIERS)[1]}。価格より納期重視。{self.r.choice(TRAPS)}対応を要求される。",
                        "", f"展示会で名刺交換（{ROMAJI[p[0]]} {p[1]}）。年明けに再訪。"])
                    ws.append([cust[0], self.r.choice(["購買部", "生産技術課", "品質保証部", "資材課"]), f"{p[0]} {p[1]}", mail, tel, zipc,
                               addr, self.r.choice("ABC"), sales, date(2026, self.r.randint(1, 11), self.r.randint(1, 28)), memo])
                    n += 1
                    for t, k in [(cust[0], "社名"), (f"{p[0]} {p[1]}", "人名"), (mail, "メール"), (tel, "電話番号"), (zipc, "郵便番号"), (addr, "住所")]:
                        self.secret(t, k, "must", f)
                    if memo:
                        for word in [p[0], cust[1], ROMAJI[p[0]]] + [x for x in FACTORIES if x in memo] + [s[1] for s in SUPPLIERS if s[1] in memo]:
                            if word in memo:
                                self.secret(word, "社名" if word in (cust[1], *[s[1] for s in SUPPLIERS]) else "人名" if word in (p[0], ROMAJI[p[0]]) else "拠点",
                                            "should" if word in FACTORIES else "must", f)
        for row in ws.iter_rows(min_row=2, min_col=10, max_col=10):
            row[0].number_format = "yyyy/mm/dd"
        wb.save(out / f)
        self.files[f] = {"format": "xlsx", "rows": n,
                         "columns": {"会社名": "社名", "部署": "区分", "担当者": "人名", "メール": "メール", "電話": "電話番号", "郵便番号": "郵便番号",
                                     "住所": "住所", "ランク": "区分", "年間売上見込(円)": "金額", "最終訪問日": "日付", "メモ": "自由記述"},
                         "keys": ["会社名"], "numeric_secret": ["年間売上見込(円)"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(__file__).parent / "out"))
    ap.add_argument("--scale", type=int, default=1)
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    g = Gen(SEED, a.scale)
    for step in (g.orders, g.quotes, g.bom, g.bop, g.inspection, g.customers):
        step(out)
    truth = {"seed": SEED, "scale": a.scale, "files": g.files, "secrets": g.secrets, "traps": TRAPS}
    (out / "truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
    must = sum(s["tier"] == "must" for s in g.secrets)
    print(f"wrote {len(g.files)} files + truth.json to {out}  (secrets: {must} must, {len(g.secrets) - must} should)")


if __name__ == "__main__":
    main()
