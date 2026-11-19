"""
analysis_result_signals.py - 历史因子计算 + 信号 diff

核心函数:
  compute_factor_history(ctx, lookback) → list[dict]
  diff_rows(prev, curr)                       → dict  变化摘要

render 和回测都调 compute_factor_history，保证一致性。

2026-10-30 删: score_top_signals / score_bottom_signals / backtest_signal / analyze_fp
  (旧的加权信号打分, 方向信号现由威科夫阶段转变 + sub-event + MA 偏离提供)
"""
from __future__ import annotations

import math


# ============================================================
# 因子历史走势表的回看交易日数 (2026-11-05)
# ============================================================

# 股票: 120 个交易日 (≈6 个月), 沿用至今
# ETF:  200 个交易日 —— 指数走势比个股慢, 120 根看不出一个完整波段;
#       且 ETF 普遍上市较晚 (不少只有 300~500 根), 多给 80 根才够看阶段切换。
FACTOR_HISTORY_LOOKBACK = 120
FACTOR_HISTORY_LOOKBACK_ETF = 200


def _safe_num(v, nd: int = 2):
    """安全转数字: None / NaN / Inf / 非法值 一律转 None。

    2026-11-13 加: parquet 空值读出来是 pandas **NaN** (float), 不是 None →
    `if v is not None` 判不出来 → `round(float(nan))` = nan → 报告表格出现字面量
    "nan" (实测 100,065 行 / 17.5%)。判空必须覆盖 NaN / NaT / Inf。
    """
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(f) or math.isinf(f):
        return None
    return round(f, nd)


def factor_history_lookback(code: str) -> int:
    """按标的类型给「因子历史走势」表的回看交易日数

    判定用 etf_basic 表 (**权威**: 代码在表里就是 ETF), 不用前缀猜 ——
    前缀规则 (5/15/16/18) 在 store 里已有, 但那是"K线从 ETF 目录兜底"的判据,
    与"这只票是不是 ETF"不完全等价。

    Args:
        code: 6 位代码 ('515790' / '515790.SH' 都行)

    Returns:
        ETF → 200, 股票 → 120
    """
    try:
        from tools.storage.store import DataStore
        if DataStore.get_etf_basic(code):
            return FACTOR_HISTORY_LOOKBACK_ETF
    except Exception:
        pass
    return FACTOR_HISTORY_LOOKBACK


