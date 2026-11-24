"""
wyckoff/stage_factor.py - 威科夫 3 大阶段 (Accumulation / Markup / Distribution)

v5.4 重写 (2026-07-28): 从 tools.wyckoff 拆过来, 跟 WyckoffTradingAgent 1:1
- 9 detector: tools.factors.wyckoff.detectors
- 13 helper: tools.factors.wyckoff.helpers
- 评分: 内联 (跟原 wyckoff_stage_v2 评分逻辑 1:1, 保证 confidence 数值一致)

输入: K 线 DataFrame (close/high/low/volume/open/pct_chg)
输出: dict { 阶段, 含义, 操作, 置信度, 趋势_30日_pct, sub_events, sub_event_count, 判定,
              stage, stage_name, action, confidence, stage_detail, phase_progress, scores,
              accum_detail, distribution_detail, markup_detail, signals }

--------------------------------------------------------------------------
v6.3 结构化重构 (2026-11-23) — **行为等价**, 阈值与判定口径一字未改
--------------------------------------------------------------------------
原来 `wyckoff_judge` 是 540 行巨型函数 (取数 → 三阶段门 → 打分 → 选 stage → 拼输出 全揉一起),
本文件只能整体调用, 任何一段逻辑都没法单独复用 / 单测。

现在拆成 6 块, 每块职责单一、可独立调用:

    _extract_base()    → WyckoffBase          一次算完的共享基础量 (30 个字段)
    _eval_accumulation()→ AccumVerdict       累积门 + 打分 + detail
    _eval_markup()     → MarkupVerdict        主升浪门 + 打分 + detail
    _eval_distribution()→ DistributionVerdict 派发门 + 打分 + detail
    _resolve_stage()   → (stage, channel, scores)   主路径 + fallback 链
    _build_output()    → dict                 输出契约拼装

`wyckoff_judge` 现在只是**薄编排层**: 取基础量 → 跑三个门 → 定 stage → 拼输出。

顺带消除的重复计算 (行为不变, 只是不再算两遍):
  ① Markup 三层门: 原来 L340/346/348 的打分条件 与 L442/446/449 的 gate_strict/weak/extra
     是**同一组表达式写了两遍** → 现在门先算, 打分读门的结果。
  ② Distribution 的 `any(e in sub_events for e in (...))` 原来算了 3 次 → 算 1 次。
  ③ fallback1 的 `dev_ma200 > -15` 与 is_uptrend 的 dev_ma200 门槛是**同一个阈值**
     → 统一走 helpers.UPTREND_DEV_MA200_MIN, 不再各写一份字面量。

⚠️ 本文件所有阈值都只在这里定义一次, 渲染侧 (report_renderer.py) 引用同一常量, 别写死字面量。

--------------------------------------------------------------------------
⚠️ factor_values 契约键改名 (2026-11-23): 两个量能键改成 vol5 / vol60
--------------------------------------------------------------------------
命名规范禁「小写+下划线+数字」后缀 (tools/verify.py 的 l2_naming)。stage_factor.py
全文件重写后, 那两行进了 git 的"新增行" → 被 lint 拦下。
- 生产侧: factor_values 里 5 日/60 日均量两个键 → vol5 / vol60
- 消费侧: report_renderer.py 的 `fv.get(...)` 同步改名 (只有这一处消费)
- 报告展示文本同步改成 vol5= / vol60 (纯标签, 判定与数值不变)
其余 factor_values 键名**不动** (ma50_ma200_ratio_pct / b_test_count 等本来就不违规)。
"""
from dataclasses import dataclass
from typing import Any, Optional

from tools.factors.wyckoff.helpers import (
    _ma50_reached_ma200, MARKUP_ANGLE_MIN, stage_strength,
    ma50_long_gap_ok, UPTREND_DEV_MA200_MIN, RALLY_START_MIN_PCT,
)


# ============================================================================
# 阈值常量 (本文件内唯一真源; 跟 helpers 的共享常量分工见下)
# ============================================================================
#
# helpers 里的常量 = **跨文件共享** (生产侧 + 渲染侧都要读) → 放 helpers
# 本文件里的常量 = **只在判定侧用** (渲染侧不复算, 只读 *_detail) → 放本文件
#
MARKUP_CONFIRM_DAYS = 5       # 对齐 cfg.markup_ma_crossover_confirm_days
MARKUP_CROSS_LOOKBACK = 10    # 对齐 max(confirm_days*2, 10)
# MARKUP_ANGLE_MIN 已下沉到 helpers (与 FB1_TREND30_MIN / MA50_MA200_TOLERANCE 同处),
#   生产侧 (本文件) 与报告渲染侧共用同一个常量, 避免阈值一调两边对不上。

# ── Accumulation 累积门 ──
ACCUM_BASE_LOW_MAX_MULT = 1.45    # 当前价 ≤ 期间低点 × 1.45 才算"在底部区"
ACCUM_VOL_RATIO_MAX = 0.75       # 缩量比 < 0.75 才算量能萎缩
ACCUM_B_TEST_LOOKBACK = 60       # B 阶段底部测试回看根数 (含当前根)
ACCUM_B_TEST_TOL = 0.05          # B 测试: |low - 期间低点| / 期间低点 ≤ 5%
ACCUM_C_LOW_RATIO = 0.97         # C 阶段: 20 日低点 ≥ 期间低点 × 0.97
ACCUM_WEAK_RALLY_MAX = 8.0      # 弱信号 A: rally_60 < 8 (从 60 日最低收盘价起算涨不到 8%)
ACCUM_WEAK_POS_LO = 25           # 弱信号 A: 位置 % 区间下界 (不含)
ACCUM_WEAK_POS_HI = 75           # 弱信号 A: 位置 % 区间上界 (不含)
ACCUM_WEAK_POS_BELOW = 30        # 弱信号 B/C: 位置 % 上限
ACCUM_WEAK_DEV_MA200_MAX = -5.0  # 弱信号 B/C: dev_ma200 上限

# ── Markup 主升浪门 ──
MARKUP_GAP_PCT_MIN = 0.5         # 价格须高于 MA 基准 0.5%
MARKUP_EXTRA_DEV_MA20_MIN = 5.0  # 加分线: dev_ma20 > 5%
MARKUP_EXTRA_POS_MIN = 60        # 加分线: 位置 > 60%

# ── Distribution 派发门 ──
DIST_START_DEV_MA200_MIN = 30.0  # 派发起点: dev_ma200 > 30%
DIST_WEAK_DEV_MA200_MIN = 15.0   # 派发弱信号: dev_ma200 > 15%
VOL_SHRINK_RATIO = 0.5           # 缩量: vol5 < vol60 × 0.5 (量能通用口径)

# ── 趋势 / fallback 门槛 ──
# ⚠️ is_uptrend 的 dev_ma200 门槛 = helpers.UPTREND_DEV_MA200_MIN (2026-11-23 用户拍板
#   -10 → -15), 渲染侧 report_renderer.py 引用同一个常量 —— 别再在这里写死字面量。
#   fallback1 的 dev_ma200 门槛 (-15) 跟它是**同一个阈值**, 也统一走这个常量。
FB1_DEV_MA200_MIN = UPTREND_DEV_MA200_MIN  # fallback1 的 dev_ma200 门槛 (同一阈值, 走常量)
# ⚠️ 2026-11-24: 方向口径**统一成 rally** (helpers.RALLY_START_MIN_PCT) 后,
#   UPTREND_TREND30_MIN / FB1_TREND30_MIN / FB2_SLOPE_ABS_MIN / FB2_TREND_ABS_MIN
#   全部作废: rally 恒 >= 0 → `rally_30 > -15` / `> -5` 恒真 (无信息量),
#   `rally_60 < -5` 恒假 (死代码) → 按「死代码立即删」原则一并删除。

