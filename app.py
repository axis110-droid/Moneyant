import math
import os
import json
import sqlite3
import time
from datetime import datetime, timezone
from flask import Flask, jsonify, request, send_from_directory
import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__)

# ---------------------------------------------------------------------------
# 경로 설정
# - 캐시 DB(stock_cache.db)는 DATA_DIR 환경변수가 있으면 그 경로에,
#   없으면 app.py가 있는 폴더에 저장합니다. (cwd에 의존하지 않음)
# - 개인정보·API 키는 코드에 포함되어 있지 않습니다.
# ---------------------------------------------------------------------------
DATA_DIR = os.environ.get("DATA_DIR") or BASE_DIR
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except OSError:
    # 읽기 전용 환경이면 캐시 저장이 조용히 비활성화됩니다 (get_cache/set_cache의 예외 처리).
    pass
DB_PATH = os.path.join(DATA_DIR, "stock_cache.db")
# 개인정보처리방침 문의처: 배포 시 CONTACT_EMAIL 환경변수로 지정 (비어 있으면 안내 문구 표시)
CONTACT_EMAIL = os.environ.get("CONTACT_EMAIL", "").strip()
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; StockAnalyzer/1.0)"}

DEFAULT_WATCHLIST = [
    {"symbol": "005930.KS", "name": "삼성전자", "market": "KRX"},
    {"symbol": "000660.KS", "name": "SK하이닉스", "market": "KRX"},
    {"symbol": "005380.KS", "name": "현대차", "market": "KRX"},
    {"symbol": "NVDA", "name": "엔비디아", "market": "US"},
    {"symbol": "TSLA", "name": "테슬라", "market": "US"},
    {"symbol": "AAPL", "name": "애플", "market": "US"},
    {"symbol": "^KS11", "name": "코스피", "market": "IDX"},
    {"symbol": "^IXIC", "name": "나스닥", "market": "IDX"},
]

# 차트에 보여 주는 기간(range)과 별개로, 지표·유사 패턴 탐색·백테스트 계산에는
# 항상 최대 3년치(약 750거래일) 일봉을 Yahoo Finance에서 조회합니다.
# (상장 기간이 짧은 종목은 Yahoo가 돌려주는 만큼만 사용하고, 데이터가 짧으면 함수들이 알아서 방어합니다.)
ANALYSIS_FETCH_RANGE = "3y"
# 백테스트 검증 샘플 상한: 약 2년(504거래일). 3년치(~750봉)면 60거래일 워밍업 + horizon 결과 구간을 빼고도 꽉 찹니다.
BACKTEST_MAX_SAMPLES = 504
DISPLAY_BARS = {
    "1mo": 22,
    "3mo": 65,
    "6mo": 126,
    "1y": 252,
}

# 예측 기간(거래일) 선택 옵션: 10일 / 20일.
# 허용값이 아니면 가장 가까운 허용값으로, 숫자가 아니면 기본값(10일)으로 처리합니다.
ALLOWED_HORIZONS = (10, 20)
DEFAULT_HORIZON = 10


def normalize_horizon(raw):
    try:
        h = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return DEFAULT_HORIZON
    if h in ALLOWED_HORIZONS:
        return h
    # 가장 가까운 허용값 (거리가 같으면 작은 값 우선)
    return min(ALLOWED_HORIZONS, key=lambda a: (abs(a - h), a))