def compute_factor_history(ctx, lookback: int = 60,
                           history=None) -> list[dict]:
    """把 AnalysisResult 列表转成 flat dict 列表 (拼装, 不调 analyze_history)

    Args:
        ctx:         RawContext，含完整 K 线
        lookback:    回看天数（默认 60 = 3个月）
        history:     必填, dict[date, AnalysisResult], 调用方预算好传进来
                     (不传会 raise, 强制避免重跑 analyze_history)

    Returns:
        list[dict]，按日期升序

    2026-11-11 删: step 参数 (降采样开关)
      用户定调: "step 这个本来就没意义" —— 因子历史表永远日度全量,
      少一行就少一个数据点, 没有任何场景值得为省体积牺牲信息。
      历史包袱: 曾经 render 用 step=5, 回测用 step=1, 2026-10-12 用户要日度 PE 数据
      后统一成 1, 到 2026-11-11 干脆把开关本身删掉。
    """
    if history is None:
        raise ValueError(
            "compute_factor_history 必须传 history (调用方先 engine.analyze_history 算好)"
        )

    kline = ctx.kline
    start = max(0, len(kline) - lookback)
    dates = [kline[i]["trade_date"] for i in range(start, len(kline))]

    # 预建索引，避免 for-loop 里 O(n) 查找
    date_to_ki    = {k["trade_date"].replace("-","")[:8]: i for i, k in enumerate(kline)}
    date_to_close = {k["trade_date"].replace("-","")[:8]: k["close"] for k in kline}

    # 2026-10-12 加: 批量读 daily_basic (含 pe/pe_ttm pb) 注入每行
    # 1 次 SQL 拿 N 天数据, 0 网络 (走 DataStore 落盘 parquet)
    # FinanceStrategy 只算季报, 但用户要看"每日 PE" 走势
    from tools.storage.store import batch_load_daily_basic
    daily_basic_map = batch_load_daily_basic(
        ctx.code,
        [d.replace("-", "")[:8] for d in dates],
    )

    # 2026-10-08 删: cyq_perf (胜率/中位成本, 跟 RSI/MA 同步, 没新信息)

    # 从 ctx 预算数组里取各日期对应值（WyckoffStrategy 已算，O(1) 查询）
    d_arrs = ctx.kline_arrs        # 日线 arrs

    rows = []
    for date in dates:
        date_clean = date.replace("-", "")[:8]
        result = history.get(date_clean)
        if result is None:
            continue
        close = date_to_close.get(date_clean, 0)

        ki = date_to_ki.get(date_clean, len(kline))

        # MA/Boll 从预算数组 O(1) 读，不重算
        ma5     = d_arrs.get('ma5',   [None] * (ki+2))
        ma20    = d_arrs.get('ma20',  [None] * (ki+2))
        ma60    = d_arrs.get('ma60',  [None] * (ki+2))
        ma120   = d_arrs.get('ma120', [None] * (ki+2))
        ma200   = d_arrs.get('ma200', [None] * (ki+2))
        boll_upper = d_arrs.get('boll_upper', [None] * (ki+2))
        boll_lower = d_arrs.get('boll_lower', [None] * (ki+2))
        boll_mid   = d_arrs.get('boll_mid',   [None] * (ki+2))
        boll_pct   = d_arrs.get('boll_pct',   [None] * (ki+2))
        boll_width = d_arrs.get('boll_width',  [None] * (ki+2))

        def _dev(price, ma):
            return round((price / ma - 1) * 100, 1) if ma and ma > 0 else None

        # v6.2.8 加: MA5/MA20/MA60 偏离 (cell 显示用 3 个分数)
        ma5_v  = ma5[ki]  if ki < len(ma5)  else None
        ma20_v = ma20[ki] if ki < len(ma20) else None
        ma60_v = ma60[ki] if ki < len(ma60) else None
        ma5_dev  = _dev(close, ma5_v)
        # 2026-10-27: 原先读 obv_raw.get("ma20_dev") (藏在 ObvStrategy 输出里),
        #   OBV 删除后直接用 _dev(close, ma20_v) — 数值完全一致 (都是 round((c/ma-1)*100, 1))
        ma20_dev_v = _dev(close, ma20_v)
        ma60_dev  = _dev(close, ma60_v)

        ma_devs = {
            "ma_dev_daily":  ma20_dev_v,    # v6.2.8 改: ma20 日偏离 (不是别的)
            "ma5_dev":       ma5_dev,
            "ma60_dev":      ma60_dev,
            "ma120_dev":     _dev(close, ma120[ki] if ki < len(ma120) else None),
            # 2026-11-13 加 (用户: 「MA偏离 这一列加上 MA200」): ma200 日偏离
            #   ma200 = 标准 200 日滑动均线 (build_kline_features 里 'ma200'),
            #   跟 ma5/ma20/ma60 同一套口径。⚠️ 跟威科夫判定的「真 MA200」不同 ——
            #   威科夫用 ma_window (250 日), 这里用标准 200 日 (跟表里其余 MA 档一致)。
            #   K 线不足 200 根 (行业指数短历史) → None → 该档不显示。
            "ma200_dev":     _dev(close, ma200[ki] if ki < len(ma200) else None),
            "boll_upper":    boll_upper[ki] if ki < len(boll_upper) else None,
            "boll_lower":    boll_lower[ki] if ki < len(boll_lower) else None,
            "boll_mid":      boll_mid[ki]   if ki < len(boll_mid)   else None,
            "boll_pct":      boll_pct[ki]   if ki < len(boll_pct)   else None,
            "boll_width":    boll_width[ki] if ki < len(boll_width) else None,
        }

        # 2026-10-08 删: cyq_perf (胜率/中位成本) 字段

        # 2026-10-12 加: 每日 PE / PE_TTM / PB (走 batch_load_daily_basic, 0 网络)
        # 注: stk_factor 数据晚 1 天 (T+1 同步), 但用户想看日度变化
        db_row = daily_basic_map.get(date_clean) or {}
        # 2026-11-13 改 (用户: 「pe 好像算得不对」): PE 列改用 **pe_ttm**
        #   原来取 `pe` = 市值 / **上年度**净利润 (Tushare 静态 PE) → 与
        #   finance-glossary 的定义不一致 (「PE (静态) = 市值 / TTM 净利润」)。
        #   实测全市场 20261112: pe/pe_ttm 平均 1.32, **37% 的票差 >20%**,
        #   16.9% 差 >50% —— 业绩下滑的票静态 PE 系统性偏高 (埃斯顿 658 vs TTM 143),
        #   而且跟同一份报告财务表的 PE (最新年化) 直接打架 (天安新材 36 vs 73)。
        #   改 TTM 后与 glossary / 财务表口径统一。
        #   ⚠️ 代价: TTM 亏损的票 pe_ttm 为 null → 该列显示「—」(实测空值 619 vs 539)。
        pe_ttm_v = _safe_num(db_row.get("pe_ttm"))
        pb_v = _safe_num(db_row.get("pb"))
        daily_val = {
            "pe":       pe_ttm_v,
            "pe_ttm":   pe_ttm_v,
            "pb":       pb_v,
        }

        rows.append({**_extract_row(result, date, close), **ma_devs, **daily_val})
        # 提取完立即释放，避免 AnalysisResult 大对象在循环结束前全部驻留内存
        del history[date_clean]

    # 2026-11-19 加: 个股资金流 (moneyflow) → 近 5 日净流入 + 占成交额比
    #   用户: 「在历史因子显示最近几天是不是有资金进来, 进了多少」
    #   ⚠️ 单位: moneyflow 的 amount 系列是**万元**, daily.amount 是**千元** (差 10 倍)
    #      占比% = net(万元) × 1e4 / (成交额(千元) × 1e3) × 100 = net × 10 / 成交额
    from tools.storage.store import batch_load_moneyflow, moneyflow_ratio_pct
    _mf_dates = [d.replace("-", "")[:8] for d in dates]
    _mf_map = batch_load_moneyflow(ctx.code, _mf_dates)
    _amount_by_date = {k["trade_date"].replace("-", "")[:8]: k.get("amount") for k in kline}
    MONEYFLOW_WINDOW = 5
    _mf_window: dict[str, tuple] = {}
    for _i, _d in enumerate(_mf_dates):
        _lo = max(0, _i - MONEYFLOW_WINDOW + 1)
        _net = None
        _amt = None
        for _j in range(_lo, _i + 1):
            _dj = _mf_dates[_j]
            _mrow = _mf_map.get(_dj)
            if _mrow:
                _v = _mrow.get("net_mf_amount")
                if _v is not None:
                    _net = (_net or 0.0) + float(_v)
            _a = _amount_by_date.get(_dj)
            if _a:
                _amt = (_amt or 0.0) + float(_a)
        _ratio = moneyflow_ratio_pct(_net, _amt)
        _mf_window[_d] = (_net, _ratio)
    for _row in rows:
        _v = _mf_window.get(str(_row.get("date", "")).replace("-", "")[:8])
        _row["moneyflow_net_5d"] = _v[0] if _v else None
        _row["moneyflow_ratio_5d"] = _v[1] if _v else None

    # 2026-11-19 加: 成交额放大率 (前 20 个交易日累计成交额 ÷ 再前 20 个交易日累计成交额)
    #   含义 = 资金参与度在放大 (>1) 还是萎缩 (<1)
    #   实测 (12,566 笔 A→M 事件, 剔除大涨日): 6 个「资金/参与度」候选里**唯一单调**的 →
    #   Q5 (放大最猛) 胜率 59.1% / 均收益 +0.582%, Q1 (最冷) 55.1% / +0.193%
    #   ⚠️ 是 6 个候选里挑出来的 → 有多重比较偏差, **未做样本外验证** → 列上不参与任何判定
    _amt_by_idx = [k.get("amount") for k in kline]
    _kline_start = len(kline) - len(dates)
    _date_to_i = {d.replace("-", "")[:8]: i for i, d in enumerate(dates)}
    _amp_window = 20
    for _row in rows:
        _d = str(_row.get("date", "")).replace("-", "")[:8]
        _i = _date_to_i.get(_d)
        if _i is None:
            _row["turnover_amplification"] = None
            continue
        _ki = _kline_start + _i
        _recent = [a for a in _amt_by_idx[max(0, _ki - _amp_window):_ki] if a]
        _prev = [a for a in _amt_by_idx[max(0, _ki - _amp_window * 2):max(0, _ki - _amp_window)] if a]
        if len(_recent) < 5 or len(_prev) < 5 or sum(_prev) <= 0:
            _row["turnover_amplification"] = None
            continue
        _row["turnover_amplification"] = round(sum(_recent) / sum(_prev), 3)

    # 2026-11-05 删: post-process 计算连续 Accum 天数 (accum_days_daily/weekly)。
    #   原「A天(日/周)」列已改为「威科夫强度」列 (m/m1/m2/A/D), 该字段无消费方。

    # post-process: MA5 / MA20 5日斜率 (per-row, 行内字段 ma5_slope / ma20_slope)
    # 斜率 = (MA_N[i] - MA_N[i-5]) / MA_N[i-5] / 5 * 100
    # MA_N 通过 close / (1 + ma_dev/100) 反算 (跟 render 端同算法)
    #   ma20 用 ma_dev_daily (ma20 偏离), ma5 用 ma5_dev
    # 不足 5 天的行 (含首 5 行) 写 None
    #
    # 2026-11-13 加 ma5_slope (用户: 「MA20斜率 这一列要加上 MA5 的斜率」)
    # 2026-11-13 修 (用户: 「修」): 去掉 `md == 0` 也当缺失的误加防御。
    #   偏离恰好 0 (= 收盘价正好等于该均线) 是**完全合法**的值, 之前被当缺失跳过 →
    #   MA20 斜率约 1.5% 的行显示「—」、MA5 斜率约 5.2% 的行显示「—」。
    #   真实除零只发生在 md == -100 (收盘价为 0), 已由 ZeroDivisionError 兜住。
    def _slope_of(row_prev, dev_key):
        """由 close + 偏离反算 MA, 再算 5 日斜率 (%/日)。任一环缺失 → None。

        ⚠️ 偏离为 0 **不是**缺失 —— 那是「收盘价正好等于该均线」的合法状态。
        """
        c0  = row_prev.get('close')
        md0 = row_prev.get(dev_key)
        if not (c0 and md0 is not None):
            return None
        try:
            ma0 = c0 / (1 + md0 / 100)
        except ZeroDivisionError:
            return None
        return ma0

    for i, row in enumerate(rows):
        if i < 5:
            row['ma20_slope'] = None
            row['ma5_slope'] = None
            continue
        prev = rows[i - 5]
        ma0  = _slope_of(row, 'ma_dev_daily')
        ma5  = _slope_of(prev, 'ma_dev_daily')
        if ma0 is None or ma5 is None or ma5 <= 0:
            row['ma20_slope'] = None
        else:
            try:
                row['ma20_slope'] = (ma0 - ma5) / ma5 / 5 * 100
            except (ZeroDivisionError, TypeError):
                row['ma20_slope'] = None
        # MA5 斜率 (同一算法, 偏离字段换 ma5_dev)
        a0 = _slope_of(row, 'ma5_dev')
        a5 = _slope_of(prev, 'ma5_dev')
        if a0 is None or a5 is None or a5 <= 0:
            row['ma5_slope'] = None
        else:
            try:
                row['ma5_slope'] = (a0 - a5) / a5 / 5 * 100
            except (ZeroDivisionError, TypeError):
                row['ma5_slope'] = None

    # 2026-11-11 加: 行业威科夫 3 列 (行业 stage / 强度 / 子事件)
    #   判定在生产侧算好塞进行数据 (规则下沉) —— 渲染器只读不算。
    #   行业判定复用个股**同一套** analyze_history, 结果按 (行业, 日期) 缓存到
    #   data/cache/industry_wyckoff/ (只增不删) → 5,000 只票不会重复算 134 个行业。
    _inject_industry_wyckoff(ctx, rows)

    return rows


