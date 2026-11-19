"""
trade_simulator.py — 回测交易模拟 (止盈 / 止损 / 移动止损 / 分批止盈)

口径 (2026-11-19 用户拍板, 全项目回测统一):
  - 入场后 N 个交易日内, 盘中最高价触及 +止盈%  → 止盈成交
  - 入场后 N 个交易日内, 盘中最低价触及 -止损%  → 止损成交
  - 浮盈峰值达 +激活% 后转「保护模式」: 保护价 = 入场价 × (1 + 峰值浮盈 × 回撤比例)
    盘中最低价跌破保护价 → 移动止损成交 (把浮盈锁住)
  - 浮盈达 +分批止盈% → 卖出 指定比例 落袋, **剩余仓位止损上移到成本价** (保本)
  - 浮盈达 +观察激活% → **次日起**进入观察期, 收盘价满足「苗头不对」→ 离场
    (ma_break=跌破MA5 / down_day=连涨中断 / breakeven=跌回成本价)
  - 都没触及                                  → 第 N 个交易日收盘价平仓 (到期)
  - 同日既触及止盈又触及止损                  → 保守按止损 (盘中先后不可知)
  - 胜率 = 实际盈亏 > 0 的比例

为什么必须有这个模块 (2026-11-19 事故):
  旧 batch_backtest 把「未来 N 天最高涨幅」直接当收益 ——
  一只票先跌 20% 再涨回 +50%, 旧口径记 +50%, 但真实交易没有止损就爆了, 拿不到。
  胜率虚高、无法反映可执行性。用户在 t-backtest 明确否掉这个口径。

移动止损的保护价基于**前一日收盘时的浮盈峰值** (实盘只能挂前一天的价, 当天路径未知) → 可执行。

成交价假设: 止盈/止损/移动止损均按设定价位成交, 不计滑点与手续费 (信号研究口径)。
⚠️ 跳空缺口按设定价成交 = 偏乐观; `max_drawdown_pct` 记录的是真实盘中最低价,
   所以它可能比止损线还低 (跳空低开当天 low 到 -10%, 但成交仍按 -3% 止损价计)。

用法:
    from tools.analysis.trade_simulator import simulate_trade, summarize_trades
    trade = simulate_trade(kline, signal_index=10, holding_days=20,
                            take_profit_pct=5.0, stop_loss_pct=3.0,
                            trailing_activation_pct=3.0, trailing_drawdown_ratio=0.5)
"""
from __future__ import annotations

DEFAULT_TAKE_PROFIT_PCT = 5.0
DEFAULT_STOP_LOSS_PCT = 3.0
DEFAULT_HOLDING_DAYS = 30
DEFAULT_TRAILING_DRAWDOWN_RATIO = 0.5

# 入场口径: 信号次日开盘 (推荐, 信号是收盘后算出来的, 当日收盘价买不到)
#           / 信号当日收盘 (历史口径, 偏乐观)
ENTRY_NEXT_OPEN = "next_open"
ENTRY_SIGNAL_CLOSE = "signal_close"

EXIT_TAKE_PROFIT = "take_profit"
EXIT_STOP_LOSS = "stop_loss"
EXIT_TRAILING_STOP = "trailing_stop"
EXIT_OBSERVE_EXIT = "observe_exit"
EXIT_EXPIRED = "expired"

_REASON_LABEL = {
    EXIT_TAKE_PROFIT: "止盈",
    EXIT_STOP_LOSS: "止损",
    EXIT_TRAILING_STOP: "移动止损",
    EXIT_OBSERVE_EXIT: "苗头不对走",
    EXIT_EXPIRED: "到期平仓",
}

# 观察期离场 (主观「苗头不对」的量化版本):
#   浮盈达 +激活% → **次日起**进入观察, 收盘价满足条件 → 卖 (按收盘价)
#   ma_break  : 收盘价跌破 MA5 (短期均线破位 = 上涨节奏断了)
#   down_day  : 收盘价低于前一日收盘 (连涨中断)
#   breakeven : 收盘价跌回入场价 (保本出局, 这笔不亏)
OBSERVE_MA_BREAK = "ma_break"
OBSERVE_DOWN_DAY = "down_day"
OBSERVE_BREAKEVEN = "breakeven"
OBSERVE_MODES = (OBSERVE_MA_BREAK, OBSERVE_DOWN_DAY, OBSERVE_BREAKEVEN)


