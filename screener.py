"""코스피 시가총액 상위 200 종목 스크리너.

실행:  python screener.py            (필요한 것만 새로 받고 나머지는 data/ 캐시 사용)
       python screener.py --offline  (네트워크 없이 data/ 캐시만 사용)
결과:  index.html
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import sys
from pathlib import Path

import pandas as pd

import config

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
PRICES = DATA / "prices"
RS_DIR = DATA / "rs"
LISTING_CSV = DATA / "kospi_listing.csv"
OUT_HTML = ROOT / "index.html"

RS_INDEX = "https://dalinaum.github.io/rs/"
UA = {"User-Agent": "Mozilla/5.0 (personal stock screener)"}

# 조건 값은 모두 config.py에 있습니다
TOP_N = config.TOP_N
PRICE_START = "2025-09-01"  # 52주 + 여유

OFFLINE = "--offline" in sys.argv


# ---------------------------------------------------------------- RS 점수
def latest_rs_url() -> tuple[str, str]:
    """RS 사이트 첫 페이지에서 가장 최근 '코스피 상대강도' 글 주소와 날짜를 찾는다."""
    import requests

    r = requests.get(RS_INDEX, headers=UA, timeout=20)
    r.raise_for_status()
    links = re.findall(r'href="([^"]*/rs/(\d{4})/(\d{2})/(\d{2})/kospi-rs\.html)"', r.text)
    if not links:
        raise RuntimeError("RS 사이트에서 코스피 상대강도 글을 찾지 못했습니다")
    href, y, m, d = max(links, key=lambda x: x[1:])
    return requests.compat.urljoin(RS_INDEX, href), f"{y}-{m}-{d}"


def parse_rs_table(page_html: str) -> pd.DataFrame:
    """공개된 표(종목코드/이름/종가/상대강도)만 읽는다."""
    import lxml.html

    doc = lxml.html.fromstring(page_html)
    for table in doc.iter("table"):
        trs = table.xpath(".//tr")
        if not trs:
            continue
        head = [c.text_content().strip() for c in trs[0].xpath("./th|./td")]
        if "상대강도" in head and "종목코드" in head:
            rows = []
            for tr in trs[1:]:
                cells = [c.text_content().strip() for c in tr.xpath("./td")]
                if len(cells) != len(head):
                    continue
                rec = dict(zip(head, cells))
                m = re.match(r"\s*(\d+)", rec["상대강도"])
                rows.append({
                    "Code": rec["종목코드"].zfill(6),
                    "Name": rec["이름"],
                    "RSClose": float(rec["종가"].replace(",", "")),
                    "RS": int(m.group(1)) if m else None,
                })
            return pd.DataFrame(rows)
    raise RuntimeError("RS 표를 찾지 못했습니다")


def load_rs() -> tuple[pd.DataFrame, str, str]:
    RS_DIR.mkdir(parents=True, exist_ok=True)
    if not OFFLINE:
        try:
            url, date = latest_rs_url()
            cache = RS_DIR / f"kospi_rs_{date}.csv"
            if not cache.exists():
                import requests

                r = requests.get(url, headers=UA, timeout=30)
                r.raise_for_status()
                r.encoding = "utf-8"
                df = parse_rs_table(r.text)
                if len(df) < 100:
                    raise RuntimeError(f"RS 표 행 수가 이상합니다 ({len(df)})")
                df.to_csv(cache, index=False, encoding="utf-8-sig")
                (RS_DIR / f"kospi_rs_{date}.url").write_text(url, encoding="utf-8")
                print(f"RS {date}: {len(df)}종목 저장")
            else:
                print(f"RS {date}: 캐시 사용")
        except Exception as e:  # 네트워크 실패 시 캐시로
            print(f"RS 최신 글 확인 실패, 캐시 사용: {e}")
    files = sorted(RS_DIR.glob("kospi_rs_*.csv"))
    if not files:
        raise SystemExit("RS 데이터가 없습니다 (온라인으로 한 번 실행하세요)")
    f = files[-1]
    date = f.stem.removeprefix("kospi_rs_")
    url_f = f.with_suffix(".url")
    url = url_f.read_text(encoding="utf-8") if url_f.exists() else RS_INDEX
    df = pd.read_csv(f, dtype={"Code": str})
    return df, date, url


# ---------------------------------------------------------------- 상장 목록
def load_listing() -> tuple[pd.DataFrame, str]:
    if LISTING_CSV.exists() and (OFFLINE or _fresh(LISTING_CSV, days=7)):
        df = pd.read_csv(LISTING_CSV, dtype={"Code": str})
    else:
        import FinanceDataReader as fdr

        df = fdr.StockListing("KOSPI")[["Code", "Name", "Stocks"]]
        df.to_csv(LISTING_CSV, index=False, encoding="utf-8-sig")
        print(f"상장 목록 {len(df)}종목 저장")
    fetched = dt.date.fromtimestamp(LISTING_CSV.stat().st_mtime).isoformat()
    return df, fetched


def _fresh(p: Path, days: int) -> bool:
    return (dt.datetime.now().timestamp() - p.stat().st_mtime) < days * 86400


# ---------------------------------------------------------------- 주가
def load_prices(code: str, asof: str) -> pd.DataFrame:
    PRICES.mkdir(parents=True, exist_ok=True)
    f = PRICES / f"{code}.csv"
    old = None
    if f.exists():
        old = pd.read_csv(f, index_col=0, parse_dates=True)
        if OFFLINE or (len(old) and old.index[-1].strftime("%Y-%m-%d") >= asof):
            return old
    if OFFLINE:
        return pd.DataFrame()
    import FinanceDataReader as fdr

    start = (old.index[-1] + pd.Timedelta(days=1)).strftime("%Y-%m-%d") if old is not None and len(old) else PRICE_START
    new = fdr.DataReader(code, start, asof)
    df = pd.concat([old, new]) if old is not None else new
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df.to_csv(f)
    return df


# ---------------------------------------------------------------- 스크리닝
def evaluate(row, px: pd.DataFrame, asof: str, P: dict) -> dict | None:
    HIGH_WITHIN, SMA_DAYS, RS_MIN = P["high_within"], P["sma_days"], P["rs_min"]
    px = px[px.index <= asof]
    px = px[px["Close"] > 0]
    if len(px) < SMA_DAYS or px.index[-1].strftime("%Y-%m-%d") != asof:
        return None
    last = px.iloc[-1]
    win = px.tail(P["window_52w"])
    hi = float(win["High"].max())
    hi_date = win["High"].idxmax().strftime("%Y-%m-%d")
    close = float(last["Close"])
    sma = float(px["Close"].tail(SMA_DAYS).mean())
    rs = row.RS
    from_high = close / hi - 1  # 음수 = 최고가 아래
    c1 = close >= hi * (1 - HIGH_WITHIN)
    c2 = close > sma
    c3 = pd.notna(rs) and rs >= RS_MIN
    # 가까움 점수: 각 조건이 모자란 정도(%)의 합. 0이면 모두 통과
    gap1 = max(0.0, (hi * (1 - HIGH_WITHIN) - close) / (hi * (1 - HIGH_WITHIN))) * 100
    gap2 = max(0.0, (sma - close) / sma) * 100
    gap3 = max(0.0, RS_MIN - (rs if pd.notna(rs) else 0))
    return {
        "code": row.Code, "name": row.Name, "rank": int(row.Rank),
        "mcap": float(row.MCap), "stocks": int(row.Stocks),
        "close": close, "rs_close": float(row.RSClose),
        "high52": hi, "high52_date": hi_date, "high52_from": win.index[0].strftime("%Y-%m-%d"),
        "from_high": from_high * 100, "sma20": sma, "vs_sma": (close / sma - 1) * 100,
        "rs": int(rs) if pd.notna(rs) else None,
        "c1": bool(c1), "c2": bool(c2), "c3": bool(c3),
        "gap": gap1 + gap2 + gap3, "gaps": [gap1, gap2, gap3],
    }


def main():
    rs, asof, rs_url = load_rs()
    listing, listing_date = load_listing()
    df = listing.merge(rs[["Code", "RSClose", "RS"]], on="Code", how="inner")
    df["MCap"] = df["Stocks"] * df["RSClose"]
    df = df.sort_values("MCap", ascending=False).head(TOP_N).reset_index(drop=True)
    df["Rank"] = df.index + 1
    print(f"기준일 {asof}, 대상 {len(df)}종목 (상장목록∩RS표 {len(listing.merge(rs, on='Code'))}종목 중)")

    P = config.scenario(config.SCREEN)
    others = {o["id"]: {"label": o["label"], "names": []} for o in config.all_scenarios() if o["id"] != P["id"]}
    results, missing = [], []
    for i, row in enumerate(df.itertuples(), 1):
        try:
            px = load_prices(row.Code, asof)
            r = evaluate(row, px, asof, P) if len(px) else None
            for o in config.all_scenarios():
                if o["id"] in others and len(px):
                    ro = evaluate(row, px, asof, o)
                    if ro and ro["c1"] and ro["c2"] and ro["c3"]:
                        others[o["id"]]["names"].append(row.Name)
        except Exception as e:
            print(f"  {row.Code} {row.Name} 실패: {e}")
            r = None
        if r is None:
            missing.append(f"{row.Name}({row.Code})")
        else:
            results.append(r)
        if i % 25 == 0:
            print(f"  {i}/{len(df)}")

    passed = sorted([r for r in results if r["c1"] and r["c2"] and r["c3"]], key=lambda r: -r["rs"])
    near = [] if passed else sorted(results, key=lambda r: r["gap"])[:3]
    print(f"통과 {len(passed)}종목, 평가 불가 {len(missing)}종목")

    meta = {
        "asof": asof, "rs_url": rs_url, "listing_date": listing_date,
        "generated": dt.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "universe": len(df), "evaluated": len(results), "missing": missing,
        "params": P, "others": list(others.values()),
    }
    OUT_HTML.write_text(render(passed, near, meta), encoding="utf-8")
    (DATA / "last_result.json").write_text(
        json.dumps({"meta": meta, "passed": passed, "near": near}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"→ {OUT_HTML}")


# ---------------------------------------------------------------- HTML
def won(x: float) -> str:
    return f"{x:,.0f}원"


def cap(x: float) -> str:
    jo = x / 1e12
    return f"{jo:,.1f}조원" if jo >= 1 else f"{x / 1e8:,.0f}억원"


def render(passed, near, m) -> str:
    e = html.escape
    asof = m["asof"]
    P = m["params"]
    hw, sd, rm = f'{P["high_within"] * 100:.0f}%', P["sma_days"], P["rs_min"]
    src_px = f'FinanceDataReader 일봉, {asof} 종가'
    src_rs = f'<a href="{e(m["rs_url"])}" target="_blank" rel="noopener">달리나음 코스피 상대강도 {asof}</a>'

    def check(ok, label, value, src):
        cls = "ok" if ok else "no"
        mark = "✓" if ok else "✗"
        return (f'<li class="{cls}"><span class="mark">{mark}</span>'
                f'<span class="lbl">{label}</span><span class="val">{value}</span>'
                f'<span class="src">{src}</span></li>')

    def card(r, near_card=False):
        conds = "".join([
            check(r["c1"], f"52주 최고가 {hw} 이내",
                  f'최고가 대비 {r["from_high"]:+.1f}%',
                  f'52주 최고가 {won(r["high52"])} ({r["high52_date"]}, 고가 기준, {r["high52_from"]}~{asof}) · FinanceDataReader'),
            check(r["c2"], f"{sd}일 평균가 위",
                  f'평균 대비 {r["vs_sma"]:+.1f}%',
                  f'{sd}일 종가 평균 {won(r["sma20"])} ({asof}까지 {sd}거래일) · FinanceDataReader'),
            check(r["c3"], f"RS {rm}점 이상",
                  f'{r["rs"] if r["rs"] is not None else "–"}점',
                  f'{asof} · {src_rs}'),
        ])
        badge = f'<span class="badge near">{sum([r["c1"], r["c2"], r["c3"]])}/3 충족</span>' if near_card else '<span class="badge pass">3/3 충족</span>'
        return f"""