# 行业威科夫字段名 → factor history row 里的 key
_IND_FIELDS = (
    "stage_daily", "stage_weekly",
    "strength_daily", "strength_weekly",
    "channel_daily", "channel_weekly",
    "sub_event_daily", "sub_event_weekly",
)


def _inject_industry_wyckoff(ctx, rows: list[dict]) -> None:
    """给每行补行业威科夫字段 (没行业/没数据 → 全 None, 渲染成 "—")

    只读本地 parquet + cache, **0 网络**。
    """
    if not rows:
        return
    # 先把 key 铺好 (即使没行业也要有 key, 渲染器不用判存在性)
    for row in rows:
        for f in _IND_FIELDS:
            row[f"ind_{f}"] = None

    try:
        from tools.analysis.industry_stage import industry_of_stock, industry_wyckoff_rows
        ind_code = industry_of_stock(getattr(ctx, "code", "") or "")
        if not ind_code:
            return
        dates = [str(r.get("date", "")).replace("-", "")[:8] for r in rows]
        ind_rows = industry_wyckoff_rows(ind_code, dates)
        if not ind_rows:
            return
        for row in rows:
            d = str(row.get("date", "")).replace("-", "")[:8]
            hit = ind_rows.get(d)
            if not hit:
                continue
            for f in _IND_FIELDS:
                row[f"ind_{f}"] = hit.get(f)
    except Exception:
        # 行业列是增强信息, 算不了不该拖垮整张表 → 保持 None
        pass


