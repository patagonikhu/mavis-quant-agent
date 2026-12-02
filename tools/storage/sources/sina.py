#!/usr/bin/env python
"""
sina.py — 新浪财经实时行情适配器 (L1 网络层)

给「尾盘选股」提供盘中实时快照:
  - 实时快照 (hq.sinajs.cn/list=...) 一次可带 400 只, 含 现价/昨收/最高/最低/成交量/成交额
  - 5 分钟 K 线 (quotes.sina.cn/...) 含成交额 → 算日内均价线

实测 (2026-12-02):
  - 单批 400 只 0.42s; 全主板非ST 3053 只 = 8 个请求 / 1.5s, 成功率 100%
  - 快照 400 只 = 102 KB; 5min K 线 datalen=48 = 7 KB / 只 (datalen=200 时 27 KB)
  - 这个接口**没有分钟级限频** (与付费接口不同)

⚠️ **不重试** (2026-12-02 用户定): 失败即跳过, 但**必须打印警告** ——
   静默少一批 = 静默漏票, 比慢一点更危险。

⚠️ 本模块是**唯一**允许出现网络调用的地方之一 (另一处是 sync 的数据源模块)。
   业务层 (analysis / render / factors / batch) 一律 0 网络。
"""
from __future__ import annotations

import urllib.request

# 新浪行情接口 (公开网页行情页用的同一套)
SNAPSHOT_URL = "https://hq.sinajs.cn/list={symbols}"
MINUTE_KLINE_URL = (
    "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
    "?symbol={symbol}&scale={scale}&ma=no&datalen={datalen}"
)
REQUEST_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://finance.sina.com.cn",
}

SNAPSHOT_BATCH_SIZE = 400      # 单批最多 400 只 (实测 400 OK, URL 约 3.7KB)
SNAPSHOT_TIMEOUT_SECONDS = 8

# 5 分钟 K 线的最小安全根数 = **一个完整交易日的 bar 数**
# (09:35~11:30 共 24 根 + 13:05~15:00 共 24 根 = 48 根)
# 实测 (2026-12-02): datalen=48 → 返回的 48 根全是当日, 当日 VWAP 与 datalen=200 时**完全一致**
# (接口返回的是最近 N 根, 所以 48 永远覆盖当天已产生的全部 bar, 盘中也不会漏)
MINUTE_BARS_PER_DAY = 48


def to_sina_symbol(ts_code: str) -> str:
    """002472.SZ → sz002472 ; 601689.SH → sh601689"""
    code, market = str(ts_code).split(".")
    return ("sh" if market.upper() == "SH" else "sz") + code


def _fetch_text(url: str, timeout: int) -> str:
    request = urllib.request.Request(url, headers=REQUEST_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("gbk", errors="ignore")


def _parse_snapshot_line(line: str) -> dict | None:
    """一行快照 → 标准 dict (取不到就 None)"""
    if '="' not in line:
        return None
    key = line.split("=")[0].replace("var hq_str_", "").strip()
    body = line.split('="', 1)[1].rstrip('";')
    fields = body.split(",")
    if len(fields) < 32:
        return None
    try:
        volume_share = float(fields[8])
        amount_yuan = float(fields[9])
    except (TypeError, ValueError):
        return None
    if volume_share <= 0 or amount_yuan <= 0:
        return None      # 停牌 / 无成交
    return {
        "sina_symbol": key,
        "name": fields[0],
        "open": float(fields[1]),
        "previous_close": float(fields[2]),
        "price": float(fields[3]),
        "high": float(fields[4]),
        "low": float(fields[5]),
        "traded_volume_share": volume_share,
        "traded_amount_yuan": amount_yuan,
        "quote_date": fields[30],
        "quote_time": fields[31],
    }


def fetch_snapshots(symbols: list[str],
                    batch_size: int = SNAPSHOT_BATCH_SIZE) -> list[dict]:
    """批量拉实时快照

    ⚠️ **不重试** (2026-12-02 用户定): 失败即整批跳过, 并**打印警告** ——
       静默少一批 = 静默漏票, 比慢一点更危险, 所以失败必须看得见。
    """
    results: list[dict] = []
    for start in range(0, len(symbols), batch_size):
        batch = symbols[start:start + batch_size]
        url = SNAPSHOT_URL.format(symbols=",".join(batch))
        try:
            text = _fetch_text(url, SNAPSHOT_TIMEOUT_SECONDS)
        except Exception as exc:                          # noqa: BLE001
            print(f"  ⚠️  新浪快照批次失败 ({len(batch)} 只, 从 {batch[0]} 起): {exc}")
            print(f"      → 这 {len(batch)} 只本次**没有行情**, 已被剔除 (不是没入选, 是没数据)")
            continue
        for line in text.strip().split("\n"):
            parsed = _parse_snapshot_line(line)
            if parsed:
                results.append(parsed)
    return results


def fetch_minute_bars(symbol: str, scale: int = 5,
                      datalen: int = MINUTE_BARS_PER_DAY) -> list[dict]:
    """拉分钟 K 线 (scale=5 → 5 分钟; datalen 默认 48 = 一个完整交易日)

    ⚠️ **不重试** (2026-12-02 用户定): 失败返回空 list, 调用方按「判定不通过」处理
       (fail closed), 不能当成「无异常 → 占比 1.0 → 通过」。
    """
    import json

    url = MINUTE_KLINE_URL.format(symbol=symbol, scale=scale, datalen=datalen)
    try:
        request = urllib.request.Request(url, headers=REQUEST_HEADERS)
        with urllib.request.urlopen(request, timeout=SNAPSHOT_TIMEOUT_SECONDS) as response:
            text = response.read().decode("utf-8", errors="ignore")
    except Exception as exc:                              # noqa: BLE001
        print(f"  ⚠️  新浪分钟线失败 {symbol}: {exc} → 该票按「均价线规则不通过」处理")
        return []
    if not text.strip():
        return []
    try:
        raw = json.loads(text)
    except json.JSONDecodeError:
        return []
    bars = []
    for item in raw:
        try:
            bars.append({
                "trade_time": item["day"],
                "open": float(item["open"]),
                "high": float(item["high"]),
                "low": float(item["low"]),
                "close": float(item["close"]),
                "volume_share": float(item["volume"]),
                "amount_yuan": float(item["amount"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return bars
