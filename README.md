# 📈 주식 차트 분석기 (Stock Chart Predictor)

국내·해외 주식과 주요 지수의 차트, 기술적 지표(이동평균선·RSI·MACD·볼린저 밴드), **과거 유사 패턴의 실제 이후 경로로 그린 10·20거래일 미래 캔들(P25~P75 밴드)**, **과거 유사 패턴 통계**, **±1σ 통계 밴드**, **최근 백테스트 적중률**을 보여 주는 Flask 웹 서비스입니다.
원래 미니앱으로 만들어진 소스를 Render·Railway 같은 웹 호스팅에 바로 배포할 수 있도록 정리한 패키지입니다.

- 회원가입·로그인 없음
- 개인정보·API 키 없음
- 시세 데이터 출처: Yahoo Finance 차트 API, 네이버 증권 공개 검색 API (별도 키 없이 호출)

> ⚠️ **투자 유의사항**
> 본 서비스의 10·20거래일 시나리오 예측은 과거 유사 패턴의 실제 이후 경로와 최근 60일 변동성·추세를 참고해 계산한 통계적 참고 자료이며, 실제 주가 보장이나 투자 권유가 아닙니다. 모든 투자 판단과 책임은 이용자 본인에게 있습니다.

---

## 1. 파일 구성

| 파일 | 설명 |
| --- | --- |
| `app.py` | Flask 백엔드. `/`(index.html 서빙), `/privacy`, `/health`, `/api/load`, `/api/analyze`, `/api/search` 라우트와 지표·시나리오 계산 로직 |
| `index.html` | 프런트엔드 (차트·확대/축소·10/20일 시나리오 밴드·유사 패턴·백테스트 카드·종목 검색). AdSense 코드 자리와 투자 유의사항 포함 |
| `requirements.txt` | 필요한 파이썬 패키지 (`Flask`, `requests`, `gunicorn`) |
| `Procfile` | Railway·Heroku 형식 실행 명령 |
| `render.yaml` | Render Blueprint(무료 웹 서비스) 자동 배포 설정 |
| `.gitignore` | `__pycache__/`, `*.db`, `.env` 등 제외 |

---

## 2. 로컬에서 실행해 보기

```bash
cd stock-chart-predictor
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 개발용 (개발 서버)
python app.py                      # http://localhost:5000

# 배포와 동일한 실행 (gunicorn)
gunicorn app:app --bind 0.0.0.0:5000 --workers 2 --threads 4
```

확인할 주소:

- `http://localhost:5000/` — 서비스 화면
- `http://localhost:5000/privacy` — 개인정보처리방침
- `http://localhost:5000/health` — 헬스체크 (`{"status":"ok","db":"ok"}`)
- `http://localhost:5000/api/analyze?symbol=005930.KS&range=6mo&horizon=20` — 삼성전자 분석 JSON (`horizon`: `10`·`20`, 기본 `10`)

### 환경변수 (선택)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `PORT` | `5000` | 서버 포트. Render/Railway는 자동으로 주입해 줍니다. |
| `DATA_DIR` | `app.py`가 있는 폴더 | SQLite 캐시 DB(`stock_cache.db`)를 저장할 폴더. |
| `CONTACT_EMAIL` | (비어 있음) | `/privacy` 개인정보처리방침의 문의처 이메일. **배포 시 설정을 권장합니다.** |

`stock_cache.db`는 시세 조회 결과를 최대 5분 동안 캐시하는 용도이며, 지워져도 서비스 동작에는 문제가 없습니다.

---

## 3. GitHub에 올리기

1. GitHub에서 새 저장소(Repository)를 만듭니다. (예: `stock-chart-predictor`, Public 권장 — 무료 호스팅·애드센스 심사에 유리)
2. 이 폴더(`web-apps/stock-chart-predictor`)에서 아래 명령을 실행합니다.

```bash
git init
git add .
git commit -m "주식 차트 분석기 웹 서비스 배포 패키지"
git branch -M main
git remote add origin https://github.com/<내-깃허브-아이디>/stock-chart-predictor.git
git push -u origin main
```

> `*.db`는 `.gitignore`에 있어 `stock_cache.db`는 저장소에 올라가지 않습니다.

---

## 4. Render에 배포하기 (무료)

### 방법 A — Blueprint 자동 배포 (`render.yaml` 사용)