def _extract_row(result, date: str, close: float) -> dict:
    """从 AnalysisResult 提取单行因子快照"""
    raw       = result.raw
    wy_raw     = raw.get("wyckoff",         {}) or {}
    tech_raw   = raw.get("technical",        {}) or {}  # v6.2.8 改: TechnicalStrategy 8 指标
    p3         = wy_raw.get("3period") or {}

    pos_raw = raw.get("position", {}) or {}

    return {
        # 基础
        "date":       date,
        "close":      close,

        # 移植因子: 价格位置 (WyckoffTradingAgent → mavis, 2026-08)
        "close_pos_day":       float(pos_raw.get("close_pos_day", 0.0))    if isinstance(pos_raw, dict) else 0.0,
        "close_pos_20":        float(pos_raw.get("close_pos_20", 0.0))     if isinstance(pos_raw, dict) else 0.0,
        "upper_shadow_pct":    float(pos_raw.get("upper_shadow_pct", 0.0)) if isinstance(pos_raw, dict) else 0.0,
        "upper_shadow_5d_avg": float(pos_raw.get("upper_shadow_5d_avg", 0.0)) if isinstance(pos_raw, dict) else 0.0,

        # 威科夫二주期
        "wyckoff_daily":  (p3.get("daily")  or {}).get("stage", "?"),
        "wyckoff_weekly": (p3.get("weekly") or {}).get("stage", "?"),
        # 2026-11-05 加: 判定强度档位 (strict/weak/extra_only/fallback/none)
        #   生产侧 wyckoff_judge 直接给出, 报告层只读不算 (规则下沉范式)。
        #   缺失 (旧缓存 / 无 strength 字段) → None, 渲染成 "—"。
        "wyckoff_strength_daily":  (p3.get("daily")  or {}).get("strength"),
        "wyckoff_strength_weekly": (p3.get("weekly") or {}).get("strength"),
        # 2026-11-05 加: 实际命中通道 (main_strict/main_weak/main_extra/fallback1/fallback2_*)
        #   strength 把 fallback1 / fallback2 都塌成 "fallback", 要分成 mf1 / mf2
        #   必须靠 channel → 生产侧 stage_factor.py 的 channel 字段直出。
        "wyckoff_channel_daily":  (p3.get("daily")  or {}).get("channel"),
        "wyckoff_channel_weekly": (p3.get("weekly") or {}).get("channel"),

        # 威科夫 sub_event 当天新触发（顶/底都显示）
        "sub_event_daily":  _today_sub_events(wy_raw, "daily",  date),
        "sub_event_weekly": _today_sub_events(wy_raw, "weekly", date),

        # 估值 (FinanceStrategy 季报粒度, 共享最新季值)
        # v6.2.8 删: 历史表里不再有 ROC%/EY% 列 (跨季才变, 跟"## 财务数据" section 重复)

        # Technical 8 指标 (v6.2.8 加: TechnicalStrategy 时序)
        # 从 tech_raw 抽 per-date 字段 (TechnicalStrategy.analyze_history 算出)
        "macd_dif":   tech_raw.get("macd_dif"),
        "macd_dea":   tech_raw.get("macd_dea"),
        "macd_bar":   tech_raw.get("macd_bar"),       # v6.2.x 加: MACD 柱
        "macd_bar_delta": tech_raw.get("macd_bar_delta"),  # v6.2.x 加: 柱变化
        "rsi6":       tech_raw.get("rsi6"),
        "rsi12":      tech_raw.get("rsi12"),          # 2026-09-17 加: 中期 RSI
        "kdj_k":      tech_raw.get("kdj_k"),
        "kdj_d":      tech_raw.get("kdj_d"),     # 2026-10-14 加: KDJ D 值 (金叉死叉用)
        "kdj_j":      tech_raw.get("kdj_j"),     # 2026-10-14 加: KDJ J 值 (超买超卖)
        "atr_pct":    tech_raw.get("atr_pct"),
        "vol_ratio":  tech_raw.get("vol_ratio"),
    }


