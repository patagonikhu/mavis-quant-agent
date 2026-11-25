# 威科夫 / Markup / fallback 判定体系

> 本文件是 `handbook/project-lessons.md` 的主题分册 (01-wyckoff.md)。
> 索引 (全 47 条一句话摘要) 见 [`handbook/lessons/README.md`](README.md)。
> 用法: **grep 查**, 不用通读 —— 提到具体话题先在这里搜关键词。

---


### WyckoffTradingAgent 参考实现的 MA 判定 (2026-11-03 查证)
Type: fact
> **摘要:** 参考实现里**没有** MA50≥MA200×0.95 这种容差; MA 判定是独立一层 (L2.5 趋势判定), 只在主路径漏斗后跑

**用户曾称参考实现里有 "ma50 >= ma200*0.95" 判断 —— 实测不存在。** 全仓库 grep 确认:
- `0.95` 只出现在 3 个无关地方: `sos_vol_quantile` (量能分位数) / `a_share_entry_research.py` 的
  `CONFIRMED_SIGNAL_PRIOR` (信号置信度权重) / `accum_weight * 0.95` (权重系数)。
  **没有任何一处是 MA 容差。**
- 参考实现有**两套**独立的 stage 判定, 别混:
  1. `core/wyckoff_structure.py::_infer_stage` (L252-264) — **结构判定, 完全不看均线**。
     Markup 唯一判据是 `last_close >= tr.resistance` (突破 TradingRange 阻力)。
     其余: spring/lps → Accum_C; 靠近支撑下 35% → Accum_B; 否则 Accum_A。
  2. `core/wyckoff_engine.py::_detect_markup_entry` (L1682-1732, Layer 2.5) — **趋势判定, 看均线**。
     4 条全满足才算 Markup:
       ① `ma_short(MA50) > ma_long(MA200)` — **严格比较, 无 0.95 容差**
       ② 近 lookback(=10) 日内发生过 MA50 上穿 MA200
       ③ 最近 confirm_days(=5) 日 MA50 连续 > MA200
       ④ MA50 近 5 日角度 ≥ `markup_ma_angle_min` = 2.0%
     配置在 `FunnelConfig` L321-324。
  两套结果合并: `stage_map = accum_stage_map.copy()` 再 `markup_symbols` 覆盖成 "Markup" (L2851-2853)。

**关键差异: 参考实现的 MA 判定是"独立的一层" (Layer 2.5), 不是 fallback。**
它跑在已过 L1/L2/L3 漏斗的池子上, 本身就是强过滤 —— 而我们的 fallback2 是"主路径分数全 0 时
的兜底", 两者地位完全不同, 不能直接照抄阈值。

**apply when:** 讨论威科夫 stage 判定 / fallback2 加严 / 对齐参考实现时。
兜底路径比参考实现的主判定层宽松是结构性的, 不只是阈值问题。

### 威科夫 Markup 判定对齐 WTA + fallback2 加严 (2026-11-03 落地, commit 0a16616)
Type: fact
> **摘要:** 生产 Markup 判定 = WTA L2.5 趋势判定 + fallback 加严, 已对齐 (0a16616), 别再自行推导

**做了什么:** 把 Markup 判定 1:1 对齐 WyckoffTradingAgent Layer 2.5 (`_detect_markup_entry`),
4 条判据全满足才算主升浪: ① MA50 > MA200(严格无容差) ② 近10日金叉 ③ 连续5日 MA50 > MA200 ④ MA50 近5日角度 ≥ 2.0%。

**关键: 修掉 3 处静默的 MA200 语义 bug** (注释写 MA200, 代码用别的):
- `above_ma200_sustained` 比较的是 `arrs['ma_long']` = **MA60** 而非 MA200 → 443 候选池 **134 只 (30%)** 判定错误 (含持仓 002415 海康威视)
- `golden_cross_recent` 用 `arrs['ma_window']` = **window(250) 均线** 而非真 200 日均线
- `detectors/markup_entry.py` 同样用 `ma_window`(250) → 688617 只上穿 250 日线、从未上穿真 200 日线却被判 True
**注意**: `arrs['ma_long']` 是 MA60 的 alias, `arrs['ma_window']` 是 250 日均线, `arrs['ma200']` 才是真 200 日均线。

**fallback2 加严**: 改前只要 `len(sub_events)>=1 + slope_60>5 + trend_30>5` 就判 Markup (完全不看 MA200/金叉),
改后额外要求通过 WTA 4 判据。实测 443 只生产候选池 **A→M 命中 10 → 4** (000333/300406/300488/603199)。
被砍的 9 只 MA50/MA200 全在 56.4%~94.7%, dev_ma200 全负, **无一站上 MA200**。

**验证手法 (可复用)**: 新增 `stage_factor.detect_markup_entry()` 与已有的 `detectors/markup_entry.py`
交叉验证 → **432/432 完全一致**, 证明 1:1 搬运无误。

**持仓影响**: 4 只原本靠宽松 fallback2 判 Markup 的被正确拦下 — 东方电缆(603606)/巴比食品(605338)/
我武生物(300357)/广东宏大(002683)。剩余 Markup 持仓 (001219/301101/601033/301109/002690) 均走主路径加分。

**apply when:** 讨论威科夫 stage / A→M 命中数 / MA200 相关判定时。
`markup_detail` 现含 `wta_*` 字段 (4 条判据布尔 + 实际值), 报告渲染「WTA Layer 2.5 判定」表。

### MA 容差口径统一到 helpers._ma50_reached_ma200 (2026-11-03, commit 40edb52)
Type: fact
> **摘要:** MA50/MA200 容差只认 `helpers._ma50_reached_ma200` 一个函数, 到处自己算必然漂

**做了什么:** 把 `ma50 >= ma200 * 0.95` 提取成共享 helper, 消除全链路口径分歧。

```python
# tools/factors/wyckoff/helpers.py (Section 3 顶部)
MA50_MA200_TOLERANCE = 0.95

def _ma50_reached_ma200(ma50, ma200, tolerance=MA50_MA200_TOLERANCE) -> bool:
    if ma200 is None or ma50 is None or ma200 <= 0:
        return False
    return ma50 >= ma200 * tolerance
```

**统一了 6 处调用点** (原先散落且两套口径并存):
- `stage_factor.py` fallback1 (L349)
- `stage_factor.py::detect_markup_entry` 判据 ①②③ (原严格 `>`)
- `detectors/markup_entry.py` (原严格 `>`) —— **两条 Markup 路径原本容差不同**
- `report_renderer.py` fallback1 复算 + 展示 (2 处)

**为什么必要**: 同一只票不同路径给出矛盾结论。实测 300406: MA50/MA200 = 96.6%
已过 95% 线, 但 WTA 表显示「MA50 未站上 MA200」❌ —— 因为 WTA 用严格 `>`。

**⚠️ 口径语义 (别搞混)**:
- `_ma50_reached_ma200` = **放宽**口径 (MA50 追到年线 95% 即算数)
- WTA 参考实现 = **严格** `MA50 > MA200`
- 参考实现跑在已过 L1/L2/L3 漏斗的池子 (本身强过滤), 本项目跑在财务初筛池,
  两者地位不同, 阈值不可直接照抄。

**实测影响**: A→M 命中 4 → 4 不变 (4 只命中票全走主路径, 不经 WTA 门槛);
但报告里 300406 的 WTA 判据 ① 从假 ❌ 变 ✅。两条 Markup 路径交叉验证 432/432 一致。

**apply when:** 任何涉及「MA50 是否够到 MA200」的判定 —— 别再手写 `* 0.95`, 一律走 helper。

### MA50/MA200 容差调参: 命中数对容差**非单调** (2026-11-03, 最终 0.90, commit aebcb00)
Type: rule
> **摘要:** 命中数对容差**非单调**, 调参必须实测扫描取值, 不能靠直觉 (2026-11-23 最终 0.85)

**最终值: `helpers.MA50_MA200_TOLERANCE = 0.85`** (2026-11-23 用户拍板; 0.95 → 0.90 见 commit aebcb00;
0.90 → 0.85 见本条)。6 处调用点全部跟随。

**完整调参轨迹 (443 只生产候选池实测, 2026-11-03)**:
| 容差 | A→M 命中 | M 总根数 |
|---|---|---|
| 0.95 | 4 (美的/九强/恒锋/九华) | 2289 |
| 0.90 | 3 (美的/恒锋/九华) | 2606 |
| 0.85 | 2 (美的/恒锋) | 2929 |
| 0.80 | 3 (美的/恒锋/中国电研) | 3068 |
| 0.75 | 5 (多出西麦食品 净利yoy+81.9%, 也放回巴比食品 净利yoy+2.28%) | 3107 |

**2026-11-23 定案 0.85 的实测 (3406 只候选池, 数据 20261123, 全市场扫描)**:
| 容差 | A→M 命中 | strict / loose |
|---|---|---|
| 0.90 | 10 | 4 / 6 |
| **0.85** | **9** | **4 / 5** |

差异集: **净掉 002642 荣联科技 1 只, 无新增**, 其余 9 只 (000729 燕京啤酒 / 002749 国光股份 /
301575 艾芬达 / 301618 长联科技 / 600885 宏发股份 / 601689 拓普集团 / 603004 鼎龙科技 /
603317 天味食品 / 688475 萤石网络) 命中集与阶段判定不变。

**⚠️ 荣联科技掉出的根因 (再次验证 m_ratio 效应, 不是 bug)**:
该票 MA50/MA250 = 0.8946 —— **tol=0.90 时 MA50 够不到 MA250 (阈值 6.98 > MA50 6.93),
tol=0.85 时够得到 (阈值 6.59)**。即 0.85 放宽让它**更早进 M**, 但 40 根窗口内 M 占比
撑破 V13 的 10% 上限 → 被当「反复 M」踢掉。**放宽反而掉票**, 跟 300406 九强生物
(tol=0.95 命中 / tol=0.90 被踢) 是同一个机制。