# ── 阶段名 / 操作建议 (纯展示映射, 不参与判定) ──
_STAGE_NAMES = {'Accumulation': '累积', 'Markup': '主升浪', '?': '未知'}
_STAGE_ACTIONS = {
    'Accumulation': '等待 Spring 触发 (sub-event) 确认建仓',
    'Markup': '持有, 主升浪中',
    'Distribution': '减仓, 警惕 UTAD',
    '?': '数据不足',
}


# ============================================================================
# Markup 判定 — 1:1 对齐 WyckoffTradingAgent/core/wyckoff_engine.py::_detect_markup_entry
# ============================================================================
#
# 参考实现 (Layer 2.5) 的 4 条判据, 必须**全满足**:
#   ① 当前 MA50 够到 MA200                           (容差口径, 见 _ma50_reached_ma200)
#   ② 近 lookback(=10) 日内发生过 MA50 上穿 MA200      (金叉, 同一容差口径)
#   ③ 最近 confirm_days(=5) 日, MA50 连续够到 MA200   (同一容差口径)
#   ④ MA50 近 5 日角度 >= 2.0%                        (markup_ma_angle_min)
#
# 与参考实现的差异 (有意为之, 已实测):
#   - 参考实现跑在已过 L1/L2/L3 漏斗的池子上 (本身就是强过滤);
#     本项目的 fallback2 是"主路径分数全 0 时的兜底", 地位不同。
#   - 参考实现用严格 `MA50 > MA200`; 本项目统一用**带容差**口径
#     (MA50 追到年线的容差比例即算数), 口径集中定义在 helpers._ma50_reached_ma200
#     (阈值算法 helpers.ma50_reached_threshold, 容差常量 MA50_MA200_TOLERANCE)。
#     ⚠️ 注释里别再写死具体数值 —— 数值只有一个真源: 常量。
#   - 所以这里做成**可开关的判定器**, 由 wyckoff_judge 统一调用,
#     而不是替换掉整个评分体系。
#
# ⚠️ 别跟 detectors/markup_entry.py::markup_entry_conditions 合并!
#   两者 4 条判据**看着一样, 实际口径不同** (2026-11-23 核对):
#     - guard: 本函数要求 i ≥ 205; markup_entry_conditions 要求 i ≥ 210 (lookback + ma_long)
#     - above_days: 本函数算最近 5 根**含当前根** (i-4..i);
#                    markup_entry_conditions 算**不含当前根** (i-5..i-1)
#   本函数的产物只喂 markup_detail.wta_* (报告不展示, 仅供人工排查),
#   不参与 stage / channel / scores 判定 → 合并不会改判定结果, 但会改 wta_* 字段值。
#   保持两份独立, 免得后人误合并后把历史 wta_* 数值悄悄改掉。


def detect_markup_entry(i, arrs):
    """Markup 趋势判定 — 1:1 对齐参考实现 _detect_markup_entry。

    返回 dict:
        {
          "hit":        bool,   # 4 条判据是否全满足
          "score":      float,  # recent_above / confirm_days (对齐参考实现返回值)
          "ma50_gt":    bool,   # ① MA50 > MA200
          "cross":      bool,   # ② 近 10 日发生过金叉
          "sustained":  bool,   # ③ 最近 5 日 MA50 连续 > MA200
          "angle_ok":   bool,   # ④ MA50 近 5 日角度 >= 2%
          "angle_5d":   float,
          "above_days": int,    # 最近 5 日里 MA50 > MA200 的天数
          "ma50":       float,
          "ma200":      float,
        }
    """
    closes = arrs['closes']
    n = len(closes)
    ma50_arr = arrs['ma50']
    ma200_arr = arrs['ma200']

    # 参考实现: len(df) < max(ma_long=200, confirm_days) + 5 → None
    #           即至少 205 根 K 线 (200 日均线 warm-up + 5 日确认)
    if n < max(205, MARKUP_CONFIRM_DAYS + 5) or i < 205:
        return None

    ma50 = ma50_arr[i]
    ma200 = ma200_arr[i]

    # ① MA50 够到 MA200 (带容差, 口径统一见 helpers._ma50_reached_ma200)
    ma50_gt = _ma50_reached_ma200(ma50, ma200)

    # ② 近 lookback 日内发生过 MA50 上穿 MA200 (同样用 0.95 容差口径)
    cross = False
    lo = max(1, i - MARKUP_CROSS_LOOKBACK + 1)
    for j in range(lo, i + 1):
        if (not _ma50_reached_ma200(ma50_arr[j - 1], ma200_arr[j - 1])
                and _ma50_reached_ma200(ma50_arr[j], ma200_arr[j])):
            cross = True
            break

    # ③ 最近 confirm_days 日 MA50 连续够到 MA200
    above_days = sum(1 for j in range(i - MARKUP_CONFIRM_DAYS + 1, i + 1)
                     if _ma50_reached_ma200(ma50_arr[j], ma200_arr[j]))
    sustained = above_days >= MARKUP_CONFIRM_DAYS

    # ④ MA50 近 5 日角度 (参考实现: tail(6) 首尾变化率)
    ma50_5d_ago = ma50_arr[i - 5]
    angle = (ma50 / ma50_5d_ago - 1) * 100.0 if ma50_5d_ago > 0 else 0.0
    angle_ok = angle >= MARKUP_ANGLE_MIN

    hit = ma50_gt and cross and sustained and angle_ok

    return {
        "hit": hit,
        "score": float(above_days / MARKUP_CONFIRM_DAYS),
        "ma50_gt": ma50_gt,
        "cross": cross,
        "sustained": sustained,
        "angle_ok": angle_ok,
        "angle_5d": angle,
        "above_days": above_days,
        "ma50": ma50,
        "ma200": ma200,
    }


# ============================================================================
# 中间结果数据结构 —— 三个阶段门的"判定 + 打分 + 可读 detail"三合一
# ============================================================================
# 每个 gate 函数返回自己的 Verdict:
#   - score    : 该阶段的分数 (进 scores)
#   - detail   : 该阶段的 detail dict (进 accum_detail / markup_detail / ...)
#   - 其余字段 : 供 _resolve_stage 决定 stage / channel 用
#
# 规则下沉范式: **判定在生产侧算好, 渲染器只读不算**。
# (2026-11-03 教训: 渲染侧复刻条件必然漂移 —— 旧口径 45 只标 fallback1 的里只有 6 只真走)


@dataclass(frozen=True)
class WyckoffBase:
    """单根 bar 的共享基础量 —— 三个阶段门共用, 只算一次。"""
    i: int
    arrs: dict
    sub_events: Any            # set[str] | list[str]
    window: int
    period_label: str
    # 价格 / 均线
    p: float
    ma20: float
    ma50: float
    ma60: float
    ma200: float               # window(250) 均线 (i<199 退化 ma60)
    ma200_true: float          # 真 MA200 (rolling 200)
    ma200_gap: float           # Markup gap 基准 (真 MA200, i<199 退 ma60)
    ma50_prev: float
    ma200_prev: float
    ma50_5d_ago: float
    # 偏离度
    dev_ma20: float
    dev_ma60: float
    dev_ma200: float
    # 斜率 / 趋势
    slope_60: float
    trend_30: float
    # rally 口径: 从区间最低收盘价算起的涨幅 (2026-11-24 加)
    #   恒 >= 0, 表达不了「跌」→ 只能用于 fallback2 的**上涨**分支
    rally_60: float
    rally_30: float
    # 「已启动」门槛 (rally_60 / rally_30 的比较阈值) —— 随标的类型不同:
    #   个股 RALLY_START_MIN_PCT (5%) / ETF RALLY_START_MIN_PCT_ETF (2.5%)
    start_min_pct: float
    ma50_angle_5d: float
    ma_gap_pct_above: float
    is_uptrend: bool
    # 价格位置
    recent_low: float
    recent_high: float
    pos_pct: float
    # MA 金叉 / 持续上方
    golden_cross_recent: bool
    above_ma200: bool
    above_ma200_sustained: bool
    # 量能
    vol_shrink: bool
    vol_dry_3d_consecutive: bool