def _today_sub_events(wy_raw: dict, level: str, date: str) -> str:
    """返回当天新触发的 sub_events (去重)"""
    evs = (wy_raw.get("sub_events_by_period") or {}).get(level, [])
    if not evs:
        return "—"
    date_clean = date.replace("-", "")[:8]
    names = sorted({e["name"] for e in evs
                    if str(e.get("date", "")).replace("-", "")[:8] == date_clean})
    return " ".join(names) if names else "—"


# ============================================================
# diff：相邻两行的变化
# ============================================================


def diff_rows(prev: dict, curr: dict) -> dict:
    """对比相邻两行，返回变化摘要。

    Returns:
        dict，只包含有变化的字段，如:
          {"wyckoff_daily": "Accumulation→Markup"}
    """
    changes = {}

    # 标量字段: 直接比
    for field in ("wyckoff_daily", "wyckoff_weekly"):
        if prev.get(field) != curr.get(field):
            changes[field] = f"{prev.get(field)}→{curr.get(field)}"

    # sub_event：只记录与前一天不同的新事件（避免同一事件连续多天重复记录）
    for field in ("sub_event_daily", "sub_event_weekly"):
        p = prev.get(field, "—") or "—"
        c = curr.get(field, "—") or "—"
        if c != "—" and c != p:
            changes[field] = c



    # MA20 偏离穿越（跨越 ±10% / ±20% / ±30% 阈值时记录）
    _MA_THRESHOLDS = [30, 20, 10, -10, -20, -30]

    def _ma_zone(v):
        """把 MA 偏离值归入区间标签"""
        if v is None: return None
        if v >=  30: return "≥+30%🔴"
        if v >=  20: return "≥+20%🟠"
        if v >=  10: return "≥+10%🟡"
        if v <= -30: return "≤-30%🔴"
        if v <= -20: return "≤-20%🟠"
        if v <= -10: return "≤-10%🟡"
        return "正常"

    for field in ("ma_dev_daily", "ma_dev_weekly"):
        p_v = prev.get(field)
        c_v = curr.get(field)
        if p_v is None or c_v is None:
            continue
        p_zone = _ma_zone(p_v)
        c_zone = _ma_zone(c_v)
        if p_zone != c_zone:
            changes[field] = f"{p_zone}→{c_zone}({c_v:+.1f}%)"

    return changes