**⚠️ 两列方向相反 (核心洞察, 别混)**:
- **M 总根数随容差放宽单调增** (2289 → 3107) —— 放宽容差确实让更多 K 线被判 Markup
- **A→M 命中数非单调** —— V13 的 m_ratio 上限对 M 增量高度敏感:
  放宽容差 → 更多票在 40 根窗口内被判 M → m_ratio 撑破 10% → 被当"反复 M"踢掉

实测 300406 九强生物: tol=0.95 时 M数 3/40 (ratio 0.075) 过 V13;
tol=0.90 时 15/40 (ratio 0.375) 被踢。
另测 688128 中国电研在 tol=0.80 命中、0.90 掉出。

**另测: 股价/MA200 乖离门槛 (`ma_gap_pct_above`, 判 Markup 主路径用)** —
放宽 0.5% → 0% → -3% 也掉票 (4→3), 同理是 m_ratio 效应, 保持 0.5% 不动。

**两个不同的比值别搞混**:
- `ma50 >= ma200 * TOL` = **MA50/MA200** (均线追上年线的程度) ← 本次调的是这个
- `ma_gap_pct_above > 0.5` = **股价/MA200** (股价站上年线的乖离)

**apply when:** 调容差前必须先扫全档位看**两条曲线** (M 根数 + A→M 命中数) 而非单点;
命中数变少不一定是变严, 也可能是 m_ratio 效应踢掉了本来该留的票。

### fallback2 加严方向搞反: 兜底路径不该带主路径级门槛 (2026-11-03 修, commit c5cf58a)
Type: rule
> **摘要:** 兜底路径不该带主路径级门槛 —— 又漏又慢, 方向反了 (c5cf58a)

**用户指出: "fallback2 不对吧, 怎么比 WTA 还要严格呀" —— 完全正确, 上一版改错了。**

**根因:** fallback2 的定位是「主路径分数全 0 时的**兜底**」, 逻辑上必须比主路径宽松。
commit 0a16616 把 WTA Layer 2.5 的 4 条判据当 fallback2 门槛, 造成:
- **fallback2 变死代码**: 实测放行 **0 只** (入口条件过的 41 只全被 WTA 拦下)
- **语义倒挂**: 主路径宽松分支只要 `股价 > MA200`, fallback2 却要求
  `MA50够到MA200 + 金叉 + 连续5日 + 角度2%` —— 兜底比主路径还严

**根本差异**: 参考实现的 Markup 判定是**独立一层** (L2.5, 跑在已过 L1/L2/L3 漏斗的池子上),
我们的是「主路径 → fallback 兜底」串行链。**不能把独立层的门槛直接套到兜底路径上。**

**改法 (只修真 bug, 保持兜底性质)**: fallback2 判定 `slope_60 > -20` → `slope_60 > 5`
- 修掉的真 bug: 改前 fallback2 完全不看 60 日方向, 一只「60日跌15%、只是近30日反弹」的票
  也被判主升浪 (实测原 10 只命中里 4 只 60 日斜率为负)
- WTA 4 判据降级为**独立参考信号** (`markup_detail.wta_*` / 报告表格), 不参与判定

**三方案实测 (443 只候选池)**:
| 方案 | fallback2 条件 | 命中 |
|---|---|---|
| A 还原 | 入口 (无条件) | 10 (含 4 只斜率为负) |
| **C 当前** | **入口 + slope_60 > 5** | **6** |
| B 加 WTA | 入口 + WTA 4 判据 | 3 (fallback2 死代码) |

**apply when:** 任何"给 fallback / 兜底路径加严"的需求 —— 先确认**加严后的条件仍比主路径宽松**,
否则兜底就失去意义 (要么放行 0 只, 要么比主路径还严 = 语义倒挂)。
同理: 参考实现的**独立判定层** (跑在已过滤池子上) 不能直接套到我们的**兜底路径** (跑在全池子上)。

### fallback1/fallback2 的真实出处 (2026-11-03 从 .git/filter-repo 挖出)
Type: fact
> **摘要:** 出处从 `.git/filter-repo` 挖出来的, 别猜也别凭印象

**8-20 的 `init` 提交不是源头** —— 它是 filter-repo 改写后的结果。
原始 469 commits 完整保留在 `.git/filter-repo/fast-export.original` (init 提交信息里写了
"重置整个 commit history, force-push 后 remote 只看 1 init commit")。
**查历史方法**: `grep -n "关键词" .git/filter-repo/fast-export.original` (fast-export 是文本格式,
每条 commit 有 `data <unix_ts>` / `author` / commit message)。

**fallback1 诞生: 2026-07-25 16:04, commit "refactor: 威科夫 v4 完全对齐 WyckoffTradingAgent 3 大阶段"**
- 提交信息明写 "整体对齐度: v3 85% → v4 95%"
- Markup 判定分 3 档 (强信号 / 弱信号 / **弱 fallback**):
  - 强信号: MA50/MA200 金叉 + 持续 5 日 + gap > 0.5% + 上升趋势
  - 弱信号: 在 MA200 上方 + gap > 0.5% + 上升趋势
  - **弱 fallback: slope_60 > 0 + bias_200 > -15% + ma50 ≥ ma200*0.95** ← 就是现在的 fallback1
- **注意: v4 对齐的只是 3 大阶段框架, 没有"兜底路径"这个概念** —— 参考实现本身没有 fallback。

**fallback2 诞生: 2026-07-25 16:20, commit "fix: 周线威科夫 0 个 `?` 阶段 (18/18 全部识别)"**
- 起因是**用户报告 bug**: 特变电工周线 stage=? conf=0% (子事件 ['LPSY'] 周线触发率 < 1/只/年)
- 修法加了两个 fallback:
  - 弱信号 fallback 3: 大跌后低位 + 任何累积/派发类 sub_event → Accumulation
  - **弱信号 fallback 4 (避免 `?`): 有 sub_event + 明确趋势 (slope > 5 → Markup, slope < -5 → Accumulation)** ← 就是现在的 fallback2
- **fallback2 的设计动机是"消灭 ? 状态", 不是"识别主升浪"** —— 这是理解它的关键。

**2026-08-03 v5.10.66 加守卫**: "fallback Markup 也加 trend_30>-10 和 slope_60>-20 守卫
→ 防止大跌后死猫反弹触发 fallback Markup" —— slope_60 > -20 这个松阈值就是这么来的。

**apply when:** 讨论 fallback 语义时 —— fallback2 本质是**兜底消除"数据不足"**，
不是"主升浪的宽松定义"。所以它比 fallback1 松是**符合设计意图**的,
但今天 (commit c5cf58a) 收紧 slope_60 > 5 后它变成了"趋势确认路径", 语义已变。
如果要恢复原语义, 应该是恢复成 slope_60 > -20 或保留但重命名。

### fallback2 语义之争实测: 对 A→M 命中集零影响 (2026-11-03, commit a743e1c)
Type: fact
> **摘要:** 两种语义对 A→M 命中集**零影响**, 不用在这上面耗时间 (a743e1c)

**实测 462 只生产候选池 → 恢复原语义 (`slope_60 > -20`) vs 当前 (`slope_60 > 5`),
A→M 命中集合完全相同 (6 只: 000333/002683/300488/603199/605338/688128)。**

**原因: fallback1 在串行链里优先于 fallback2。** 分歧区 (-20 < slope_60 <= 5) 的票
(000333 美的 slope=+0.07 / 603199 九华 slope=+4.76) 全部走 **fallback1**,
根本轮不到 fallback2 判定。

→ **fallback2 的 slope 门槛怎么改, 都不会影响 /t-wyckoff-a2m 的命中数。**
  之前 c5cf58a 那次「收紧」对 A→M 扫描其实没有实质效果 (价值在于修正报告叙述 + 挡住 4 只历史误判)。

**4 只被挡住的「60日跌15%死猫反弹」**: 000423 东阿阿胶 -10.18% / 002946 新乳业 -13.38%
/ 300357 我武生物 -8.96% / 688615 合合信息 -15.38%。

### fallback2 的 Accumulation 分支是死代码 (2026-11-03 修, commit a743e1c)
Type: bug
> **摘要:** 已删; 留着只会让人以为它在起作用

**原始设计** (2026-07-25 commit「fix: 周线威科夫 0 个 `?` 阶段」) 原文:
> "弱信号 fallback 4 (避免 `?`): 有 sub_event + 明确趋势
>  (slope > 5 → Markup, slope < -5 → Accumulation)"

→ Markup/Accumulation 是**互斥双分支, 靠 slope 正负号区分**,
入口条件只有「有 sub_event + |slope| > 5」, **没有 trend_30 门槛**。

**Bug: 入口条件多了 `trend_30 > 5`**, 导致 `elif trend_30 < -5` (判 Accumulation)
**永远进不去** —— 这条分支从 8 月起就是死代码。

**修法:**
```python
fb2_base = (len(sub_events) >= 1 and (slope_60 > 5 or slope_60 < -5))
# Markup       : slope_60 > 5 and trend_30 > 5   (双向上)
# Accumulation : slope_60 < -5 and trend_30 < -5 (双向下 = 真跌势)
```
渲染器 `report_renderer.py` 的 fallback2 表同步 (Accumulation 分支条件加 `slope_60 < -5`)。

**apply when:** 任何"某条 if/elif 分支从没被执行过"的排查 — 先看**入口条件是否已经把
该分支的前提排除了**。分支写成互斥双分支时, 入口不能带其中任一分支的前提。