def _bar_date(bar: dict) -> str:
    return str(bar.get("trade_date", "")).replace("-", "")[:8]


def simulate_trade(
    kline: list[dict],
    signal_index: int,
    holding_days: int = DEFAULT_HOLDING_DAYS,
    take_profit_pct: float = DEFAULT_TAKE_PROFIT_PCT,
    stop_loss_pct: float = DEFAULT_STOP_LOSS_PCT,
    entry_mode: str = ENTRY_NEXT_OPEN,
    trailing_activation_pct: float = 0.0,
    trailing_drawdown_ratio: float = DEFAULT_TRAILING_DRAWDOWN_RATIO,
    partial_take_profit_pct: float = 0.0,
    partial_take_profit_ratio: float = 0.5,
    observe_activation_pct: float = 0.0,
    observe_exit_mode: str = OBSERVE_MA_BREAK,
) -> dict | None:
    """按路径逐日模拟一笔交易, 返回实际可拿到的结果。

    Args:
        kline: 升序日K (含 open/high/low/close/trade_date)
        signal_index: 信号 K 线下标
        holding_days: 最多持有交易日数
        take_profit_pct: 总止盈百分比 (正数, 如 5.0 = +5%)
        stop_loss_pct: 止损百分比 (正数, 如 3.0 = -3%)
        entry_mode: ENTRY_NEXT_OPEN (信号次日开盘) / ENTRY_SIGNAL_CLOSE (信号当日收盘)
        trailing_activation_pct: 浮盈峰值达该值 (%) 才启用移动止损; 0 = 不启用
        trailing_drawdown_ratio: 从浮盈峰值回撤多少就卖 (0.5 = 回撤一半)
        partial_take_profit_pct: 分批止盈触发值 (%); 0 = 不启用
        partial_take_profit_ratio: 触发时卖出多少比例 (0.5 = 卖一半)
        observe_activation_pct: 观察期激活值 (%); 浮盈达该值后**次日**起看「苗头不对」; 0 = 不启用
        observe_exit_mode: 苗头不对的判定 (ma_break / down_day / breakeven), 按**收盘价**判

    Returns:
        交易结果 dict; 窗口不足 (剩余 K线 < holding_days) 时返回 None
    """
    if signal_index < 0 or signal_index >= len(kline):
        return None

    if entry_mode == ENTRY_SIGNAL_CLOSE:
        entry_index = signal_index
        entry_price = float(kline[signal_index]["close"])
        first_check_index = signal_index + 1   # 信号当日盘中已过, 不参与触发
    else:
        entry_index = signal_index + 1
        if entry_index >= len(kline):
            return None
        entry_price = float(kline[entry_index]["open"])
        first_check_index = entry_index

    last_check_index = entry_index + holding_days - 1
    if last_check_index >= len(kline):
        return None
    if entry_price <= 0:
        return None

    take_profit_price = entry_price * (1 + take_profit_pct / 100)
    stop_loss_price = entry_price * (1 - stop_loss_pct / 100)
    trailing_enabled = trailing_activation_pct > 0
    partial_enabled = partial_take_profit_pct > 0
    partial_price = entry_price * (1 + partial_take_profit_pct / 100) if partial_enabled else None

    max_gain_pct = 0.0
    max_drawdown_pct = 0.0
    peak_gain_pct = 0.0        # 到**前一日收盘**为止的浮盈峰值 (实盘只能挂昨天的价)
    partial_done = False
    partial_ratio = 0.0         # 已落袋的仓位比例 (0 = 没分批)
    realized_return_pct = 0.0   # 分批已落袋部分的加权收益贡献 (%)
    observe_enabled = observe_activation_pct > 0
    observe_price = entry_price * (1 + observe_activation_pct / 100) if observe_enabled else None
    observe_from_index = None    # 浮盈达激活值的**次日**才看苗头 (用户原话「隔天苗头不对」)

    for bar_index in range(first_check_index, last_check_index + 1):
        bar = kline[bar_index]
        day_high = float(bar["high"])
        day_low = float(bar["low"])
        max_gain_pct = max(max_gain_pct, (day_high / entry_price - 1) * 100)
        max_drawdown_pct = min(max_drawdown_pct, (day_low / entry_price - 1) * 100)

        # 分批落袋后, 剩余仓位的止损价上移到**成本价** (保本)
        stop_price_now = entry_price if partial_done else stop_loss_price

        # 保护价基于前一日收盘时的浮盈峰值 (今天的新高还没发生, 挂不了单)
        guard_price = None
        if trailing_enabled and peak_gain_pct >= trailing_activation_pct:
            guard_price = entry_price * (1 + peak_gain_pct * trailing_drawdown_ratio / 100)

        # 同日双触 → 保守按止损 (盘中先后不可知, 宁可低估)
        if day_low <= stop_price_now:
            return _make_result(kline, entry_index, entry_price, bar_index,
                                stop_price_now, EXIT_STOP_LOSS,
                                max_gain_pct, max_drawdown_pct, realized_return_pct, partial_ratio)
        if day_high >= take_profit_price:
            return _make_result(kline, entry_index, entry_price, bar_index,
                                take_profit_price, EXIT_TAKE_PROFIT,
                                max_gain_pct, max_drawdown_pct, realized_return_pct, partial_ratio)
        if guard_price is not None and day_low <= guard_price:
            return _make_result(kline, entry_index, entry_price, bar_index,
                                guard_price, EXIT_TRAILING_STOP,
                                max_gain_pct, max_drawdown_pct, realized_return_pct, partial_ratio)

        # 分批止盈: 卖一部分锁住浮盈, 剩余仓位止损上移到成本价继续持有
        if partial_enabled and not partial_done and day_high >= partial_price:
            realized_return_pct = partial_take_profit_ratio * partial_take_profit_pct
            partial_ratio = partial_take_profit_ratio
            partial_done = True

        # 观察期: 浮盈达激活值 → 次日起看「苗头不对」(收盘价判定, 模拟人工看盘)
        if observe_enabled and observe_from_index is None and day_high >= observe_price:
            observe_from_index = bar_index + 1
        if observe_from_index is not None and bar_index >= observe_from_index:
            close_price = float(bar["close"])
            if _observe_triggered(kline, bar_index, entry_price, observe_exit_mode):
                return _make_result(kline, entry_index, entry_price, bar_index,
                                    close_price, EXIT_OBSERVE_EXIT,
                                    max_gain_pct, max_drawdown_pct, realized_return_pct, partial_ratio)

        # 收盘后更新峰值 (明天才能据此挂保护单)
        peak_gain_pct = max(peak_gain_pct, (day_high / entry_price - 1) * 100)

    # 都没触发 → 到期平仓 (收盘价)
    exit_index = last_check_index
    exit_price = float(kline[exit_index]["close"])
    return _make_result(kline, entry_index, entry_price, exit_index,
                        exit_price, EXIT_EXPIRED,
                        max_gain_pct, max_drawdown_pct, realized_return_pct, partial_ratio)


