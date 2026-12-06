"""10년 성적표 화면 (data/backtest/results.json → HTML 조각). config.py의 조건 묶음을 나란히 보여 준다."""
from __future__ import annotations

import html
import json
from pathlib import Path

import config

DATA = Path(__file__).resolve().parent / "data"
LWC = "https://unpkg.com/lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js"
COLORS = ["#2952cc", "#e07b00", "#0a8f6a", "#b5179e", "#6b4fd8"]   # 조건 묶음 순서대로
KOSPI_COLOR = "#9ca3af"
e = html.escape


def pct(x, sign=True, d=1):
    return f"{x:+.{d}f}%" if sign else f"{x:.{d}f}%"


def changed_lines(a: dict, b: dict, K: dict) -> list[str]:
    """기준(a)과 바꾼 조건(b)의 차이를 쉬운 말 세 줄로."""
    what = config.diff_text(a["params"], b["params"])
    more = "늘었" if b["trades"] > a["trades"] else "줄었"
    ratio = abs(b["trades"] / a["trades"] - 1) * 100 if a["trades"] else 0
    l1 = (f"<b>사는 횟수:</b> 조건을 바꾸니({what}) 10년 동안 산 횟수가 {a['trades']:,}번에서 {b['trades']:,}번으로 "
          f"{ratio:.0f}% {more}습니다. 돈이 주식에 들어가 있던 비중도 평균 {pct(a['exposure'], False)} → {pct(b['exposure'], False)}가 됐습니다.")
    d = b["avg"] - a["avg"]
    verdict = "거의 그대로입니다" if abs(d) < 0.1 else ("나아졌습니다" if d > 0 else "나빠졌습니다")
    l2 = (f"<b>한 번 살 때:</b> 이긴 비율 {pct(a['win'], False)} → {pct(b['win'], False)}, "
          f"거래당 평균 {pct(a['avg'], d=2)} → {pct(b['avg'], d=2)}로 {verdict}.")
    kt = K["total"]
    if a["total"] < kt and b["total"] < kt:
        kp = f"둘 다 코스피를 그냥 들고 있기({pct(kt)})에는 크게 못 미칩니다."
    elif b["total"] >= kt > a["total"]:
        kp = f"바꾼 쪽은 코스피({pct(kt)})를 넘어섰습니다."
    else:
        kp = f"코스피는 {pct(kt)}였습니다."
    why = ""
    if a["total"] < 0 and b["total"] < 0 and b["total"] > a["total"] and d <= 0.1 and b["exposure"] < a["exposure"]:
        why = " 손실이 줄어든 건 한 번 한 번이 나아져서가 아니라, 덜 사서 돈이 덜 들어가 있었기 때문입니다."
    elif a["total"] < 0 and b["total"] < a["total"] and d >= -0.1 and b["exposure"] > a["exposure"]:
        why = " 손실이 커진 건 한 번 한 번이 나빠져서가 아니라, 더 자주 사서 돈이 더 들어가 있었기 때문입니다."
    l3 = (f"<b>10년 전체:</b> 누적 수익률 {pct(a['total'])} → {pct(b['total'])}, "
          f"가장 크게 떨어졌던 폭 {pct(a['mdd'])} → {pct(b['mdd'])}이고, {kp}{why}")
    return [l1, l2, l3]