### fallback1 的完整来源与条件演变 (2026-11-03 考古定案)
Type: fact
> **摘要:** 已考古定案, 改动前先读这条

**fallback1 诞生: 2026-07-25 16:04, commit「refactor: 威科夫 v4 完全对齐 WyckoffTradingAgent 3 大阶段」**
提交信息明写 "整体对齐度: v3 85% → v4 95%"。
**引入时的原始代码** (blob 9c944a9a, tools/wyckoff.py L488):
```python
elif slope_60 > 0 and dev_ma200 > -15 and ma50 >= ma200 * 0.95:
    # 弱 fallback: 上升趋势 + 在 MA200 附近, 判 Markup 起点
    stage = 'Markup'
```

**⚠️ `ma50 >= ma200 * 0.95` 不是参考实现里的** —— 已复查参考实现:
`grep -rn "0\.95" core/` 只命中 3 处无关地方
(`sos_vol_quantile` 量能分位数 / `a_share_entry_research.CONFIRMED_SIGNAL_PRIOR` 置信度权重 /
`accum_weight * 0.95` 权重系数), **没有一处是 MA 容差**。
参考实现 `_detect_markup_entry` 用的是**严格 `MA50 > MA200`**, 无容差。
→ 这个 0.95 是**我们自己拍的**经验值, 提交标题「完全对齐」名不副实 (只对齐了 3 大阶段框架)。

**条件演变 (4 步)**:
| 时间 | 条件 | 依据 |
|---|---|---|
| 2026-07-25 | `slope_60>0 + dev_ma200>-15 + ma50≥ma200*0.95` | v4 重构, "在 MA200 附近判 Markup 起点" |
| 2026-08-03 v5.10.66 | `+ trend_30 > -10` | commit "威科夫阶段误判 + LPS 假信号": "fallback Markup 也加 trend_30>-10 和 slope_60>-20 守卫 → 防止大跌后死猫反弹触发 fallback Markup" |
| 2026-11-03 (40edb52) | `0.95` → `MA50_MA200_TOLERANCE` (现 0.90) | 口径统一, 数值可调 |
| 2026-11-03 (a743e1c) | 现状 | fallback2 Accumulation 分支修复, fallback1 不变 |

**同 commit 还把 fallback2 入口写成 `len(sub_events)>=1 and (slope_60>5 or slope_60<-5)`** —
即 fallback1 与 fallback2 在 v4/v5.10.66 时代是**紧挨着的两条 elif**, fallback1 在前。

**apply when:** 讨论 fallback1 语义 / MA 容差调参 / 「对齐参考实现」时。
记住: fallback1 的 4 项条件里, **3 项是我们自创的** (slope_60>0, dev_ma200>-15, 0.95容差),
只有 trend_30>-10 是 8-03 补的守卫。参考实现没有「弱 fallback」这个概念。

### Markup 判定准确度实测 (2026-11-03, 443 只生产池, 0 回测)
Type: fact
> **摘要:** 443 只生产池实测 (0 回测), 结论以此为准

**标签**: 判定日**过去** N 日涨幅 ≥ +3% (无未来函数; 数据截止 20261102)。
**随机基准线**: 全池正样本占比 **41.4%** (10日) / 42.1% (5日) / 44.2% (20日)。

| 路径 | 判定数 | 准确率(10日) | 召回率 | F1 |
|---|---|---|---|---|
| main | 4 | 25.0% | 1.2% | 2.4% |
| fallback1 | 45 | 57.8% | 32.5% | 41.6% |
| **fallback2** | 8 | **87.5%** | 8.8% | 15.9% |
| fb1+fb2 | 53 | 62.3% | 41.2% | 49.6% |
| 现有全部Markup | 57 | 59.6% | 42.5% | 49.6% |
| struct (WTA结构路径) | 34 | 67.6% | 28.7% | 40.4% |
| **struct∩trend** | 18 | **83.3%** | 18.8% | 30.6% |

**结论**: 现有 Markup 判定整体准确率 59.6% vs 基准 41.4% → **有信息量但不强**。
fallback2 (8 只) 和 struct∩trend (18 只) 准确率最高 (83-88%), 但**召回率极低** (9-19%)。
→ **fallback2 是"少而准"**, fallback1 是"多而杂"。

**关键洞察 (推翻了我之前的错误解释)**:
fallback1 不是"WTA结构路径的替身"。实测两条路径**几乎不重叠**:
- 结构路径判 34 只, 现有 fallback 判 53 只, **交集仅 5 只**
- fallback 认出的票 (青岛食品 slope+76% / 郑中设计 +69% / 中国石油 +27%)
  结构路径大多判「无箱体」—— 因为**它们已经涨了 20-76%, 不在箱体里**
→ fallback1 的真实功能 = **识别"已经启动的主升浪"**, 而结构路径 = **识别"刚突破的启动点"**
→ 两者是**时间轴上的互补**, 不是替代关系

**WTA `_infer_stage` 单独用有 47% 假突破** (34 只里 16 只趋势在跌) —— 因为它的 Markup 判据
只是 `last_close >= tr.resistance`, **不要求放量/大阳线**。对比 WTA 自己的 SOS 触发器:
`structure_breakout`(接近阻力) AND `enough_push`(当日涨幅≥6%) AND `enough_volume`(量比≥2.0)。
→ 移植必须用 SOS 口径, 不能直接搬 `_infer_stage`。

**持仓 11 只验证**: 7 只判 Markup 的**全部近 20 日上涨** (+7.7%~+69.6%);
2 只判 `?` (我武生物 trend30+10.9% / 基蛋生物 -14.5%) 方向存疑;
WTA 4 判据在持仓里**全 ❌** (MA50/MA200 78.7%~103.9% 都没稳定站上年线)。

**apply when:** 讨论 Markup 判定准确度 / fallback1 vs fallback2 取舍 / 结构路径是否值得接。
评估脚本已于 2026-11-23 删除 (一次性调参脚本, 结论已沉淀在本条) —— 需要复现时按本条方法重写。
结果存档 `docs/eval/markup-accuracy-20261103.txt`。
**注意**: 曾把 `closes[-1+n]` 当成"未来 n 日" (实际是过去), 标签方向写反过 —— 用前 n 日涨幅当标签时
必须用 `closes[-1-n]`。

### Markup 主路径只占 0.93% — 93% 的 Markup 判定靠 fallback 兜 (2026-11-03 实测)
Type: fact
> **摘要:** 93% 的 Markup 判定靠 fallback 兜 —— 优化主路径收益有限, 别在这上面使劲

**443 只生产候选池 (432 只有效), 最后一根 K 线:**

| stage | 只数 | 占比 |
|---|---|---|
| Accumulation | 341 | 78.94% |
| Markup | 57 | 13.19% |
| ? | 34 | 7.87% |

**Markup 内部通道拆分:**
| 通道 | 只数 | 占全池 | 占Markup |
|---|---|---|---|
| **main(主路径/默认判定)** | **4** | **0.93%** | **7.0%** |
| fallback1 | 45 | 10.42% | **78.9%** |
| fallback2 | 8 | 1.85% | 14.0% |

→ **「默认判定」几乎不触发, Markup 判定 93% 是 fallback 兜出来的。**

**主路径 5 档 (render 已按这个渲染, commit c980052):**
① 强信号 `golden_cross_recent AND above_ma200_sustained AND gap>0.5 AND is_uptrend`
② 弱信号 `above_ma200 AND gap>0.5 AND is_uptrend` (stage_factor L308)
③ 加分线 `dev_ma20>5 AND pos_pct>60 AND is_uptrend` (stage_factor L310)
④ fallback1 ④ 条件
⑤ fallback2 sub-event + slope>5 + trend_30>5

**主路径那 4 只**: 300864 南大环境 / 301109 军信股份 / 301603 乔锋智能 / 688628 优利德
→ 3 只走②弱信号, 1 只走③加分线。**全部 WTA 4 判据 ❌, 全部金叉 ❌**。

**apply when:** 讨论 Markup 判定 / 主路径有效性 / fallback 占比时。
评估脚本已于 2026-11-23 删除 (结论已沉淀在本条)。

### fallback1 的 trend_30 门槛: 实测数据 + 已定案为 -5 (2026-11-03 实测 / 2026-11-05 定案, commit d56c772)
Type: fact
> **摘要:** 门槛已定案为 -5 (d56c772), 别再改

**✅ 已落地**: 门槛 -10 → **-5**, 抽成常量 `FB1_TREND30_MIN = -5.0`
(`tools/factors/wyckoff/helpers.py`), 生产判定 + 报告渲染 + 8 个评估脚本三方共用。
**不要再提议调回 -10, 不要再在脚本里写死 -10。** 下面是当初的调参依据。

**⚠️ 之前记的 "12 只里 11 只近月在跌" 是错的** —— 生产候选池实测是 **63 只走 fb1, 其中 19 只 (30%) trend_30 < 0**。

**门槛定义**: `stage_factor.py::_resolve_stage` 的 fallback1 第 4 条件 (`trend_30 > FB1_TREND30_MIN`)。
`trend_30` = `(closes[i]/closes[i-31]-1)*100` (**31 根**, 不是 30) → 语义 "近 31 根最多跌 10%"。
**来源**: 2026-08-03 v5.10.66 commit, 原文 "fallback Markup 也加 trend_30>-10 ... 防止大跌后死猫反弹",
只验了 3 只票 (300308/300274/002371) → **-10 是拍脑袋的**, 从未量化过放行集合。

**交叉验证**: 复刻 fb1 4 条件 vs 生产 `wyckoff_judge` → **432/432 一致**, 集合完全相同 (63 只)。