def _observe_triggered(kline: list[dict], bar_index: int, entry_price: float,
                       mode: str) -> bool:
    """「苗头不对」的收盘价判定 (三种可量化版本)

    ma_break  : 收盘价跌破 MA5 (短期均线破位 = 上涨节奏断了)
    down_day  : 收盘价低于前一日收盘 (连涨中断)
    breakeven : 收盘价跌回入场价 (保本出局)
    """
    close_price = float(kline[bar_index]["close"])
    if mode == OBSERVE_BREAKEVEN:
        return close_price <= entry_price
    if mode == OBSERVE_DOWN_DAY:
        if bar_index < 1:
            return False
        return close_price < float(kline[bar_index - 1]["close"])
    # ma_break
    if bar_index < 4:
        return False
    ma5 = sum(float(kline[i]["close"]) for i in range(bar_index - 4, bar_index + 1)) / 5.0
    return close_price < ma5


def _make_result(kline, entry_index, entry_price, exit_index, exit_price,
                 exit_reason, max_gain_pct, max_drawdown_pct,
                 realized_return_pct=0.0, partial_ratio=0.0) -> dict:
    """组装结果 dict。

    分批时: 总收益 = 已落袋部分 (realized_return_pct, 已按比例加权)
          + 剩余仓位收益 × (1 - partial_ratio)
    """
    remaining_ratio = 1.0 - partial_ratio
    final_return_pct = (exit_price / entry_price - 1) * 100
    total_return_pct = realized_return_pct + final_return_pct * remaining_ratio
    return {
        "entry_date": _bar_date(kline[entry_index]),
        "entry_price": round(entry_price, 4),
        "exit_date": _bar_date(kline[exit_index]),
        "exit_price": round(exit_price, 4),
        "exit_reason": exit_reason,
        "exit_reason_label": _REASON_LABEL.get(exit_reason, exit_reason),
        "return_pct": round(total_return_pct, 3),
        "holding_days": exit_index - entry_index + 1,
        "max_gain_pct": round(max_gain_pct, 3),
        "max_drawdown_pct": round(max_drawdown_pct, 3),
        "partial_ratio": round(partial_ratio, 4),
        "realized_return_pct": round(realized_return_pct, 3),
        "remaining_return_pct": round(final_return_pct * remaining_ratio, 3),
    }



