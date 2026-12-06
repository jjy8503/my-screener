"""내 조건으로 지난 10년을 시험하는 백테스트 (Backtesting.py).

실행:  python backtest.py             (없는 주가만 받아 data/prices에 저장 → config.py의 조건 묶음마다 시험 → index.html 다시 생성)
       python backtest.py --download  (주가만 받기)

조건 값은 모두 config.py에 있습니다. 규칙의 모양:
  사기:  장 마감 기준 ① 52주 최고가에서 high_within 이내 ② 종가 > sma_days일 평균 ③ 직접 계산한 RS ≥ rs_min
         → 다음 거래일 시가에 매수 (그날 알 수 있는 정보만 사용)
  팔기:  매수가 +tp 익절, −sl 손절 (장중 고가/저가로 판정, 갭이면 시가), 둘 다 아니면 매수 hold거래일 뒤 시가에 매도
  비용:  사고팔 때마다 fee
  RS:    가중 수익률 = 0.4×3개월 + 0.2×6개월 + 0.2×9개월 + 0.2×12개월 (최근 3개월 2배),
         그날 코스피 종목들 사이 백분위 → 1~99점
"""
from __future__ import annotations

import json
import shutil
import sys
import warnings

import numpy as np
import pandas as pd

import config
import screener as sc

START = config.BACKTEST_START
FETCH_START = "2015-06-01"    # RS·52주 계산에 필요한 1년 이상 앞선 기록
BT = sc.DATA / "backtest"
CANDLES = BT / "candles"
BACKFILLED = sc.PRICES / "_backfilled.txt"


# ---------------------------------------------------------------- 주가 받기
def load_long(code: str, asof: str, done: set[str]) -> pd.DataFrame:
    """data/prices/{code}.csv를 FETCH_START까지 늘리고 asof까지 채운다. 이미 받은 건 다시 받지 않는다."""
    import FinanceDataReader as fdr

    f = sc.PRICES / f"{code}.csv"
    df = pd.read_csv(f, index_col=0, parse_dates=True) if f.exists() else None
    changed = False
    if code not in done:
        end = (df.index[0] - pd.Timedelta(days=1)).strftime("%Y-%m-%d") if df is not None and len(df) else asof
        old = fdr.DataReader(code, FETCH_START, end)
        df = pd.concat([old, df]) if df is not None else old
        done.add(code)
        changed = True
    if len(df) and df.index[-1].strftime("%Y-%m-%d") < asof:
        new = fdr.DataReader(code, (df.index[-1] + pd.Timedelta(days=1)).strftime("%Y-%m-%d"), asof)
        df = pd.concat([df, new])
        changed = True
    if changed:
        df = df[~df.index.duplicated(keep="last")].sort_index()
        df.to_csv(f)
    return df


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """거래정지일(시가·고가·저가 0, 거래량 0)은 거래가 없던 날이므로 뺀다."""
    df = df[(df["Open"] > 0) & (df["High"] > 0) & (df["Low"] > 0) & (df["Close"] > 0)]
    return df[["Open", "High", "Low", "Close", "Volume"]].astype(float)


def download_all(asof: str, codes: list[str]) -> dict[str, pd.DataFrame]:
    sc.PRICES.mkdir(parents=True, exist_ok=True)
    done = set(BACKFILLED.read_text().split()) if BACKFILLED.exists() else set()
    out = {}
    for i, c in enumerate(codes, 1):
        try:
            out[c] = load_long(c, asof, done)
        except Exception as e:
            print(f"  {c} 실패: {e}")
        if i % 100 == 0:
            BACKFILLED.write_text("\n".join(sorted(done)))
            print(f"  주가 {i}/{len(codes)}", flush=True)
    BACKFILLED.write_text("\n".join(sorted(done)))
    return out