**反事实 (标签 = 判定日过去 10 日涨幅 >=+3%, 无未来函数, 基准 19.2%)**:
| 门槛 | 放行 | 准确率(10日) | 召回率 | F1 |
|---|---|---|---|---|
| >-10 (当前) | 63 | 60.3% | 45.8% | 52.1% |
| **>-5** | 54 | **70.4%** | 45.8% | **55.5%** ← F1 峰值 |
| >0 | 44 | 72.7% | 38.6% | 50.4% |
| >5 | 30 | 76.7% | 27.7% | 40.7% |

**分组对照 (当前 63 只)**: `trend_30<0` 19 只 → 准确率(10日) 31.6%, **20日仅 5.3% (≈随机, 纯噪声)**;
`trend_30>=0` 44 只 → 10日 72.7%, 20日 75.0%。**在跌那 19 只贡献 30% 放行量但几乎全是噪声**。

**被挡掉的 14 只**: 13 只挡对 (在跌), 1 只误挡 (002289 宇顺电子 trend_30=-12.03 但过去 10 日 +8.08%)。

**对 A→M 无影响**: 6 命中里 3 只走 fb1 (000333 +1.69 / 300488 +2.97 / 603199 +3.51, trend_30 全为正);
另 3 只走 fb2 (自带 trend_30>5, 不受影响)。

**2026-11-05 定案落地 (commit d56c772)**: 门槛改 -5, 符号 `FB1_TREND30_MIN`。
**落地后实测**: AST 插桩真走 fb1 5 只 → **3 只**; 掉出 002745 木林森 / 002246 北化股份
(slope_60 +3.95 / +0.10 未达 fb2 入口 → 落 '?', 是**换通道/掉队**不是淘汰);
A→M 命中 6 只集合**完全不变**; 持仓 11 只 stage/通道**无一只改变**;
全部 Markup F1 5 日 44.0→44.4% / 10 日 49.1→49.7% / 20 日 62.7→63.6% (判定数 58→56)。
⚠️ **改 fb1 门槛时必须重跑**: AST 通道校验 + A→M + 持仓 11 只 + 全量 lint/pytest。
存档 `docs/eval/fb1-trend30-eval-20261103.txt` (旧门槛研究, 保留)。

### ⚠️ 定案: fallback1/fallback2 实际命中 — AST 插桩 (2026-11-03, **取代下面被否掉的说法**)
Type: bug
> **摘要:** 用 AST 插桩实测 fallback 命中, **取代下面被否掉的说法** (以本条为准)

**fb1 真触发 5 只, fb2 真触发 6 只, fb2_accum 0 只。** (AST 插桩捕获实际执行分支)

| 通道 | 只数 |
|---|---|
| main (主路径) | 373 |
| **fb1** | **5** |
| **fb2_markup** | **6** |
| fb2_base 进内部分支不满足→'?' | 32 |
| (else '?') | 16 |
| **fb2_accum** | **0** |

**fb1 那 5 只**: 300299 富春股份 / 301589 诺瓦星云 / 688097 博众精工 / 002430 杭氧股份 / 603209 兴通股份
**fb2 那 6 只**: 002683 广东宏大 / 301608 博实结 / 002956 西麦食品 / 603889 新澳股份 / 605338 巴比食品 / 688128 中国电研
**A→M 6 只**: 3 只走 fb2 (002683/605338/688128), 3 只走 main。

**⚠️⚠️ 教训 (最重要): 判定分支必须用 AST 插桩捕获, 不能读输出反推!**
我先前用「读函数返回的最终 scores, 再测 max(scores.values())>0」复刻通道, 得出
"fb1=0, fb2=0" 的**错误结论**。根因: 生产代码的 fallback 分支会**写回 scores**
(`stage_factor.py` L386/L393: `stage='Markup'; scores['Markup']=1`)
→ fallback 命中后返回的 scores 里 Markup=1, 但那是 **fallback 设的**。
→ 复刻因此把 fallback 票误判成 "走主路径"。
**输出里没有"判定当时"的信息, 只有插桩能给。**
脚本已于 2026-11-23 删除 (一次性 AST 插桩验证脚本, 方法记录在本条) —— 需要复现时按本条方法重写。
→ 顺带: 之前两次用"复刻 + 交叉验证 432/432"抓不到这类 bug, 因为复刻的**输入**就错了。

**渲染器标签确实不可信 (这条成立)**:
`report_renderer.py` L451-453 显示侧反推 `_fb2 = trend_30>5 and slope_60>5` (不要求 sub_event/分数为 0)。
→ 标 "fallback1" 的 45 只里只有 5 只真走 fb1, **40 只是主路径误标**;
   标 "fallback2" 的 8 只里 6 只真走 fb2, 2 只 (301101 明月镜片/002690 美亚光电) 误标。

**Markup 57 只的主路径细分**: 42 弱信号 + 4 加分线 + 0 强信号 + 11 只其实是 fb1/fb2。

**修正**: "fb1/fb2 从未触发" **错**; "Markup 全部主路径打的" **错** (11 只是 fallback)。
但 "fb1/fb2 近乎死代码" 仍**接近成立**: 触发率 11/432 = 2.5%。

**apply when**: 讨论 fb1/fb2 命中数/准确率/调参前, 必须用 AST 插桩口径, 别用复刻。
建议 (A) stage_factor 输出加 `channel` 字段, 渲染器直接读 (根治);
(B) 渲染器改判「主路径 3 分支」, 剩余才是 fallback (改动小)。
存档 `docs/eval/fb2-channel-eval-20261103.txt`。

---

### MA200 基准三分裂定案 (2026-11-03, commit e6cbdbe)
Type: fact
> **摘要:** MA200 基准有 3 种口径, 已定案 (e6cbdbe), 别混用

**项目里「MA200」这个词历史上指三个不同的东西**, 报告里混用会自相矛盾:

| 口径 | 变量 | 谁在用 |
|---|---|---|
| **window(250) 均线** | `arrs['ma_window'][i]`, factor_values `"ma200"` | fallback1 / Accumulation MA 胶着 / bias_200 (Spring/LPS/EVR/SOS 共用) |
| **真 200 日均线** | `arrs['ma200'][i]`, factor_values `"ma200_true"` | Markup 主路径 (金叉 / above_ma200 / MA gap) / MarkupEntry detector |
| **gap 基准** | `factor_values "ma200_gap"` = 真 MA200, warm-up (i<199) 退回 ma60 | ma_gap_pct_above / above_ma200 |

**报告标签规则**: fallback1 / Accumulation MA 胶着 / bias_200 那几行写 **MA250**;
Markup 段金叉 / MA gap 写 **MA200**。

**已修的 4 处 bug** (e6cbdbe): 金叉行混用真 MA200 prev + 250 日均线 current;
`ma50_angle_5d` 分母用 `sum(closes[i-54:i-49])/5` 而非 `arrs['ma50'][i-5]`;
MA gap 基准用 250 均线; 金叉 lookback 文案写 5 日但代码是 10 日。

**apply when:** 任何碰 MA 基准的改动 — 先问「这行该写 MA200 还是 MA250」。
新增 factor 字段: `ma200_true` / `ma200_gap` / `ma50_5d_ago`。
`ma200_prev` 已修真 MA200 (i>=200, 否则退回 ma200_true)。

### 规则下沉: markup_entry_conditions() 是 4 条判据唯一事实源 (2026-11-03, commit e6cbdbe)
Type: pattern
> **摘要:** `markup_entry_conditions()` 是 4 条判据**唯一事实源**, 改判据只改这一处

**反模式**: 渲染器从 `factor_values` / `markup_detail` 里挑几个字段自己手算判据。
→ 渲染器复刻 = 第二份实现 = 必然漂移 (金叉行就曾混用两个 MA200 源)。

**正解**: `tools/factors/wyckoff/detectors/markup_entry.py::markup_entry_conditions()`
返回 4 条判据**逐条结果** dict (ma50_reached / golden_cross / above_5d / angle_ok /
hit / lookback / pairs / above_days / angle / ma50 / ma200 / ma50_5d_ago / ma50_thr)。
`detect_markup_entry()` 只是它的薄封装 (返回 cond["hit"])。

渲染器 (`report_renderer.py::_wy_sub_events_md`) 直接 `from ... import markup_entry_conditions`
调用, **不手算**。

**apply when:** 任何"报告里要展示某判据是否满足"的需求 → 先在 detector 里加字段,
再让渲染器读。不要在渲染器里写 `if a > b and c < d`。
重构验证脚本已于 2026-11-23 删除 (逐根 176494 次对照的方法记录在本条)。

### 周期口径真源: 威科夫日线/周线 (2026-11-05 修 BUG 固化)
Type: pattern
> **摘要:** 威科夫日线/周线的真实周期口径有固定真源, 别自己重算 (2026-11-05 修 BUG 固化)

**报告「周线分析」段曾错显日线数据** (2026-11-05 修掉, commit 77016e3)。
根因: analysis dict 里**从来没有** `wyckoff_weekly` 顶层 key (它只是 RawContext 上的字段,
没进 raw), 所以 `s5.get("wyckoff_weekly") or s5.get("wyckoff")` 永远 fallback 到**日线**。
影响: 67 只样本 47% stage 不一致、53% strength 不一致 (600763 日线 Markup/extra_only,
周线真值 Accumulation/weak)。

**唯一真源**:
- 日线判定 = `raw["wyckoff"]`
- 周线判定 = `raw["wyckoff"]["3period"]["weekly"]`
- 周线 sub_events = `raw["wyckoff"]["sub_events_by_period"]["weekly"]`
- 周线 bars = `ctx.weekly` → `RenderData.weekly_kline`