@dataclass
class AccumVerdict:
    """Accumulation 判定结果"""
    score: int
    detail: dict
    abc_pass: bool             # 严格 AND 门通过
    weak_hit: str              # 弱信号 A/B/C (实际拿到那 +1 分的是哪条)
    b_test_count: int
    stage_detail: str          # 'Accum_A' / 'Accum_B' / 'Accum_C' / ''
    # 供 factor_values 展示 (不在 detail 里, 因为 detail 是判定结果, 这些是输入量)
    period_low: float
    recent_20_low: Optional[float]
    vol_recent_avg: float
    vol_baseline_avg: float


@dataclass
class MarkupVerdict:
    """Markup 判定结果"""
    score: int
    detail: dict
    gate_strict: bool
    gate_weak: bool
    gate_extra: bool


@dataclass
class DistributionVerdict:
    """Distribution 判定结果"""
    score: int
    detail: dict
    start: bool                # 派发起点 (严格)
    weak: bool                 # 派发弱信号
    utad: bool                 # 派发起点 + UTAD 事件
    stage_detail: str          # 'UTAD' / ''


# ============================================================================
# 1) 基础量提取 —— 三个阶段门共享, 只算一次
# ============================================================================
def _extract_base(i, arrs, sub_events, window, period_label,
                  start_min_pct: float = RALLY_START_MIN_PCT) -> Optional[WyckoffBase]:
    """把判定要用的基础量一次算齐。

    返回 None = 该 bar 不参与判定 (越界)。

    ⚠️ 三种 MA200 的区别 (2026-11-03 修过 3 处混用 BUG, 别再搞混):
       ma200       = window(250) 均线 → dev_ma200 / MA 胶着 / fallback1 用
       ma200_true  = 真 MA200 (rolling 200) → Markup 金叉 / MA50 比值用
       ma200_gap   = Markup 判据统一基准 (i≥199 用真 MA200, 否则退 ma60)
    """
    closes = arrs['closes']
    n_bars = len(closes)
    if i < 1 or i >= n_bars:
        return None

    p     = closes[i]
    ma20  = arrs['ma20'][i]
    ma50  = arrs['ma50'][i]
    ma60  = arrs['ma60'][i]
    # ma200 = window 均线, 当 i < 199 时退化为 ma60
    ma200 = arrs['ma_window'][i] if i >= 199 else arrs['ma60'][i]
    # 2026-11-03 加: 真 MA200 (arrs['ma200'] = sliding_ma(closes, 200)).
    #   本项目的 "ma200" 变量是 window(250) 均线, 不是真的 200 日均线;
    #   而参考实现 WyckoffTradingAgent 的 ma_long=200 用的是 rolling(200).
    #   Markup 判定的 4 条判据全部要跟 MA200 比, 所以这里必须用真 MA200。
    ma200_true = arrs['ma200'][i]
    # 2026-11-03 修 BUG (MA 基准混用): ma_gap_pct_above / above_ma200 原来用 ma200
    #   (window=250 均线), 但同一组 Markup 判据里的金叉 / 持续上方用的是**真 MA200**
    #   → 同一个判定块里混了两个 MA200 源, 报告里也会出现「ma200_prev=真MA200
    #   而 ma200=250均线」这种同格两个基准的情况。
    #   统一改用真 MA200。warm-up (i < 199, MA200 还没满 200 根) 时退回 ma60,
    #   与 ma200 变量本身的降级策略一致。
    ma200_gap = ma200_true if i >= 199 else ma60

    dev_ma20  = (p / ma20  - 1) * 100 if ma20  > 0 else 0.0
    dev_ma60  = (p / ma60  - 1) * 100 if ma60  > 0 else 0.0
    dev_ma200 = (p / ma200 - 1) * 100 if ma200 > 0 else 0.0

    slope_60 = arrs['slope_60'][i]
    trend_30 = arrs['trend_30'][i]
    # 2026-11-24: rally 口径 —— 从「区间最低收盘价」算起的涨幅, 而非「固定起点前收盘价」。
    #   rally_60 = (close / min(close[-60:]) - 1) * 100, rally_30 同理 (30 根窗口)。
    #   语义: 区间内从低点起算的累计涨幅, 恒 >= 0 (跌势下为 0)。
    #   ⚠️ 恒 >= 0 → 表达不了「跌」→ 原 fallback2 的「跌势分支」恒假 → 已删。
    #      方向判定**全部**统一成 rally (is_uptrend / weak_A / fallback1 / fallback2),
    #      slope_60 / trend_30 只作为 factor_values 参考口径输出, 不再参与判定。
    rally_60 = arrs['rally_60'][i]
    rally_30 = arrs['rally_30'][i]

    recent_low  = arrs['rmin_l_pos'][i]
    recent_high = arrs['rmax_h_pos'][i]
    pos_pct = (
        (p - recent_low) / (recent_high - recent_low) * 100
        if recent_high > recent_low > 0 else 50.0
    )

    # MA 金叉 / 持续上方
    # 2026-11-03: ma200_prev / golden_cross_recent 统一改用**真 MA200** (arrs['ma200']),
    #   不再用 arrs['ma_window'] (window=250 均线) —— 跟 above_ma200_sustained 保持一致,
    #   也跟参考实现 WTA 的 close.rolling(200).mean() 一致。
    ma50_prev  = arrs['ma50'][i - 1]  if i >= 1   else ma50
    # 2026-11-03 修 BUG (MA 基准混用): else 分支原来退回 `ma200` (250 均线),
    #   但 ma200_prev 的正常分支是真 MA200 → 同一变量两个基准。
    #   统一退回真 MA200。
    ma200_prev = arrs['ma200'][i - 1] if i >= 200 else ma200_true
    # 2026-10-19 对齐 WTA: 当前 MA50 必须仍在 MA200 上方 (guard), 窗口 5→10 天,
    #   above_ma200_sustained 语义改为 MA50>MA200 (无容差), 与 markup_entry.py 路径统一
    golden_cross_recent = False
    # 2026-11-03 修 BUG: guard 原来比的是 250 均线 (ma200), 而循环体内用的是
    #   真 MA200 (arrs['ma200']) → guard 和被检条件不是同一个基准, 金叉被误挡。
    #   统一改用真 MA200。
    if i >= 2 and i >= 200 and ma50 > ma200_true:   # guard: 当前仍须在上方
        # 近 10 日内任一天发生金叉即 True
        for j in range(max(1, i - 9), i + 1):
            if (arrs['ma50'][j - 1] <= arrs['ma200'][j - 1]
                    and arrs['ma50'][j] > arrs['ma200'][j]):
                golden_cross_recent = True
                break

    confirm_days = 5
    # 2026-11-03 修 BUG: 原来比的是 250 均线 (ma200), 但同一组判据里的
    #   above_ma200_sustained / golden_cross_recent 用的是真 MA200。
    #   统一改用 ma200_gap (真 MA200, warm-up 退回 ma60)。
    above_ma200 = p > ma200_gap
    # 2026-11-03 修 BUG: 原来比的是 arrs['ma_long'] (= MA60!) 而不是 MA200.
    #   注释写"MA50 > MA200"但代码用 ma_long, 语义与注释不符 → 134/443 只候选票判定错误
    #   (含持仓 002415 海康威视). 现在改用真 MA200 (arrs['ma200']).
    if i >= 205:   # 需要 200 日均线 warm-up + 5 日确认窗口
        above_ma200_sustained = all(
            arrs['ma50'][j] > arrs['ma200'][j]
            for j in range(i - confirm_days + 1, i + 1)
        )
    else:
        above_ma200_sustained = above_ma200

    # 量能
    vol5  = arrs['vol5'][i]
    vol60 = arrs['vol60'][i]
    vol_shrink = vol5 < vol60 * VOL_SHRINK_RATIO if vol60 > 0 else False

    vol3  = arrs['vol3'][i]
    dist_confirm_days = 3
    vol_dry_3d_consecutive = (
        vol3 < vol60 * VOL_SHRINK_RATIO
        if vol60 > 0 and i >= 60 + dist_confirm_days
        else vol_shrink
    )

    # 2026-11-03 修 BUG (分母写错): ma50_angle_5d 原来分母是
    #   sum(closes[i-54:i-49])/5 —— 那是「5 天前的收盘均价」, **不是 MA50**。
    #   报告里印的公式却是 (ma50[i]/ma50[i-5]-1)*100, 公式和数值对不上。
    #   改成真正的 arrs['ma50'][i-5] (i>=54 保证 i-5>=49, 是完整 50 日均线)。
    ma50_angle_5d = 0.0
    ma50_5d_ago = 0.0
    if i >= 54:
        ma50_5d_ago = arrs['ma50'][i - 5]
        if ma50_5d_ago > 0:
            ma50_angle_5d = (ma50 / ma50_5d_ago - 1) * 100

    # 2026-11-03 修 BUG (MA 基准混用): ma_gap_pct_above 原来用 ma200 (window=250 均线),
    #   而同一组判据里的金叉 / 持续上方用真 MA200 → 同一 AND 门里两个 MA200 源。
    #   统一改用 ma200_gap (真 MA200)。
    ma_gap_pct_above = (p - ma200_gap) / ma200_gap * 100 if ma200_gap > 0 else 0.0

    # ⚠️ 阈值走 helpers.UPTREND_DEV_MA200_MIN (2026-11-23 用户拍板 -10 → -15),
    #   渲染侧 report_renderer.py 引用同一个常量 —— 别再在这里写死字面量。
    # 2026-11-24: 方向口径**统一成 rally** (从区间最低收盘价起算的涨幅)。
    #   is_uptrend = 「已从 60 日 + 30 日低点启动」且「离 MA200 不远」。
    #   ⚠️ rally 恒 >= 0 → 原来的 `trend_30 > -15` 恒真 → 已删 (无信息量)。
    #      原来的 `slope_60 > 0` (= 比 60 天前高) 在 rally 口径下的对应物是
    #      「已从 60 日低点启动超 RALLY_START_MIN_PCT%」—— 同一个语义, 同一份常量。
    is_uptrend = (
        rally_60 > start_min_pct
        and rally_30 > start_min_pct
        and dev_ma200 > UPTREND_DEV_MA200_MIN
    )

    return WyckoffBase(
        i=i, arrs=arrs, sub_events=sub_events, window=window, period_label=period_label,
        p=p, ma20=ma20, ma50=ma50, ma60=ma60,
        ma200=ma200, ma200_true=ma200_true, ma200_gap=ma200_gap,
        ma50_prev=ma50_prev, ma200_prev=ma200_prev, ma50_5d_ago=ma50_5d_ago,
        dev_ma20=dev_ma20, dev_ma60=dev_ma60, dev_ma200=dev_ma200,
        slope_60=slope_60, trend_30=trend_30,
        rally_60=rally_60, rally_30=rally_30, start_min_pct=start_min_pct,
        ma50_angle_5d=ma50_angle_5d, ma_gap_pct_above=ma_gap_pct_above,
        is_uptrend=is_uptrend,
        recent_low=recent_low, recent_high=recent_high, pos_pct=pos_pct,
        golden_cross_recent=golden_cross_recent,
        above_ma200=above_ma200, above_ma200_sustained=above_ma200_sustained,
        vol_shrink=vol_shrink, vol_dry_3d_consecutive=vol_dry_3d_consecutive,
    )


