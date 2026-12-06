"""조건은 모두 이 파일 한 곳에서 바꿉니다.

- COMMON: 모든 시험에 똑같이 쓰는 조건
- SCENARIOS: 비교해 볼 조건 묶음. 맨 위가 '기준', 나머지는 기준과 나란히 비교됩니다.
  바꾸고 싶은 값만 적으면 나머지는 COMMON을 따릅니다. 묶음을 추가·삭제하면 화면도 따라 바뀝니다.
- SCREEN: 오늘 종목 카드에 쓸 조건 묶음의 id

바꾼 뒤:  python backtest.py   (오늘 카드와 10년 성적표를 모두 다시 만듭니다)
"""

TOP_N = 200                     # 코스피 시가총액 상위 몇 종목
BACKTEST_START = "2016-12-05"   # 10년 시험 시작일

COMMON = {
    # 사는 조건
    "high_within": 0.10,  # 52주 최고가에서 이 비율 안 (0.10 = 10%)
    "window_52w": 252,    # 52주 = 252거래일
    "sma_days": 20,       # 종가가 이 기간 평균보다 위
    "rs_min": 80,         # RS 점수 이 값 이상
    # 파는 조건
    "tp": 0.10,           # 산 값보다 10% 오르면 판다
    "sl": 0.05,           # 산 값보다 5% 내리면 판다
    "hold": 20,           # 둘 다 아니면 20거래일 뒤 판다
    # 비용
    "fee": 0.0025,        # 사고팔 때마다 0.25%
}

SCENARIOS = [
    {"id": "rs80", "label": "RS 80점 이상"},
    {"id": "rs90", "label": "RS 90점 이상", "rs_min": 90},
]

SCREEN = "rs80"

# 화면에 조건 이름을 쓸 때 쓰는 말
LABELS = {
    "high_within": ("52주 최고가와의 거리", lambda v: f"{v * 100:.0f}% 이내"),
    "window_52w": ("52주 길이", lambda v: f"{v}거래일"),
    "sma_days": ("평균 기간", lambda v: f"{v}일"),
    "rs_min": ("RS 기준", lambda v: f"{v}점"),
    "tp": ("익절", lambda v: f"+{v * 100:.0f}%"),
    "sl": ("손절", lambda v: f"−{v * 100:.0f}%"),
    "hold": ("보유 기간", lambda v: f"{v}거래일"),
    "fee": ("비용", lambda v: f"{v * 100:.2f}%"),
}


def scenario(sid: str) -> dict:
    for s in SCENARIOS:
        if s["id"] == sid:
            return {**COMMON, **s}
    raise KeyError(f"config.SCENARIOS에 '{sid}'가 없습니다")


def all_scenarios() -> list[dict]:
    return [{**COMMON, **s} for s in SCENARIOS]


def diff_text(a: dict, b: dict) -> str:
    """두 조건 묶음에서 달라진 값만 '이름 A → B'로 적는다."""
    parts = [f"{LABELS[k][0]} {LABELS[k][1](a[k])} → {LABELS[k][1](b[k])}"
             for k in COMMON if a[k] != b[k]]
    return ", ".join(parts) or "조건 같음"