**禁止写** `s5.get("wyckoff_weekly")` —— 该 key 不存在, 写了等于静默退回日线。
`analysis_result_signals.py` 是对的样板 (用 `p3 = wy_raw.get("3period")`)。

**apply when:** 碰报告里任何 "周线" 段的威科夫/阶段/强度取值时。
(原回归防线脚本 `_verify_weekly_period` 已于 2026-11-23 删除 —— 改周线口径后,
自己写个临时脚本做「报告 md ↔ 生产值」双向对账: 日线/周线各查 stage + 判定强度。)

### ⚠️ 陷阱: WyckoffStrategy.analyze() 是死代码, 口径跟生产不同
Type: bug
> **摘要:** 它的口径跟生产不同 —— **别用**, 生产走 AnalysisEngine

`WyckoffStrategy.analyze(ctx)` **没有任何生产调用** —— 全链路 (report_renderer /
t_analyze_one / t_analyze_all / factor_5y / batch_matrix /
caches/analysis) 都走 `AnalysisEngine.analyze_history()`。

两者子事件扫描口径不同:
- `analyze_history` 传 `precomputed_arrs` → detector 里 ma200 取 `arrs['ma_window']` (250 均线)
- `analyze()` 不传 → detector 内部 `sum(c[i-200:i])/200` (真 MA200)
→ 实测 67 只里 **1 只日线 + 8 只周线** 判定不同 (死路径更宽松, 多认出 EVR)。
例如 301109 周线: 死路径 Accumulation/weak, 生产 `?`/none。

**apply when:** 量化/验证威科夫判定时**必须走 analyze_history**。
我用 `WyckoffStrategy().analyze()` 写探针, 拿到的周线数是错的口径, 差点把错误数字
写进结论 (已修正)。这类"顺手调个类直接跑"的脚本, 动手前先 grep 确认它是否在生产链路上。

### 持仓威科夫事件是否"存在"先 grep 后回答 (2026-10-08 固化)
Type: rule
> **摘要:** 先 grep 再回答, 别凭印象说"有/没有"

**反例 (今天 600089 之后又翻车):**
- 用户问"持仓怎么最近一个威科夫子事件都没有"
- LLM 凭印象回答"持仓内威科夫事件没触发" — 这是错的
- 实际数据: 23 只持仓, 20+ 只持仓里 Spring×3, UTAD×4~14, LPS×4~18 满报告
- 用户问的"最近一个都没有"是 "今天新增触发", 不是 "历史结构"

**正确答案:**
- "持仓里**今天**有没有出现 Spring/UTAD/JAC 的**当日新触发**" — 今天缺,因为大盘阴跌没反转
- "持仓的**历史威科夫事件累计**" — 大量都在,详报里全有

**铁律:** 任何关于"持仓里 X 事件有没有" / "信号触发没触发" 类问题, 先 grep 数据再回答. 不要凭"今天底部信号列表里没有 X 就说没有". 

```
bash tools/with_venv.sh python -c "
import re, os
files = ...
for f in sorted(files):
    ...
    found = []
    for kw in [Spring, UTAD, LPS, JAC, ...]:
        n = re.findall(kw, content)
        if n: found.append(f'{kw}×{n}')
    print(code, name, found)
"
```

apply when: 用户问任何 "持仓/板块里事件/信号/触发是否存在" 类问题. 不凭印象, 先 grep.


### fallback2 的 slope_60 门槛放宽到 3: 5 年全市场回测, 零收益 (2026-11-05 固化)
Type: fact
> **摘要:** slope_60 > 5 放宽到 3 → 信号量 +0.5%, 命中率 **0.0pp**, 新增信号质量反而**低 1.5pp**; **别再提放宽**

**问题:** fallback2 入口是 `channel=='none' AND slope_60 > 5 AND trend_30 > 5 AND 有活跃子事件`。
`slope_60 > 5` 意味着「近 61 根净涨超 5%」, 看起来偏严 —— 放宽到 3 能不能多捞出真机会?

**回测方法** (一次性 judge 遍历同时算两套门槛; 脚本已于 2026-11-23 删除, 方法记录在本条):
- 全市场 5818 只 × 5 年 K 线 (1 次 SQL 载入 642 万行, 1.3s)
- 每只票 1 次 `build_kline_features` + 1 次 `scan_sub_events` 全段扫 → 每根 bar 调 `wyckoff_judge` (O(1))
- 滑窗复现 V13 (当前 Markup + 40 根内 M 占比 <10% + 单日涨跌 ≤20%)
- 转变日收盘买入 → 未来 30 天最大涨幅 / 到期涨幅
- **按 (股票, 转变日) 去重** —— 不去重会虚增样本量 (raw 101845 → unique 51460)

**结果** (去重后, 每「股票+转变日」算 1 笔):

| 集合 | n | 命中率(≥10%) | 最大涨幅均 | 到期均 | 负收益 |
|---|---|---|---|---|---|
| slope>5 (现状) | 51460 | 51.2% | +17.64% | +1.31% | 55.4% |
| slope>3 (放宽) | 51703 | 51.2% | +17.66% | +1.37% | 55.3% |
| **仅放宽新增** | 2652 | **49.7%** | +17.33% | +2.33% | 54.3% |

→ 信号量 **+0.5%**, 命中率 **-0.0pp**, 到期 **+0.06pp** (噪音级), 新增部分命中率**比现状低 1.5pp**。

**同期对照 (新增组 vs 同年现状组), Δ命中率:**
2021 +7.4 / 2022 +0.3 / 2023 -6.1 / 2024 +7.1 / 2025 -7.3 / 2026 **-11.4** pp
→ 年际无稳定方向 = 市场 beta 主导, 不是信号质量差异。2026 新增组差是因为**现状组 2026 本身也差 (41.4%)**。

**落到生产面的影响更小:**
- A→M 扫描器 548 只池内只有 **2 只**翻转, 命中 19 → 20 (+1 只)
- 新增那只 = 东方电缆, 形态质量存疑: `dev_ma200 = -18.73%` (MA200 缺口 14.5%), 末子事件 20260424 (129 根无新事件)
- 扫描器还有 PE / 质量 / 杠杆闸兜着 → 回测层面新增的 2652 笔几乎都到不了最终命中集

**结论: 不改。** 11-03 刚把门槛从 `-20` 收紧到 `5` (c5cf58a), 方向是对的 —— fallback2 是兜底路径,
不该带主路径级门槛, 但收紧方向 (排除弱反弹) 比放宽方向 (纳入弱反弹) 更符合兜底定位。

**附: 5 只采样会骗人** —— 早前 5 只样本上「新增 6 信号 → 命中率 100%」, 全市场真值是 **49.7%**。
调参结论**必须**全市场跑, 别拿小样本下结论 (同 lesson 04 第 15 条「逐只 diff 不能只看跑通了」同源)。

apply when: 有人 (包括 LLM 自己) 提议放宽 `slope_60` 门槛 / 调 fallback2 参数时 —— 引用本条结论,
**不要重跑回测**; 真要重跑, 按本条「回测方法」段落重建脚本 (~4 分钟)。

---

### MA50 容差口径收敛: 判定早就是共有的, **阈值计算**不是 (2026-11-16)

**现象**: 用户看报告里的「MA50 ≥ MA250 × 0.9」, 问「好几个地方都在用呀, 应该是个共有的方法吧」。

**审计结果** (改之前):

| 环节 | 状态 |
|---|---|
| **判定** (谁算「够到」) | ✅ 已共用 `helpers._ma50_reached_ma200` —— stage_factor / markup_entry / report_renderer 都走它 |
| **阈值计算** (门槛是多少) | ❌ 两处各算一遍: `markup_entry.py` (`ma_long × 容差`) + `report_renderer.py` (`ma200 × 容差`) → 改容差时报告显示的门槛可能跟代码用的不是同一个 |
| **eval 脚本** | ✅ 已收敛 (一次性 eval 脚本 2026-11-23 全部删除, 只剩生产 + 常驻 verify) |
| **「MA 胶着 ≤ 8%」** | ❌ 8 硬编码在 `stage_factor.py` 判定里 + 报告文字里各一份 |
| **default 参数** | ⚠️ `tolerance: float = MA50_MA200_TOLERANCE` 是 **def 时绑定** → 运行时改常量不生效 |

**改法**:
1. `helpers.ma50_reached_threshold(ma_long, tolerance=None)` —— 阈值**唯一算法**; 判定和展示都走它。
2. `_ma50_reached_ma200(..., tolerance=None)` —— **调用时**读常量 (不再是 def 时绑定)。
3. 「MA 胶着」也收敛: `ACCUM_MA_GAP_MAX_PCT = 8.0` + `ma50_long_gap_pct()` + `ma50_long_gap_ok()`。
4. eval 脚本改调共用方法; 死常量 `TOL = 0.90` 删除; 注释里不再写死具体数值。

**验收**: 重刷 4 份详报 (走该分支 / 不走 / 边界 / 换档) → **逐字节 diff 0 行** (重构不改任何数字);
新增 `tests/unit/test_ma50_tolerance.py` 10 条 (含「判定路径不许再出现写死的容差」grep 断言)。

**⛔ 通用教训**: **共用方法只做了一半 = 没共用**。
判定共用但阈值各算 → 改参数时两边会漂; 「同一口径」要连**判定 + 阈值 + 展示**三段一起收。

**⚠️ 附带坑**: `def f(x, tol=CONST)` 是 **def 时绑定** → 运行时改 `CONST` 不生效。
要运行时可改 → `tol=None` + 调用时读常量。同理, 改常量后**旧 .pyc 可能被复用**
(同长度 + 同一秒内改动 → mtime 秒级精度不够) → 测参数时先清 `__pycache__`。

**apply when**: 任何「同一个阈值散在多处」的场景; 任何调参试验 (改常量 → 跑 → 量影响)。