# 信号提取 (diff_rows 输出 → 结构化信号列表)
# 唯一真源：render 和 backtest 都调这里，不重复实现
# ============================================================

_WY_TOP   = {"DistributionStart", "UTAD", "EVR", "LPSY", "BC", "UT"}
_WY_BOT   = {"Spring", "LPS", "SOS", "SC", "AR", "Compression"}

TRANSITION_LOOSE = "loose"
TRANSITION_STRICT = "strict"


def is_markup_transition(prev_stage: str | None, cur_stage: str | None,
                         mode: str = TRANSITION_LOOSE) -> bool:
    """A→M 转变日判定 (纯函数, 回测和信号层共用)

    loose : 前一交易日 stage ≠ 'Markup' 且当日 = 'Markup'
            (含从 '?' (判定不出) / 'Accumulation' / 'Distribution' 转进 Markup)
    strict: 前一交易日 stage = 'Accumulation' 且当日 = 'Markup'

    ⚠️ prev_stage 为 None = 前一根没缓存 → **判定不了** → 不算转变
       (宁可少算, 不猜 —— 猜错会把「其实不是转变」的票算进来)

    2026-11-19 加: /t-backtest 要测「A→M 转变日次日开盘入场」, 原来引擎只会判
    「当前 stage = X」(持续买入) → 两种口径差一个量级, 必须能分别回测。
    """
    if cur_stage != "Markup":
        return False
    if prev_stage is None:
        return False
    if mode == TRANSITION_STRICT:
        return prev_stage == "Accumulation"
    return prev_stage != "Markup"