# ============================================================================
# 2) Accumulation 累积门
# ============================================================================
def _eval_accumulation(base: WyckoffBase) -> AccumVerdict:
    """累积门判定 + 打分 + detail。

    严格 AND 门 (base_low ∧ ma_gap ∧ volume) 命中 → +3, 再叠两个加分项 (事件 +2 / 短期均线 +1)。
    否则走弱信号 A/B/C (OR 关系, elif 链 → 只命中第一条) → +1。
    """
    i = base.i
    arrs = base.arrs
    p = base.p
    ma50 = base.ma50
    ma200 = base.ma200

    # 2026-10-17: 默认值, 防止 fallback 路径下 i<20 / i<30 时 UnboundLocalError
    period_low = 0.0
    recent_20_low = None
    vol_recent_avg = 0.0
    vol_baseline_avg = 0.0
    base_low_ok = ma_gap_ok = volume_ok = False
    b_test_count = 0
    c_ok = abc_pass = False

    if i >= 30:
        period_low = arrs['rmin_l_250'][i]
        base_low_ok = period_low > 0 and p <= period_low * ACCUM_BASE_LOW_MAX_MULT

        if ma200 > 0:
            # 「MA 胶着」口径统一在 helpers.ma50_long_gap_ok (上限 ACCUM_MA_GAP_MAX_PCT)
            ma_gap_ok = ma50_long_gap_ok(ma50, ma200)

        # 量比双窗: 长窗 20d/100d 优先, 短窗 10d/20d fallback (K 线 < 120 根)
        #   vol_recent_avg (近 20d 均量) / vol_baseline_avg (基线 100d 均量) = 缩量比
        #   K 线 < 120 根 fallback 短窗: vol10 (10d) / vol_ref_30_10 (20d)
        #   详报里看到的 "近 20d/基线 100d" 是 99% 走长窗的情况, 新股短 K 线才走 fallback
        if i >= 120:
            vol_recent_avg   = arrs['vol20'][i]              # 近 20d 均量
            vol_baseline_avg = arrs['vol_ref_120_20'][i]    # 基线 100d 均量 (i-120 ~ i-20, 长度 100)
        elif i >= 40:
            vol_recent_avg   = arrs['vol10'][i]              # 近 10d 均量 (fallback 短窗)
            vol_baseline_avg = arrs['vol_ref_30_10'][i]     # 基线 20d 均量 (fallback)
        else:
            vol_recent_avg = vol_baseline_avg = 0.0

        if vol_baseline_avg > 0 and vol_recent_avg / vol_baseline_avg < ACCUM_VOL_RATIO_MAX:
            volume_ok = True

        # B 阶段底部测试次数 — O(60) 有界常数
        if base_low_ok:
            start_j = max(0, i - ACCUM_B_TEST_LOOKBACK + 1)
            lows = arrs['lows']
            b_test_count = sum(
                1 for j in range(start_j, i + 1)
                if period_low > 0 and abs(lows[j] - period_low) / period_low <= ACCUM_B_TEST_TOL
            )

        if base_low_ok and i >= 20:
            recent_20_low = arrs['rmin_l_20'][i]
            if (recent_20_low >= period_low * ACCUM_C_LOW_RATIO
                    and vol_baseline_avg > 0
                    and vol_recent_avg / vol_baseline_avg < ACCUM_VOL_RATIO_MAX):
                c_ok = True

        if base_low_ok and ma_gap_ok and volume_ok:
            abc_pass = True

    # 2026-11-03: 弱信号 A/B/C 抽成具名变量。
    #   三条是 **OR 关系** (任一成立即 +1 分), 但执行上是 elif 链 → 只命中第一条。
    #   渲染器以前自己复刻这三个条件, 跟生产逻辑可能漂移 (跟 fallback 标签出错的教训同源),
    #   现在把**真实判定结果**下沉到 accum_detail, 报告直接读。
    has_accum_ev = any(e in base.sub_events for e in ('Spring', 'LPS', 'EVR'))
    # 2026-11-24: weak_A 的斜率条件换成 rally 口径 → `abs(slope_60) < 8`
    #   变成 `rally_60 < 8` (rally 恒 >= 0, abs 化简掉)。
    #   语义反而更准: 「从 60 日最低收盘价起算涨不到 8%」= **还在底部**, 不该叫启动。
    #   (旧口径的 `abs(slope_60) < 8` 是「横盘」的弱代理 —— 起点若在区间高点,
    #    起点后的回落会把斜率拉平, 于是一只已经涨了 15% 的票也会被判成「还在吸筹」。
    #    真实案例: 600885 宏发股份 20261105, 收盘 +1.49%、离 60 日低点 +15.31%,
    #    只因 slope_60 从 -9.23 跨到 -7.85 就从 Markup 翻成 Accumulation → 用户指出。)
    #   ⚠️ 用户明确要求 weak_A **不要额外加排除条件** —— 换口径就够了, 不加补丁。
    weak_A_ok = (base.rally_60 < ACCUM_WEAK_RALLY_MAX
                 and ACCUM_WEAK_POS_LO < base.pos_pct < ACCUM_WEAK_POS_HI
                 and has_accum_ev)
    weak_B_ok = (base.pos_pct < ACCUM_WEAK_POS_BELOW
                 and base.dev_ma200 < ACCUM_WEAK_DEV_MA200_MAX
                 and has_accum_ev)
    weak_C_ok = (base.pos_pct < ACCUM_WEAK_POS_BELOW
                 and base.dev_ma200 < ACCUM_WEAK_DEV_MA200_MAX
                 and len(base.sub_events) >= 1)
    # 实际命中分支 (elif 链语义: A→B→C 顺序, 只记第一条成立)
    weak_hit = ""
    if abc_pass:
        pass  # 严格 AND 门命中, 弱信号链根本没执行
    elif weak_A_ok:
        weak_hit = "A"
    elif weak_B_ok:
        weak_hit = "B"
    elif weak_C_ok:
        weak_hit = "C"

    # 2026-11-14: 两个加分项抽成具名变量 —— 报告要显示它们。
    #   原来这两个条件**只活在打分里**, 报告的「Accumulation 累积」表只列 AND 门 3 条 →
    #   score=6 用表里 3 条条件根本对不上账 (用户 2026-11-14 指出)。
    #   has_accum_ev 已在上面算好 (语义与原来的 any(...) 完全相同), 直接复用。
    event_bonus_ok = has_accum_ev
    short_ma_bonus_ok = base.dev_ma20 < 5 and base.dev_ma60 < 0

    score = 0
    if abc_pass:
        score += 3
        if event_bonus_ok:
            score += 2
        if short_ma_bonus_ok:
            score += 1
    elif weak_A_ok:
        score += 1
    elif weak_B_ok:
        score += 1
    elif weak_C_ok:
        score += 1

    stage_detail = ""
    if abc_pass:
        if b_test_count >= 3:
            stage_detail = 'Accum_C' if c_ok else 'Accum_B'
        else:
            stage_detail = 'Accum_A'

    detail = {
        "base_low_ok": base_low_ok, "ma_gap_ok": ma_gap_ok,
        "volume_dry_ok": volume_ok, "b_test_count": b_test_count,
        "c_stage_ok": c_ok, "pass_all": abc_pass,
        # 2026-11-14: 严格门通过后的两个**加分项** (事件 +2 / 短期均线 +1)。
        #   下沉到 accum_detail 是为了让渲染器**直接读**, 不自己复刻 (同 11-03 教训)。
        "event_bonus_ok": event_bonus_ok,
        "short_ma_bonus_ok": short_ma_bonus_ok,
        # 2026-11-03: 弱信号 A/B/C 真实判定 (OR 关系, 报告直接读, 渲染器不再复刻)
        #   weak_A_ok/weak_B_ok/weak_C_ok = 各条条件是否成立
        #   weak_hit                   = 实际拿到那 +1 分的是哪条 (A/B/C, 空 = 严格门已过或都没成立)
        "weak_A_ok": weak_A_ok, "weak_B_ok": weak_B_ok,
        "weak_C_ok": weak_C_ok, "weak_hit": weak_hit,
    }

    return AccumVerdict(
        score=score, detail=detail, abc_pass=abc_pass, weak_hit=weak_hit,
        b_test_count=b_test_count, stage_detail=stage_detail,
        period_low=period_low, recent_20_low=recent_20_low,
        vol_recent_avg=vol_recent_avg, vol_baseline_avg=vol_baseline_avg,
    )


