"""주도 테마 대장주 급락 알림 (텔레그램).

하루 흐름
  1) 장 시작 전: config.GROUPS(섹터·테마)마다 강도를 매겨 주도 테마를 고르고(최근 20일·60일 수익률, 거래대금 증가),
     주도 테마마다 최근 거래대금 상위 종목을 대장주로 정한다 → 텔레그램으로 오늘 감시 목록을 보낸다.
  2) 장중: 한국투자증권 Open API로 대장주 현재가를 주기적으로 확인해,
     최근 60거래일 고점(오늘 장중 고가 포함) 대비 −10%, −15%, −20%에 처음 닿을 때마다 한 번씩 알린다.
     새 고점이 나오면 단계가 처음부터 다시 시작된다. 이미 보낸 알림은 data/monitor/state.json에 남아 다시 보내지 않는다.

실행
  python monitor.py                 하루 감시 (장 마감 뒤 스스로 끝남)
  python monitor.py --plan          오늘의 주도 테마·대장주만 계산해서 보여 주기 (텔레그램·증권사 연결 없음)
  python monitor.py --chat-id       텔레그램 봇에 말을 건 뒤 실행하면 내 chat id를 알려 줌
  python monitor.py --test-telegram 텔레그램 시험 메시지
  python monitor.py --test-kis      한국투자증권 시세 시험 (삼성전자 현재가)

비밀값은 .env에만 둡니다 (저장소에 올라가지 않음, .env.example 참고).
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

import config
import screener as sc

ROOT = Path(__file__).resolve().parent
MON = sc.DATA / "monitor"
REF = sc.DATA / "ref"
NAMES_CACHE = REF / "stock_codes.json"
STATE = MON / "state.json"
TOKEN = MON / "kis_token.json"
LOG = MON / "monitor.log"
KIS_BASE = "https://openapi.koreainvestment.com:9443"
M = config.MONITOR


# ---------------------------------------------------------------- 공통
def log(msg: str):
    MON.mkdir(parents=True, exist_ok=True)
    line = f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_env() -> dict:
    env = {}
    f = ROOT / ".env"
    if f.exists():
        for ln in f.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if ln and not ln.startswith("#") and "=" in ln:
                k, v = ln.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def need(env: dict, *keys):
    miss = [k for k in keys if not env.get(k)]
    if miss:
        raise SystemExit(f".env에 {', '.join(miss)} 값이 없습니다 (.env.example 참고)")


# ---------------------------------------------------------------- 종목 이름 → 코드
def resolve_names() -> tuple[dict, list]:
    """테마의 종목 이름을 코드로 바꾼다. 찾은 결과는 data/ref/stock_codes.json에 쌓아 두고,
    KRX 사이트가 점검 중이어도 저장된 결과로 돌아간다."""
    REF.mkdir(parents=True, exist_ok=True)
    cache = json.loads(NAMES_CACHE.read_text(encoding="utf-8")) if NAMES_CACHE.exists() else {}
    wanted = {n for _, ns in config.GROUPS.values() for n in ns}
    todo = wanted - set(cache)
    if todo and sc.LISTING_CSV.exists():
        kospi = pd.read_csv(sc.LISTING_CSV, dtype={"Code": str})
        for n, c in zip(kospi.Name, kospi.Code):
            if n in todo:
                cache[n] = c
    todo = wanted - set(cache)
    if todo:
        import FinanceDataReader as fdr

        for kind in ("KRX-DESC", "KRX"):
            try:
                lst = fdr.StockListing(kind)
                lst = lst[lst["Market"].isin(["KOSPI", "KOSDAQ", "KOSDAQ GLOBAL"])]
                for n, c in zip(lst.Name, lst.Code):
                    if n in todo:
                        cache[n] = str(c).zfill(6)
                break
            except Exception as e:
                log(f"상장 목록({kind})을 받지 못했습니다: {str(e)[:80]}")
    NAMES_CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    return cache, sorted(wanted - set(cache))


# ---------------------------------------------------------------- 주도 테마·대장주
def daily(code: str, asof: str) -> pd.DataFrame:
    px = sc.load_prices(code, asof)
    px = px[(px["Open"] > 0) & (px["High"] > 0) & (px["Low"] > 0)]   # 거래정지일 제외
    return px[px.index < pd.Timestamp(dt.date.today())]                 # 오늘(장중) 일봉은 쓰지 않음


def make_plan() -> dict:
    """어제까지 일봉만으로 오늘의 주도 테마와 대장주를 정한다 (그날 모르는 정보 없음)."""
    codes, missing = resolve_names()
    today = dt.date.today()
    asof = (pd.Timestamp(today) - pd.offsets.BDay(1)).strftime("%Y-%m-%d")
    hd, vd = M["high_days"], M["value_days"]

    stock, themes = {}, []
    for theme, (kind, names) in config.GROUPS.items():
        rows = []
        for n in names:
            c = codes.get(n)
            if not c:
                continue
            if c not in stock:
                try:
                    px = daily(c, asof)
                except Exception as e:
                    log(f"{n}({c}) 일봉 실패: {e}")
                    continue
                if len(px) < 125:
                    continue
                cl, val = px["Close"], px["Close"] * px["Volume"]
                win = px.tail(hd)
                stock[c] = {
                    "code": c, "name": n, "date": px.index[-1].strftime("%Y-%m-%d"), "close": float(cl.iloc[-1]),
                    "r20": float(cl.iloc[-1] / cl.iloc[-21] - 1) * 100,
                    "r60": float(cl.iloc[-1] / cl.iloc[-61] - 1) * 100,
                    "value": float(val.tail(vd).mean()), "value120": float(val.tail(120).mean()),
                    "high": float(win["High"].max()), "high_date": win["High"].idxmax().strftime("%Y-%m-%d"),
                }
            rows.append(stock[c])
        if len(rows) < 2:
            continue
        themes.append({
            "theme": theme, "kind": kind, "n": len(rows),
            "r20": float(np.mean([r["r20"] for r in rows])),
            "r60": float(np.mean([r["r60"] for r in rows])),
            "surge": float(sum(r["value"] for r in rows) / max(1.0, sum(r["value120"] for r in rows))),
            "members": [r["code"] for r in rows],
        })

    df = pd.DataFrame(themes)
    # 주도 점수: 테마끼리 20일 수익률·60일 수익률·거래대금 증가(20일/120일 평균)의 순위를 내서 평균
    df["score"] = (df["r20"].rank(pct=True) + df["r60"].rank(pct=True) + df["surge"].rank(pct=True)) / 3 * 100
    df = df.sort_values("score", ascending=False).reset_index(drop=True)
    lead = []
    picks = pd.concat([df[df["kind"] == "테마"].head(M["leading_themes"]),
                       df[df["kind"] == "섹터"].head(M.get("leading_sectors", 0))])
    for t in picks.to_dict("records"):
        members = sorted((stock[c] for c in t["members"]), key=lambda r: -r["value"])
        t["leaders"] = [m["code"] for m in members[: M["leaders_per_theme"]]]
        lead.append(t)
    plan = {
        "date": today.isoformat(), "data_until": max(s["date"] for s in stock.values()),
        "themes": df.drop(columns=["members"]).to_dict("records"), "leading": lead,
        "stocks": stock, "unresolved": missing,
    }
    MON.mkdir(parents=True, exist_ok=True)
    (MON / f"plan_{today.isoformat()}.json").write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    return plan


def plan_text(plan: dict) -> str:
    out = [f"📊 오늘의 주도 섹터·테마 ({plan['date']}, {plan['data_until']} 종가까지 · FinanceDataReader)"]
    kind_now = None
    for i, t in enumerate(plan["leading"], 1):
        if t["kind"] != kind_now:
            kind_now = t["kind"]
            out.append(f"\n━━ 주도 {kind_now} ━━")
        out.append(f"\n{i}. [{t['kind']}] {t['theme']}  20일 {t['r20']:+.1f}% · 60일 {t['r60']:+.1f}% · 거래대금 {t['surge']:.1f}배")
        for c in t["leaders"]:
            s = plan["stocks"][c]
            dd = (s["close"] / s["high"] - 1) * 100
            out.append(f"   · {s['name']}  {s['close']:,.0f}원 · {M['high_days']}일 고점 {s['high']:,.0f}원({s['high_date']}) 대비 {dd:+.1f}%")
    out.append(f"\n고점 대비 −{'%, −'.join(str(x) for x in M['alert_levels'])}%에 닿으면 장중에 알려 드립니다.")
    if plan["unresolved"]:
        out.append(f"(코드를 못 찾은 종목 {len(plan['unresolved'])}개는 오늘 빠짐: {', '.join(plan['unresolved'][:8])}…)")
    return "\n".join(out)


# ---------------------------------------------------------------- 텔레그램
def telegram(env: dict, text: str) -> bool:
    need(env, "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
    try:
        r = requests.post(f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN']}/sendMessage",
                          data={"chat_id": env["TELEGRAM_CHAT_ID"], "text": text, "disable_web_page_preview": "true"},
                          timeout=15)
        ok = r.ok and r.json().get("ok")
        if not ok:
            log(f"텔레그램 전송 실패: {r.status_code} {r.text[:200]}")
        return bool(ok)
    except Exception as e:
        log(f"텔레그램 전송 실패: {e}")
        return False


def print_chat_ids(env: dict):
    need(env, "TELEGRAM_BOT_TOKEN")
    r = requests.get(f"https://api.telegram.org/bot{env['TELEGRAM_BOT_TOKEN']}/getUpdates", timeout=15).json()
    seen = {}
    for u in r.get("result", []):
        chat = (u.get("message") or u.get("channel_post") or {}).get("chat")
        if chat:
            seen[chat["id"]] = chat.get("first_name") or chat.get("title") or chat.get("username")
    if not seen:
        print("받은 메시지가 없습니다. 텔레그램에서 내 봇을 열어 아무 말이나 보낸 뒤 다시 실행하세요.")
    for cid, who in seen.items():
        print(f"TELEGRAM_CHAT_ID={cid}    ({who})")


# ---------------------------------------------------------------- 한국투자증권
class KIS:
    def __init__(self, env: dict):
        need(env, "KIS_APP_KEY", "KIS_APP_SECRET")
        self.key, self.secret = env["KIS_APP_KEY"], env["KIS_APP_SECRET"]
        self.token = self._token()

    def _token(self) -> str:
        # 발급할 때마다 카카오톡 알림이 가고 1분에 한 번만 발급되므로, 하루짜리 토큰을 저장해 다시 쓴다
        if TOKEN.exists():
            t = json.loads(TOKEN.read_text(encoding="utf-8"))
            if dt.datetime.fromisoformat(t["expires"]) > dt.datetime.now() + dt.timedelta(minutes=30):
                return t["token"]
        r = requests.post(f"{KIS_BASE}/oauth2/tokenP", timeout=15,
                          headers={"Content-Type": "application/json"},
                          data=json.dumps({"grant_type": "client_credentials", "appkey": self.key, "appsecret": self.secret}))
        j = r.json()
        if "access_token" not in j:
            raise SystemExit(f"한국투자증권 토큰 발급 실패: {j.get('error_description') or j}")
        exp = dt.datetime.strptime(j["access_token_token_expired"], "%Y-%m-%d %H:%M:%S")
        MON.mkdir(parents=True, exist_ok=True)
        TOKEN.write_text(json.dumps({"token": j["access_token"], "expires": exp.isoformat()}), encoding="utf-8")
        return j["access_token"]

    def price(self, code: str) -> dict:
        for attempt in range(3):
            r = requests.get(f"{KIS_BASE}/uapi/domestic-stock/v1/quotations/inquire-price", timeout=10,
                             headers={"content-type": "application/json; charset=utf-8",
                                      "authorization": f"Bearer {self.token}", "appkey": self.key,
                                      "appsecret": self.secret, "tr_id": "FHKST01010100", "custtype": "P"},
                             params={"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code})
            j = r.json()
            if j.get("rt_cd") == "0":
                o = j["output"]
                return {"price": float(o["stck_prpr"]), "high": float(o["stck_hgpr"]),
                        "low": float(o["stck_lwpr"]), "chg": float(o["prdy_ctrt"]), "vol": float(o["acml_vol"])}
            if j.get("msg_cd") == "EGW00201":      # 초당 호출 한도
                time.sleep(1.1)
                continue
            raise RuntimeError(f"{j.get('msg_cd')} {j.get('msg1')}")
        raise RuntimeError("호출 한도 초과가 계속됩니다")


# ---------------------------------------------------------------- 알림 판정
def seed(state: dict, stocks: list[dict], levels: list[int]):
    """장 시작 전: 어제 종가에서 이미 넘어 있던 단계는 보낸 것으로 친다.
    며칠 전에 일어난 하락을 오늘 아침 '돌파'로 알리지 않고, 오늘 새로 닿는 단계만 알린다."""
    for s in stocks:
        st = state.get(s["code"])
        if st is None or st["high"] != s["high"]:
            drop = (s["close"] / s["high"] - 1) * 100
            state[s["code"]] = {"high": s["high"], "sent": [lv for lv in levels if -drop >= lv]}


def check(state: dict, s: dict, q: dict, levels: list[int]) -> list[tuple[int, float, float]]:
    """고점(60일 고점과 오늘 장중 고가 중 높은 값) 대비 하락률이 새 단계에 닿았는지 본다.
    같은 고점에서 같은 단계는 한 번만. 고점이 새로 높아지면 단계를 다시 센다."""
    high = max(s["high"], q["high"])
    st = state.setdefault(s["code"], {"high": high, "sent": []})
    if high > st["high"]:
        st.update(high=high, sent=[])
    drop = (q["price"] / high - 1) * 100
    hits = [lv for lv in levels if -drop >= lv and lv not in st["sent"]]
    if hits:
        st["sent"] = sorted(set(st["sent"]) | set(hits))
        return [(max(hits), drop, high)]          # 여러 단계를 한꺼번에 넘으면 가장 깊은 단계로 한 번만
    return []


def alert_text(s: dict, theme: str, lv: int, drop: float, high: float, q: dict) -> str:
    when = dt.datetime.now().strftime("%m/%d %H:%M")
    hi_note = "오늘 장중" if q["high"] >= s["high"] else s["high_date"]
    return (f"🔻 {s['name']} 고점 대비 −{lv}% 돌파 ({theme} 대장주)\n"
            f"현재가 {q['price']:,.0f}원 ({drop:+.1f}%) · 오늘 {q['chg']:+.2f}%\n"
            f"고점 {high:,.0f}원 ({hi_note}, 최근 {M['high_days']}거래일)\n"
            f"{when} · 한국투자증권 시세")


def hm(s: str) -> dt.time:
    return dt.datetime.strptime(s, "%H:%M").time()


def run_day(env: dict):
    plan = make_plan()
    log(f"주도 테마: {', '.join(t['theme'] for t in plan['leading'])}")
    telegram(env, plan_text(plan))
    watch = list({c: (plan["stocks"][c], t["theme"]) for t in reversed(plan["leading"]) for c in t["leaders"]}.values())
    kis = KIS(env)
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    seed(state, [s for s, _ in watch], M["alert_levels"])
    open_t, close_t = hm(M["market_open"]), hm(M["market_close"])
    while dt.datetime.now().time() < open_t:
        time.sleep(20)
    seen_trade = False
    while dt.datetime.now().time() <= close_t:
        for s, theme in watch:
            try:
                q = kis.price(s["code"])
            except Exception as e:
                log(f"{s['name']} 시세 실패: {e}")
                continue
            seen_trade |= q["vol"] > 0
            for lv, drop, high in check(state, s, q, M["alert_levels"]):
                text = alert_text(s, theme, lv, drop, high, q)
                log(text.replace("\n", " | "))
                telegram(env, text)
            time.sleep(0.2)
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        if not seen_trade and dt.datetime.now().time() > dt.time(9, 10):
            log("09:10까지 거래가 없어 오늘은 휴장일로 보고 끝냅니다")
            return
        time.sleep(M["poll_seconds"])
    log("장 마감, 감시를 끝냅니다")


def main():
    env = load_env()
    if "--plan" in sys.argv:
        print(plan_text(make_plan()))
    elif "--chat-id" in sys.argv:
        print_chat_ids(env)
    elif "--test-telegram" in sys.argv:
        print("보냈습니다" if telegram(env, "✅ my-screener 알림 시험 메시지입니다.") else "실패 (data/monitor/monitor.log 참고)")
    elif "--test-kis" in sys.argv:
        print("삼성전자", KIS(env).price("005930"))
    else:
        try:
            run_day(env)
        except BaseException as e:   # 작업 스케줄러로 창 없이 돌 때 오류가 사라지지 않게 기록하고 알린다
            import traceback

            log("감시 중단: " + traceback.format_exc())
            if not isinstance(e, KeyboardInterrupt):
                telegram(env, f"⚠️ my-screener 감시가 멈췄습니다: {str(e)[:200]}\n(data/monitor/monitor.log 참고)")
            raise


if __name__ == "__main__":
    main()