<article class="card">
  <header>
    <div><h3>{e(r["name"])}</h3><span class="code">{r["code"]} · 시총 {r["rank"]}위</span></div>
    {badge}
  </header>
  <div class="price"><b>{won(r["close"])}</b><span class="src">종가 · {asof} · {src_px}</span></div>
  <ul class="conds">{conds}</ul>
  <p class="mcap">시가총액 {cap(r["mcap"])} <span class="src">= 주식 수 {r["stocks"]:,}주 (FinanceDataReader StockListing KOSPI, {m["listing_date"]} 받음) × RS 표 종가 {won(r["rs_close"])} ({asof})</span></p>
</article>"""

    if passed:
        body = f'<h2>조건에 맞는 종목 <span class="count">{len(passed)}</span></h2><div class="grid">{"".join(card(r) for r in passed)}</div>'
    else:
        body = ('<h2>조건에 맞는 종목 <span class="count">0</span></h2>'
                '<p class="empty">세 조건을 모두 만족하는 종목이 없습니다.</p>'
                '<h2>아깝게 빠진 종목</h2>'
                f'<p class="note">가까운 정도 = 모자란 만큼의 합 (최고가 기준선까지 %, {sd}일 평균까지 %, RS {rm}점까지 점수)</p>'
                f'<div class="grid">{"".join(card(r, True) for r in near)}</div>')

    for o in m.get("others", []):
        names = ", ".join(o["names"]) or "없음"
        body += f'<p class="note">「{e(o["label"])}」 조건이면 오늘 통과: {e(names)} ({len(o["names"])}종목) · {asof} · config.py</p>'
    body += render_backtest()

    missing = ""
    if m["missing"]:
        missing = f'<p class="note">주가를 받지 못해 평가에서 빠진 종목 {len(m["missing"])}개: {e(", ".join(m["missing"]))}</p>'

    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>코스피 스크리너 · {asof}</title>
<style>
:root {{ --bg:#f6f7f9; --card:#fff; --ink:#16181d; --mute:#6b7280; --line:#e5e7eb; --ok:#0a7d4f; --okbg:#e7f6ee; --no:#b42318; --nobg:#fdecea; --acc:#2952cc; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#0f1115; --card:#181b21; --ink:#e8eaed; --mute:#9aa1ab; --line:#2a2f37; --ok:#4cc38a; --okbg:#14291f; --no:#f97066; --nobg:#2e1715; --acc:#8ea8ff; }} }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--ink); font:15px/1.5 -apple-system, "Segoe UI", "Malgun Gothic", "Apple SD Gothic Neo", sans-serif; }}
main {{ max-width:1100px; margin:0 auto; padding:32px 20px 64px; }}
h1 {{ font-size:24px; margin:0 0 4px; }}
h2 {{ font-size:18px; margin:32px 0 12px; }}
.count {{ display:inline-block; min-width:28px; padding:0 8px; border-radius:14px; background:var(--acc); color:#fff; font-size:14px; text-align:center; }}
.sub {{ color:var(--mute); margin:0 0 16px; }}
.rules {{ display:flex; flex-wrap:wrap; gap:8px; margin:12px 0; padding:0; list-style:none; }}
.rules li {{ background:var(--card); border:1px solid var(--line); border-radius:8px; padding:6px 12px; }}
.rules li.cfg {{ background:transparent; border-style:dashed; color:var(--mute); }}
.interp {{ background:var(--card); border-left:3px solid var(--acc); padding:10px 14px; border-radius:4px; font-size:14px; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(320px, 1fr)); gap:16px; }}
.card {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px; }}
.card header {{ display:flex; justify-content:space-between; align-items:flex-start; gap:8px; }}
.card h3 {{ margin:0; font-size:18px; }}
.code {{ color:var(--mute); font-size:13px; }}
.badge {{ font-size:12px; font-weight:600; padding:3px 10px; border-radius:12px; white-space:nowrap; }}
.badge.pass {{ background:var(--okbg); color:var(--ok); }}
.badge.near {{ background:var(--nobg); color:var(--no); }}
.price {{ margin:12px 0; }}
.price b {{ font-size:22px; font-variant-numeric:tabular-nums; margin-right:8px; }}
.conds {{ list-style:none; padding:0; margin:0; border-top:1px solid var(--line); }}
.conds li {{ display:grid; grid-template-columns:22px 1fr auto; column-gap:6px; padding:8px 0; border-bottom:1px solid var(--line); }}
.conds .mark {{ font-weight:700; }}
.conds .ok .mark {{ color:var(--ok); }}
.conds .no .mark {{ color:var(--no); }}
.conds .val {{ font-variant-numeric:tabular-nums; font-weight:600; }}
.conds .src {{ grid-column:2 / 4; }}
.src {{ color:var(--mute); font-size:12px; }}
.src a {{ color:var(--acc); }}
.mcap {{ margin:10px 0 0; font-size:14px; }}
.mcap .src {{ display:block; }}
.empty {{ background:var(--card); border:1px dashed var(--line); border-radius:12px; padding:16px; color:var(--mute); }}
.note {{ color:var(--mute); font-size:13px; }}
section#bt {{ margin-top:48px; padding-top:8px; border-top:2px solid var(--line); }}
.bt-grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(320px, 1fr)); gap:16px; }}
.panel {{ background:var(--card); border:1px solid var(--line); border-radius:12px; padding:18px; margin:16px 0; }}
.bt-grid .panel {{ margin:0; }}
.panel h3 {{ margin:0 0 12px; font-size:16px; }}
details.panel summary {{ cursor:pointer; font-weight:600; }}
.kpi {{ width:100%; border-collapse:collapse; font-variant-numeric:tabular-nums; }}
.kpi th, .kpi td {{ padding:8px 6px; border-bottom:1px solid var(--line); text-align:right; }}
.kpi th:first-child {{ text-align:left; font-weight:500; color:var(--mute); }}
.kpi thead th {{ color:var(--mute); font-weight:500; font-size:13px; }}
.kpi td {{ font-size:17px; font-weight:600; }}
.win {{ color:var(--ok); }} .lose {{ color:var(--no); }}
.stats {{ list-style:none; margin:0; padding:0; }}
.stats li {{ display:flex; justify-content:space-between; gap:12px; padding:7px 0; border-bottom:1px solid var(--line); }}
.stats span {{ color:var(--mute); }} .stats b {{ font-variant-numeric:tabular-nums; }}
.chart {{ height:280px; }} .chart.tall {{ height:420px; }}
.legend {{ font-size:13px; color:var(--mute); margin:0 0 8px; display:flex; align-items:center; gap:6px; }}
.sw {{ display:inline-block; width:14px; height:3px; border-radius:2px; }} .sw.a {{ background:#2952cc; }} .sw.b {{ background:#9ca3af; margin-left:10px; }}
.mk.buy {{ color:#d63b3b; }} .mk.sell {{ color:#2f6fd6; margin-left:10px; }}
.warn {{ background:var(--nobg); color:var(--ink); border-radius:8px; padding:10px 14px; font-size:14px; }}
#pick {{ font:inherit; padding:6px 10px; border-radius:8px; border:1px solid var(--line); background:var(--bg); color:var(--ink); margin-bottom:10px; max-width:100%; }}
.trades {{ width:100%; border-collapse:collapse; font-size:13px; font-variant-numeric:tabular-nums; margin-top:12px; }}
.trades th, .trades td {{ padding:5px 6px; border-bottom:1px solid var(--line); text-align:right; }}
.trades th {{ color:var(--mute); font-weight:500; }}
#tlist {{ max-height:320px; overflow:auto; }}
.trades td.open {{ color:var(--mute); }}
.why {{ margin:0; padding-left:18px; }} .why li {{ margin:6px 0; }}
.chips {{ list-style:none; padding:0; margin:12px 0; display:flex; flex-wrap:wrap; gap:8px; }}
.chips li {{ background:var(--card); border:1px solid var(--line); border-radius:8px; padding:6px 12px; display:flex; align-items:center; gap:8px; }}
.dot {{ display:inline-block; width:10px; height:10px; border-radius:50%; margin-right:6px; vertical-align:middle; }}
.diffbox {{ border-left:4px solid var(--acc); }}
.diffbox ol {{ padding-left:20px; }}
.tscroll {{ overflow-x:auto; }}
.cmp th, .cmp td {{ white-space:nowrap; }}
.cmp thead th {{ text-align:right; }}
.cmp td .src {{ font-weight:400; }}
.cmp tr.sep th {{ text-align:left; color:var(--ink); font-weight:600; font-size:13px; padding-top:16px; background:transparent; }}
.cmp td.na {{ color:var(--mute); font-weight:400; }}
.sw {{ margin-left:10px; }} .legend .sw:first-child {{ margin-left:0; }}
.pickrow {{ display:flex; flex-wrap:wrap; gap:8px; }}
#pickS {{ font:inherit; padding:6px 10px; border-radius:8px; border:1px solid var(--line); background:var(--bg); color:var(--ink); margin-bottom:10px; }}
footer {{ margin-top:40px; color:var(--mute); font-size:13px; }}
</style></head>
<body><main>
<h1>코스피 시가총액 상위 {m["universe"]} 스크리너</h1>
<p class="sub">기준일 {asof} (금) 종가 · 평가 {m["evaluated"]}종목 · 생성 {m["generated"]}</p>
<ul class="rules">
  <li>① 52주 최고가에서 {hw} 이내</li>
  <li>② {sd}일 평균 가격보다 위</li>
  <li>③ RS 점수 {rm}점 이상</li>
  <li class="cfg">조건: config.py「{e(P["label"])}」</li>
</ul>
<p class="interp"><b>해석:</b> ① 최근 {P["window_52w"]}거래일의 장중 고가 중 최고값 대비 종가가 −{hw} 이상, ② 종가가 최근 {sd}거래일 종가 단순평균보다 높음, ③ 달리나음 사이트의 가장 최근 코스피 상대강도(1~99) {rm} 이상 · 시총 순위 = 상장목록 주식 수(보통주·우선주 각각) × RS 표 종가.</p>
{body}
{missing}
<footer>
  출처 · 주가: FinanceDataReader(github.com/FinanceData/FinanceDataReader) 일봉, {asof} 종가까지, data/prices/에 저장 ·
  RS: {src_rs} 공개 표 · 주식 수: FinanceDataReader StockListing('KOSPI'), {m["listing_date"]} 받음.
  투자 권유가 아닌 조건 검색 결과입니다.
</footer>
</main></body></html>"""


from report import render_backtest  # noqa: E402  (10년 성적표 화면)


if __name__ == "__main__":
    main()