# ============================================================================
# 3) Markup 主升浪门
# ============================================================================
def _eval_markup(base: WyckoffBase) -> MarkupVerdict:
    """主升浪门判定 + 打分 + detail。

    三层门:
      严格门 (main_strict) = 金叉 ∧ 持续在 MA200 上方 ∧ gap > 0.5% ∧ is_uptrend  → +3
      弱信号门 (main_weak) = 在 MA200 上方 ∧ gap > 0.5% ∧ is_uptrend            → +1
      加分线   (main_extra) = dev_ma20 > 5 ∧ 位置 > 60 ∧ is_uptrend             → +1 (独立 if)

    严格门与弱信号门**互斥** (先满足者生效); 加分线是**独立 if**, 可与弱信号叠加。

    ⚠️ 2026-11-06 起三层门**无条件**计算 (不管最终阶段是不是 Markup):
      原来只在 `stage == 'Markup'` 分支里算 → 非 Markup 票 (含 score=0 的 '?')
      的 channel 是空串 → 渲染器「Markup 三层门判定」表整块被跳过 → 读者看不到
      弱信号门 / 加分线各自成没成立 (实测 600089 特变电工: 日线 '?', 表里 4 项全 ❌,
      后面直接跳到 Fallback, 中间少一层可见性)。
      规则下沉: 判定在**生产侧**算好, 渲染器只读不算。
    """
    gate_strict = bool(
        base.golden_cross_recent and base.above_ma200_sustained
        and base.ma_gap_pct_above > MARKUP_GAP_PCT_MIN and base.is_uptrend
    )
    gate_weak = bool(
        base.above_ma200 and base.ma_gap_pct_above > MARKUP_GAP_PCT_MIN
        and base.is_uptrend
    )
    gate_extra = bool(
        base.dev_ma20 > MARKUP_EXTRA_DEV_MA20_MIN
        and base.pos_pct > MARKUP_EXTRA_POS_MIN
        and base.is_uptrend
    )

    score = 0
    if gate_strict:
        score += 3
        if 'SOS' in base.sub_events:
            score += 1
        if base.ma50_angle_5d >= MARKUP_ANGLE_MIN:
            score += 1
    elif gate_weak:
        score += 1
    if gate_extra:
        score += 1

    # 2026-11-03 加: 参考实现 Layer 2.5 的 Markup 判定 (4 条全满足)
    #   跟本项目原评分体系并行: 原评分算 score_Markup, 这里算独立的 hit 标志
    #   (产物只进 markup_detail.wta_*, 报告不展示这张表, 仅供人工排查)
    markup_wta = detect_markup_entry(base.i, base.arrs)
    markup_wta_hit = bool(markup_wta and markup_wta["hit"])

    detail = {
        "golden_cross_recent": base.golden_cross_recent,
        "above_ma200_sustained": base.above_ma200_sustained,
        "ma_gap_pct_above": base.ma_gap_pct_above, "ma50_angle_5d": base.ma50_angle_5d,
        # 2026-11-06 加: 三层门成立与否 (**无条件**计算, 不管最终阶段是不是 Markup)。
        #   渲染器靠它渲染「Markup 三层门判定」表 → 非 Markup 票也能看到
        #   弱信号门 / 加分线各自成没成立 (原来只在 Markup 时才渲染, 整块跳过)。
        "gate_strict": gate_strict,
        "gate_weak": gate_weak,
        "gate_extra": gate_extra,
        # 2026-11-03 加: 参考实现 Layer 2.5 的 Markup 4 条判据 + 判定依据
        #   (报告不展示这张表, 仅保留在 markup_detail 里供人工排查)。
        "wta_markup_hit": markup_wta_hit,
        "wta_ma50_gt_ma200": bool(markup_wta["ma50_gt"]) if markup_wta else None,
        "wta_cross_recent": bool(markup_wta["cross"]) if markup_wta else None,
        "wta_sustained": bool(markup_wta["sustained"]) if markup_wta else None,
        "wta_angle_ok": bool(markup_wta["angle_ok"]) if markup_wta else None,
        "wta_angle_5d": round(markup_wta["angle_5d"], 2) if markup_wta else None,
        "wta_above_days": markup_wta["above_days"] if markup_wta else None,
        "wta_ma50": round(markup_wta["ma50"], 4) if markup_wta else None,
        "wta_ma200": round(markup_wta["ma200"], 4) if markup_wta else None,
    }

    return MarkupVerdict(
        score=score, detail=detail,
        gate_strict=gate_strict, gate_weak=gate_weak, gate_extra=gate_extra,
    )