def init_db():
    with sqlite3.connect(DB_PATH, timeout=5) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cache (
                key TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                ts REAL NOT NULL
            )
            """
        )


def get_cache(key, ttl=300):
    try:
        init_db()
        with sqlite3.connect(DB_PATH, timeout=5) as conn:
            row = conn.execute("SELECT payload, ts FROM cache WHERE key = ?", (key,)).fetchone()
            if row and (time.time() - row[1]) < ttl:
                return json.loads(row[0])
    except Exception:
        pass
    return None


def set_cache(key, data):
    try:
        init_db()
        with sqlite3.connect(DB_PATH, timeout=5) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO cache (key, payload, ts) VALUES (?, ?, ?)",
                (key, json.dumps(data, ensure_ascii=False), time.time()),
            )
    except Exception:
        pass


def sma(values, period):
    out = [None] * len(values)
    for i in range(period - 1, len(values)):
        window = [v for v in values[i - period + 1 : i + 1] if v is not None]
        if len(window) == period:
            out[i] = sum(window) / period
    return out


def ema(values, period):
    out = [None] * len(values)
    k = 2.0 / (period + 1)
    start = None
    for i, v in enumerate(values):
        if v is not None:
            start = i
            break
    if start is None or start + period > len(values):
        return out
    seed = sum(values[start : start + period]) / period
    out[start + period - 1] = seed
    prev = seed
    for i in range(start + period, len(values)):
        v = values[i]
        if v is None:
            out[i] = prev
            continue
        prev = v * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(values, period=14):
    out = [None] * len(values)
    if len(values) <= period:
        return out
    gains = []
    losses = []
    for i in range(1, period + 1):
        diff = values[i] - values[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))
    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period
    out[period] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
    for i in range(period + 1, len(values)):
        diff = values[i] - values[i - 1]
        gain = max(diff, 0.0)
        loss = max(-diff, 0.0)
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        out[i] = 100.0 if avg_loss == 0 else 100.0 - (100.0 / (1.0 + avg_gain / avg_loss))
    return out


def bollinger(values, period=20, num_std=2.0):
    upper = [None] * len(values)
    lower = [None] * len(values)
    mid = sma(values, period)
    for i in range(period - 1, len(values)):
        m = mid[i]
        if m is None:
            continue
        window = values[i - period + 1 : i + 1]
        var = sum((x - m) ** 2 for x in window) / period
        std = math.sqrt(var)
        upper[i] = m + num_std * std
        lower[i] = m - num_std * std
    return upper, mid, lower


def macd(values, fast=12, slow=26, signal=9):
    e_fast = ema(values, fast)
    e_slow = ema(values, slow)
    line = [
        (f - s) if (f is not None and s is not None) else None
        for f, s in zip(e_fast, e_slow)
    ]
    valid_idx = [i for i, v in enumerate(line) if v is not None]
    sig = [None] * len(values)
    hist = [None] * len(values)
    if len(valid_idx) >= signal:
        compact = [line[i] for i in valid_idx]
        sig_compact = ema(compact, signal)
        for idx, s_val in zip(valid_idx, sig_compact):
            sig[idx] = s_val
            if s_val is not None and line[idx] is not None:
                hist[idx] = line[idx] - s_val
    return line, sig, hist


def _drift_and_vol(sample):
    """가격 리스트로 (완화된 일간 드리프트, 일간 변동성)을 계산. 데이터가 부족하면 (None, None)."""
    if len(sample) < 10:
        return None, None
    log_rets = []
    for i in range(1, len(sample)):
        if sample[i - 1] > 0 and sample[i] > 0:
            log_rets.append(math.log(sample[i] / sample[i - 1]))
    if len(log_rets) < 5:
        return None, None
    mean_ret = sum(log_rets) / len(log_rets)
    var = sum((r - mean_ret) ** 2 for r in log_rets) / max(len(log_rets) - 1, 1)
    vol = math.sqrt(var)
    # Damp drift slightly so projections don't look wildly exaggerated
    damped_drift = max(min(mean_ret * 0.5, 0.008), -0.008)
    return damped_drift, vol


def compute_projection(closes, horizon=10):
    """최근 60거래일 드리프트·변동성으로 ±1σ 통계 밴드(base/bull/bear)를 계산합니다.

    차트의 미래 캔들은 `compute_analog_patterns`가 만드는 과거 유사 패턴의
    실제 이후 경로(중앙값·P25~P75)를 쓰고, 이 ±1σ 밴드는 백테스트 검증과
    비교용 보조 토글에만 사용합니다. (가짜 사인파 캔들은 제거했습니다.)
    """
    # Use last 60 trading days log returns for drift & volatility cone
    sample = closes[-60:] if len(closes) >= 60 else closes
    damped_drift, vol = _drift_and_vol(sample)
    if damped_drift is None:
        return None

    last_price = closes[-1]
    base = []
    bull = []
    bear = []
    for t in range(1, horizon + 1):
        center = last_price * math.exp(damped_drift * t)
        spread = vol * math.sqrt(t)
        base.append(round(center, 2))
        bull.append(round(last_price * math.exp(damped_drift * t + 1.0 * spread), 2))
        bear.append(round(last_price * math.exp(damped_drift * t - 1.0 * spread), 2))

    return {
        "horizon": horizon,
        "daily_vol_pct": round(vol * 100, 2),
        "base": base,
        "bull": bull,
        "bear": bear,
        "end_base_pct": round((base[-1] / last_price - 1) * 100, 2),
        "end_bull_pct": round((bull[-1] / last_price - 1) * 100, 2),
        "end_bear_pct": round((bear[-1] / last_price - 1) * 100, 2),
    }


def _percentile(sorted_vals, p):
    """정렬된 값 리스트의 p(0~1) 분위수. 표본이 없으면 None. 선형 보간(numpy 기본) 방식."""
    n = len(sorted_vals)
    if n == 0:
        return None
    if n == 1:
        return sorted_vals[0]
    k = (n - 1) * p
    f = int(math.floor(k))
    c = int(math.ceil(k))
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def _drift_fallback_path(projection, last_price):
    """표본이 부족한 종목용 대체 경로: ±1σ 통계 밴드(base/bull/bear)로 캔들을 구성합니다."""
    if not projection:
        return None, None, None, None
    base, bull, bear = projection["base"], projection["bull"], projection["bear"]
    candles = []
    prev = last_price
    for t in range(len(base)):
        o = round(prev, 2)
        c = base[t]
        h = max(bull[t], o, c)
        l = min(bear[t], o, c)
        candles.append({"o": o, "h": round(h, 2), "l": round(l, 2), "c": c})
        prev = c
    return list(base), list(bear), list(bull), candles


def round_list(lst, digits=2):
    return [round(v, digits) if v is not None else None for v in lst]


def _months_between(start, end):
    """'YYYY-MM-DD' 두 날짜 사이의 개월 수(정수, 반올림). 날짜가 없거나 잘못되면 None."""
    try:
        d1 = datetime.strptime(start, "%Y-%m-%d")
        d2 = datetime.strptime(end, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    days = (d2 - d1).days
    if days < 0:
        return None
    return int(round(days / 30.4375))


def _pearson_corr(a, b):
    """두 수열의 피어슨 상관계수. 분산이 0이거나 길이가 다르면 None."""
    n = len(a)
    if n < 3 or len(b) != n:
        return None
    ma = sum(a) / n
    mb = sum(b) / n
    num = 0.0
    da = 0.0
    db = 0.0
    for x, y in zip(a, b):
        dx = x - ma
        dy = y - mb
        num += dx * dy
        da += dx * dx
        db += dy * dy
    den = math.sqrt(da * db)
    if den <= 1e-12:
        return None
    return num / den


def compute_analog_patterns(closes, horizon=10, window=20, top_k=12, dates=None, highs=None, lows=None):
    """과거 유사 구간 패턴 매칭 + 상위 K개 유사 패턴의 '실제 이후 경로' 집계.

    최근 `window`거래일 종가 곡선을 시작가 대비로 정규화해 두고, 현재 구간과
    겹치지 않는 과거 구간들(그리고 그 뒤 `horizon`거래일 결과가 이미 있는 구간)과
    피어슨 상관계수를 계산해 상위 `top_k`개의 실제 결과를 통계로 요약합니다.
    탐색 풀은 조회된 전체 시계열(최대 약 3년치)이며, 실제 탐색 구간·후보 수를 함께 돌려줍니다.

    상위 유사 구간 K개의 종료 시점(현재 위치) 대비 이후 1..horizon거래일 실제 경로를
    일자별로 모아(종가·고가·저가 비율), 현재 종가(last_price)에 곱해 차트용 경로를 만듭니다:
      - median_path: 일자별 종가 중앙값(P50) 가격 경로
      - p25_path / p75_path: 일자별 종가 하위 25% / 상위 75% 가격 밴드
      - candles: 시가=전일 중앙값, 종가=당일 중앙값, 고가·저가=실제 패턴들의 일자별
        고가·저가 중앙값(최소한 봉 몸통은 감싸도록 보정)으로 만든 궤적 캔들
    표본이 3개 미만인 초신규 상장 종목은 경로를 만들지 않고(path_available=False)
    호출부에서 드리프트 밴드 폴백으로 처리합니다.
    """
    n = len(closes)
    empty = {
        "horizon": horizon,
        "window": window,
        "top_k": top_k,
        "samples": 0,
        "avg_similarity": None,
        "up_probability": None,
        "avg_return_pct": None,
        "median_return_pct": None,
        "best_return_pct": None,
        "worst_return_pct": None,
        "matches": [],
        "pool_start": None,
        "pool_end": None,
        "pool_months": None,
        "pool_trading_days": n if dates else None,
        "candidates": 0,
        "path_available": False,
        "median_path": None,
        "p25_path": None,
        "p75_path": None,
        "candles": None,
        "median_end_price": None,
    }
    if n < window + 5 or window < 3 or horizon < 1:
        return empty

    cur = closes[n - window:]
    if cur[0] <= 0:
        return empty
    cur_norm = [v / cur[0] for v in cur]

    # 후보 구간 시작 s: [s, s+window-1] 이 현재 구간 [n-window, n-1]과 겹치지 않고,
    # 결과 지수 s+window-1+horizon 이 데이터 안에 있어야 함.
    max_s = min(n - window - horizon, n - 2 * window)
    if max_s < 0:
        return empty

    scored = []
    for s in range(max_s + 1):
        first = closes[s]
        if first <= 0:
            continue
        hist_norm = [v / first for v in closes[s:s + window]]
        corr = _pearson_corr(cur_norm, hist_norm)
        if corr is None:
            continue
        end_idx = s + window - 1
        exit_idx = end_idx + horizon
        if exit_idx >= n or closes[end_idx] <= 0:
            continue
        ret_pct = (closes[exit_idx] / closes[end_idx] - 1.0) * 100.0
        scored.append((corr, end_idx, ret_pct))

    if not scored:
        return empty

    scored.sort(key=lambda x: (-x[0], x[1]))
    top = scored[:top_k]
    k = len(top)
    rets = [t[2] for t in top]
    rets_sorted = sorted(rets)
    mid = k // 2
    median = rets_sorted[mid] if k % 2 == 1 else (rets_sorted[mid - 1] + rets_sorted[mid]) / 2.0
    up_count = sum(1 for r in rets if r > 0)

    matches = []
    for corr, end_idx, ret_pct in top[:5]:
        matches.append({
            "end_date": dates[end_idx] if dates and end_idx < len(dates) else None,
            "similarity": round(corr, 3),
            "return_pct": round(ret_pct, 2),
        })

    # 유사 구간 후보가 차지하는 구간: 첫 후보 시작 ~ 마지막 후보의 윈도우 끝
    pool_start = dates[0] if dates else None
    pool_end = dates[max_s + window - 1] if dates and max_s + window - 1 < len(dates) else None

    result = {
        "horizon": horizon,
        "window": window,
        "top_k": top_k,
        "samples": k,
        "avg_similarity": round(sum(t[0] for t in top) / k, 3),
        "up_probability": round(up_count / k * 100.0, 1),
        "avg_return_pct": round(sum(rets) / k, 2),
        "median_return_pct": round(median, 2),
        "best_return_pct": round(max(rets), 2),
        "worst_return_pct": round(min(rets), 2),
        "matches": matches,
        "pool_start": pool_start,
        "pool_end": pool_end,
        "pool_months": _months_between(pool_start, pool_end),
        "pool_trading_days": n,
        "candidates": len(scored),
        "path_available": False,
        "median_path": None,
        "p25_path": None,
        "p75_path": None,
        "candles": None,
        "median_end_price": None,
    }

    # 표본이 3개 미만이면 경로를 만들지 않음(호출부에서 드리프트 밴드 폴백)
    if k < 3:
        return result

    last_price = closes[-1]
    use_hl = bool(highs and lows and len(highs) == n and len(lows) == n)

    rel_c = [[] for _ in range(horizon)]
    rel_h = [[] for _ in range(horizon)]
    rel_l = [[] for _ in range(horizon)]
    for _, end_idx, _ in top:
        base_close = closes[end_idx]
        for t in range(1, horizon + 1):
            j = end_idx + t
            c_ratio = closes[j] / base_close
            rel_c[t - 1].append(c_ratio)
            if use_hl and highs[j] is not None and lows[j] is not None:
                rel_h[t - 1].append(highs[j] / base_close)
                rel_l[t - 1].append(lows[j] / base_close)
            else:
                rel_h[t - 1].append(c_ratio)
                rel_l[t - 1].append(c_ratio)

    median_path, p25_path, p75_path, candles = [], [], [], []
    prev_close = last_price
    for t in range(horizon):
        s_close = sorted(rel_c[t])
        med = _percentile(s_close, 0.50)
        p25 = _percentile(s_close, 0.25)
        p75 = _percentile(s_close, 0.75)
        c_px = round(last_price * med, 2)
        median_path.append(c_px)
        p25_path.append(round(last_price * p25, 2))
        p75_path.append(round(last_price * p75, 2))

        o_px = round(prev_close, 2)
        hi_px = round(last_price * _percentile(sorted(rel_h[t]), 0.50), 2)
        lo_px = round(last_price * _percentile(sorted(rel_l[t]), 0.50), 2)
        # 고가·저가는 최소한 봉 몸통(시가·종가)을 감싸도록 보정
        hi_px = max(hi_px, o_px, c_px)
        lo_px = min(lo_px, o_px, c_px)
        candles.append({"o": o_px, "h": hi_px, "l": lo_px, "c": c_px})
        prev_close = c_px

    result["path_available"] = True
    result["median_path"] = median_path
    result["p25_path"] = p25_path
    result["p75_path"] = p75_path
    result["candles"] = candles
    result["median_end_price"] = median_path[-1]
    # 카드의 중앙값 수익률을 차트 마지막 날 캔들 종가(median_path[-1])와 같은 값에서 계산해 일치시킴
    result["median_return_pct"] = round((median_path[-1] / last_price - 1.0) * 100.0, 2)
    return result


def compute_backtest(closes, horizon=10, max_samples=BACKTEST_MAX_SAMPLES, dates=None):
    """최근 구간에 대해 현재 모델(드리프트 밴드)을 실제로 돌려 적중률을 검증.

    각 거래일 t마다 그 시점까지의 최근 60거래일만으로 `horizon`거래일 뒤의
    방향과 ±1σ 밴드를 예측하고, 실제 종가와 비교합니다.
    기본 상한 `max_samples`=504(약 2년)이며, 데이터가 짧으면 있는 만큼만 검증합니다.
    """
    n = len(closes)
    empty = {
        "horizon": horizon,
        "samples": 0,
        "direction_hit_rate": None,
        "band_hit_rate": None,
        "theoretical_band_rate": 68.0,
        "period_start": None,
        "period_end": None,
        "period_months": None,
        "period_trading_days": 0,
        "outcome_end": None,
    }
    last_t = n - 1 - horizon
    # 최소 10개 가격(로그수익률 9개)이 있어야 모델을 돌릴 수 있음
    if last_t < 10:
        return empty
    first_t = max(10, last_t - (max_samples - 1))

    dir_hits = 0
    band_hits = 0
    samples = 0
    for t in range(first_t, last_t + 1):
        sample = closes[max(0, t - 59):t + 1]
        drift, vol = _drift_and_vol(sample)
        if drift is None or vol is None:
            continue
        last_price = closes[t]
        actual = closes[t + horizon]
        if last_price <= 0:
            continue
        pred_ret = drift * horizon
        spread = vol * math.sqrt(horizon)
        low = last_price * math.exp(pred_ret - spread)
        high = last_price * math.exp(pred_ret + spread)
        if pred_ret > 0:
            dir_hits += 1 if actual > last_price else 0
        elif pred_ret < 0:
            dir_hits += 1 if actual < last_price else 0
        else:
            dir_hits += 1 if actual == last_price else 0
        if low <= actual <= high:
            band_hits += 1
        samples += 1

    if samples == 0:
        return empty

    period_start = dates[first_t] if dates and first_t < len(dates) else None
    period_end = dates[last_t] if dates and last_t < len(dates) else None
    return {
        "horizon": horizon,
        "samples": samples,
        "direction_hit_rate": round(dir_hits / samples * 100.0, 1),
        "band_hit_rate": round(band_hits / samples * 100.0, 1),
        "theoretical_band_rate": 68.0,
        "period_start": period_start,
        "period_end": period_end,
        "period_months": _months_between(period_start, period_end),
        "period_trading_days": last_t - first_t + 1,
        "outcome_end": dates[last_t + horizon] if dates and last_t + horizon < len(dates) else None,
    }


def fetch_and_analyze(symbol, range_key="6mo", horizon=DEFAULT_HORIZON):
    symbol = symbol.strip().upper()
    if range_key not in DISPLAY_BARS:
        range_key = "6mo"
    horizon = normalize_horizon(horizon)
    # horizon·유사 패턴 실제 경로(v5)를 캐시 키에 반영해 구버전 캐시와 섞이지 않게 함
    cache_key = f"analyze_v5:{symbol}:{range_key}:h{horizon}"
    cached = get_cache(cache_key, ttl=300)
    if cached:
        return cached

    # 표시 기간과 무관하게 유사 패턴·백테스트용으로 최대 3년치 일봉을 조회
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range={ANALYSIS_FETCH_RANGE}&interval=1d"
    r = requests.get(url, headers=HEADERS, timeout=8)
    if r.status_code != 200:
        raise ValueError(f"종목 데이터를 불러오지 못했어요 ({symbol})")
    payload = r.json()
    results = payload.get("chart", {}).get("result")
    if not results:
        raise ValueError(f"검색 결과가 없는 종목 코드예요 ({symbol})")
    res = results[0]
    meta = res.get("meta", {})
    timestamps = res.get("timestamp") or []
    quote = (res.get("indicators", {}).get("quote") or [{}])[0]
    raw_closes = quote.get("close") or []
    raw_opens = quote.get("open") or []
    raw_highs = quote.get("high") or []
    raw_lows = quote.get("low") or []
    raw_vols = quote.get("volume") or []

    dates, opens, highs, lows, closes, vols = [], [], [], [], [], []
    for i, ts in enumerate(timestamps):
        c = raw_closes[i] if i < len(raw_closes) else None
        if c is None:
            continue
        o = raw_opens[i] if i < len(raw_opens) and raw_opens[i] is not None else c
        h = raw_highs[i] if i < len(raw_highs) and raw_highs[i] is not None else c
        l = raw_lows[i] if i < len(raw_lows) and raw_lows[i] is not None else c
        v = raw_vols[i] if i < len(raw_vols) and raw_vols[i] is not None else 0
        dt = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        dates.append(dt)
        opens.append(round(float(o), 2))
        highs.append(round(float(h), 2))
        lows.append(round(float(l), 2))
        closes.append(round(float(c), 2))
        vols.append(int(v))

    if len(closes) < 5:
        raise ValueError("분석할 가격 데이터가 부족해요")

    ma5 = sma(closes, 5)
    ma20 = sma(closes, 20)
    ma60 = sma(closes, 60)
    bb_up, bb_mid, bb_low = bollinger(closes, 20, 2.0)
    rsi14 = rsi(closes, 14)
    macd_line, macd_sig, macd_hist = macd(closes, 12, 26, 9)
    projection = compute_projection(closes, horizon=horizon)
    analog = compute_analog_patterns(closes, horizon=horizon, dates=dates, highs=highs, lows=lows)
    backtest = compute_backtest(closes, horizon=horizon, dates=dates)

    # 차트 미래 영역: 기본은 과거 유사 패턴 실제 경로(analog),
    # 표본이 3개 미만인 초신규 종목만 드리프트 ±1σ 밴드로 폴백
    projection_source = "analog" if analog.get("path_available") else "drift_fallback"
    if projection_source == "drift_fallback":
        if projection:
            fb_med, fb_p25, fb_p75, fb_candles = _drift_fallback_path(projection, closes[-1])
            analog["median_path"] = fb_med
            analog["p25_path"] = fb_p25
            analog["p75_path"] = fb_p75
            analog["candles"] = fb_candles
            analog["median_end_price"] = fb_med[-1] if fb_med else None
        analog["fallback"] = True
    else:
        analog["fallback"] = False

    last_c = closes[-1]
    prev_c = closes[-2] if len(closes) >= 2 else last_c
    chg = last_c - prev_c
    chg_pct = (chg / prev_c * 100) if prev_c else 0.0

    last_ma5 = ma5[-1]
    last_ma20 = ma20[-1]
    last_ma60 = ma60[-1]
    last_rsi = rsi14[-1]
    last_macd = macd_line[-1]
    last_sig = macd_sig[-1]
    last_bb_up = bb_up[-1]
    last_bb_low = bb_low[-1]

    # Build technical signals
    signals = []
    score = 0

    if last_ma5 and last_ma20 and last_ma60:
        if last_ma5 > last_ma20 > last_ma60:
            signals.append({"label": "이동평균선", "state": "정배열 (상승 추세)", "tone": "up"})
            score += 2
        elif last_ma5 < last_ma20 < last_ma60:
            signals.append({"label": "이동평균선", "state": "역배열 (하락 추세)", "tone": "down"})
            score -= 2
        elif last_c > last_ma20:
            signals.append({"label": "이동평균선", "state": "20일선 위 유지", "tone": "up"})
            score += 1
        else:
            signals.append({"label": "이동평균선", "state": "20일선 아래 혼조", "tone": "down"})
            score -= 1
    elif last_ma20:
        if last_c > last_ma20:
            signals.append({"label": "이동평균선", "state": "20일선 상회", "tone": "up"})
            score += 1
        else:
            signals.append({"label": "이동평균선", "state": "20일선 하회", "tone": "down"})
            score -= 1

    if last_rsi is not None:
        if last_rsi >= 70:
            signals.append({"label": "RSI (14)", "state": f"{last_rsi:.1f} · 과매수 구간", "tone": "warn"})
            score -= 1
        elif last_rsi <= 30:
            signals.append({"label": "RSI (14)", "state": f"{last_rsi:.1f} · 과매도 구간", "tone": "up"})
            score += 1
        elif last_rsi >= 55:
            signals.append({"label": "RSI (14)", "state": f"{last_rsi:.1f} · 매수 우위", "tone": "up"})
            score += 1
        elif last_rsi <= 45:
            signals.append({"label": "RSI (14)", "state": f"{last_rsi:.1f} · 매도 우위", "tone": "down"})
            score -= 1
        else:
            signals.append({"label": "RSI (14)", "state": f"{last_rsi:.1f} · 중립 구간", "tone": "flat"})

    if last_macd is not None and last_sig is not None:
        if last_macd > last_sig:
            signals.append({"label": "MACD", "state": "시그널 상향 (강세)", "tone": "up"})
            score += 1
        else:
            signals.append({"label": "MACD", "state": "시그널 하향 (약세)", "tone": "down"})
            score -= 1

    if last_bb_up is not None and last_bb_low is not None and (last_bb_up - last_bb_low) > 0:
        pos = (last_c - last_bb_low) / (last_bb_up - last_bb_low)
        if pos >= 0.9:
            signals.append({"label": "볼린저 밴드", "state": "상단 근접 (단기 과열 주의)", "tone": "warn"})
        elif pos <= 0.1:
            signals.append({"label": "볼린저 밴드", "state": "하단 근접 (반등 주시)", "tone": "up"})
        else:
            signals.append({"label": "볼린저 밴드", "state": f"밴드 내 {int(pos * 100)}% 위치", "tone": "flat"})

    # Volume comparison
    recent_vol = sum(vols[-5:]) / max(len(vols[-5:]), 1)
    prev_vol = sum(vols[-25:-5]) / max(len(vols[-25:-5]), 1) if len(vols) >= 10 else recent_vol
    vol_ratio = (recent_vol / prev_vol) if prev_vol > 0 else 1.0

    # Support / Resistance (last 20 trading days)
    win20_high = max(highs[-20:])
    win20_low = min(lows[-20:])
    win60_high = max(highs[-60:]) if len(highs) >= 60 else max(highs)
    win60_low = min(lows[-60:]) if len(lows) >= 60 else min(lows)

    if score >= 2:
        verdict = "강세 흐름"
        verdict_tone = "up"
        verdict_desc = "주요 기술적 지표가 상승 우위를 가리키고 있어요. 다만 단기 과열 여부를 함께 보세요."
    elif score <= -2:
        verdict = "약세 흐름"
        verdict_tone = "down"
        verdict_desc = "하락 압력이 우세한 구간이에요. 지지선 안착과 거래량 변화를 확인하는 편이 안전해요."
    else:
        verdict = "중립 · 혼조"
        verdict_tone = "flat"
        verdict_desc = "매수·매도 힘이 맞서는 구간이에요. 20일선과 지지·저항 돌파 방향을 지켜보세요."

    # Display slice
    n = DISPLAY_BARS[range_key]
    data = {
        "symbol": symbol,
        "name": meta.get("shortName") or meta.get("longName") or symbol,
        "currency": meta.get("currency") or "USD",
        "price": round(last_c, 2),
        "prev_close": round(prev_c, 2),
        "change": round(chg, 2),
        "change_pct": round(chg_pct, 2),
        "last_date": dates[-1],
        "range": range_key,
        "verdict": verdict,
        "verdict_tone": verdict_tone,
        "verdict_desc": verdict_desc,
        "score": score,
        "signals": signals,
        "support_20": round(win20_low, 2),
        "resistance_20": round(win20_high, 2),
        "support_60": round(win60_low, 2),
        "resistance_60": round(win60_high, 2),
        "vol_ratio": round(vol_ratio, 2),
        "latest_rsi": round(last_rsi, 1) if last_rsi is not None else None,
        "history": {
            "start": dates[0],
            "end": dates[-1],
            "trading_days": len(dates),
            "months": _months_between(dates[0], dates[-1]),
        },
        "projection": projection,
        "projection_source": projection_source,
        "analog": analog,
        "backtest": backtest,
        "series": {
            "dates": dates[-n:],
            "opens": opens[-n:],
            "highs": highs[-n:],
            "lows": lows[-n:],
            "closes": closes[-n:],
            "vols": vols[-n:],
            "ma5": round_list(ma5[-n:]),
            "ma20": round_list(ma20[-n:]),
            "ma60": round_list(ma60[-n:]),
            "bb_up": round_list(bb_up[-n:]),
            "bb_low": round_list(bb_low[-n:]),
            "rsi": round_list(rsi14[-n:], 1),
            "macd_hist": round_list(macd_hist[-n:], 3),
        },
    }
    set_cache(cache_key, data)
    return data


@app.get("/api/load")
def load():
    # Return stable initial structure + cached/fetched default symbol
    default_sym = "005930.KS"
    try:
        initial_analysis = fetch_and_analyze(default_sym, "6mo", horizon=DEFAULT_HORIZON)
        err = None
    except Exception as e:
        initial_analysis = None
        err = str(e)
    return jsonify(
        watchlist=DEFAULT_WATCHLIST,
        initial=initial_analysis,
        error=err,
    )


@app.get("/api/analyze")
def analyze():
    sym = (request.args.get("symbol") or "005930.KS").strip()
    range_key = (request.args.get("range") or "6mo").strip()
    horizon = normalize_horizon(request.args.get("horizon"))
    try:
        data = fetch_and_analyze(sym, range_key, horizon=horizon)
        return jsonify(ok=True, data=data)
    except Exception as e:
        return jsonify(ok=False, error=str(e)), 400


@app.get("/api/search")
def search():
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify(ok=True, items=[])

    items = []
    seen = set()

    # 1. Naver Stock autocomplete (handles Korean queries like "삼성", "현대", "엔비디아")
    try:
        naver_url = f"https://ac.stock.naver.com/ac?q={requests.utils.quote(q)}&target=stock"
        nr = requests.get(naver_url, headers=HEADERS, timeout=5)
        if nr.status_code == 200:
            for item in nr.json().get("items") or []:
                code = (item.get("code") or "").strip()
                name = (item.get("name") or code).strip()
                nation = (item.get("nationCode") or "").upper()
                type_code = (item.get("typeCode") or "").upper()
                type_name = item.get("typeName") or type_code
                if not code:
                    continue
                if nation == "KOR":
                    sym = f"{code}.KQ" if "KOSDAQ" in type_code else f"{code}.KS"
                    market = "KRX"
                elif nation == "USA":
                    sym = code.replace(".", "-")
                    market = "US"
                elif nation == "JPN":
                    sym = f"{code}.T"
                    market = "JP"
                else:
                    sym = (item.get("reutersCode") or code).strip()
                    market = nation or ""
                if sym in seen:
                    continue
                seen.add(sym)
                items.append({
                    "symbol": sym,
                    "name": name,
                    "exch": type_name,
                    "market": market,
                    "type": item.get("category") or "stock",
                })
    except Exception:
        pass

    # 2. Yahoo Finance search fallback / supplement (for indices, ETFs, global tickers)
    if len(items) < 10:
        try:
            url = f"https://query1.finance.yahoo.com/v1/finance/search?q={requests.utils.quote(q)}&quotesCount=8&newsCount=0"
            r = requests.get(url, headers=HEADERS, timeout=5)
            if r.status_code == 200:
                for item in r.json().get("quotes") or []:
                    sym = (item.get("symbol") or "").strip()
                    if not sym or sym in seen:
                        continue
                    seen.add(sym)
                    market = "KRX" if (sym.endswith(".KS") or sym.endswith(".KQ")) else "US"
                    items.append({
                        "symbol": sym,
                        "name": item.get("shortname") or item.get("longname") or sym,
                        "exch": item.get("exchDisp") or item.get("exchange") or "",
                        "market": market,
                        "type": item.get("quoteType") or "",
                    })
        except Exception:
            pass

    return jsonify(ok=True, items=items[:15])


# ---------------------------------------------------------------------------
# 웹 페이지 라우트 (index.html 서빙 · 개인정보처리방침 · 헬스체크)
# ---------------------------------------------------------------------------
PRIVACY_HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<title>개인정보처리방침 · 주식 차트 분석기</title>
<meta name="description" content="주식 차트 분석기 개인정보처리방침">
<style>
:root {
  --ground: #F6F7F9; --card: #FFFFFF; --text: #111214; --quiet: #5B6169; --faint: #8A9099;
  --line: rgba(17, 18, 20, 0.10); --link: #1D4ED8;
}
@media (prefers-color-scheme: dark) {
  :root {
    --ground: #101114; --card: #1B1D22; --text: #F4F5F7; --quiet: #B0B5BF; --faint: #8A9099;
    --line: rgba(255, 255, 255, 0.12); --link: #93C5FD;
  }
}
* { box-sizing: border-box; }
html, body {
  margin: 0; padding: 0; background: var(--ground); color: var(--text);
  font-family: Pretendard, -apple-system, BlinkMacSystemFont, system-ui, sans-serif;
  word-break: keep-all; overflow-wrap: break-word; -webkit-text-size-adjust: 100%;
}
body { padding: 16px 16px calc(40px + env(safe-area-inset-bottom)); }
.wrap { max-width: 760px; margin: 0 auto; }
.topbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px; }
.brand { font-size: 18px; font-weight: 700; letter-spacing: -0.02em; }
.back {
  display: inline-flex; align-items: center; min-height: 40px; padding: 0 14px;
  border-radius: 999px; background: var(--card); color: var(--text);
  font-size: 13px; font-weight: 600; text-decoration: none;
}
.card { background: var(--card); border-radius: 20px; padding: 22px 20px; }
h1 { margin: 0 0 6px; font-size: 22px; letter-spacing: -0.02em; }
.updated { margin: 0 0 18px; font-size: 13px; color: var(--quiet); }
h2 { margin: 24px 0 8px; font-size: 15px; letter-spacing: -0.01em; }
p, li { font-size: 14px; line-height: 1.65; color: var(--quiet); }
p { margin: 6px 0; }
ul { margin: 6px 0; padding-left: 20px; }
li { margin: 4px 0; }
a { color: var(--link); }
.note {
  margin-top: 20px; padding: 12px 14px; border-radius: 14px;
  border: 1px solid var(--line); font-size: 13px; line-height: 1.6; color: var(--quiet);
}
.footer { margin-top: 16px; text-align: center; font-size: 12px; color: var(--faint); }
.footer a { color: var(--faint); }
</style>
</head>
<body>
<div class="wrap">
  <div class="topbar">
    <span class="brand">주식 차트 분석기</span>
    <a class="back" href="/">← 서비스로 돌아가기</a>
  </div>
  <main class="card">
    <h1>개인정보처리방침</h1>
    <p class="updated">시행일: 2026년 12월 21일</p>

    <p>본 개인정보처리방침은 ‘주식 차트 분석기’(이하 “서비스”)가 웹사이트를 운영하면서 이용자의 정보를 어떻게 처리하는지 투명하게 안내하기 위해 마련되었습니다. 서비스는 회원가입과 로그인 절차가 없으며, 이름·전화번호·이메일 주소 등 이용자를 직접 식별할 수 있는 개인정보를 입력받아 수집하지 않습니다.</p>

    <h2>1. 수집하는 정보</h2>
    <ul>
      <li><strong>이용자가 직접 입력하는 개인정보:</strong> 없음 (회원가입·로그인·결제 기능 없음)</li>
      <li><strong>자동으로 생성·수집될 수 있는 정보:</strong> 접속 IP 주소, 브라우저 및 기기 정보, 접속 일시, 방문 페이지, 쿠키 정보. 이 정보는 웹 호스팅 사업자와 광고 사업자(Google 등)에 의해 서비스 제공·보안·통계·광고 목적으로 자동 처리될 수 있습니다.</li>
      <li><strong>브라우저에만 저장되는 정보:</strong> 관심종목, 최근 조회 종목 등은 이용자 기기의 브라우저 저장소(localStorage·sessionStorage)에만 저장되며 서버로 전송되지 않습니다.</li>
    </ul>

    <h2>2. 개인정보의 이용 목적</h2>
    <ul>
      <li>주식 시세·차트 분석 서비스의 제공 및 유지</li>
      <li>서비스 오류 대응, 부정 이용 방지 및 안정적인 운영</li>
      <li>방문 통계 분석을 통한 서비스 개선</li>
      <li>광고 게재 및 이용자의 관심사에 맞춘 맞춤형 광고 제공</li>
    </ul>

    <h2>3. 쿠키 및 제3자 광고(Google AdSense)</h2>
    <p>서비스는 Google AdSense 등 제3자 광고 서비스를 이용할 수 있습니다. Google을 포함한 제3자 공급업체는 쿠키를 사용하여 이용자가 이전에 본 서비스 또는 다른 웹사이트를 방문한 기록을 기반으로 광고를 게재할 수 있습니다.</p>
    <ul>
      <li>Google이 광고 쿠키를 사용하는 방식은 <a href="https://policies.google.com/technologies/ads" target="_blank" rel="noopener noreferrer">Google 광고 기술 안내</a>에서 확인할 수 있습니다.</li>
      <li>이용자는 <a href="https://adssettings.google.com" target="_blank" rel="noopener noreferrer">Google 광고 설정</a>에서 맞춤형 광고를 해제할 수 있습니다.</li>
      <li>이용자는 <a href="https://www.aboutads.info" target="_blank" rel="noopener noreferrer">www.aboutads.info</a>에서 제3자 공급업체의 맞춤형 광고용 쿠키를 비활성화할 수 있습니다.</li>
      <li>브라우저 설정(쿠키 차단·삭제)을 통해서도 쿠키 저장을 거부하거나 삭제할 수 있습니다. 다만 쿠키를 차단하면 일부 기능이나 광고 표시가 달라질 수 있습니다.</li>
    </ul>

    <h2>4. 서버에 저장되는 데이터</h2>
    <p>서비스 서버는 종목 시세 조회 결과를 응답 속도를 높이기 위한 <strong>임시 캐시(최대 5분)</strong> 목적으로만 저장하며, 개인 식별 정보는 서버 데이터베이스에 저장하지 않습니다. 캐시 데이터는 갱신 과정에서 자동으로 덮어써집니다.</p>

    <h2>5. 제3자 서비스 및 정보 제공</h2>
    <p>서비스는 시세·종목 정보를 불러오기 위해 Yahoo Finance, 네이버 증권의 공개 검색 API에 종목 코드 또는 검색어를 전송합니다. 이 과정에서 개인정보는 전송되지 않습니다. 서비스는 법령에 따른 경우를 제외하고 이용자의 개인정보를 제3자에게 판매하거나 제공하지 않습니다.</p>

    <h2>6. 데이터의 보관 및 파기</h2>
    <p>서비스는 회원 정보를 보관하지 않으므로 별도의 개인정보 보관 기간이 없습니다. 브라우저 저장소에 남은 관심종목 정보는 이용자가 브라우저의 사이트 데이터 삭제 기능으로 언제든지 삭제할 수 있습니다. 호스팅·광고 사업자가 처리하는 접속 기록은 각 사업자의 정책에 따라 보관·파기됩니다.</p>

    <h2>7. 아동의 개인정보</h2>
    <p>서비스는 만 14세 미만 아동을 대상으로 하지 않으며, 아동으로부터 고의로 개인정보를 수집하지 않습니다.</p>

    <h2>8. 투자 정보에 관한 안내</h2>
    <p>서비스가 제공하는 10·20거래일 시나리오 예측은 과거 유사 패턴의 실제 이후 경로와 최근 60일 변동성·추세를 참고해 계산한 통계적 참고 자료이며, 실제 주가 보장이나 투자 권유가 아닙니다. 모든 투자 판단과 책임은 이용자 본인에게 있습니다.</p>

    <h2>9. 개인정보처리방침의 변경</h2>
    <p>본 방침은 관련 법령이나 서비스 내용의 변경에 따라 개정될 수 있으며, 개정 시 본 페이지에 변경 내용과 시행일을 게시합니다.</p>

    <h2>10. 문의처</h2>
    <p>개인정보 처리와 관련한 문의는 아래 연락처로 보내 주세요.</p>
    <div class="note">운영자 문의 이메일: __CONTACT_EMAIL__</div>
  </main>
  <div class="footer"><a href="/">주식 차트 분석기 홈으로</a></div>
</div>
</body>
</html>
"""


@app.get("/")
def index():
    """메인 페이지(index.html) 서빙."""
    return send_from_directory(BASE_DIR, "index.html")


@app.get("/privacy")
def privacy():
    """구글 애드센스 심사 등에 필요한 개인정보처리방침(한국어) 페이지."""
    contact = CONTACT_EMAIL or "운영자 이메일은 배포 시 CONTACT_EMAIL 환경변수로 설정해 주세요."
    html = PRIVACY_HTML.replace("__CONTACT_EMAIL__", contact)
    return html, 200, {"Content-Type": "text/html; charset=utf-8"}


@app.get("/health")
def health():
    """Render/Railway 헬스체크용 라우트."""
    db_status = "ok"
    try:
        init_db()
    except Exception:
        db_status = "unavailable"
    return jsonify(status="ok", db=db_status)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)