# ---------------------------------------------------------------- RS
def compute_rs(raw: dict[str, pd.DataFrame], calendar: pd.DatetimeIndex) -> pd.DataFrame:
    """날짜마다 그날까지의 종가만으로 RS(1~99)를 계산한다."""
    closes = pd.DataFrame({c: clean(d)["Close"] for c, d in raw.items() if len(d)}).reindex(calendar)
    seen = closes.notna().cumsum()                  # 그날까지 쌓인 거래일 수
    c = closes.ffill()                              # 거래정지일은 직전 종가 유지
    score = sum(w * c / c.shift(n) for w, n in [(0.4, 63), (0.2, 126), (0.2, 189), (0.2, 252)])
    score = score.where(seen > 252)                 # 1년 넘는 기록이 있는 종목만
    n = score.notna().sum(axis=1)
    rs = (1 + (score.rank(axis=1) - 1).div((n - 1).clip(lower=1), axis=0) * 98).round()
    return rs.where(score.notna())


# ---------------------------------------------------------------- 전략
def _patch_relative_brackets():
    """Backtesting.py의 SL/TP는 절대 가격이다. 매수 체결가(다음 날 시가)를 주문 시점엔 모르므로,
    체결되는 순간 체결가 기준 −sl/+tp로 바꿔 끼운다. 체결 당일 장중 도달도 그대로 판정된다."""
    from backtesting import backtesting as bt

    if getattr(bt._Broker, "_rel_patched", False):
        return
    orig = bt._Broker._open_trade

    def _open_trade(self, price, size, sl, tp, time_index, tag):
        if isinstance(tag, tuple) and tag and tag[0] == "rel" and size > 0:
            sl, tp = price * (1 - tag[1]), price * (1 + tag[2])
        return orig(self, price, size, sl, tp, time_index, tag)

    bt._Broker._open_trade = _open_trade
    bt._Broker._rel_patched = True


def make_strategy(P: dict):
    from backtesting import Strategy

    tp, sl, hold = P["tp"], P["sl"], P["hold"]

    class MyRules(Strategy):
        def init(self):
            pass

        def next(self):
            i = len(self.data) - 1
            for t in self.trades:
                if i - t.entry_bar >= hold - 1:      # 매수일 포함 hold거래일 보유 → 다음 시가 매도
                    t.close()
            if not self.position and self.data.Signal[-1]:
                c = self.data.Close[-1]
                # sl/tp는 자리표시, 체결 순간 체결가 기준으로 바뀐다 (_patch_relative_brackets)
                self.buy(sl=c * (1 - sl), tp=c * (1 + tp), tag=("rel", sl, tp))

    return MyRules


def signals(px: pd.DataFrame, rs: pd.Series, P: dict) -> pd.DataFrame:
    df = px.copy()
    w = P["window_52w"]
    df["Hi52"] = df["High"].rolling(w, min_periods=w).max()
    df["SMA"] = df["Close"].rolling(P["sma_days"]).mean()
    df["RS"] = rs.reindex(df.index)
    df["C1"] = df["Close"] >= df["Hi52"] * (1 - P["high_within"])
    df["C2"] = df["Close"] > df["SMA"]
    df["C3"] = df["RS"] >= P["rs_min"]
    df["Signal"] = (df["C1"] & df["C2"] & df["C3"] & (df.index >= START)).astype(int)
    return df


def run_one(df: pd.DataFrame, P: dict):
    from backtesting import Backtest

    bt = Backtest(df, make_strategy(P), cash=1e10, commission=P["fee"],
                  trade_on_close=False, exclusive_orders=False, finalize_trades=True)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return bt.run()


def drawdown(eq: pd.Series) -> float:
    return float((eq / eq.cummax() - 1).min() * 100)


def cagr(eq: pd.Series) -> float:
    yrs = (eq.index[-1] - eq.index[0]).days / 365.25
    return float(((eq.iloc[-1] / eq.iloc[0]) ** (1 / yrs) - 1) * 100)


