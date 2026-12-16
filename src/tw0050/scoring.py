#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""0050 推薦指數（0–100）與散戶銀彈評分邏輯。

本模組由 live 腳本 tw0050_report.py 拆出，評分結果與原版完全一致：
同一份輸入 → 同一份 (total, det, stage) 與同一份總分燈號。

所有權重與門檻集中在本檔頂部常數區（band 表格），方便其他 AI 調整：
改門檻只需改表格，不必動評分函式本體。每個 band 條目為
    (threshold, op, points, template)
op 為 ">=" / "<=" / "<" / ">"，依序比對、第一個命中者勝出；
template 可用 {v}（原值）、{a}（絕對值）、{basis}（比較基準）。
det 訊息文字與原版逐字一致（包含 ⚠️ 缺值中性分訊息）。

維度權重（滿分 100）：
  1. 散戶銀彈消耗度與買力枯竭訊號  40 分（核心）
  2. 技術面位階與超跌程度          25 分
  3. 大戶與法人籌碼轉折            20 分
  4. 國安基金與消息面              15 分

評分函式皆為純函式：輸入為已驗證數字或 None；None 時給中性分並標註 ⚠️，
絕不編造數字。階段：dim1 <= 14 子彈滿滿瘋搶、15–27 套牢觀望、28+ 彈盡援絕。
"""
import operator

# ---------------------------------------------------------------------------
# 權重與階段切分（改權重／切分點只改這裡）
# ---------------------------------------------------------------------------
W_RETAIL = 40   # 維度 1：散戶銀彈消耗度（零股10 + 折溢價8 + 融資6 + 維持率5 + 集保5 + MoneyDJ散戶6）
W_TECH = 25     # 維度 2：技術面位階與超跌程度（強化均線乖離14 + RSI5 + KD3 + 量能3）
W_CHIP = 15     # 維度 3：大戶與法人籌碼轉折（外資0050 6 + 外資大盤3 + 投信3 + 期貨3）
W_NEWS = 20     # 維度 4：恐懼貪婪與國安消息（CNN恐懼貪婪8 + 國安基金7 + 消息面5）

STAGE_CUT_FRENZY = 14   # dim1 <= 14：子彈滿滿瘋搶（stage 1）
STAGE_CUT_COOLING = 27  # dim1 <= 27：套牢觀望（stage 2）；否則彈盡援絕（stage 3）

# 均線乖離子分公式（強化乖離權重）：s = clamp(round(MA_DEV_BASE + (-avg_dev) * MA_DEV_SLOPE), 0, MA_DEV_MAX)
MA_DEV_BASE = 7
MA_DEV_SLOPE = 0.40
MA_DEV_MAX = 14

# 缺值時的中性分
NEUTRAL = {
    "odd_ratio": 5, "premium": 4, "margin": 3, "maint": 3, "tdcc": 3, "mdj_retail": 3,
    "ma_dev": 7, "rsi": 3, "kd": 2, "vol": 2,
    "f0050": 3, "f_mkt": 2, "trust": 2, "fut": 2,
    "fear_greed": 4,
}

# ---------------------------------------------------------------------------
# Band 表格（門檻／分數／訊息模板；det 訊息與原版逐字一致）
# ---------------------------------------------------------------------------
# 維度 1a：零股熱度（10 分；今日零股量 / 前 5 日中位數）
ODD_RATIO_BANDS = [
    (3.0, ">=", 2, "今日零股量為{basis} {v:.1f} 倍，爆量瘋搶"),
    (1.5, ">=", 4, "今日零股量為{basis} {v:.1f} 倍，明顯升溫"),
    (0.8, ">=", 7, "今日零股量為{basis} {v:.1f} 倍，持平"),
    (0.4, ">=", 9, "今日零股量為{basis} {v:.1f} 倍，明顯降溫"),
]
ODD_RATIO_DEFAULT = (10, "今日零股量僅{basis} {v:.1f} 倍，急凍")

# 維度 1b：折溢價（8 分；下跌日溢價＝散戶瘋搶，折價＝買力退潮）
PREMIUM_BANDS = [
    (0.3, ">=", 1, "+{v:.2f}%（明顯溢價，散戶搶進）"),
    (0.1, ">=", 2, "+{v:.2f}%（小幅溢價，仍有人搶）"),
    (-0.1, ">=", 5, "{v:+.2f}%（近乎平價）"),
    (-0.3, ">=", 7, "{v:+.2f}%（小幅折價，買力退潮）"),
]
PREMIUM_DEFAULT = (8, "{v:+.2f}%（明顯折價，散戶買不動）")

# 維度 1c：融資變化（6 分；逆勢大增＝散戶加槓桿接刀）
#   優先用 0050 個股融資餘額單日變化 %，無則用大盤融資餘額單日增減（億元）。
MARGIN_0050_BANDS = [
    (3, ">=", 1, "0050 融資餘額單日 +{v:.2f}%，逆勢大增"),
    (1, ">=", 2, "0050 融資餘額單日 +{v:.2f}%，持續增加"),
    (-1, ">=", 4, "0050 融資餘額單日 {v:+.2f}%，變化不大"),
    (-3, ">=", 5, "0050 融資餘額單日 {v:+.2f}%，開始減肥"),
]
MARGIN_0050_DEFAULT = (6, "0050 融資餘額單日 {v:+.2f}%，大幅減肥")
MARGIN_MKT_BANDS = [
    (40, ">=", 1, "最新一日融資餘額 +{v:.2f} 億元，逆勢大增"),
    (10, ">=", 2, "最新一日融資餘額 +{v:.2f} 億元，持續增加"),
    (-10, ">=", 4, "最新一日融資餘額 {v:+.2f} 億元，變化不大"),
    (-40, ">=", 5, "最新一日融資餘額 {v:+.2f} 億元，開始減肥"),
]
MARGIN_MKT_DEFAULT = (6, "最新一日融資餘額 {v:+.2f} 億元，大幅減肥")

# 維度 1d：維持率（5 分；140% 警戒、135% 以下斷頭潮）
MAINT_BANDS = [
    (135, "<", 5, "{v:.2f}%（低於 135%，斷頭潮區）"),
    (140, "<", 4, "{v:.2f}%（跌破 140% 警戒）"),
    (150, "<", 3, "{v:.2f}%（逼近警戒）"),
    (160, "<", 2, "{v:.2f}%（仍有緩衝）"),
]
MAINT_DEFAULT = (1, "{v:.2f}%（遠高於警戒，無斷頭壓力）")

# 維度 1e：集保週散戶變化（5 分）
TDCC_BANDS = [
    (0.5, ">=", 1, "50 張以下散戶持股比率 +{v:.2f} 百分點，散戶增持"),
    (0.1, ">=", 2, "50 張以下散戶持股比率 +{v:.2f} 百分點"),
    (-0.1, ">=", 3, "50 張以下散戶持股比率 {v:+.2f} 百分點，持平"),
    (-0.5, ">=", 4, "50 張以下散戶持股比率 {v:+.2f} 百分點，散戶減持"),
]
TDCC_DEFAULT = (5, "50 張以下散戶持股比率 {v:+.2f} 百分點，散戶明顯出清")

# 維度 1f：MoneyDJ 大盤散戶指標買賣淨差（6 分；buy_pct - sell_pct，負值代表散戶賣壓沉重/恐慌退場）
MDJ_RETAIL_BANDS = [
    (0.50, ">=", 1, "買賣淨差 {v:+.2f}%（散戶積極追買，籌碼偏亂）"),
    (0.15, ">=", 2, "買賣淨差 {v:+.2f}%（散戶買盤略強）"),
    (-0.15, ">=", 3, "買賣淨差 {v:+.2f}%（散戶買賣拉鋸）"),
    (-0.50, ">=", 5, "買賣淨差 {v:+.2f}%（散戶轉為淨賣出）"),
]
MDJ_RETAIL_DEFAULT = (6, "買賣淨差 {v:+.2f}%（散戶大舉殺出，反向訊號）")

# 維度 2：RSI（5 分）、KD（3 分）、量能（3 分）
RSI_BANDS = [
    (25, "<", 5, "{v:.1f}（極度超賣）"),
    (30, "<", 4, "{v:.1f}（超賣）"),
    (40, "<", 3, "{v:.1f}（偏弱）"),
    (55, "<", 2, "{v:.1f}（中性）"),
]
RSI_DEFAULT = (1, "{v:.1f}（偏熱）")
KD_BANDS = [
    (15, "<", 3, "K={v}（低檔鈍化）"),
    (25, "<", 2, "K={v}（低檔）"),
    (50, "<", 1, "K={v}（中性偏低）"),
]
KD_DEFAULT = (0, "K={v}（偏高）")
VOL_BANDS = [
    (1.5, ">=", 1, "今日成交量為 20 日均量 {v:.2f} 倍，恐慌爆量換手"),
    (1.2, ">=", 2, "今日成交量為 20 日均量 {v:.2f} 倍，放量"),
    (0.8, ">=", 2, "今日成交量為 20 日均量 {v:.2f} 倍，量能正常"),
]
VOL_DEFAULT = (3, "今日成交量僅 20 日均量 {v:.2f} 倍，爆量後量縮")

# 維度 3：外資 0050（6 分）、外資全市場（3 分）、投信全市場（3 分）、外資期貨空單（3 分）
F0050_BANDS = [
    (-100_000_000, "<=", 1, "單日賣超 {a:,.0f} 股，巨量倒貨"),
    (-20_000_000, "<", 2, "單日賣超 {a:,.0f} 股，大幅賣超"),
    (0, "<", 4, "單日賣超 {a:,.0f} 股，小幅賣超"),
    (20_000_000, "<", 5, "單日買超 {v:,.0f} 股，小幅買超"),
]
F0050_DEFAULT = (6, "單日買超 {v:,.0f} 股，積極買進")
WHALE_INTRADAY_BANDS = [
    (-25_000, "<=", 1, "盤中大戶淨賣超 {a:,.0f} 張，大戶倒貨"),
    (-8_000, "<", 2, "盤中大戶淨賣超 {a:,.0f} 張，賣壓偏重"),
    (0, "<", 3, "盤中大戶淨賣超 {a:,.0f} 張，小幅偏賣"),
    (8_000, "<", 4, "盤中大戶淨買超 {v:,.0f} 張，小幅買超"),
    (20_000, "<", 5, "盤中大戶淨買超 {v:,.0f} 張，積極買進"),
]
WHALE_INTRADAY_DEFAULT = (6, "盤中大戶淨買超 {v:,.0f} 張，大戶強力掃貨")
F_MKT_BANDS = [
    (-300, "<=", 0, "單日賣超 {a:.2f} 億元，系統性倒貨"),
    (-100, "<=", 1, "單日賣超 {a:.2f} 億元"),
    (50, "<=", 2, "單日 {v:+.2f} 億元，變化不大"),
]
F_MKT_DEFAULT = (3, "單日買超 {v:.2f} 億元")
TRUST_BANDS = [
    (-50, "<=", 0, "單日賣超 {a:.2f} 億元，連法人同步賣"),
    (0, "<", 1, "單日賣超 {a:.2f} 億元"),
    (50, "<", 2, "單日買超 {v:.2f} 億元，小幅撐盤"),
]
TRUST_DEFAULT = (3, "單日買超 {v:.2f} 億元，積極撐盤")
FUT_BANDS = [
    (-2000, "<=", 0, "單日增加 {a:,.0f} 口，空方加碼"),
    (0, "<", 1, "單日增加 {a:,.0f} 口"),
    (3000, "<", 2, "單日減少 {v:,.0f} 口，空單小幅回補"),
]
FUT_DEFAULT = (3, "單日減少 {v:,.0f} 口，空單明顯回補")

# 維度 4：CNN 恐懼貪婪（8 分）、國安基金（7 分）、消息面（5 分）
FEAR_GREED_BANDS = [
    (20, "<=", 8, "{v:.1f}（極度恐懼，長線超跌）"),
    (35, "<=", 6, "{v:.1f}（恐懼區間）"),
    (55, "<=", 4, "{v:.1f}（中性情緒）"),
    (75, "<=", 2, "{v:.1f}（貪婪偏熱）"),
]
FEAR_GREED_DEFAULT = (0, "{v:.1f}（極度貪婪，防追高）")

NSF_POINTS = {
    "active": (7, "第 10 次護盤進行中"),
    "standby": (5, "已授權待命"),
    "exit": (3, "護盤結束退場"),
    "none": (2, "目前無新護盤訊號"),
}
NEWS_POINTS = {
    "high": (1, "系統性利空擴散（美股重挫、權值股利空、事件風險未除）"),
    "low": (5, "利空鈍化或出現利多催化"),
    "mid": (3, "漲跌互見，無單一主導利空"),
}

# 總分燈號切分（由高到低；第一個 score >= threshold 者勝出）
BAND_CUTS = [
    (80, "🟢", "強烈適合買入（散戶已枯竭＋長線超跌）", "積極分批加碼"),
    (65, "🟡", "適合買入（小額試單）", "小額分批試單"),
    (45, "⚪", "暫時觀望（維持定期定額，不額外加碼）", "暫時觀望，維持定期定額"),
    (25, "🟠", "不建議買入（散戶子彈仍多、接刀風險高）", "不建議買入，防接刀"),
]
BAND_DEFAULT = ("🔴", "強烈觀望（過熱或急殺未止穩，保留現金）", "強烈觀望，保留現金")


# ---------------------------------------------------------------------------
# Band 查詢 helper
# ---------------------------------------------------------------------------
_OPS = {">=": operator.ge, "<=": operator.le, "<": operator.lt, ">": operator.gt}


def _pick(v, bands, default):
    """依序比對 bands 的 (threshold, op, points, template)，
    回傳第一個命中的 (points, 已格式化的 template)，否則回傳 default。
    模板可用 {v}（原值）、{a}（絕對值）、{basis}（比較基準）。"""
    for th, op, pts, tpl in bands:
        if _OPS[op](v, th):
            return pts, tpl
    return default


def _band_det(label, v, bands, default, max_pts, basis=None):
    """回傳 (points, det 訊息)：f"{label}：{template} → {points}/{max_pts}"。
    注意原版排版細節：模板以全形右括號「）」結尾時，→ 前沒有空格
    （如「（斷頭潮區）→ 5/5」）；其餘模板 → 前有一格空格。"""
    pts, tpl = _pick(v, bands, default)
    text = tpl.format(v=v, a=abs(v), basis=basis)
    sep = "" if text.endswith("）") else " "
    return pts, f"{label}：{text}{sep}→ {pts}/{max_pts}"


# ---------------------------------------------------------------------------
# 評分函式（純函式；None 時給中性分並標註 ⚠️）
# ---------------------------------------------------------------------------
def score_retail_ammo(inp):
    """維度 1：散戶銀彈消耗度（滿分 40）。inp keys：
    odd_ratio（今日零股量 / 前 5 日中位數）、premium_pct（折溢價 %）、
    margin_chg_yi（最新融資餘額單日增減，億元）、maint_rate（維持率 %）、
    retail_chg_pp（集保 50 張以下散戶持股比率週變化，百分點；None=無對照）、
    mdj_retail_net（MoneyDJ 大盤散戶買進減賣出指標淨差 %；None=未取得）。
    回傳 (score, details[list], stage_key)。stage: 1=子彈滿滿瘋搶 / 2=套牢觀望 / 3=彈盡援絕。"""
    det, total = [], 0
    # a. 零股熱度（10 分）；odd_ratio_basis 說明比較基準（前 5 日中位數／前一日）
    basis = inp.get("odd_ratio_basis", "前 5 日中位數")
    r = inp.get("odd_ratio")
    if r is None:
        det.append("零股熱度：⚠️ 未取得，給中性 5/10（改以成交量能與折溢價輔助判讀）")
        total += NEUTRAL["odd_ratio"]
    else:
        p, msg = _band_det("零股熱度", r, ODD_RATIO_BANDS, ODD_RATIO_DEFAULT, 10, basis=basis)
        det.append(msg)
        total += p
    # b. 折溢價（8 分；下跌日溢價＝散戶瘋搶，折價＝買力退潮）
    p = inp.get("premium_pct")
    if p is None:
        det.append("折溢價：⚠️ 未取得，給中性 4/8")
        total += NEUTRAL["premium"]
    else:
        pts, msg = _band_det("折溢價", p, PREMIUM_BANDS, PREMIUM_DEFAULT, 8)
        det.append(msg)
        total += pts
    # c. 融資變化（6 分；逆勢大增＝散戶加槓桿接刀）
    mc_pct = inp.get("margin_0050_chg_pct")
    mc = inp.get("margin_chg_yi")
    if mc_pct is not None:
        pts, msg = _band_det("融資變化", mc_pct, MARGIN_0050_BANDS, MARGIN_0050_DEFAULT, 6)
        det.append(msg)
        total += pts
    elif mc is None:
        det.append("融資變化：⚠️ 未取得，給中性 3/6")
        total += NEUTRAL["margin"]
    else:
        pts, msg = _band_det("融資變化", mc, MARGIN_MKT_BANDS, MARGIN_MKT_DEFAULT, 6)
        det.append(msg)
        total += pts
    # d. 維持率（5 分；140% 警戒、135% 以下斷頭潮）
    mr = inp.get("maint_rate")
    if mr is None:
        det.append("維持率：⚠️ 未取得，給中性 3/5")
        total += NEUTRAL["maint"]
    else:
        pts, msg = _band_det("維持率", mr, MAINT_BANDS, MAINT_DEFAULT, 5)
        det.append(msg)
        total += pts
    # e. 集保週散戶變化（5 分）
    rc = inp.get("retail_chg_pp")
    if rc is None:
        det.append("集保週變化：⚠️ 無上週對照，給中性 3/5")
        total += NEUTRAL["tdcc"]
    else:
        pts, msg = _band_det("集保週變化", rc, TDCC_BANDS, TDCC_DEFAULT, 5)
        det.append(msg)
        total += pts
    # f. MoneyDJ 大盤散戶指標買賣淨差（6 分）
    mdj = inp.get("mdj_retail_net")
    if mdj is None:
        det.append("MoneyDJ 散戶指標：⚠️ 未取得，給中性 3/6")
        total += NEUTRAL["mdj_retail"]
    else:
        pts, msg = _band_det("MoneyDJ 散戶指標", mdj, MDJ_RETAIL_BANDS, MDJ_RETAIL_DEFAULT, 6)
        det.append(msg)
        total += pts
    stage = 1 if total <= STAGE_CUT_FRENZY else (2 if total <= STAGE_CUT_COOLING else 3)
    return total, det, stage


def score_technicals(t):
    """維度 2：技術面位階與超跌程度（滿分 25）。"""
    det, total = [], 0
    # 均線乖離（14 分；強化權重，以 20/60/240MA 平均乖離為錨）
    devs = [t.get("dev20"), t.get("dev60"), t.get("dev240")]
    devs = [x for x in devs if x is not None]
    if not devs:
        det.append("均線乖離：⚠️ 均線不足，給中性 7/14")
        total += NEUTRAL["ma_dev"]
    else:
        avg_dev = sum(devs) / len(devs)
        s = clamp(round(MA_DEV_BASE + (-avg_dev) * MA_DEV_SLOPE), 0, MA_DEV_MAX)
        d20 = f"{t.get('dev20'):+.2f}%" if t.get('dev20') is not None else "—"
        d60 = f"{t.get('dev60'):+.2f}%" if t.get('dev60') is not None else "—"
        d240 = f"{t.get('dev240'):+.2f}%" if t.get('dev240') is not None else "—"
        det.append(f"均線乖離：平均乖離 {avg_dev:+.2f}%（20MA {d20}、60MA {d60}、"
                   f"240MA {d240}）→ {s}/14")
        total += s
    # RSI（5 分）
    rsi = t.get("rsi14")
    if rsi is None:
        det.append("RSI：⚠️ 無法計算，給中性 3/5")
        total += NEUTRAL["rsi"]
    else:
        pts, msg = _band_det("RSI14", rsi, RSI_BANDS, RSI_DEFAULT, 5)
        det.append(msg)
        total += pts
    # KD（3 分）
    k = t.get("k9")
    if k is None:
        det.append("KD：⚠️ 無法計算，給中性 2/3")
        total += NEUTRAL["kd"]
    else:
        pts, msg = _band_det("KD", k, KD_BANDS, KD_DEFAULT, 3)
        det.append(msg)
        total += pts
    # 量能（3 分）：恐慌爆量後量縮止穩給高分，爆量當日給低分
    vr = t.get("vol_ratio")
    if vr is None:
        det.append("量能：⚠️ 無法計算，給中性 2/3")
        total += NEUTRAL["vol"]
    else:
        pts, msg = _band_det("量能", vr, VOL_BANDS, VOL_DEFAULT, 3)
        det.append(msg)
        total += pts
    return total, det


def score_institutional(inp):
    """維度 3：大戶與法人籌碼轉折（滿分 15）。inp keys：
    f0050_shares（外資 0050 單日淨買賣超股數）、intraday_whale_lots（盤中大戶累積淨買賣張數，無 T86 時替代）、
    f_mkt_yi（外資全市場單日淨買賣超億元）、trust_mkt_yi（投信全市場億元）、
    fut_chg（外資台指期淨空單單日變化口數，正=空單減少）。"""
    det, total = [], 0
    f = inp.get("f0050_shares")
    iw = inp.get("intraday_whale_lots")
    if f is not None:
        pts, msg = _band_det("外資 0050", f, F0050_BANDS, F0050_DEFAULT, 6)
        det.append(msg)
        total += pts
    elif iw is not None:
        pts, msg = _band_det("盤中大戶買賣力", iw, WHALE_INTRADAY_BANDS, WHALE_INTRADAY_DEFAULT, 6)
        det.append(msg)
        total += pts
    else:
        det.append("外資 0050：⚠️ 未取得，給中性 3/6")
        total += NEUTRAL["f0050"]
    fm = inp.get("f_mkt_yi")
    if fm is None:
        det.append("外資全市場：⚠️ 未取得，給中性 2/3")
        total += NEUTRAL["f_mkt"]
    else:
        pts, msg = _band_det("外資全市場", fm, F_MKT_BANDS, F_MKT_DEFAULT, 3)
        det.append(msg)
        total += pts
    tm = inp.get("trust_mkt_yi")
    if tm is None:
        det.append("投信全市場：⚠️ 未取得，給中性 2/3")
        total += NEUTRAL["trust"]
    else:
        pts, msg = _band_det("投信全市場", tm, TRUST_BANDS, TRUST_DEFAULT, 3)
        det.append(msg)
        total += pts
    fc = inp.get("fut_chg")
    if fc is None:
        det.append("外資期貨空單：⚠️ 未取得，給中性 2/3（改以現貨法人動向判讀）")
        total += NEUTRAL["fut"]
    else:
        pts, msg = _band_det("外資期貨空單", fc, FUT_BANDS, FUT_DEFAULT, 3)
        det.append(msg)
        total += pts
    return total, det


def score_nsf_news(inp):
    """維度 4：恐懼貪婪與國安消息（滿分 20）。inp keys：
    fear_greed（CNN Fear & Greed Index 0-100；None=未取得）、
    nsf（'active' 護盤進行中 / 'standby' 已授權待命 / 'none' 無訊號 / 'exit' 退場；
    可附 nsf_note）、news_risk（'high' 系統性利空擴散 / 'mid' 漲跌互見 / 'low' 利空鈍化）。"""
    det, total = [], 0
    fg = inp.get("fear_greed")
    if fg is None:
        det.append("CNN 恐懼貪婪：⚠️ 未取得，給中性 4/8")
        total += NEUTRAL["fear_greed"]
    else:
        pts, msg = _band_det("CNN 恐懼貪婪", fg, FEAR_GREED_BANDS, FEAR_GREED_DEFAULT, 8)
        det.append(msg)
        total += pts
    nsf = inp.get("nsf", "none")
    note = inp.get("nsf_note", "")
    pts, label = NSF_POINTS.get(nsf, NSF_POINTS["none"])
    suffix = f"，{note}" if note and nsf in ("active", "standby") else ""
    det.append(f"國安基金：{label}{suffix} → {pts}/7")
    total += pts
    nr = inp.get("news_risk", "mid")
    pts, label = NEWS_POINTS.get(nr, NEWS_POINTS["mid"])
    sep = "" if label.endswith("）") else " "
    det.append(f"消息面：{label}{sep}→ {pts}/5")
    total += pts
    return total, det


def band(score):
    """總分 -> (燈號, 結論, 建議)。"""
    for th, light, verdict, advice in BAND_CUTS:
        if score >= th:
            return light, verdict, advice
    return BAND_DEFAULT


# ---------------------------------------------------------------------------
# 技術指標計算（與原版逐字一致，由 live 腳本抽出）
# ---------------------------------------------------------------------------
def _sma(vals, n):
    if len(vals) < n:
        return None
    return sum(vals[-n:]) / n



def _wilder_rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        ch = closes[i] - closes[i - 1]
        gains.append(max(ch, 0.0))
        losses.append(max(-ch, 0.0))
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
    if al == 0:
        return 100.0 if ag > 0 else 50.0
    rs = ag / al
    return 100 - 100 / (1 + rs)



def _kd(highs, lows, closes, n=9, k_smooth=3, d_smooth=3):
    """KD(9,3,3)：標準遞迴平滑，回傳 (K, D)。"""
    if len(closes) < n:
        return None, None
    k = 50.0
    d = 50.0
    for i in range(n - 1, len(closes)):
        hh = max(highs[i - n + 1:i + 1])
        ll = min(lows[i - n + 1:i + 1])
        rsv = 100 * (closes[i] - ll) / (hh - ll) if hh != ll else 50.0
        k = (2 / 3) * k + (1 / 3) * rsv
        d = (2 / 3) * d + (1 / 3) * k
    return round(k, 1), round(d, 1)



def compute_technicals(daily):
    """daily: {date: {open, high, low, close, volume}}（已按日期排序）。
    回傳 MA20/60/240、乖離、RSI14、KD、量比、52 週高低。"""
    dates = sorted(daily)
    closes = [daily[d]["close"] for d in dates]
    highs = [daily[d]["high"] for d in dates]
    lows = [daily[d]["low"] for d in dates]
    vols = [daily[d]["volume"] for d in dates]
    last = closes[-1]
    ma20, ma60, ma240 = _sma(closes, 20), _sma(closes, 60), _sma(closes, 240)
    vol20 = sum(vols[-20:]) / min(20, len(vols)) if vols else None
    k, dval = _kd(highs, lows, closes)
    return {
        "last_date": dates[-1], "last_close": last,
        "prev_close": closes[-2] if len(closes) >= 2 else None,
        "ma20": ma20, "ma60": ma60, "ma240": ma240,
        "dev20": (last / ma20 - 1) * 100 if ma20 else None,
        "dev60": (last / ma60 - 1) * 100 if ma60 else None,
        "dev240": (last / ma240 - 1) * 100 if ma240 else None,
        "rsi14": _wilder_rsi(closes),
        "k9": k, "d9": dval,
        "vol": vols[-1] if vols else None,
        "vol20_avg": vol20,
        "vol_ratio": (vols[-1] / vol20) if vols and vol20 else None,
        "high52w": max(highs[-252:]) if len(highs) >= 5 else None,
        "low52w": min(lows[-252:]) if len(lows) >= 5 else None,
        "chg_5d": (last / closes[-6] - 1) * 100 if len(closes) >= 6 else None,
        "chg_1m": (last / closes[-22] - 1) * 100 if len(closes) >= 22 else None,
        "n_days": len(closes),
    }



def clamp(x, lo, hi):
    return max(lo, min(hi, x))



STAGE_LABEL = {
    1: ("🟢 銀彈充足（瘋狂接刀中）", "散戶越跌越買，子彈還很多，底部未到"),
    2: ("🟡 銀彈消耗中（買氣轉弱）", "散戶買盤鈍化，套牢觀望，銀彈逐漸見底"),
    3: ("🔴 彈盡援絕（買不動／斷頭出清）", "散戶買超萎縮甚至轉賣，維持率告急，彈盡援絕"),
}