**相关代码:**
- `tools/factors/wyckoff/helpers.py::ma50_reached_threshold` / `_ma50_reached_ma200` / `ACCUM_MA_GAP_MAX_PCT`
- `tools/factors/wyckoff/detectors/markup_entry.py` (阈值走共用算法)
- `tools/render/report_renderer.py` (展示走共用算法 + 共用常量)
- `tests/unit/test_ma50_tolerance.py` (收敛回归测试)

---

### 容差 0.85 试验: 放宽不是「多抓票」, 是「提前抓」 (2026-11-16 实测, **未采纳**)

用户: 「MA50 ≥ MA250 × 0.9, 把 0.9 改成 0.85 试试」。

> ⚠️ **0.85 未被采纳** —— 生产口径仍是 **0.90**。用户要的是「看效果」,
> 不是「改口径」; 试跑 commit 当天已 revert (86cb2e6)。本条只留**实测数据**,
> 下次要调容差时直接看, 别重新踩一遍。
>
> ✅ **2026-11-16 用户定案: 保持 0.90**。

**实测 (3615 只候选池, 数据 20261116)**:
| 容差 | A→M 命中 | strict | loose |
|---|---|---|---|
| 0.90 (原) | 25 | 10 | 15 |
| 0.85 (试) | 20 | 9 | 11 |

**机制** (逐票诊断, 不是猜):
- 容差放宽 → MA50 更早「够到」MA200 → **提前进 Markup** → 40 根窗口里 M 根数暴增
  → V13 的「M 占比 < 10% (排除反复 M)」把它**反过来踢掉**。
  例: 600694 大商股份 首个 M 从 20261113 提前到 **20260914 (60 天)**, M 数 2/40 → 35/40。
- 反方向也有: 0.90 时末根还是 `?` 的边缘票, 0.85 提前进 M → 新命中
  (002557 洽洽食品 / 600600 青岛啤酒 / 600970 中材国际, 都是 strict 档)。

**结论**: 容差不是「宽严旋钮」, 是「**起点位置**旋钮」→ 命中数**非单调**。
调容差必须实测命中集变化, 不能看阈值大小推断效果。

**⚠️ 国电南瑞 600406 个案**: 日线进 M 时点**不变** (都是 20261116, 提前 0 天);
变的是**周线 MarkupEntry 消失** (0.90 触发 4 次 0313/0320/0327/0403 → 0.85 触发 0 次)
—— 容差放宽 → 金叉**提前** → 最近 10 根窗口内没有新的金叉 → 事件不触发。

**apply when:** 调 `MA50_MA200_TOLERANCE` / `FB1_TREND30_MIN` / `MARKUP_ANGLE_MIN` 这类阈值时。

---

### stage_factor 重构: 540 行巨型函数拆成 6 块 + 行为等价验证方法 (2026-11-23)

**背景**: 用户判断 `tools/factors/wyckoff/stage_factor.py` "复用性太差"。
根因: `wyckoff_judge` 是 **540 行巨型函数** (L114-653), 把「取基础数据 → 三阶段各自的门
→ 打分 → 选 stage → 拼输出」全揉在一起 → 任何一段逻辑都没法单独复用 / 单测。

**重构后结构** (阈值与判定口径**一字未改**):
| 部件 | 职责 |
|---|---|
| `_extract_base()` | 一次算完的共享基础量 → `WyckoffBase` (32 字段 dataclass) |
| `_eval_accumulation()` | 累积门 + 打分 + detail → `AccumVerdict` |
| `_eval_markup()` | 主升浪三层门 + 打分 + detail → `MarkupVerdict` |
| `_eval_distribution()` | 派发门 + 打分 + detail → `DistributionVerdict` |
| `_resolve_stage()` | 取 max + fallback 链 → (stage, channel, scores) |
| `_build_output()` | 渲染器数据契约拼装 |

`wyckoff_judge` 现在只是**薄编排层**。

**顺带消除的重复计算** (行为不变, 只是不再算两遍):
- ① Markup 三层门: 原来 L340/346/348 的**打分条件** 与 L442/446/449 的
  `gate_strict/weak/extra` 是**同一组表达式写了两遍** → 现在门先算, 打分读门的结果。
- ② Distribution 的 `any(e in sub_events for e in (...))` 原来算 3 次 → 算 1 次。
- ③ fallback1 的 `dev_ma200 > -15` 与 is_uptrend 的门槛是**同一个阈值**
  → 统一走 `helpers.UPTREND_DEV_MA200_MIN`。

**行为等价怎么证明** (可复用方法, 别再靠"看着没变"):
```bash
# 改前 / 改后各跑一次快照
bash tools/with_venv.sh python -m tools.batch.wyckoff_stage_snapshot --out /tmp/base_before.json
bash tools/with_venv.sh python -m tools.batch.wyckoff_stage_snapshot --out /tmp/base_after.json
bash tools/with_venv.sh python -m tools.batch.wyckoff_stage_snapshot --compare /tmp/base_before.json /tmp/base_after.json
```
实测 (199 只跨市场采样 × 全历史 = 425,666 条判定):
- ✅ **判定摘要 (`judgment_sha256`) 全一致** —— 387 个票×周期零差异
- 唯一差异: `factor_values` 的两个量能键改名 (见下)
- 报告层: 3 只详报逐字节 diff → 6 处差异**全是**那一行的标签文本, 数值完全相同

**⚠️ 陷阱 1: 命名规范 lint 扫的是 git diff 的「新增行」**
`tools/verify.py::l2_naming` 只对 **git diff 新增/修改的行** fail (历史遗留只 warn)。
→ **全文件重写 = 整文件都算「新增行」** → 原本挂着的历史违规全部变成「新增违规」必须处理。
本次因此把 `factor_values` 的两个量能键从「下划线+数字」改成 `vol5` / `vol60`
(生产侧 1 处 + 渲染器消费侧 1 处 + 报告展示文本)。
⚠️ **连注释里写旧键名都会被拦** —— 注释里也不能出现「小写+下划线+数字」。

**⚠️ 陷阱 2: `stage_factor.detect_markup_entry` 不能跟 `detectors/markup_entry.py` 合并**
两者 4 条判据**看着一样, 口径不同**:
- guard: 前者要求 i ≥ 205, 后者要求 i ≥ 210 (lookback + ma_long)
- `above_days`: 前者算最近 5 根**含当前根** (i-4..i), 后者**不含当前根** (i-5..i-1)
前者的产物只喂 `markup_detail.wta_*` (报告不展示, 仅供人工排查), 不参与 stage/channel/scores 判定。
→ 合并不会改判定结果, 但会改 `wta_*` 字段值。保持两份独立, 别让后人误合并。

**回归防线**: `tests/unit/test_stage_factor_gates.py` (20 条) —— 覆盖
三种 MA200 口径不混用 / is_uptrend 走共享常量 / 三层门独立计算 /
弱信号 elif 链只记第一条 / channel "+" 拼接 / fallback 写回 scores / 平局取 Accumulation。

**apply when:** 改 stage_factor.py、调威科夫阈值、改渲染器的威科夫段 —— 先跑快照对比再下结论。

---

### 追加实测: dev_ma200 门槛 -15 在**生产 A→M 扫描**层面的效果 (2026-11-23, 数据 20261123)

刷新 `docs/` 后拿到的**端到端**结论 (不是 3406 只池的中间口径):

| 项 | 结果 |
|---|---|
| 命中集变化 | **601689 拓普集团掉出** (转留档 ⚠️) / **600619 海立股份进来** (当日) |
| 命中总数 | **仍是 9** (strict 4 / loose 5) —— 一进一出, **总数不变** |
| 持仓 14 只 + blowout 3 只 | 判定**未变** (只有报告展示文本随门槛变) |
| 刷新前后 md 差异 | 55 份有变化: 53 份**仅展示文本** (vol5 标签 / -15 门槛), 2 份**判定相关** (就是上面那两只) |

⚠️ **又一个「阈值放宽 ≠ 多抓票」的实例**, 跟第 21 条 (MA 容差) 同源:
放宽 dev_ma200 → 更多票 is_uptrend 翻 True → 提前进 M → 40 根窗口 M 占比涨 →
**V13 的「M 占比 < 10%」反过来踢掉** → 总数不变, 只是换人。
→ **命中集非单调, 改阈值必须实测扫描比对, 不能推断。**

**apply when:** 动 `UPTREND_DEV_MA200_MIN` / `MA50_MA200_TOLERANCE` / `FB1_TREND30_MIN` /
`MARKUP_ANGLE_MIN` 任何一个之后, 必须跑 `python -m tools.batch.wyckoff_a2m_scan` 比对**命中集**
(不只是命中数), 并刷新 `docs/` (否则报告里的门槛文本与生产口径不一致)。

---

### rally 口径: **方向判定全部统一成「从区间最低收盘价起算」** (2026-11-24, 用户拍板)

**问题现场 (两轮, 用户各提一次)**:
1. 600885 宏发股份 20261104 当根判成 `'?'` (fb2_base_unresolved),
   而 11-03 / 11-05 都判 Accumulation —— 夹在中间的 11-04 反而落空。
2. 改完第一版后, **11-05 又从 Markup 翻成 Accumulation** —— 价格当天 +1.49% 却 M→A。
   用户原话: 「价格涨了, 反而 M 转 A 了, 这个就不对了」。

**根因不是某个阈值, 是「两套方向口径在打架」**:
| 口径 | 公式 | 基准 | 同一只票可以说 |
|---|---|---|---|
| `slope_60` / `trend_30` | `(p/closes[i-60]-1)*100` | **固定起点前收盘价** | 「横盘」(起点后的回落把斜率拉平) |
| `rally_60` / `rally_30` | `(p/min(closes[i-59..i])-1)*100` | **区间内最低收盘价** | 「已从底部启动」 |