def by_year(eq: pd.Series) -> dict:
    out = {}
    for y in sorted(set(eq.index.year)):
        cur, prev = eq[eq.index.year == y], eq[eq.index.year < y]
        base = prev.iloc[-1] if len(prev) else cur.iloc[0]
        out[int(y)] = float((cur.iloc[-1] / base - 1) * 100)
    return out


# ---------------------------------------------------------------- 조건 묶음 하나 시험
def run_scenario(P: dict, top: pd.DataFrame, px_all: dict, rs: pd.DataFrame,
                 period: pd.DatetimeIndex, asof: str) -> tuple[dict, list]:
    curves, trades_all, per_stock = {}, [], []
    for row in top.itertuples():
        if row.Code not in px_all:
            continue
        df = signals(px_all[row.Code], rs[row.Code] if row.Code in rs else pd.Series(dtype=float), P)
        st = run_one(df, P)
        curves[row.Code] = (st["_equity_curve"]["Equity"] / 1e10).reindex(period).ffill().fillna(1.0)
        recs = []
        for t in st["_trades"].itertuples():
            reason = "익절" if t.ExitPrice >= t.EntryPrice * (1 + P["tp"]) - 1e-6 else (
                "손절" if t.ExitPrice <= t.EntryPrice * (1 - P["sl"]) + 1e-6 else "기간")
            rec = {"code": row.Code, "entry": t.EntryTime.strftime("%Y-%m-%d"),
                   "exit": t.ExitTime.strftime("%Y-%m-%d"), "ep": float(t.EntryPrice),
                   "xp": float(t.ExitPrice), "ret": round(float(t.ReturnPct * 100), 3),
                   "bars": int(t.ExitBar - t.EntryBar), "why": reason}
            if t.ExitTime.strftime("%Y-%m-%d") == asof and reason == "기간" and t.ExitBar - t.EntryBar < P["hold"]:
                # 마지막 날까지 팔 조건이 안 온 거래: finalize_trades가 계산용으로 닫은 것일 뿐 실제 매도가 아니다.
                # 기준일 종가로 평가만 하고(팔았다면 비용 포함), 거래 통계에서는 뺀다.
                last = float(df["Close"].iloc[-1])
                rec.update(why="보유중", exit=None, xp=last,
                           ret=round(float((last * (1 - P["fee"]) / (t.EntryPrice * (1 + P["fee"])) - 1) * 100), 3))
            recs.append(rec)
        trades_all += recs
        done = [r for r in recs if r["why"] != "보유중"]
        if recs:
            per_stock.append({"code": row.Code, "n": len(done), "open": len(recs) - len(done),
                              "tot": float((np.prod([1 + r["ret"] / 100 for r in done]) - 1) * 100)})

    port = pd.DataFrame(curves).mean(axis=1)        # 종목 수만큼 똑같이 나눠 담은 계좌
    port = port / port.iloc[0]
    closed = [t for t in trades_all if t["why"] != "보유중"]
    rets = np.array([t["ret"] for t in closed])
    why = pd.Series([t["why"] for t in closed]).value_counts().to_dict()
    exposure = float(sum(t["bars"] for t in trades_all) / (len(period) * len(curves)) * 100)
    summary = {
        "id": P["id"], "label": P["label"], "params": {k: P[k] for k in config.COMMON},
        "stocks": len(curves),
        "total": float((port.iloc[-1] - 1) * 100), "cagr": cagr(port), "mdd": drawdown(port),
        "trades": len(closed), "open": len(trades_all) - len(closed),
        "win": float((rets > 0).mean() * 100) if len(rets) else 0.0,
        "avg": float(rets.mean()) if len(rets) else 0.0,
        "avg_win": float(rets[rets > 0].mean()) if (rets > 0).any() else 0.0,
        "avg_loss": float(rets[rets <= 0].mean()) if (rets <= 0).any() else 0.0,
        "why": why, "exposure": exposure, "by_year": by_year(port),
        "curve": [round((p - 1) * 100, 2) for p in port],
        "per_stock": per_stock,
        "diag": diagnose(P, px_all, rs, trades_all, list(curves)),
    }
    return summary, trades_all


