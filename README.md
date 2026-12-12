# 코스피 스크리너

코스피 시가총액 상위 200종목 중 아래 세 조건을 모두 만족하는 종목을 카드로 보여 주고, 같은 조건으로 지난 10년을 시험한 성적표를 붙인 정적 화면입니다.

1. 52주 최고가에서 10% 이내
2. 20일 평균 가격보다 위
3. RS 점수 80점 이상 (오늘 화면: [달리나음 코스피 상대강도](https://dalinaum.github.io/rs/) 공개 점수 / 10년 시험: 그날까지의 주가로 직접 계산)

`index.html`과 `data/` 아래 결과 파일만으로 열리므로, 배포한 곳(Vercel)에서는 Python이 돌지 않습니다.

## 조건 바꾸기

조건 값은 모두 `config.py` 한 곳에 있습니다. `SCENARIOS`에 조건 묶음을 추가하거나 값을 바꾸고 `python backtest.py`를 실행하면,
맨 위 묶음을 기준으로 나머지가 성적표에 나란히 붙고 "무엇이 달라졌나" 세 줄도 다시 만들어집니다.
오늘 종목 카드에 쓸 묶음은 `SCREEN`으로 고릅니다.

## 다시 계산하기 (내 컴퓨터)

```
pip install -r requirements.txt
python screener.py      # 오늘 조건 검색 → index.html
python backtest.py      # 10년 시험 → data/backtest/, index.html 다시 생성
```

주가는 `data/prices/`에 저장해 두고 다음부터는 빠진 날짜만 받습니다 (저장소에는 올리지 않음).
새로 계산한 뒤 `index.html`과 `data/`를 commit·push하면 Vercel이 새 화면으로 다시 배포합니다.

## 주의

- 지금 시가총액 상위 종목으로 과거를 시험했기 때문에 그사이 사라진 종목이 빠져 있습니다 (생존 편향).
- 투자 권유가 아닌 조건 검색·시험 결과입니다.

## 주도 테마 대장주 급락 알림 (텔레그램)

`monitor.py`가 장 시작 전 `config.py`의 `THEMES` 중 주도 테마(20일·60일 수익률, 거래대금 증가 순위)를 고르고,
테마마다 최근 거래대금 상위 3종목을 대장주로 정해 장중에 한국투자증권 시세로 감시합니다.
최근 60거래일 고점 대비 −10%, −15%, −20%에 새로 닿을 때마다 텔레그램으로 한 번씩 알립니다.

1. `.env.example`을 `.env`로 복사해 텔레그램 봇 토큰, chat id, 한국투자증권 앱키를 채웁니다.
2. `python monitor.py --test-telegram`, `python monitor.py --test-kis`로 확인합니다.
3. 평일 장 전에 `python monitor.py`가 돌도록 Windows 작업 스케줄러에 등록합니다 (PC가 켜져 있어야 합니다).

`python monitor.py --plan`은 연결 없이 오늘의 주도 테마와 대장주만 보여 줍니다. 테마와 기준 값은 `config.py`에서 바꿉니다.