# ============================================================================
# 4) Distribution 派发门
# ============================================================================
def _eval_distribution(base: WyckoffBase) -> DistributionVerdict:
    """派发门判定 + 打分 + detail。

    严格 (distribution_start) = dev_ma200 > 30 ∧ 连续 3 日缩量        → +3 (+1 事件 +1 EVR)
    弱信号 (distribution_weak) = dev_ma200 > 15 ∧ 缩量 ∧ 有派发类事件  → +2 (+1 事件)

    ⚠️ 事件判定原来算了 3 次 any(...), 现在算 1 次 (行为不变)。
    """
    sub_events = base.sub_events
    has_dist_ev = any(e in sub_events for e in ('DistributionStart', 'UTAD'))
    has_evr = 'EVR' in sub_events

    start = base.dev_ma200 > DIST_START_DEV_MA200_MIN and base.vol_dry_3d_consecutive
    weak = (
        base.dev_ma200 > DIST_WEAK_DEV_MA200_MIN
        and base.vol_shrink
        and (has_dist_ev or has_evr)
    )

    score = 0
    if start:
        score += 3
        if has_dist_ev:
            score += 1
        if has_evr:
            score += 1
    elif weak:
        score += 2
        if has_dist_ev:
            score += 1

    utad = start and ('UTAD' in sub_events)

    detail = {
        "bias_200": base.dev_ma200,
        "bias_200_ok": base.dev_ma200 > DIST_START_DEV_MA200_MIN,
        "vol_dry_3d": base.vol_dry_3d_consecutive,
        "distribution_start": start,
    }

    return DistributionVerdict(
        score=score, detail=detail, start=start, weak=weak, utad=utad,
        stage_detail='UTAD' if utad else '',
    )


# ============================================================================
# 5) 选 stage + channel —— 主路径 + fallback 兜底链
# ============================================================================
def _resolve_stage(base: WyckoffBase, accum: AccumVerdict,
                   markup: MarkupVerdict, dist: DistributionVerdict):
    """三门打分 → 取 max → 落不到就走 fallback 链。

    返回 (stage, channel, scores)。

    ⚠️ channel 必须在**生产侧**定死 (2026-11-03 教训):
      渲染器以前靠"显示侧反推"猜通道 (读 factor_values 重算一遍条件),
      跟生产实际分支对不上 (旧口径: 45 只标 fallback1 的里只有 6 只真走 fallback1)。
    """
    scores = {
        'Accumulation': accum.score,
        'Markup': markup.score,
        'Distribution': dist.score,
    }
    channel = ""

    if max(scores.values()) > 0:
        stage = max(scores, key=scores.get)
        # 主路径内部再分: 严格 AND 门 / 弱信号 A-B-C / Markup 弱信号
        if stage == 'Accumulation':
            if accum.abc_pass:
                channel = 'main_strict'
            elif accum.weak_hit:
                channel = f'main_weak_{accum.weak_hit}'
        elif stage == 'Markup':
            # ⚠️ Markup 的**加分线是独立 if**, 不是 elif —— 可以和弱信号**同时**成立
            #   (score_Markup 累加)。所以 channel 允许多值, 用 "+" 连接。
            #   写成互斥单值会把「弱信号 + 加分线」误标成只有弱信号。
            _ch = []
            if markup.gate_strict:
                _ch.append('main_strict')
            elif markup.gate_weak:
                _ch.append('main_weak')
            if markup.gate_extra:
                _ch.append('main_extra')
            channel = '+'.join(_ch) if _ch else 'none'
        elif stage == 'Distribution':
            # 同理: UTAD 加分是独立 if, 可与 distribution_start 同时成立
            _ch = []
            if dist.start:
                _ch.append('main_strict')
            elif dist.weak:
                _ch.append('main_weak')
            if dist.start and dist.utad:
                _ch.append('main_extra')
            channel = '+'.join(_ch) if _ch else 'none'
    elif (base.rally_60 > base.start_min_pct
          and base.rally_30 > base.start_min_pct
          and base.dev_ma200 > FB1_DEV_MA200_MIN
          and _ma50_reached_ma200(base.ma50, base.ma200)):
        # 2026-11-24: 方向口径统一成 rally (从区间最低收盘价起算的涨幅)。
        #   4 项软条件: rally_60>5 + rally_30>5 (已从低点启动) + dev_ma200>-15% + MA50 够到 MA200。
        #   ⚠️ 原来的 `trend_30 > -5` 门槛 (2026-11-05 调的, 准确率 70.4%) 在 rally 口径下
        #      恒真 (rally_30 >= 0) → 无信息量 → 已删。
        #      原来那层的语义 (「别接跌狠的飞刀」) 改由 rally_30 > 5 承担 ——
        #      近 30 天也得从低点起来 5%+ 才算启动。
        stage = 'Markup'; scores['Markup'] = 1; channel = 'fallback1'
    elif _fb2_base(base):
        if base.rally_60 > base.start_min_pct and base.rally_30 > base.start_min_pct:
            # fallback2 → Markup: **从区间最低收盘价起算**的 60 日 + 30 日双向上
            # (2026-11-03: 加 slope_60 > 5 修 "60日跌但近30日反弹" 误判;
            #  实测拦住 000423 东阿阿胶 -10.18% / 002946 新乳业 -13.38%
            #        300357 我武生物 -8.96% / 688615 合合信息 -15.38%)
            # 2026-11-24 改口径: slope_60/trend_30 → rally_60/rally_30。
            #   旧口径基准是「固定起点前收盘价」(closes[i-60] / closes[i-31]),
            #   起点若在区间高点 → 起点后的回落会把涨幅吃掉, 明明从低点涨了 13% 却判成 -4.9%。
            #   新口径基准是「区间内最低收盘价」(rolling_min), 表达「从低点起算涨了多少」。
            stage = 'Markup'; scores['Markup'] = 1; channel = 'fallback2_markup'
        else:
            # ⚠️ 2026-11-24: 原来的「跌势 → Accumulation」分支 (slope_60 < -5 且 trend_30 < -5)
            #   在 rally 口径下**恒假** (rally 恒 >= 0) → 死代码 → 删除。
            #   「还在底部」的语义由 weak_A 承担 (rally_60 < 8 = 从 60 日低点涨不到 8%)。
            stage = '?'; channel = 'fb2_base_unresolved'
    else:
        stage = '?'; channel = 'none'

    return stage, channel, scores


