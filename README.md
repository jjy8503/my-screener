# 코스피 스크리너

코스피 시가총액 상위 200종목 중 아래 세 조건을 모두 만족하는 종목을 카드로 보여 주고, 같은 조건으로 지난 10년을 시험한 성적표를 붙인 정적 화면입니다.

1. 52주 최고가에서 10% 이내
2. 20일 평균 가격보다 위
3. RS 점수 80점 이상 (오늘 화면: [달리나음 코스피 상대강도](https://dalinaum.github.io/rs/) 공개 점수 / 10년 시험: 그날까지의 주가로 직접 계산)

`index.html`과 `data/` 아래 결과 파일만으로 열리므로, 배포한 곳(Vercel)에서는 Python이 돌지 않습니다.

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