def diagnose(P, px_all, rs, trades_all, codes) -> dict:
    """결과가 왜 이렇게 나왔는지: 사는 신호 자체의 힘과 파는 규칙의 영향을 따로 잰다."""
    hold, fee = P["hold"], P["fee"]
    sig_r, all_r, hold_r = [], [], []
    for c in codes:
        df = signals(px_all[c], rs[c], P)
        fwd = (df["Open"].shift(-(hold + 1)) / df["Open"].shift(-1) - 1) * 100  # 다음 날 시가 → hold거래일 뒤 시가
        m = df.index >= START
        all_r.append(fwd[m].dropna())
        sig_r.append(fwd[m & (df["Signal"] == 1)].dropna())
    for t in trades_all:
        if t["why"] == "보유중":
            continue
        px = px_all[t["code"]]
        i = px.index.get_loc(pd.Timestamp(t["entry"]))
        if i + hold < len(px):
            hold_r.append(((px["Open"].iloc[i + hold] * (1 - fee)) / (px["Open"].iloc[i] * (1 + fee)) - 1) * 100)
    vol = float(np.median([px_all[c]["Close"].pct_change().tail(2500).std() for c in codes]) * 100)
    S, A = pd.concat(sig_r), pd.concat(all_r)
    return {"sig_fwd": float(S.mean()), "all_fwd": float(A.mean()), "sig_n": int(len(S)),
            "hold_fwd": float(np.mean(hold_r)) if hold_r else 0.0,
            "hold_win": float(np.mean(np.array(hold_r) > 0) * 100) if hold_r else 0.0, "vol": vol}