def _fb2_base(base: WyckoffBase) -> bool:
    """fallback2 入口条件: 有活跃 sub_event + **已从 60 日低点启动**。

    2026-11-24 (方向口径统一成 rally):
      旧: 有 sub_event + |slope_60| > 5 (「60 日方向明确, 正负都行」)
      新: 有 sub_event + rally_60 > RALLY_START_MIN_PCT (从区间最低收盘价起算已启动)
      → rally 恒 >= 0, 没有「负方向」, 原入口的「正负都行」不再成立。
      → 原「跌势 → Accumulation」内部分支随之恒假 → 一并删除 (见 _resolve_stage)。

    历史 (2026-11-03 语义归属定案, 实测 462 只生产候选池):
      - 原始设计 (2026-07-25): "有 sub_event + |slope| > 5", 两个分支靠 slope 正负区分,
        **没有 trend_30 门槛**。
      - ⚠️ 原实现入口多了 `trend_30 > 5` → 内部分支 `elif trend_30 < -5` 永远进不去,
        "跌势 → Accumulation" 那条是死代码。2026-11-03 修: 入口去掉 trend_30 门槛。
    """
    return (len(base.sub_events) >= 1
            and base.rally_60 > base.start_min_pct)


def _resolve_stage_detail(base: WyckoffBase, stage: str,
                           accum: AccumVerdict, dist: DistributionVerdict) -> str:
    """定 stage_detail。

    顺序很关键: 累积门的 Accum_A/B/C 先定, **派发门的 UTAD 后定且覆盖**
    (两者同时成立时最终是 'UTAD') —— 跟重构前一致。
    """
    stage_detail = accum.stage_detail
    if dist.stage_detail:
        stage_detail = dist.stage_detail

    if not stage_detail and (stage == 'Accumulation' or accum.score > 0):
        sub_names = {e if isinstance(e, str) else e.get('name', '') for e in base.sub_events}
        if 'Spring' in sub_names:
            stage_detail = 'Accum_Spring'
        elif accum.b_test_count >= 3:
            stage_detail = 'Accum_B'
        elif any(n in sub_names for n in ('LPS', 'EVR')):
            stage_detail = 'Accum_A'
        else:
            stage_detail = 'Accum_Fallback'

    return stage_detail


# ============================================================================
# 6) 输出拼装 —— 数据契约 (渲染器直接读, 字段名/值语义一个字都不能改)
# ============================================================================
def _build_output(base: WyckoffBase, stage: str, channel: str, scores: dict,
                  stage_detail: str, accum: AccumVerdict, markup: MarkupVerdict,
                  dist: DistributionVerdict) -> dict:
    """把判定结果拼成渲染器的数据契约。"""
    max_score = scores.get(stage, 0)
    confidence = int(max_score / (sum(scores.values()) or 1) * 100)

    if stage == 'Distribution' and stage_detail == 'UTAD':
        stage_name = '派发/UTAD'
    elif stage == 'Distribution':
        stage_name = '派发'
    else:
        stage_name = _STAGE_NAMES.get(stage, '未知')

    sub_list = sorted(base.sub_events) if isinstance(base.sub_events, set) else list(base.sub_events)

    i = base.i
    arrs = base.arrs

    return {
        "stage": stage, "stage_name": stage_name, "stage_detail": stage_detail,
        "channel": channel,  # 2026-11-03: 实际命中通道 (main_strict/main_weak_X/fallback1/fallback2_*)
        # 2026-11-05 加: 判定强度档位 (strict/weak/extra_only/fallback/none)。
        #   ⚠️ 纯**标注**字段: 不参与任何判定, 只描述本次是走的哪一层门。
        #   由 (stage, channel) 唯一推出, 口径单一事实源在 helpers.stage_strength。
        #   报告渲染器只读不算 (规则下沉范式, 同 markup_entry_conditions)。
        "strength": stage_strength(stage, channel),
        "action": _STAGE_ACTIONS.get(stage, '—'),
        "confidence": confidence,
        "sub_events": sub_list, "sub_event_count": len(sub_list),
        "phase_progress": _phase_progress_map(stage, stage_detail, sub_list,
                                              accum.abc_pass, dist.start),
        "scores": scores,
        "accum_detail": accum.detail,
        "distribution_detail": dist.detail,
        "markup_detail": markup.detail,
        # 2026-10-17 加: 把判定用到的 24+ 个核心变量的实际值打包暴露
        # 方便用户自己手算验证 (报告里会渲染成"用到的 factor 实际值"表)
        "factor_values": {
            # ── 价格基准 ──
            "p": round(base.p, 4),
            # ── 均线 ──
            "ma20": round(base.ma20, 4), "ma50": round(base.ma50, 4),
            "ma60": round(base.ma60, 4), "ma200": round(base.ma200, 4),
            # 2026-11-03 加: 真 MA200 (200 日均线) — ma200 变量是 window(250) 均线,
            #   跟参考实现 WTA 的 rolling(200) 不是一回事. Markup 判据用真 MA200.
            "ma200_true": round(base.ma200_true, 4),
            # 2026-11-03 加: ma200_gap = Markup gap / above_ma200 的统一基准 (真 MA200,
            #   warm-up i<199 退回 ma60)。跟 "ma200" (window=250 均线) 区别见渲染器标签。
            "ma200_gap": round(base.ma200_gap, 4),
            # 2026-11-03 加: MA50 五日前的值 (ma50_angle_5d 的分母)
            "ma50_5d_ago": round(base.ma50_5d_ago, 4) if base.ma50_5d_ago > 0 else None,
            "ma50_ma200_ratio_pct": round(base.ma50 / base.ma200_true * 100, 2) if base.ma200_true > 0 else None,
            "ma50_prev": round(base.ma50_prev, 4) if (i >= 51 and base.ma50_prev is not None) else None,
            "ma200_prev": round(base.ma200_prev, 4) if (i >= 201 and base.ma200_prev is not None) else None,
            # ── 偏离度 ──
            "dev_ma20": round(base.dev_ma20, 2), "dev_ma60": round(base.dev_ma60, 2),
            "dev_ma200": round(base.dev_ma200, 2),
            # ── 斜率 / 趋势 (2026-11-24 起**不再参与判定**, 只作参考口径) ──
            #   方向判定已统一成 rally (见 factor_values 下一组) —— slope/trend 的基准是
            #   「固定起点前收盘价」, 会跟 rally 打架, 所以退出判定但保留数值供参考。
            "slope_60": round(base.slope_60, 2), "trend_30": round(base.trend_30, 2),
            # ── rally 口径 (2026-11-24 起是**唯一的方向口径**) ──
            #   从「区间内最低收盘价」起算的涨幅 → 表达「从低点起算涨了多少」
            "rally_60": round(base.rally_60, 2), "rally_30": round(base.rally_30, 2),
            # 「已启动」门槛 (随标的类型不同) —— 渲染器显示门槛时读这里, 不写死字面量
            "rally_start_min_pct": base.start_min_pct,
            "ma50_angle_5d": round(base.ma50_angle_5d, 2),
            "ma_gap_pct_above": round(base.ma_gap_pct_above, 2),
            "ma_gap_pct": round(abs(base.ma50 - base.ma200) / base.ma200 * 100, 2) if base.ma200 > 0 else 0,
            # ── 价格位置 ──
            "recent_low": round(base.recent_low, 4), "recent_high": round(base.recent_high, 4),
            "pos_pct": round(base.pos_pct, 1),
            # 2026-11-03 加: 活跃 sub-event 数 (fallback2 判定用 len(sub_events) >= 1)
            #   注意: 跟顶层 sub_event_count (历史累计 sub_list) 不是一回事
            "active_sub_event_count": len(base.sub_events),
            "active_sub_events": sorted(base.sub_events),
            # ── Accumulation 用 ──
            "period_low": round(accum.period_low, 4),
            "vol_recent_avg": round(accum.vol_recent_avg, 2),
            "vol_baseline_avg": round(accum.vol_baseline_avg, 2),
            # 量比窗口天数: 详报里直白显示 "近 20d / 基线 100d" 或 fallback "近 10d / 基线 20d"
            "vol_recent_days": 20 if i >= 120 else (10 if i >= 40 else 0),
            "vol_baseline_days": 100 if i >= 120 else (20 if i >= 40 else 0),
            "vol_ratio_accum": round(accum.vol_recent_avg / accum.vol_baseline_avg, 3) if accum.vol_baseline_avg > 0 else None,
            "b_test_count": accum.b_test_count,
            "recent_20_low": round(accum.recent_20_low, 4) if (accum.recent_20_low is not None and i >= 20) else None,
            # ── Distribution 用 ──
            "vol5": round(arrs['vol5'][i], 2), "vol60": round(arrs['vol60'][i], 2),
            "vol_shrink": bool(base.vol_shrink),
            "vol_dry_3d": bool(base.vol_dry_3d_consecutive),
            # ── Markup / Accum 共同用 ──
            "is_uptrend": bool(base.is_uptrend),
            "above_ma200": bool(base.above_ma200),
            "golden_cross_recent": bool(base.golden_cross_recent),
            "above_ma200_sustained": bool(base.above_ma200_sustained),
        },
        "signals": [
            f"{base.window}根斜率({base.period_label}): {base.slope_60:+.1f}%",
            f"MA20偏({base.period_label}): {base.dev_ma20:+.1f}%",
            f"MA60偏({base.period_label}): {base.dev_ma60:+.1f}%",
            # 2026-11-03: dev_ma200 的基准是 window(250) 均线 (ma200 变量), 不是真 MA200
            #   → 标签改成 MA250, 避免和 Markup 段的真 MA200 混淆
            f"MA250偏({base.period_label}): {base.dev_ma200:+.1f}%",
            f"{base.window//2}根位置({base.period_label}): {base.pos_pct:.0f}%",
            f"子事件: {','.join(sub_list) if sub_list else '无'}",
        ],
        "verdict": f"{stage_name} (置信度 {confidence}%)",
        "趋势_30日_pct": base.trend_30,
    }


