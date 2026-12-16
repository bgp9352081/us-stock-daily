"""Stdlib unittest suite for bgp9352081/us-stock-daily (zero third-party deps required)."""
import csv
import datetime as dt
import json
import os
import re
import sys
import tempfile
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(REPO_ROOT, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from tw0050 import backfill_finmind, backfill_history, fetch_data, render_html, scoring, update_history
from us_stock import build_backtest_20y_report, daily_html, publish_pages


class TestTw0050ScoringAndHistory(unittest.TestCase):
    def test_scoring_neutral_and_bands(self):
        s1, det1, stage = scoring.score_retail_ammo({})
        self.assertEqual(s1, 5 + 4 + 3 + 3 + 3 + 3)
        self.assertEqual(stage, 2)
        self.assertEqual(len(det1), 6)
        self.assertEqual(scoring.W_RETAIL + scoring.W_TECH + scoring.W_CHIP + scoring.W_NEWS, 100)
        self.assertEqual(scoring.W_NEWS, 20)
        self.assertEqual(scoring.W_CHIP, 15)
        self.assertEqual(scoring.MA_DEV_MAX, 14)
        # Verify MoneyDJ retail net & CNN Fear & Greed scoring bands
        s1_fear, _, _ = scoring.score_retail_ammo({"mdj_retail_net": -0.60})
        self.assertEqual(s1_fear, 5 + 4 + 3 + 3 + 3 + 6)
        s4_ext_fear, det4_fear = scoring.score_nsf_news({"fear_greed": 18.0, "nsf": "active", "news_risk": "low"})
        self.assertEqual(s4_ext_fear, 20)
        self.assertEqual(len(det4_fear), 3)
        # Verify MoneyDJ MMDD rollover across year boundary
        dates = fetch_data._resolve_mmdd_dates(["1229", "1230", "0102", "0103"], dt.date(2026, 1, 5))
        self.assertEqual(dates, ["2025-12-29", "2025-12-30", "2026-01-02", "2026-01-03"])
        self.assertEqual(scoring.band(85)[0], "🟢")
        self.assertEqual(scoring.band(65)[0], "🟡")
        self.assertEqual(scoring.band(45)[0], "⚪")
        self.assertEqual(scoring.band(42)[0], "🟠")
        self.assertEqual(scoring.band(10)[0], "🔴")

    def test_technicals_wilder_rsi_and_kd(self):
        daily = {}
        base = dt.date(2026, 1, 1)
        for i in range(40):
            d = base + dt.timedelta(days=i)
            c = 80.0 + (i % 5) * 0.5 - (i * 0.1)
            daily[d] = {"open": c, "high": c + 0.8, "low": c - 0.8, "close": c, "volume": 100000}
        t = scoring.compute_technicals(daily)
        self.assertIsNotNone(t["ma20"])
        self.assertIsNone(t["ma60"])
        self.assertTrue(0 <= t["rsi14"] <= 100)
        self.assertTrue(0 <= t["k9"] <= 100)

    def test_csv_schema_and_split_adjusted_continuity(self):
        csv_path = os.path.join(REPO_ROOT, "data", "0050_history.csv")
        rows, ok = update_history.read_history(csv_path)
        self.assertTrue(ok)
        self.assertGreater(len(rows), 2400)
        # Verify 2025-06-18 split discontinuity (-74.78%) is completely gone
        for r in rows:
            if r["change_pct"]:
                chg = float(r["change_pct"])
                self.assertGreater(chg, -15.0, f"Unexpected drop on {r['record_id']}: {chg}")
                self.assertLess(chg, 15.0, f"Unexpected jump on {r['record_id']}: {chg}")
        # Verify 2026-12-11 live row retains scores and chip fields
        r_live = next(r for r in rows if r["record_id"] == "2026-12-11_postmarket")
        self.assertTrue(r_live["total_score"].isdigit())
        self.assertGreaterEqual(int(r_live["total_score"]), 0)
        self.assertLessEqual(int(r_live["total_score"]), 100)
        self.assertEqual(r_live["whale_net_lots"], "-256961")
        self.assertEqual(r_live["nsf_status"], "授權護盤中")
        # Verify FinMind backfill populated multi-year chip series
        self.assertGreater(sum(1 for r in rows if r["whale_net_lots"].strip()), 2400)
        self.assertGreater(sum(1 for r in rows if r["foreign_net_lots"].strip()), 2400)
        self.assertGreater(sum(1 for r in rows if r["margin_balance_chg_bn"].strip()), 2400)
        self.assertGreater(sum(1 for r in rows if r["mtx_retail_ratio"].strip()), 2000)

    def test_finmind_parsers(self):
        inst = [
            {"date": "2026-12-11", "name": "Foreign_Investor", "buy": 25317795, "sell": 175104170},
            {"date": "2026-12-11", "name": "Investment_Trust", "buy": 2000000, "sell": 1307000},
            {"date": "2026-12-11", "name": "Dealer_self", "buy": 1439000, "sell": 24277875},
            {"date": "2026-12-11", "name": "Dealer_Hedging", "buy": 10623118, "sell": 95652294},
        ]
        f_map, w_map = backfill_finmind.parse_institutional_rows(inst)
        self.assertEqual(f_map["2026-12-11"], -149786)
        self.assertEqual(w_map["2026-12-11"], -256961)

        margin = [{"date": "2026-12-10", "name": "MarginPurchaseMoney",
                   "TodayBalance": 433403000000, "YesBalance": 429200000000}]
        self.assertEqual(backfill_finmind.parse_margin_rows(margin)["2026-12-10"], 42.03)

        fd = [
            {"date": "2026-12-10", "trading_session": "position", "contract_date": "202612", "open_interest": 33147},
            {"date": "2026-12-10", "trading_session": "after_market", "contract_date": "202612", "open_interest": 0},
            {"date": "2026-12-10", "trading_session": "position", "contract_date": "202612/202701", "open_interest": 500},
        ]
        fi = [
            {"date": "2026-12-10", "long_open_interest_balance_volume": 12000, "short_open_interest_balance_volume": 8300},
        ]
        self.assertEqual(backfill_finmind.parse_mtx_rows(fd, fi)["2026-12-10"], -11.16)

    def test_split_adjustment_helper_idempotent(self):
        self.assertAlmostEqual(backfill_history.adjust_split(dt.date(2025, 6, 10), 188.65), 47.1625)
        self.assertAlmostEqual(backfill_history.adjust_split(dt.date(2025, 6, 18), 47.57), 47.57)

    def test_upsert_lots_conversion_and_dedup(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "hist.csv")
            ctx = {
                "date": dt.date(2026, 12, 11),
                "tech": {"last_close": 86.15, "prev_close": 91.10, "dev20": -7.16,
                         "dev60": -16.2, "dev240": -7.25, "rsi14": 36.3},
                "taiex": {"close": 36814.39},
                "score_total": 44, "stage": 1,
                "scores_detail": {"s1": 10, "s2": 19, "s3": 6, "s4": 9},
                "raw": {
                    "t86": {"ok": True, "total_net_shares": -256_961_426, "foreign_net_shares": -149_786_375},
                    "odd": {"ok": True, "shares": 47_065_098},
                    "tdcc": {"ok": False},
                    "nsf": "active",
                },
            }
            row = update_history.ctx_to_csv_row(ctx, "close", "2026-12-11 18:00")
            self.assertEqual(row["record_id"], "2026-12-11_postmarket")
            self.assertEqual(row["whale_net_lots"], -256961)
            self.assertEqual(row["foreign_net_lots"], -149786)
            added1, n1 = update_history.upsert_history_row(p, row)
            added2, n2 = update_history.upsert_history_row(p, row)
            self.assertTrue(added1)
            self.assertFalse(added2)
            self.assertEqual(n1, 1)
            self.assertEqual(n2, 1)

    def test_fugle_tick_flow_and_intraday_scoring(self):
        ticks = [
            {"serial": 99999999, "price": 87.5, "size": 500, "bid": 87.45, "ask": 87.5},  # trial ignored
            {"serial": 1, "price": 87.5, "size": 120, "bid": 87.45, "ask": 87.5},         # whale outer buy +120
            {"serial": 2, "price": 87.45, "size": 20, "bid": 87.45, "ask": 87.5},         # whale inner sell -20
            {"serial": 3, "price": 87.4, "size": 3, "bid": 87.4, "ask": 87.45},            # retail inner sell -3
            {"serial": 4, "price": 87.45, "size": 2, "bid": 87.4, "ask": 87.45},           # retail outer buy +2
        ]
        quote = {
            "total": {"tradeVolumeAtAsk": 122, "tradeVolumeAtBid": 23},
            "bids": [{"price": 87.4, "size": 100}, {"price": 87.35, "size": 50}],
            "asks": [{"price": 87.45, "size": 80}],
        }
        flow = fetch_data.compute_fugle_tick_flow(ticks, quote=quote, oddlot_shares=123456)
        self.assertTrue(flow["ok"])
        self.assertEqual(flow["whale_net_lots"], 100)
        self.assertEqual(flow["retail_net_lots"], -1)
        self.assertEqual(flow["bid5_lots"], 150)
        self.assertEqual(flow["ask5_lots"], 80)
        self.assertEqual(flow["oddlot_shares"], 123456)
        self.assertAlmostEqual(flow["outer_ratio_pct"], round(122 / 145 * 100, 1))

        s3, det3 = scoring.score_institutional({"intraday_whale_lots": 21_500})
        self.assertIn("盤中大戶買賣力", det3[0])
        self.assertEqual(s3, 6 + 2 + 2 + 2)

        row = update_history.ctx_to_csv_row({
            "date": dt.date(2026, 12, 14),
            "tech": {"last_close": 87.4, "prev_close": 86.15},
            "taiex": {"close": 37179.04},
            "score_total": 60, "stage": 2,
            "scores_detail": {"s1": 18, "s2": 18, "s3": 12, "s4": 12},
            "raw": {"t86": {"ok": False}, "fugle": flow, "tdcc": {"ok": False}, "nsf": "none"},
        }, "intra", "2026-12-14 12:00")
        self.assertEqual(row["record_id"], "2026-12-14_intraday")
        self.assertEqual(row["whale_net_lots"], 100)
        self.assertEqual(row["retail_net_lots"], -1)
        self.assertEqual(row["odd_lot_shares"], 123456)


class TestHtmlAndChartArtifacts(unittest.TestCase):
    def test_shared_chart_json_and_compact_html(self):
        chart_path = os.path.join(REPO_ROOT, "data", "0050_chart.json")
        self.assertTrue(os.path.exists(chart_path))
        with open(chart_path, encoding="utf-8") as f:
            chart_obj = json.loads(f.read())
        self.assertGreater(len(chart_obj["date"]), 2400)
        for k in ("fg", "mdj_buy", "mdj_sell", "mdj_net"):
            self.assertIn(k, chart_obj)
            self.assertTrue(any(v is not None for v in chart_obj[k]), f"Expected non-null series for {k}")

        sent_path = os.path.join(REPO_ROOT, "data", "0050_sentiment.json")
        self.assertTrue(os.path.exists(sent_path))
        with open(sent_path, encoding="utf-8") as f:
            sent_obj = json.load(f)
        self.assertGreater(len(sent_obj.get("fear_greed", {})), 200)
        self.assertGreater(len(sent_obj.get("moneydj_retail", {})), 60)

        archive_path = os.path.join(REPO_ROOT, "reports", "2026", "12", "2026-12-11_03-postmarket.html")
        self.assertLess(os.path.getsize(archive_path), 60_000)
        with open(archive_path, encoding="utf-8") as f:
            archive_html = f.read()
        self.assertIn('href="../../../index.html"', archive_html)
        self.assertIn('href="../../../backtest_0050_20y_report.html"', archive_html)
        self.assertNotIn('href="../../index.html"', archive_html)
        self.assertIn("exec-card", archive_html)
        self.assertIn("2026-12-11 03-postmarket", archive_html)
        self.assertIn("tw0050_ch5", archive_html)
        self.assertIn("tw0050_zoomIn", archive_html)
        self.assertIn("tw0050_zoomOut", archive_html)
        self.assertIn("tw0050_startDate", archive_html)
        self.assertIn("tw0050_endDate", archive_html)
        self.assertIn("drag-box", archive_html)
        self.assertIn("lbl.slice(0, 7)", archive_html)
        self.assertEqual(archive_html.count('{label: "0050 股價趨勢（元）"'), 4)
        self.assertEqual(archive_html.count("yPrice:"), 4)

    def test_render_fragment_xss_escape(self):
        row = {"total_score": "53", "retail_cash_status": "消耗中", "price_0050": "86.15",
               "change_pct": "-5.43", "twii": "36814.39",
               "score_retail": "16", "score_tech": "18", "score_chip": "3", "score_news": "16"}
        data = {"date": ["2026-12-11"], "session": ["postmarket"], "price": [86.15], "score": [53],
                "maint": [None], "mtx": [None], "prem": [None], "odd": [100],
                "whale": [None], "retail": [None], "foreign": [None], "gov": [None],
                "b20": [-7.16], "b60": [-16.2], "b240": [-7.25], "rsi": [36.3],
                "fg": [24.5], "mdj_buy": [3.03], "mdj_sell": [3.27], "mdj_net": [-0.24]}
        frag = render_html.render_fragment(
            row, data, [("1. 測試", "<ul><li>ok</li></ul>")],
            "85.7", "91.1", "</script><script>alert(1)</script>",
            [("2026-12-11", "x.html")], "2026-12-11 18:00", "2026-12-11", "收盤")
        self.assertNotIn("<script>alert(1)</script>", frag)
        self.assertIn("&lt;/script&gt;&lt;script&gt;alert(1)&lt;/script&gt;", frag)

    def test_daily_html_top_down_and_a11y(self):
        market = {
            "VOO": {"price": 600.0, "above_ma200": True, "ma200_dev_pct": 5.0, "chg_1d_pct": 0.5, "sharpe_1y": 1.2, "dd_52w_pct": -2.0},
            "QQQM": {"price": 250.0, "above_ma200": True, "ma200_dev_pct": 6.0, "chg_1d_pct": 0.7, "sharpe_1y": 1.1, "dd_52w_pct": -3.0},
            "SGOV": {"price": 100.5, "above_ma200": True, "ma200_dev_pct": 1.0, "chg_1d_pct": 0.01, "sharpe_1y": 2.0, "dd_52w_pct": 0.0},
            "BOXX": {"price": 110.0, "above_ma200": True, "ma200_dev_pct": 1.0, "chg_1d_pct": 0.01, "sharpe_1y": 2.0, "dd_52w_pct": 0.0},
            "TLT": {"price": 90.0, "above_ma200": False, "ma200_dev_pct": -1.0, "chg_1d_pct": -0.2, "sharpe_1y": 0.1, "dd_52w_pct": -5.0},
        }
        market["equity_exposure_pct"] = 100
        rows = {
            "VOO": {"ticker": "VOO", "price": 600.0, "chg_1d_pct": 0.5, "sharpe_1y": 1.2,
                    "ma200_dev_pct": 5.0, "dd_52w_pct": -6.0, "rsi14": 45.0, "composite_score": 1.0,
                    "grade": "★", "grade_reason": "站上 200MA"},
            "AAPL": {"ticker": "AAPL", "price": 220.0, "chg_1d_pct": -0.3, "sharpe_1y": 1.4,
                     "ma200_dev_pct": 4.0, "dd_52w_pct": -7.0, "rsi14": 42.0, "composite_score": 1.2,
                     "trailing_pe": 35.0, "forward_pe": 29.0, "peg": 2.1, "fwd_vs_trail_pct": -17.1,
                     "roe_pct": 140.0, "revenue_yoy_pct": 10.0, "grade": "★", "grade_reason": "站上 200MA"},
            "SGOV": {"ticker": "SGOV", "price": 100.5, "chg_1d_pct": 0.01, "sharpe_1y": 2.0,
                     "ma200_dev_pct": 1.0, "dd_52w_pct": 0.0, "rsi14": 80.0, "grade": "－", "grade_reason": "防禦"},
            "BTC": {"ticker": "BTC", "price": 90000.0, "chg_1d_pct": 1.0, "sharpe_1y": -0.5,
                    "ma200_dev_pct": -10.0, "dd_52w_pct": -20.0, "rsi14": 35.0, "vol60_ann_pct": 55.0,
                    "grade": "▼", "grade_reason": "跌破 200MA"},
        }
        html_out = daily_html.build_dashboard_html(
            "2026-12-11", "2026-12-12", market, rows,
            ["VOO"], ["AAPL"], ["BTC"], ["SGOV"],
            [rows["AAPL"]], [rows["BTC"]], "", [], rf_note="測試無風險利率 4.2%"
        )
        self.assertIn("index.html", html_out)
        self.assertIn("position: sticky; left: 0", html_out)
        self.assertIn('aria-sort="none"', html_out)
        self.assertLess(html_out.index("結論總覽"), html_out.index("完整 40 檔量化掃描表"))

    def test_backtest_20y_interactive_report_builder(self):
        with tempfile.TemporaryDirectory() as tmp:
            res = {
                "strategy_start": "2006-01-03", "strategy_end": "2026-12-11",
                "data_start": "2004-01-01", "data_end": "2026-12-11", "n_trades_main": 250,
                "excess_cagr_vs_sp500_pct": 6.5, "risk_free_note": "IRX",
                "equal_weight_definition": "等權重", "missing_tickers": [],
                "splice": {
                    "sp500": {"note": "SPY->VOO"}, "nasdaq": {"note": "QQQ->QQQM"}, "defensive": {"note": "SHY->SGOV"}
                },
                "results": {
                    k: {"n_days": 5000, "cagr_pct": 15.0, "ann_vol_pct": 14.0, "sharpe": 0.95,
                        "sortino": 1.3, "mdd_pct": -25.0, "calmar": 0.6, "monthly_win_rate_pct": 65.0,
                        "annual_turnover_pct": 180.0, "final_value": 16.0}
                    for k in ("20年多因子 Top7（主）", "20年多因子 Top6（對照）",
                              "S&P 500 合成 (SPY/VOO) Buy&Hold", "Nasdaq 100 合成 (QQQ/QQQM) Buy&Hold", "動態等權重基準")
                },
                "stress_test": {
                    "2008 金融海嘯": {"period": "2007-10-09～2009-03-09",
                                      "strategy": {"period_return_pct": -20.0, "mdd_pct": -26.0},
                                      "sp500_synth": {"period_return_pct": -50.0, "mdd_pct": -55.0}}
                },
                "annual_returns": {
                    "strategy_top7": {"2008": -15.0, "2020": 35.0},
                    "sp500_synth": {"2008": -37.0, "2020": 18.0},
                    "nasdaq_synth": {"2008": -41.0, "2020": 48.0},
                },
            }
            with open(os.path.join(tmp, "backtest_20y_results.json"), "w", encoding="utf-8") as f:
                json.dump(res, f)
            with open(os.path.join(tmp, "equity_curves_20y.csv"), "w", encoding="utf-8", newline="") as f:
                w = csv.writer(f)
                w.writerow(["date", "strategy_top7", "strategy_top6", "sp500_synth", "nasdaq_synth", "equal_weight"])
                w.writerow(["2006-01-03", "1.0", "1.0", "1.0", "1.0", "1.0"])
                w.writerow(["2026-12-11", "16.0", "14.0", "6.0", "12.0", "18.0"])
            build_backtest_20y_report.main(["--out-dir", tmp])
            with open(os.path.join(tmp, "backtest_20y_report.html"), encoding="utf-8") as f:
                out_html = f.read()
            self.assertIn("核心結論總覽", out_html)
            self.assertIn("new Chart(document.getElementById('btEq')", out_html)

    def test_hub_index_no_leaked_embed_and_daily_pct_change_fix(self):
        with open(os.path.join(REPO_ROOT, "index.html"), encoding="utf-8") as f:
            hub_html = f.read()
        self.assertLess(len(hub_html), 15_000)
        self.assertIn("台美股量化報告總覽", hub_html)
        self.assertIn("0050 長線低點與散戶銀彈報告", hub_html)
        self.assertIn("每日美股盤後分析報告", hub_html)
        self.assertIn("投資策略回測實驗報告", hub_html)
        self.assertIn('href="backtest_0050_20y_report.html"', hub_html)
        self.assertIn('href="backtest_20y_report.html"', hub_html)
        self.assertNotIn("tw0050_ch1", hub_html)
        self.assertIn("0050_latest_embed.html", publish_pages.INTERNAL_ONLY_FILES)
        self.assertFalse(os.path.exists(os.path.join(REPO_ROOT, "0050_latest_embed.html")))
        self.assertFalse(os.path.exists(os.path.join(REPO_ROOT, "0050-2026-12-11-03-postmarket.html")))

        with open(os.path.join(REPO_ROOT, "src", "us_stock", "daily_us_stock_report.py"), encoding="utf-8") as f:
            us_src = f.read()
        self.assertNotIn("rets = df.pct_change()", us_src)
        self.assertIn("r = p.pct_change().dropna()", us_src)

    def test_backtest_0050_20y_report_artifact(self):
        bt0050_path = os.path.join(REPO_ROOT, "backtest_0050_20y_report.html")
        self.assertTrue(os.path.exists(bt0050_path))
        with open(bt0050_path, encoding="utf-8") as f:
            bt_html = f.read()
        for cid in ("btC1", "btC2", "btC3", "btC4", "btC5"):
            self.assertIn(cid, bt_html)
        self.assertEqual(bt_html.count('label: "0050 股價趨勢（元）"'), 5)
        self.assertIn("五大股災實測壓力檢驗", bt_html)
        self.assertIn("進階實戰對照", bt_html)
        self.assertIn("股票質押（利率 4%）", bt_html)


if __name__ == "__main__":
    unittest.main()