def summarize_trades(trades: list[dict]) -> dict:
    """一批交易的统计 (口径统一出口)。

    胜率 = 实际盈亏 > 0 的比例; 三种离场原因各自占比。
    """
    total = len(trades)
    if total == 0:
        return {"total": 0}

    returns = [t["return_pct"] for t in trades]
    wins = [r for r in returns if r > 0]
    losses = [r for r in returns if r <= 0]
    sorted_returns = sorted(returns)
    reasons = {}
    for t in trades:
        reasons[t["exit_reason"]] = reasons.get(t["exit_reason"], 0) + 1
    partial_count = sum(1 for t in trades if t.get("partial_ratio", 0) > 0)

    return {
        "total": total,
        "win_rate": round(len(wins) / total * 100, 1),
        "win_count": len(wins),
        "avg_return": round(sum(returns) / total, 3),
        "median_return": round(sorted_returns[total // 2], 3),
        "best_return": round(max(returns), 3),
        "worst_return": round(min(returns), 3),
        "avg_holding_days": round(sum(t["holding_days"] for t in trades) / total, 1),
        "avg_max_gain": round(sum(t["max_gain_pct"] for t in trades) / total, 3),
        "avg_max_drawdown": round(sum(t["max_drawdown_pct"] for t in trades) / total, 3),
        "take_profit_count": reasons.get(EXIT_TAKE_PROFIT, 0),
        "stop_loss_count": reasons.get(EXIT_STOP_LOSS, 0),
        "trailing_stop_count": reasons.get(EXIT_TRAILING_STOP, 0),
        "expired_count": reasons.get(EXIT_EXPIRED, 0),
        "take_profit_rate": round(reasons.get(EXIT_TAKE_PROFIT, 0) / total * 100, 1),
        "stop_loss_rate": round(reasons.get(EXIT_STOP_LOSS, 0) / total * 100, 1),
        "trailing_stop_rate": round(reasons.get(EXIT_TRAILING_STOP, 0) / total * 100, 1),
        "expired_rate": round(reasons.get(EXIT_EXPIRED, 0) / total * 100, 1),
        "avg_win": round(sum(wins) / len(wins), 3) if wins else 0.0,
        "avg_loss": round(sum(losses) / len(losses), 3) if losses else 0.0,
        "partial_count": partial_count,
        "partial_rate": round(partial_count / total * 100, 1),
        "observe_exit_count": reasons.get(EXIT_OBSERVE_EXIT, 0),
        "observe_exit_rate": round(reasons.get(EXIT_OBSERVE_EXIT, 0) / total * 100, 1),
    }