def extract_signals(changes: dict) -> list[tuple[str, str, str]]:
    """diff_rows 输出 → [(signal_type, detail, direction), ...]

    signal_type: wyckoff_event_top / wyckoff_event_bot /
                 wyckoff_stage_change / ma_dev_cross
    direction:   "buy" | "sell"

    render 和 backtest 都调这个函数，保持一致。
    """
    signals = []


    # 威科夫阶段转变 (2026-11-03 加)
    #   A→M (Accumulation→Markup) = 主升浪启动 = 买入信号
    #   M→D (Markup→Distribution) = 派发开始 = 卖出信号
    #   其他转变 (A→D / D→A / 进出 ?) 不算方向信号, 只在渲染层显示
    # 改动前: 这里什么都不加, A→M 只在 format_signals_for_render 里显示成
    #   被动文字 "🔄wydaily:A→M" → 进不了 buy/sell 汇总表, 用户看不到
    for field in ("wyckoff_daily", "wyckoff_weekly"):
        raw = changes.get(field)
        if not raw or "→" not in raw:
            continue
        old, new = raw.split("→", 1)
        old, new = old.strip(), new.strip()
        period = field.split("_")[1]
        if old == "Accumulation" and new == "Markup":
            signals.append(("wyckoff_stage_change", f"A→M主升启动({period})", "buy"))
        elif old == "Markup" and new == "Distribution":
            signals.append(("wyckoff_stage_change", f"M→D派发开始({period})", "sell"))

    # 威科夫子事件
    for field in ("sub_event_daily", "sub_event_weekly"):
        event = changes.get(field, "")
        if not event or event == "—":
            continue
        period = field.split("_")[2]
        for ev in str(event).split(","):
            ev = ev.strip()
            if ev in _WY_TOP: signals.append(("wyckoff_event_top", f"{ev}({period})", "sell"))
            elif ev in _WY_BOT: signals.append(("wyckoff_event_bot", f"{ev}({period})", "buy"))


    # MA20 偏离穿越
    for field in ("ma_dev_daily", "ma_dev_weekly"):
        if field not in changes:
            continue
        val = changes[field]   # 例: "正常→≥+20%🟠(+21.3%)"
        new_zone = val.split("→")[-1] if "→" in val else val
        level = field.replace("ma_dev_", "")  # daily / weekly
        # 正偏离穿越 → 过热警告（卖）; 负偏离穿越 → 超跌（买）
        if any(t in new_zone for t in ("+10%", "+20%", "+30%")):
            signals.append(("ma_dev_cross", f"MA过热{new_zone}({level})", "sell"))
        elif any(t in new_zone for t in ("-10%", "-20%", "-30%")):
            signals.append(("ma_dev_cross", f"MA超跌{new_zone}({level})", "buy"))
        # 从过热/超跌回归正常
        elif "正常" in new_zone:
            old_zone = val.split("→")[0]
            if any(t in old_zone for t in ("+10%", "+20%", "+30%")):
                signals.append(("ma_dev_cross", f"MA回落→正常({level})", "buy"))
            elif any(t in old_zone for t in ("-10%", "-20%", "-30%")):
                signals.append(("ma_dev_cross", f"MA回升→正常({level})", "sell"))

    return signals


def format_signals_for_render(changes: dict) -> list[str]:
    """extract_signals 结果 → render 用的 emoji 字符串列表（变化列）"""
    parts = []
    for sig_type, detail, _direction in extract_signals(changes):
        if sig_type == "wyckoff_event_top":
            parts.append(f"🔴{detail}")
        elif sig_type == "wyckoff_event_bot":
            parts.append(f"✅{detail}")
        elif sig_type == "wyckoff_stage_change":
            parts.append(f"🔄{detail}")
        elif sig_type == "ma_dev_cross":
            parts.append(f"📊{detail}")
    # wyckoff stage 变化
    # 2026-11-03: A→M / M→D 已由 extract_signals 单独产出方向信号 (wyckoff_stage_change),
    #   这里跳过它们, 避免同一转变在"变化"列出现两次。
    #   其余转变 (A→D / D→A / 进出 ?) 仍走这里显示。
    for field in ("wyckoff_daily", "wyckoff_weekly"):
        if field not in changes:
            continue
        raw = changes[field]
        if "→" in raw:
            old, new = (x.strip() for x in raw.split("→", 1))
            if (old == "Accumulation" and new == "Markup") or \
               (old == "Markup" and new == "Distribution"):
                continue  # 已作为方向信号输出
        v = raw
        # 2026-09-15 缩写: Accumulation=A / Markup=M / Distribution=D / TradingRange=TR
        v = (v.replace("Accumulation", "A")
              .replace("Markup", "M")
              .replace("Distribution", "D")
              .replace("TradingRange", "TR"))
        parts.append(f"🔄wy{field.split('_')[1]}:{v}")
    return parts