# ============================================================================
# 编排层 —— 生产唯一入口
# ============================================================================
def wyckoff_judge(i, arrs, sub_events, window, period_label,
                  start_min_pct: float = RALLY_START_MIN_PCT):
    """威科夫阶段判定 — O(1) per call，使用 kline_arrays.build_kline_features() 返回的预算数组。

    参数:
        i:           绝对 K 线索引（0-based）
        arrs:        kline_arrays.build_kline_features() 返回的 dict
        sub_events:  该日期之前的 sub_events 名称集合（set[str]）
        window:      Wyckoff 回看窗口（与 arrs['window'] 一致即可）
        period_label: 'daily' / 'weekly'
        start_min_pct: 「已启动」门槛 (rally_60 / rally_30 的比较阈值)。
                      个股 RALLY_START_MIN_PCT (5%) / ETF RALLY_START_MIN_PCT_ETF (2.5%)。
                      2026-11-24 加: 低波品种 (ETF) 的 rally 分布整体左移
                      (实测 rally_60 中位 1.46% vs 个股 ~10%), 同一门槛对 ETF 相当于
                      个股的 p86 → 严到几乎不可能启动 → ETF 用更小的门槛。

    算法源: WyckoffTradingAgent/core/wyckoff_engine.py 1:1 搬运, 入参 kline_arrays
    预计算后所有滑动窗口操作变 O(1), 比 _judge_full 慢路径快 3800-10000x.

    2026-11-23 重构: 本函数退化为**薄编排层** ——
        _extract_base → _eval_accumulation/_eval_markup/_eval_distribution
                     → _resolve_stage → _build_output
    各阶段门可独立调用 / 单测; 判定口径与阈值**一字未改**。
    """
    base = _extract_base(i, arrs, sub_events, window, period_label, start_min_pct)
    if base is None:
        return None

    accum = _eval_accumulation(base)
    markup = _eval_markup(base)
    dist = _eval_distribution(base)

    stage, channel, scores = _resolve_stage(base, accum, markup, dist)
    stage_detail = _resolve_stage_detail(base, stage, accum, dist)

    return _build_output(base, stage, channel, scores, stage_detail,
                         accum, markup, dist)


# ============================================================
# phase_progress 映射: 经典 Wyckoff 子阶段 → 进度 0-100
# 2026-10-16: wyckoff_judge 唯一入口, 这里删了 wyckoff_stage 函数式 + _judge_full 慢路径
# ============================================================
PHASE_PROGRESS_MAP = {
    # Accumulation 子阶段 (经典 Wyckoff 4 阶段 A/B/C/D)
    ('Accumulation', 'Accum_A'):        20,   # 停止下跌
    ('Accumulation', 'Accum_B'):        50,   # 吸筹区间 (≥3 次测试底部)
    ('Accumulation', 'Accum_C'):        80,   # 测试成功 (准备 Spring)
    ('Accumulation', 'Accum_Spring'):   90,   # Spring 触发: 假跌破快速收回 → 即将主升
    ('Accumulation', 'Accum_Fallback'): 35,   # 阶段确认但无强信号 (放宽 fallback)
    # Markup 主升浪
    ('Markup', ''):                     100,  # 主升进行中
    # Distribution 派发子阶段
    ('Distribution', 'UTAD'):           30,   # 派发后上探前期阻力 (顶部信号)
}

def _phase_progress_map(stage, stage_detail, sub_events, accum_abc_pass, distribution_start):
    """经典 Wyckoff 子阶段 → phase_progress 0-100"""
    # 1. 优先用 stage_detail 精确映射
    if (stage, stage_detail) in PHASE_PROGRESS_MAP:
        base = PHASE_PROGRESS_MAP[(stage, stage_detail)]
    # 2. fallback: 阶段确认但 detail 空
    elif stage == 'Accumulation':
        base = 35  # fallback 中位
    elif stage == 'Markup':
        base = 100
    elif stage == 'Distribution':
        base = 60  # fallback 中位
    else:
        return 0   # stage = '?' 数据不足

    # 3. sub_event 加成 (Spring/SOS +10, LPS/UTAD +5, 其他 +2)
    bonus = 0
    for e in sub_events:
        if e in ('Spring', 'SOS'):
            bonus += 10
        elif e in ('LPS', 'UTAD', 'MarkupEntry', 'DistributionStart'):
            bonus += 5
        else:  # EVR, TrendPullback, Compression
            bonus += 2
    bonus = min(bonus, 20)  # 最多 +20

    # 4. 子条件加成
    if stage == 'Accumulation' and accum_abc_pass:
        bonus += 10
    if stage == 'Distribution' and distribution_start:
        bonus += 10

    return min(base + bonus, 100)
