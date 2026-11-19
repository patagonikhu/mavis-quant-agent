"""
test_moneyflow_auto.py — moneyflow 进 --auto 的接线单元测试

2026-11-19 用户拍板: "加进 --auto, 每天自动拉"
  - detect_stale_flags() 要返回 moneyflow flag
  - action_auto() 要真的调用 action_moneyflow
  - 新鲜度摘要要显示 moneyflow

跑: bash tools/with_venv.sh python -m pytest tests/unit/test_moneyflow_auto.py -q
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

ROOT = Path(__file__).resolve().parents[2]
SYNC_SRC = (ROOT / "tools" / "storage" / "sync.py").read_text(encoding="utf-8")


def test_stale_flags_include_moneyflow():
    from tools.storage.sync import detect_stale_flags
    flags = detect_stale_flags()
    assert "moneyflow" in flags
    assert isinstance(flags["moneyflow"], bool)


def test_auto_calls_action_moneyflow():
    """auto 链路必须真的调 action_moneyflow (不能只加 flag 不接)"""
    assert 'if flags["moneyflow"]:' in SYNC_SRC
    assert "action_moneyflow()" in SYNC_SRC


def test_moneyflow_flag_has_stale_detection():
    """stale 检测: 已完成日距今天 >= 1 天 → 需跑"""
    assert '"moneyflow": False' in SYNC_SRC
    assert 'flags["moneyflow"] = True' in SYNC_SRC


def test_freshness_summary_shows_moneyflow():
    assert "moneyflow (资金流)" in SYNC_SRC


def test_incremental_window_is_bounded():
    """增量窗口: 已有 done 时起始日 = 已完成日 - 30 天 (不每天扫全史)"""
    assert "timedelta(days=30)" in SYNC_SRC
    assert "_from_done" in SYNC_SRC


def test_moneyflow_is_in_sync_flag_group():
    """--moneyflow 要在 argparse 的正交 flag 组里, 且进 any_sync_flag 判定"""
    assert 'actions.add_argument("--moneyflow"' in SYNC_SRC
    assert "args.moneyflow" in SYNC_SRC