# ---------------------------------------------------------------- 실행
def main():
    import FinanceDataReader as fdr

    rs_today, asof, _ = sc.load_rs()
    listing, _ = sc.load_listing()
    universe = listing.merge(rs_today[["Code", "RSClose", "RS"]], on="Code")
    universe["MCap"] = universe["Stocks"] * universe["RSClose"]
    top = universe.sort_values("MCap", ascending=False).head(config.TOP_N).reset_index(drop=True)
    top["Rank"] = top.index + 1

    # RS 순위를 매길 비교 대상: 지금 코스피 상장 종목 전체
    codes = list(dict.fromkeys(top["Code"].tolist() + listing["Code"].tolist()))
    print(f"주가 확인 {len(codes)}종목 ({FETCH_START}~{asof})", flush=True)
    raw = download_all(asof, codes)
    if "--download" in sys.argv:
        return

    kospi_f = sc.DATA / "kospi_index.csv"
    k = pd.read_csv(kospi_f, index_col=0, parse_dates=True) if kospi_f.exists() else None
    if k is None or k.index[-1].strftime("%Y-%m-%d") < asof:
        k = fdr.DataReader("KS11", FETCH_START, asof)[["Open", "High", "Low", "Close"]]
        k.to_csv(kospi_f)
    k = k[k.index <= asof]
    calendar = k.index
    period = calendar[calendar >= START]

    print("RS 계산", flush=True)
    rs = compute_rs(raw, calendar)
    rs_check = check_rs(rs, rs_today, asof, top)

    # 시험 대상 종목 주가 (거래정지일 뺌, 52주 계산이 가능한 종목만)
    max_w = max(P["window_52w"] for P in config.all_scenarios())
    px_all, anomalies = {}, []
    for row in top.itertuples():
        if row.Code not in raw:
            continue
        px = clean(raw[row.Code])
        px = px[px.index <= asof]
        if len(px) < max_w + 2:
            continue
        px_all[row.Code] = px
        jumps = px["Close"].pct_change().abs()
        if (jumps > 0.31).any():   # 코스피 가격제한폭 30%를 넘는 하루 변동 = 데이터 이상 의심
            anomalies.append(f"{row.Name}({row.Code}) {jumps.idxmax():%Y-%m-%d} {jumps.max():.0%}")

    _patch_relative_brackets()
    shutil.rmtree(BT, ignore_errors=True)            # 지난 결과는 지우고 config.py 기준으로 새로 만든다
    CANDLES.mkdir(parents=True, exist_ok=True)

    scenarios = []
    for P in config.all_scenarios():
        print(f"시험: {P['label']}", flush=True)
        s, trades = run_scenario(P, top, px_all, rs, period, asof)
        d = BT / P["id"]
        d.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(trades).to_csv(d / "trades.csv", index=False, encoding="utf-8-sig")
        by_code: dict[str, list] = {}
        for t in trades:
            by_code.setdefault(t["code"], []).append({k_: v for k_, v in t.items() if k_ != "code"})
        (d / "trades.js").write_text(
            f"window.__TR=window.__TR||{{}};window.__TR['{P['id']}']={json.dumps(by_code, ensure_ascii=False)};",
            encoding="utf-8")
        scenarios.append(s)
        print(f"  누적 {s['total']:+.1f}% · 거래 {s['trades']:,}회 · 이긴 비율 {s['win']:.1f}% · 거래당 {s['avg']:+.2f}%")

    traded = {p["code"] for s in scenarios for p in s["per_stock"]}
    names = dict(zip(top["Code"], top["Name"]))
    ranks = dict(zip(top["Code"], top["Rank"]))
    for c in traded:
        df = px_all[c][px_all[c].index >= START]
        candles = [[d.strftime("%Y-%m-%d"), r.Open, r.High, r.Low, r.Close] for d, r in df.iterrows()]
        (CANDLES / f"{c}.js").write_text(
            f"window.__C=window.__C||{{}};window.__C['{c}']={json.dumps(candles)};", encoding="utf-8")

    kc = k["Close"].reindex(period)
    kc = kc / kc.iloc[0]
    out = {
        "asof": asof, "start": period[0].strftime("%Y-%m-%d"),
        "dates": [d.strftime("%Y-%m-%d") for d in period],
        "kospi": {"total": float((kc.iloc[-1] - 1) * 100), "cagr": cagr(kc), "mdd": drawdown(kc),
                  "by_year": by_year(kc), "curve": [round((q - 1) * 100, 2) for q in kc]},
        "scenarios": scenarios,
        "stocks": sorted([{"code": c, "name": names[c], "rank": int(ranks[c])} for c in traded],
                         key=lambda x: x["rank"]),
        "rs_check": rs_check, "anomalies": anomalies,
    }
    (BT / "results.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    sc.OFFLINE = True
    sc.main()


def check_rs(rs: pd.DataFrame, rs_today: pd.DataFrame, asof: str, top: pd.DataFrame) -> dict:
    """직접 계산한 RS가 달리나음 표와 얼마나 비슷한지 확인한다."""
    mine = rs.loc[asof].dropna()
    theirs = rs_today.set_index("Code")["RS"]
    both = pd.concat([mine.rename("mine"), theirs.rename("theirs")], axis=1).dropna()
    corr = both.corr(method="spearman").iloc[0, 1]
    t200 = both.reindex(top["Code"]).dropna()
    agree = {str(P["rs_min"]): float(((t200.mine >= P["rs_min"]) == (t200.theirs >= P["rs_min"])).mean())
             for P in config.all_scenarios()}
    mad = float((both.mine - both.theirs).abs().mean())
    print(f"RS 검증 {asof}: 달리나음 표와 순위상관 {corr:.3f} ({len(both)}종목), 평균 차이 {mad:.1f}점, 기준 이상 여부 일치 {agree}")
    return {"corr": float(corr), "agree": agree, "mad": mad, "n": int(len(both))}


if __name__ == "__main__":
    main()