def render_backtest() -> str:
    f = DATA / "backtest" / "results.json"
    if not f.exists():
        return ""
    R = json.loads(f.read_text(encoding="utf-8"))
    S, K = R["scenarios"], R["kospi"]
    base = S[0]
    P0 = base["params"]
    period = f'{R["start"]}~{R["asof"]}'
    src = f"Backtesting.py 시험 · FinanceDataReader 일봉 {period}"
    ksrc = f"FinanceDataReader 코스피 지수(KS11) {period}"
    n = len(S)

    chips = "".join(
        f'<li><span class="dot" style="background:{COLORS[i % len(COLORS)]}"></span><b>{e(s["label"])}</b>'
        f'<span class="src">{"기준" if i == 0 else e(config.diff_text(P0, s["params"]))}</span></li>'
        for i, s in enumerate(S))
    head = "".join(f'<th><span class="dot" style="background:{COLORS[i % len(COLORS)]}"></span>{e(s["label"])}</th>'
                   for i, s in enumerate(S))

    def row(label, vals, kospi=None, fmt=pct, judge=None):
        tds = ""
        for v in vals:
            cls = ""
            if judge is not None and kospi is not None:
                cls = "win" if judge(v, kospi) else "lose"
            tds += f'<td class="{cls}">{fmt(v)}</td>'
        k = f"<td>{fmt(kospi)}</td>" if kospi is not None else '<td class="na">—</td>'
        return f"<tr><th>{label}</th>{tds}{k}</tr>"

    better = lambda v, k: v > k  # noqa: E731
    hold = P0["hold"]
    rows = "".join([
        row("누적 수익률", [s["total"] for s in S], K["total"], judge=better),
        row("연평균 수익률", [s["cagr"] for s in S], K["cagr"], judge=better),
        row("최대 낙폭", [s["mdd"] for s in S], K["mdd"], judge=better),
        '<tr class="sep"><th colspan="99">거래 기록 (판 거래만, 비용 뺀 뒤)</th></tr>',
        row("거래 수", [s for s in S], fmt=lambda s: f'{s["trades"]:,}회' + (f'<br><span class="src">+ 보유 중 {s["open"]}건</span>' if s["open"] else "")),
        row("이긴 거래 비율", [s["win"] for s in S], fmt=lambda v: pct(v, False)),
        row("거래당 평균", [s["avg"] for s in S], fmt=lambda v: pct(v, d=2)),
        row("이긴 거래 / 진 거래 평균", [s for s in S], fmt=lambda s: f'{pct(s["avg_win"])} / {pct(s["avg_loss"])}'),
        row("판 이유 (익절·손절·기간)", [s["why"] for s in S],
            fmt=lambda w: f'{w.get("익절", 0):,} · {w.get("손절", 0):,} · {w.get("기간", 0):,}'),
        row("평균 투자 비중", [s["exposure"] for s in S], fmt=lambda v: pct(v, False)),
        '<tr class="sep"><th colspan="99">사는 신호의 힘 (파는 규칙 빼고)</th></tr>',
        row(f"신호 뒤 {hold}거래일 평균", [s["diag"] for s in S],
            fmt=lambda d: f'{pct(d["sig_fwd"], d=2)}<br><span class="src">아무 날 {pct(d["all_fwd"], d=2)} · 신호 {d["sig_n"]:,}개</span>'),
        row(f"같은 날 사서 {hold}거래일 들고 있었다면", [s["diag"] for s in S],
            fmt=lambda d: f'{pct(d["hold_fwd"], d=2)}<br><span class="src">이긴 비율 {pct(d["hold_win"], False, 0)}</span>'),
    ])

    years = sorted(K["by_year"])
    yrows = "".join(
        f'<tr><th>{y}</th>' + "".join(
            f'<td class="{"win" if s["by_year"][y] > K["by_year"][y] else "lose"}">{pct(s["by_year"][y])}</td>' for s in S)
        + f'<td>{pct(K["by_year"][y])}</td></tr>' for y in years)

    summary = ""
    for i, s in enumerate(S[1:], 1):
        lines = "".join(f"<li>{t}</li>" for t in changed_lines(base, s, K))
        summary += (f'<div class="panel diffbox" style="border-left-color:{COLORS[i % len(COLORS)]}">'
                    f'<h3>무엇이 달라졌나: 「{e(base["label"])}」 → 「{e(s["label"])}」</h3><ol class="why">{lines}</ol>'
                    f'<p class="src">{period} · {src} · 코스피: {ksrc}</p></div>')

    d0 = base["diag"]
    why_panel = f"""<details class="panel"><summary>왜 코스피에 못 미쳤나 (「{e(base["label"])}」 기준)</summary>
  <ul class="why">
    <li><b>사는 신호는 힘이 있었습니다.</b> 신호 다음 날 시가에 사서 {hold}거래일 뒤 시가까지의 평균은 {pct(d0["sig_fwd"], d=2)}로, 같은 종목·기간 아무 날({pct(d0["all_fwd"], d=2)})보다 높았습니다.</li>
    <li><b>파는 규칙이 그 힘을 지웠습니다.</b> 같은 날 사서 {hold}거래일 들고 있었다면 거래당 {pct(d0["hold_fwd"], d=2)}였지만 규칙대로면 {pct(base["avg"], d=2)}입니다. 하루 변동이 보통 {d0["vol"]:.1f}%라 −{P0["sl"] * 100:.0f}%는 이틀이면 닿는 거리이고, 손절이 {base["why"].get("손절", 0) / max(1, base["trades"]) * 100:.0f}%를 차지했습니다.</li>
    <li><b>돈이 대부분 쉬고 있었습니다.</b> 종목마다 1/{base["stocks"]}씩 나눠 두어 평균 투자 비중이 {pct(base["exposure"], False)}뿐이라, 코스피를 100% 들고 있는 것과는 오르는 해의 차이가 클 수밖에 없습니다.</li>
  </ul>
  <p class="src">{period} · {src} · 비용 {P0["fee"] * 100:.2f}%×2 반영</p>
</details>"""

    chk = R.get("rs_check")
    rs_line = ""
    if chk:
        ag = " · ".join(f"{k}점 이상 여부 일치 {v * 100:.0f}%" for k, v in chk["agree"].items())
        rs_line = (f'<p class="note">RS 계산 확인: {R["asof"]} 하루를 직접 계산한 RS와 달리나음 표를 비교하면 '
                   f'순위상관 {chk["corr"]:.2f}, 평균 차이 {chk["mad"]:.1f}점, 상위 200종목에서 {ag} ({chk["n"]}종목 비교).</p>')
    anomalies = ""
    if R["anomalies"]:
        anomalies = f'<p class="note">하루 30% 넘게 움직인 기록이 있는 종목(데이터 확인 대상): {e(", ".join(R["anomalies"]))}</p>'

    per = {s["id"]: {p["code"]: p for p in s["per_stock"]} for s in S}

    def opt_label(st):
        parts = []
        for s in S:
            p = per[s["id"]].get(st["code"])
            parts.append(f'{e(s["label"])} {p["n"]}회 {p["tot"]:+.0f}%' if p else f'{e(s["label"])} 0회')
        return f'{st["rank"]}위 {e(st["name"])} · ' + " / ".join(parts)

    opts = "".join(f'<option value="{st["code"]}">{opt_label(st)}</option>' for st in R["stocks"])
    sopts = "".join(f'<option value="{s["id"]}">{e(s["label"])}</option>' for s in S)
    names = {st["code"]: st["name"] for st in R["stocks"]}
    series = [{"name": s["label"], "color": COLORS[i % len(COLORS)], "v": s["curve"]} for i, s in enumerate(S)]
    series.append({"name": "코스피", "color": KOSPI_COLOR, "v": K["curve"]})
    legend = "".join(f'<span class="sw" style="background:{x["color"]}"></span>{e(x["name"])} ' for x in series)

    return f"""
<section id="bt">
<h2>내 전략 10년 성적표</h2>
<p class="sub">{period} · 시가총액 상위 {base["stocks"]}종목 · 조건 {n}가지 나란히 · 출처: {src}, 비교 대상: {ksrc}</p>
<p class="interp"><b>시험 방법:</b> 장 마감 뒤 세 조건(RS는 그날까지 주가로 직접 계산: 최근 3·6·9·12개월 수익률을 4:2:2:2로 더해 코스피 상장 종목 안에서 1~99점)이 맞으면 다음 날 시가에 사고, 산 값 +{P0["tp"] * 100:.0f}%면 익절, −{P0["sl"] * 100:.0f}%면 손절(장중 고가·저가로 판정, 갭이면 시가), 둘 다 아니면 산 날부터 {hold}거래일째 시가에 팝니다. 사고팔 때마다 {P0["fee"] * 100:.2f}%를 뺍니다. 종목마다 자금을 1/{base["stocks"]}씩 나눠 두고 한 번에 한 번만 삽니다. 조건 값은 config.py 한 곳에 있습니다.</p>
<ul class="chips">{chips}</ul>
{summary}
<div class="panel">
  <h3>성적표 나란히</h3>
  <div class="tscroll"><table class="kpi cmp"><thead><tr><th></th>{head}<th><span class="dot" style="background:{KOSPI_COLOR}"></span>코스피 그냥 들고 있기</th></tr></thead><tbody>{rows}</tbody></table></div>
  <p class="src">{period} 종가 기준 · 전략: {src} · 코스피: {ksrc} (배당 제외 가격지수) · 초록 = 코스피보다 나음, 빨강 = 못함</p>
</div>
<div class="panel">
  <h3>누적 수익률 추이 (%)</h3>
  <div class="legend">{legend}</div>
  <div id="eq" class="chart"></div>
  <p class="src">{period} 일별 · 전략: {src} · 코스피: {ksrc}</p>
</div>
<details class="panel"><summary>해마다 성적</summary>
  <div class="tscroll"><table class="kpi cmp"><thead><tr><th>연도</th>{head}<th>코스피</th></tr></thead><tbody>{yrows}</tbody></table></div>
  <p class="src">{R["start"][:4]}년은 {R["start"]}부터, {R["asof"][:4]}년은 {R["asof"]}까지 · {src}</p>
</details>
{why_panel}
<p class="warn">⚠ 지금({R["asof"]}) 시가총액 상위 {config.TOP_N}종목으로 과거를 시험했기 때문에, 그사이 상장폐지되거나 순위 밖으로 밀려난 종목은 빠져 있어 성적이 실제보다 좋게 나올 수 있습니다.</p>
{rs_line}
{anomalies}
<div class="panel">
  <h3>종목별 사고판 자리</h3>
  <div class="pickrow"><select id="pickS" aria-label="조건">{sopts}</select><select id="pick" aria-label="종목">{opts}</select></div>
  <div class="legend"><span class="mk buy">▲</span>산 날(다음 날 시가) <span class="mk sell">▼</span>판 날</div>
  <div id="px" class="chart tall"></div>
  <p class="src" id="pxsrc"></p>
  <div id="tlist"></div>
</div>
</section>
<script src="{LWC}"></script>
<script>
(function(){{
  const dates = {json.dumps(R["dates"])};
  const series = {json.dumps(series, ensure_ascii=False)};
  const names = {json.dumps(names, ensure_ascii=False)};
  const labels = {json.dumps({s["id"]: s["label"] for s in S}, ensure_ascii=False)};
  const dark = matchMedia('(prefers-color-scheme: dark)').matches;
  const base = {{ layout: {{ background: {{ color: 'transparent' }}, textColor: dark ? '#9aa1ab' : '#6b7280', fontFamily: 'inherit' }},
    grid: {{ vertLines: {{ visible: false }}, horzLines: {{ color: dark ? '#2a2f37' : '#eef0f3' }} }},
    rightPriceScale: {{ borderVisible: false }}, timeScale: {{ borderVisible: false }}, autoSize: true }};
  if (!window.LightweightCharts) {{ document.getElementById('eq').textContent = '차트 라이브러리를 불러오지 못했습니다 (인터넷 연결 필요).'; return; }}
  const ec = LightweightCharts.createChart(document.getElementById('eq'), base);
  const pf = {{ type: 'custom', formatter: v => v.toFixed(1) + '%' }};
  series.forEach(s => ec.addLineSeries({{ color: s.color, lineWidth: 2, priceFormat: pf, title: '' }})
    .setData(s.v.map((v, i) => ({{ time: dates[i], value: v }}))));
  ec.timeScale().fitContent();

  const pc = LightweightCharts.createChart(document.getElementById('px'), base);
  const cs = pc.addCandlestickSeries({{ upColor: '#d63b3b', downColor: '#2f6fd6', borderVisible: false,
    wickUpColor: '#d63b3b', wickDownColor: '#2f6fd6', priceFormat: {{ type: 'price', precision: 0, minMove: 1 }} }});
  const won = v => Math.round(v).toLocaleString('ko-KR') + '원';
  const selS = document.getElementById('pickS'), sel = document.getElementById('pick');
  let shownCode = null;
  function need(src, ok) {{
    const s = document.createElement('script'); s.src = src; s.onload = ok;
    s.onerror = () => {{ document.getElementById('pxsrc').textContent = '파일을 열지 못했습니다: ' + src; }};
    document.head.appendChild(s);
  }}
  function show() {{
    const code = sel.value, sid = selS.value;
    if (!(window.__C && window.__C[code])) return need('data/backtest/candles/' + code + '.js', show);
    if (!(window.__TR && window.__TR[sid])) return need('data/backtest/' + sid + '/trades.js', show);
    const c = window.__C[code], tr = window.__TR[sid][code] || [];
    if (shownCode !== code) {{ cs.setData(c.map(r => ({{ time: r[0], open: r[1], high: r[2], low: r[3], close: r[4] }}))); pc.timeScale().fitContent(); shownCode = code; }}
    const mk = [];
    tr.forEach(t => {{
      mk.push({{ time: t.entry, position: 'belowBar', color: '#d63b3b', shape: 'arrowUp', text: '▲' }});
      if (t.why !== '보유중') mk.push({{ time: t.exit, position: 'aboveBar', color: '#2f6fd6', shape: 'arrowDown',
        text: '▼' + (t.ret >= 0 ? '+' : '') + t.ret.toFixed(1) + '%' }});
    }});
    mk.sort((a, b) => a.time < b.time ? -1 : a.time > b.time ? 1 : 0);
    cs.setMarkers(mk);
    const last = c[c.length-1][0];
    document.getElementById('pxsrc').textContent = names[code] + ' ' + code + ' 일봉 ' + c[0][0] + '~' + last + ' · FinanceDataReader · 사고판 자리: 「' + labels[sid] + '」 Backtesting.py 시험 결과 (' + tr.length + '건)';
    document.getElementById('tlist').innerHTML = tr.length ? '<table class="trades"><thead><tr><th>산 날</th><th>산 값</th><th>판 날</th><th>판 값</th><th>이유</th><th>수익률(비용 뺀 뒤)</th></tr></thead><tbody>' +
      tr.slice().reverse().map(t => {{
        const r = (t.ret >= 0 ? '+' : '') + t.ret.toFixed(2) + '%';
        if (t.why === '보유중') return '<tr><td>' + t.entry + '</td><td>' + won(t.ep) + '</td><td>—</td><td>—</td><td>보유 중</td><td class="open">' +
          r + '<br><span class="src">' + last + ' 종가 ' + won(t.xp) + '에 판다면</span></td></tr>';
        return '<tr><td>' + t.entry + '</td><td>' + won(t.ep) + '</td><td>' + t.exit + '</td><td>' + won(t.xp) +
          '</td><td>' + t.why + '</td><td class="' + (t.ret > 0 ? 'win' : 'lose') + '">' + r + '</td></tr>'; }}).join('') + '</tbody></table>'
      : '<p class="note">이 조건에서는 이 종목을 산 적이 없습니다.</p>';
  }}
  sel.addEventListener('change', show); selS.addEventListener('change', show);
  if (sel.value) show();
}})();
</script>"""