600885 @11-05 实测: `slope_60 = -7.85` (跌得不多 → weak_A 成立 → 「还在吸筹」)
vs `rally_60 = +15.31` (从 60 日低点起来 15% → 「已启动」)。
**只因 slope_60 从 -9.23 跨到 -7.85 过了 -8 那条线, 阶段就从 M 翻成 A。**

**⚠️ 中间还走过一段弯路 (别重复)**: 第一版只把 fallback2 上涨分支换成 rally,
其余 4 处口径不动 → 结果 `weak_A` 用 slope、`fallback2` 用 rally, **同一只票两个指标打架**。
第二版给 weak_A 加「已启动就排除」的补丁 → 用户明确否掉: 「**weak_A 不要改**」。
**正解是把 slope/trend 从判定里彻底拿掉, 只留一个口径。**

**最终口径 (2026-11-24)** —— 方向判定全部看 rally, 一个常量 `RALLY_START_MIN_PCT = 5`:
| 判定点 | 旧 (slope/trend) | 新 (rally) |
|---|---|---|
| `is_uptrend` (Markup 三层门共同前置) | `slope_60>0 ∧ dev>-15 ∧ trend_30>-15` | `rally_60>5 ∧ rally_30>5 ∧ dev>-15` |
| `weak_A` (弱信号 A) | `abs(slope_60)<8 ∧ pos ∧ ev` | `rally_60<8 ∧ pos ∧ ev` (= 从 60 日低点涨不到 8% = **还在底部**) |
| `fallback1` | `slope_60>0 ∧ dev>-15 ∧ MA50 ∧ trend_30>-5` | `rally_60>5 ∧ rally_30>5 ∧ dev>-15 ∧ MA50` |
| `fallback2` 入口 | `\|slope_60\|>5` | `rally_60>5` |
| `fallback2` 上涨 | (原 slope/trend) | `rally_60>5 ∧ rally_30>5` |
| `fallback2` 跌势 → Accumulation | `slope_60<-5 ∧ trend_30<-5` | **删除** (rally 恒 ≥ 0 → 恒假 = 死代码) |

**三个必然后果 (机械替换的自然结果, 不是设计选择)**:
- `trend_30 > -15` / `> -5` 在 rally 口径下**恒真** (rally ≥ 0) → 无信息量 → **删除**
  (按「死代码立即删」原则, 不是留个恒真条件装样子)。
  ⚠️ 代价: 2026-11-05 那个 `FB1_TREND30_MIN = -5` (准确率 70.4% vs 60.3%) 随之作废 ——
  那层语义改由 `rally_30 > 5` 承担 (近 30 天也得从低点起来 5%+)。
- `slope_60 < -5 ∧ trend_30 < -5` **恒假** → fallback2 的「跌势 → Accumulation」分支删除。
  「还在底部」的语义由 `weak_A` 的 `rally_60 < 8` 承担 —— 更准, 因为 rally 直接测「离低点多远」。
- `slope_60 > 0` (= 比 60 天前高) 的 rally 对应物 = 「已从 60 日低点启动超 5%」,
  跟 fallback2 上涨分支**同一个常量** → 全系统一个「启动」口径, 不会再出现 A 路径说启动、B 路径说没启动。

**实现**:
- `kline_arrays.build_kline_features` 加 `rolling_min(closes, 60/30)` (现成的 O(n) 单调双端队列)
  → `rally_60` / `rally_30`; 边际成本 +8.8%。
- `helpers.py` 新增 `RALLY_START_MIN_PCT = 5.0` (唯一的方向门槛常量, 生产侧 + 渲染侧共用);
  删除作废的 `UPTREND_TREND30_MIN` / `FB1_TREND30_MIN` / `FB2_SLOPE_ABS_MIN` / `FB2_TREND_ABS_MIN`。
- `stage_factor._extract_base` 的 `is_uptrend` / `_eval_accumulation` 的 `weak_A` /
  `_resolve_stage` 的 fallback1 + fallback2 全部换 rally。
- 渲染器同步 (不改就会出现「报告说的不是代码判的」): is_uptrend 展示、weak_A 行、
  fallback1 表、fallback2 表、`_CH_LABEL` 标签全部换成 rally 口径 + 公式代入值。
- **残留清理 (2026-11-24 同日补)**: 判定链里 slope_60 / trend_30 **零残留**
  (只作为 factor_values 参考口径输出), 但顺手清掉 3 类非判定残留:
  ① 渲染器 `_c_slope_abs` / `_c_slope_raw` / `_c_trend_raw` + `_sl60` / `_tr30` /
  `_s60` / `_t30` + `c_i_60` / `c_i_31` —— 全部无引用 = 死代码 → 删 (命名规范第 5 条);
  ② 常量 `ACCUM_WEAK_SLOPE_ABS_MAX` → **`ACCUM_WEAK_RALLY_MAX`** (名字还带 SLOPE,
  判的却是 rally_60) → 改名;
  ③ `kline_arrays.py` / `stage_factor.py` 里「跌势分支仍用 slope_60/trend_30」的
  **过期注释** (那个分支 11-24 已删) → 改。
  → 逐字节 diff 验证: 600885 / 300476 / 002475 三份详报 **sha256 完全一致** (纯删除, 零行为变化)。

**验证**: `tools.verify` 全绿 (215 passed); 600885 @11-02~11-09 全判 Markup,
且 **11-03 起走主路径 `main_weak`** (不再靠 fallback 兜) —— rally 口径让信号更「正」。

**apply when:** 动 `is_uptrend` / `weak_A` / `fallback1` / `fallback2` / `RALLY_START_MIN_PCT`
任何一个之后 ——
① 跑 `python -m tools.batch.wyckoff_a2m_scan` 比对**命中集** (不只是命中数);
② 跑 3 只详报 + 逐字节 diff (1 只走 rally 分支 / 1 只不走 / 1 只边界);
③ 刷新 `docs/` (否则报告里的口径文本与生产不一致)。

---

### 「已启动」门槛按标的类型分档: ETF 用 2.5% (2026-11-24, 用户选「ETF 单独用更小门槛」)

**问题现场**: rally 口径上线后, **ETF 扫描命中从 3 只 → 0 只** —— 全被判成 `'?'`。

**根因**: rally = 从**区间最低收盘价**起算的涨幅, **波动率越低这个数越小**。
实测 rally_60 分布 (数据 20261124):

| 品种 | 样本 | p25 | 中位 | p75 | p90 |
|---|---|---|---|---|---|
| 个股 | 5652 | 0.27 | 2.85 | 7.02 | 14.82 |
| ETF | 1853 | 0.40 | **1.46** | 3.31 | **6.00** |

→ ETF 用个股那档 5%, 只有 **14%** 的 ETF 达标 (≈ ETF 的 p14) → 等于「几乎不可能启动」。
个股那边 5% 让 34.6% 达标 (= p65), **ETF 用 5% 是 p14 —— 门槛跟品种的分布完全脱节**。

**定 2.5% 的依据 (按分位对齐, 不是拍脑袋)**:
- 个股 5% → 34.6% 达标 → 个股 **p65**
- ETF 2.5% → 34.8% 达标 → ETF **p65** ✅ 同一分位
- (ETF 2.0% → p60 / 3.0% → p72, 都偏离 p65)

**⚠️ 命中数对门槛非单调 (第 3 次实例, 实测 1978 只 ETF, V13 严判)**:
| 门槛 | 5.0% | 3.0% | 2.5% | 2.0% | 1.5% | 1.0% |
|---|---|---|---|---|---|---|
| 命中数 | 0 | 2 | **2** | 2 | **3** | 2 |

1.5% 命中最多但是**孤峰** (1.0% 就掉一只, 159996) = 脆阈值 → 不选。
选 **2.5%**: 分位对齐 + 落在 2.0~3.0 的**稳定平台**。
→ **阈值要选稳定平台, 不选孤峰** (同 07-backtest 第 7 条纪律)。

**实现 (三个传递点, 一处真源)**:
```
helpers.RALLY_START_MIN_PCT = 5.0        # 个股
helpers.RALLY_START_MIN_PCT_ETF = 2.5    # ETF (分位对齐 p65)
  ↓ wyckoff_judge(..., start_min_pct=)
  ↓ base.start_min_pct
  ↓ factor_values['rally_start_min_pct']
  ↓ 渲染器 _start_min = fv.get('rally_start_min_pct')   # 只读不算, 不写死字面量
```
- **判定「是不是 ETF」用 `DataStore.get_etf_basic(code)`** (权威表),
  **不用代码前缀猜** —— 同 `analysis_result_signals.factor_history_lookback` 的口径。
- `analysis_engine.WyckoffStrategy.analyze_history` 选门槛;
  `batch/etf_wyckoff_a2m_scan.py` 直接传 ETF 门槛。

**验证**: `tools.verify` 全绿 (216 passed); ETF 扫描 **2 命中**
(159996 国泰中证全指家用电器ETF / 560030 汇添富中证800价值ETF), 详报 22/22 全 ✅;
个股报告显示 `rally_60 > 5%`, ETF 报告显示 `rally_60 > 2.5%` —— 门槛显示跟判定一致。

**⚠️ 这是唯一一处按标的类型分档的判定阈值 —— 别扩散**:
加新档位前先跑 rally 分布实测 (分布左移多少 → 门槛就降多少)。

**apply when:** 动 `RALLY_START_MIN_PCT_ETF` 之后 ——
① 重跑 `python -m tools.batch.etf_wyckoff_a2m_scan` 比对**命中集**;
② 刷 `docs/etf-wyckoff-a2m/` (门槛文本变了, 报告里的数字要跟着变)。