1. [Render](https://render.com) 로그인 → **New +** → **Blueprint**
2. 위 GitHub 저장소를 선택하면 `render.yaml`을 읽고 서비스가 자동으로 생성됩니다.
3. 필요하면 환경변수 `CONTACT_EMAIL`에 문의용 이메일을 입력하고 **Apply**.
4. 배포가 끝나면 `https://<서비스-이름>.onrender.com` 주소가 발급됩니다.

### 방법 B — 수동 Web Service 생성

1. **New +** → **Web Service** → GitHub 저장소 연결
2. 아래처럼 입력합니다.

| 항목 | 값 |
| --- | --- |
| Runtime | Python 3 |
| Region | Singapore (한국에서 가장 가까움) |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4` |
| Instance Type | Free |
| Health Check Path | `/health` |

3. **Environment Variables**에서 `PYTHON_VERSION` = `3.12.7`, (선택) `CONTACT_EMAIL`을 추가합니다.
4. **Create Web Service** → 배포 완료 후 발급된 주소로 접속합니다.

> 참고: Render 무료 플랜은 15분 정도 요청이 없으면 서비스가 잠들고, 다시 접속할 때 첫 응답이 30초~1분 정도 걸릴 수 있습니다. 캐시 DB도 재시작 시 초기화됩니다(기능상 문제 없음).

---

## 5. Railway에 배포하기 (대안)

1. [Railway](https://railway.com) 로그인 → **New Project** → **Deploy from GitHub repo** → 저장소 선택
2. Railway가 `Procfile`과 `requirements.txt`를 자동으로 인식합니다.
   - Start Command가 자동 인식되지 않으면 `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4`를 직접 입력하세요.
3. **Settings → Networking → Generate Domain**으로 공개 주소를 만들고, Healthcheck Path는 `/health`로 지정합니다.
4. (선택) Variables에 `CONTACT_EMAIL`을 추가합니다.

---

## 6. Google AdSense 코드 넣는 위치

`index.html` 안에 **주석 처리된 코드 3곳**이 준비되어 있습니다. 모두 `ca-pub-XXXXXXXXXXXXXXXX` 부분을 본인의 애드센스 **퍼블리셔 ID**(예: `ca-pub-1234567890123456`)로 교체하면 됩니다.

| 번호 | 위치 | 찾기 쉬운 표시 |
| --- | --- | --- |
| 1️⃣ | `<head>` 안 — AdSense 사이트 스크립트 | `[Google AdSense 1/2]` 주석 |
| 2️⃣ | 본문 상단 — 헤더 바로 아래 광고 슬롯 | `id="adTop"` / `[Google AdSense 2/2]` 주석 |
| 3️⃣ | 본문 하단 — 푸터 위 광고 슬롯 | `id="adBottom"` / `[Google AdSense 2/2]` 주석 |

### 순서

1. 애드센스 승인 후(또는 사이트 소유 확인 단계에서) `index.html`의 `<head>` 주석을 풀고 `ca-pub-XXXXXXXXXXXXXXXX`를 내 퍼블리셔 ID로 바꿉니다.
   - `<!--` 와 `-->` 로 둘러싸인 주석을 지우면 스크립트가 활성화됩니다.
2. 애드센스에서 **광고 단위**를 만들면 `data-ad-slot="..."` 값(숫자)이 나옵니다.
   - 상단 슬롯: `data-ad-slot="1111111111"`을 실제 슬롯 ID로 교체하고 주석 해제
   - 하단 슬롯: `data-ad-slot="2222222222"`를 실제 슬롯 ID로 교체하고 주석 해제
   - 두 슬롯 모두 `data-ad-client="ca-pub-XXXXXXXXXXXXXXXX"`도 내 ID로 교체
3. 주석을 해제하면 회색 점선 자리 표시("광고 영역")는 자동으로 숨겨집니다. (CSS `:has(ins.adsbygoogle)` 규칙) 자리 표시용 `<span class="ad-placeholder">…</span>` 줄은 삭제해도 됩니다.
4. 구글 애드센스가 **소유 확인용 `<meta>` 태그**를 줄 경우 `<head>` 안 `<title>` 아래에 그대로 붙여 넣으세요.
5. 커밋 후 GitHub에 푸시하면 Render/Railway가 자동으로 다시 배포합니다.

> 광고 슬롯은 개인정보처리방침(`/privacy`)과 함께 연결되어 있으며, 방침 페이지에는 Google AdSense 쿠키·맞춤형 광고 안내가 포함되어 있습니다.

---

## 7. API 목록

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/` | 서비스 화면 (`index.html`) |
| GET | `/privacy` | 개인정보처리방침 (한국어) |
| GET | `/health` | 헬스체크 — `{"status":"ok","db":"ok"}` |
| GET | `/api/load` | 기본 관심종목 목록 + 삼성전자 초기 분석 |
| GET | `/api/analyze?symbol=005930.KS&range=6mo&horizon=10` | 종목 분석 (range: `1mo`, `3mo`, `6mo`, `1y` / horizon: `10`, `20`, 기본 `10`) |
| GET | `/api/search?q=삼성` | 종목 검색 (네이버 증권 + Yahoo Finance) |

---

## 8. 참고 사항

### 예측·통계 모델 설명 (모두 `app.py`의 순수 Python 계산, 외부 유료 API 없음)

- **차트 미래 영역 = 과거 유사 패턴 실제 경로 (기본)**: 상위 K=12개 유사 패턴의 종료 시점 대비 이후 1..`horizon`거래일 실제 경로(종가·고가·저가 비율)를 모아 현재 종가에 곱합니다. `analog.median_path`(일자별 종가 중앙값 P50), `analog.p25_path`·`analog.p75_path`(하위 25%·상위 75% 밴드), `analog.candles`(시가=전일 중앙값, 종가=당일 중앙값, 고가·저가=실제 패턴들의 일자별 고가·저가 중앙값)를 돌려주고, 차트는 이 캔들과 P25~P75 음영을 그립니다. `data.projection_source`는 `analog`입니다. 표본이 3개 미만인 초신규 종목만 아래 ±1σ 밴드로 폴백합니다(`projection_source: "drift_fallback"`, `analog.fallback: true`).
- **±1σ 통계 밴드 (변동성·추세 모델, 보조)**: 최근 60거래일 로그수익률의 평균(완화 드리프트)과 변동성(σ)으로 `horizon`거래일 뒤 기본 추세와 ±1σ 밴드(`projection.base/bull/bear`)를 계산합니다. 차트에서는 `±1σ 통계 밴드` 토글을 켰을 때만 겹쳐 보고, 백테스트 검증에 쓰입니다.
- **분석용 데이터 기간**: 차트 표시 기간(`range` 1mo/3mo/6mo/1y)과 무관하게, 유사 패턴·백테스트 계산에는 Yahoo Finance에서 **최대 3년치(약 750거래일)** 일봉을 조회합니다. 상장 기간이 짧은 종목은 확보 가능한 만큼만 사용합니다(`data.history`).
- **과거 유사 패턴 기반 통계 (`analog`)**: 최근 20거래일 종가 곡선을 정규화해, 현재와 겹치지 않고 이후 `horizon`거래일 결과까지 존재하는 과거 구간들과 피어슨 상관계수를 구해 상위 12개(K=12)를 고릅니다. 그 12개 구간의 이후 `horizon`거래일 실제 수익률로 **상승 확률·평균·중앙값·최고/최저 수익률**을 계산합니다(`samples`, `avg_similarity`, `up_probability`, `avg_return_pct`, `median_return_pct`, `best_return_pct`, `worst_return_pct`, `matches`). 탐색 풀은 최대 3년치 전체이며 `pool_start`, `pool_end`, `pool_months`, `pool_trading_days`, `candidates`로 실제 탐색 구간을 함께 돌려줍니다.
- **최근 백테스트 검증 (`backtest`)**: 최근 최대 **504거래일(약 2년)** 동안 매 거래일 시점의 최근 60거래일 데이터만으로 같은 모델을 돌려 `horizon`거래일 뒤 방향(상승/하락)과 ±1σ 밴드 적중 여부를 실제 종가와 비교합니다(`samples`, `direction_hit_rate`, `band_hit_rate`, `theoretical_band_rate`=68.0, `period_start`, `period_end`, `period_months`, `period_trading_days`, `outcome_end`). 결과는 보정 없이 그대로 표시합니다.
- 위 통계는 모두 `/api/analyze` 응답의 `data.analog`, `data.projection`, `data.backtest`에 포함되며 `horizon`(10/20)에 따라 달라집니다. 데이터가 짧으면 `samples: 0`과 `null` 값을 돌려줍니다. `analog.median_return_pct`는 차트 마지막 날 캔들 종가(`analog.candles[-1].c` = `analog.median_path[-1]`)와 같은 값에서 계산해 일치합니다. 캐시 키는 `analyze_v5`입니다.

### 일반

- Yahoo Finance API는 공식 유료 API가 아닌 공개 엔드포인트라서, 간헐적으로 응답이 지연되거나 일시 차단될 수 있습니다. 이때는 잠시 후 다시 시도하면 됩니다.
- 기술적 지표·시나리오·유사 패턴·백테스트 계산은 모두 `app.py` 안에서 처리하며 외부 유료 API나 키를 사용하지 않습니다.
- 무료 호스팅 인스턴스는 파일 시스템이 임시(ephemeral)이므로 재배포·재시작 시 `stock_cache.db`가 새로 만들어집니다.