---

### MA200 容忍度统一成一个变量 (2026-11-25, 用户拍板)

**用户原话**: 「dev_ma200 > -15% 改成 -12%, MA50 ≥ MA250 × 0.85 改成 0.88,
另外我觉得这个是一样的吧, -12% 和 0.85, 能统一成一个变量么, 这样不用改两个地方」。

**用户是对的** —— 这两个门槛**互为补数**, 是同一句话的两种量法:

| 量法 | 公式 | 15% 时 | 12% 时 |
|---|---|---|---|
| 股价离年线多远 | `dev_ma200 = (p/ma250-1)*100` | `> -15%` | `> -12%` |
| MA50 追到年线多少 | `ma50 >= ma250 × (1 - X/100)` | `× 0.85` | `× 0.88` |

→ 统一成**一个** `helpers.MA200_TOLERANCE_PCT`, 两个常量由它派生:

```python
MA200_TOLERANCE_PCT = 12.0                                  # 唯一真源
UPTREND_DEV_MA200_MIN = -MA200_TOLERANCE_PCT               # = -12.0
MA50_MA200_TOLERANCE = 1 - MA200_TOLERANCE_PCT / 100       # = 0.88
```

**价值**: 以前改一个语义要动两个数字, 必然漂移 (跟「MA 容差口径统一」那条 lesson 同源病灶);
现在「离年线多远算数」只有一个定义, 改一处两条判定自动同步。

**实现要点**:
- `stage_factor.FB1_DEV_MA200_MIN` 是 `UPTREND_DEV_MA200_MIN` 的别名 (module 级求值) → 自动跟随 ✅
- `_ma50_reached_ma200()` 走 `ma50_reached_threshold()` → **调用时**读 `MA50_MA200_TOLERANCE` ✅
- 渲染器 3 处原来写死字面量: fallback1 表的 `dev_ma200 > -15%` / `fb_pass` 判定 /
  `_CH_LABEL` 的 fallback1 标签 —— 全部改成读常量。
  ⚠️ **`_CH_LABEL` 那处最隐蔽** (只影响标签文本, 不影响判定) → 「报告写的门槛跟代码用的不是同一个」。

**⚠️ 坑: cache 不会自动失效**:
`analysis_cache` 只存 `wy_stage` 一列, 过期判据是 `kline_hash` (最近 5 根 close + 长度)
→ **判定口径变了但 K 线没变 → hash 相同 → cache 里的旧 stage 被当成新鲜的继续用**。
→ 改判定口径后回测**必须重建 cache**, 否则测的是旧口径。

**回测口径 (2026-11-25 实测, 新旧参数对比)**:
```
--transition loose --all --days 20 --target 5 --stop 3
--trailing-activate 2 --trailing-drawdown 0.5
--partial-take-profit 2 --partial-size 0.5
--observe-activate 2 --observe-exit ma_break
--industry-leader-rank 3 --lookback 5 --workers 8
```
(样本 = cache 全市场 5788 只 → 行业双前三过滤后 **884 只**)

| 指标 | 旧 (-15 / 0.85) | 新 (-12 / 0.88) | 差 |
|---|---|---|---|
| 成交笔数 | 39,152 | 39,042 | -110 |
| **胜率** | **59.7%** | **59.6%** | -0.1pp |
| **均收益** | **+0.28%** | **+0.28%** | 持平 |
| 中位收益 | +1.00% | +1.00% | 持平 |
| 平均盈利 / 亏损 | +2.50% / -2.99% | +2.50% / -2.99% | 持平 |
| 平均持有 | 2.8 天 | 2.8 天 | 持平 |
| 止盈/止损/移动止损 | 23.0/62.9/13.9% | 23.0/62.9/13.9% | 持平 |

**结论: 收紧 3 个百分点对胜率/收益**「零影响」** —— 差值在噪声级内。
原因**: 这两个门槛只管「stage 是不是 Markup」的**准入** → 收紧 → 少认出 110 笔 A→M (0.3%)
→ 而被剔掉的那 110 笔胜率跟总体**一样** → 分布不变 → 胜率不动。
→ **说明当前市场里「股价离年线落在 -12%~-15% 之间」的票本来就少** (要么明确在涨, 要么破位更深)。

**a2m 生产扫描侧 (同一天, 全量 3404 票)**: 命中 **12 只 (strict 4 / loose 8)** —— **命中集 0 差异**,
跟旧参数**逐只一致** (000883/002896/300320/300416/300531/300576/300945/600563/603223/603515/688325/688981)。

⚠️ **回测口径 ≠ a2m 扫描口径** (别混):
| | a2m 扫描 | 回测 |
|---|---|---|
| 信号 | 当前 M + 40 根 M 占比<10% + 转折在 5 根内 (V13) | 前一日≠M 且当日=M (**无** M 占比过滤) |
| 前置 | ST / 亏损 / 数据陈旧 全剔 | **不剔** |
| 样本 | 3404 票 → 命中 12 | 5788 票 → 行业双前三 884 只 |

**apply when:** 动 `MA200_TOLERANCE_PCT` 之后 ——
① **重建 cache** (否则回测测的是旧口径) → `warmup_cache(full=True, batch_size=2000)`;
② 跑 a2m 全量扫描比对**命中集** (不只是命中数);
③ 刷全部 docs 详报 (门槛文本变了);
④ 回测要**新旧两套对比**, 单跑新的没法判断好坏。

**⚠️ 重建 cache 的两个坑**:
- `warmup_cache(full=False)` (即 `sync --cache`) **不会**重算旧口径的 stage —— 过期判据是
  `kline_hash`, 口径变了 hash 不变 → 永远判「不 stale」。必须 `full=True`。
- `full=True` 时 `batch_size` 必须 ≥ 该票 K 线根数 (1200+) 才一次算全, 否则只算最老一段。
  且 Phase1 把每只结果全存内存才写库 → 5788 只要分批 (本次 600 只/批, 4 并发, 共 ~12 分钟)。

**⚠️ 回测结果可信度自检 (2026-11-25 加)**:
改判定口径后 cache 是不是新代码算的, 必须验证 —— 抽 8 只票 × 8 个日期,
用当前代码 `analyze_history` 重算, 跟 cache 里的 `wy_stage` 逐条比对。
实测 64/64 一致 → cache 确实是新口径。

### 止盈止损放大: **必须连配套的小止盈参数一起放大** (2026-11-25 实测)

用户: 「止盈+5%/止损-3%, 改成 止盈+10%/止损-5% 再测一下」。
三组实测 (门槛固定 -12/0.88, 5 年, 行业双前三 884 只, 39,042 笔):

| 组 | 止盈/止损 | 小止盈参数 (partial/trailing/observe) | 胜率 | **均收益** | 中位 | 平均盈/亏 | 持有 | 止盈率 | 分批落袋 |
|---|---|---|---|---|---|---|---|---|---|
| A | +5/-3 | 2% / 2% / 2% | 59.6% | **+0.28%** | +1.00% | +2.50%/-2.99% | 2.8d | 23.0% | 45.7% |
| B | +10/-5 | **2% / 2% / 2%** | **71.4%** | **+0.20%** | +1.00% | +2.24%/-4.91% | 4.2d | 9.2% | **69.2%** |
| C | +10/-5 | **5% / 5% / 5%** | 52.3% | **+0.46%** | +2.50% | +5.25%/-4.79% | 6.8d | 16.9% | 44.3% |

**B 组是「假胜率」** —— 胜率 71.4% 最高, **均收益反而最低 (+0.20%)**。
原因: 止盈放大到 +10% 但分批止盈还是 +2% → **69.2% 的票在 +2% 就卖一半**, 剩下仓位止损移到成本价
→ 收益被摊平成「赚 2% 就走」(中位收益 +1.00%, 跟 A 组一模一样 → 绝大多数票**根本没走到 +10%**)。
止盈率从 23.0% 塌到 9.2% 就是证据。

**C 组 (三组一起放大) 均收益最高 +0.46%** (比 A 高 64%), 代价是胜率掉到 52.3%。

**怎么选** (别只看胜率):
| | 盈亏平衡胜率 | 实测胜率 | 超出 |
|---|---|---|---|
| A (+5/-3) | 3/(3+5) = **37.5%** | 59.6% | +22.1pp |
| B (+10/-5) | 5/(5+10) = **33.3%** | 71.4% | +38.1pp |
| C (+10/-5) | 5/(5+10) = **33.3%** | 52.3% | +19.0pp |

B 按「超出平衡线」看着最好, 但**均收益是最终裁判** (它把胜率×盈亏比×持有期全折算进去了) → **C 最优**。

**铁律: 止盈目标放大时, `partial_take_profit` / `trailing_activate` / `observe_activate`
必须按同比例放大** —— 否则策略实际退化成「赚 2% 就跑」, 止盈设得再高也没用。

**✅ 2026-11-25 用户拍板: C 组已固化为 `batch_backtest.py` 的默认参数**
(target 10 / stop 5 / trailing-activate 5 / partial-take-profit 5 / observe-activate 5;
`partial-size 0.5` + `trailing-drawdown 0.5` + `observe-exit ma_break` 不变)。
固化后**不带 flag 重跑全量回测, 与显式传参的 C 组逐项一致**:
39,042 笔 | 胜率 52.3% | 均收益 +0.46% | 中位 +2.50% | 平均盈/亏 +5.25%/-4.79% | 持有 6.8 天。
⚠️ `backtest_blowout.py` (业绩暴增季报, 另一套信号) **未改** ——
它调模拟器时**没传**三个小止盈参数 (只有固定止盈止损), 只改 target/stop 会变成 B 组那种假胜率。



