"""wyckoff_stage_snapshot.py — 威科夫阶段判定快照 + 等价性对比 (2026-11-23)

用途: 对比任意两次运行的**威科夫阶段判定结果**, 证明判定零变化。

典型场景: 改 stage_factor.py / 调阈值 / 改渲染器前后的回归验证 ———
  ① 改前: --out /tmp/base_before.json
  ② 改后: --out /tmp/base_after.json
  ③ --compare /tmp/base_before.json /tmp/base_after.json
     → 判定摘要 (judgment_sha256) 全一致 = 判定零变化
     → factor 字段差异逐个列出 (能定位到具体哪个字段变了)

⚠️ 改判定口径必须**实测**跑这个, 不能靠"看着没变"。

快照分层 (体积可控):
  - **摘要层** (默认): 每只票 × 周期 (daily/weekly) 一个 series_sha256 (全量判定序列)
    + factor_values 逐字段摘要 (字段名 → 该字段全历史值序列的 hash)
    → 几十 KB 就能覆盖全市场, diff 命中时能定位到「哪只票、哪个字段」
  - **明细层** (--detail): 指定票输出逐 bar 明细 (stage/channel/scores/... 全量)

用法:
    # 基线
    bash tools/with_venv.sh python -m tools.batch.wyckoff_stage_snapshot --out /tmp/base_before.json
    # 重构后
    bash tools/with_venv.sh python -m tools.batch.wyckoff_stage_snapshot --out /tmp/base_after.json
    cmp /tmp/base_before.json /tmp/base_after.json && echo "✅ 逐字节一致"

    # 定位差异 (某只票出问题时)
    bash tools/with_venv.sh python -m tools.batch.wyckoff_stage_snapshot --out /tmp/d.json --detail 601339
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from tools.storage.store import DataStore  # noqa: E402
from tools.analysis.analysis_engine import AnalysisEngine  # noqa: E402

PERIODS = ("daily", "weekly")


def _h(obj) -> str:
    """任意可 JSON 化对象的稳定 sha256 (前 12 位)"""
    if obj is None:
        return "None"
    try:
        s = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        s = repr(obj)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]


def _series_digest(rows: list) -> str:
    """判定序列总摘要 (顺序敏感)"""
    payload = json.dumps(rows, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _row(seg: dict) -> list:
    """单 bar 的判定摘要行 (factor_values 收成一个 hash, 不留全量)"""
    return _judge_row(seg) + [_h(seg.get("factor_values"))]


def _judge_row(seg: dict) -> list:
    """单 bar 的**判定**摘要行 (不含 factor_values) —— 判定等价性用这个"""
    return [
        seg.get("stage"),
        seg.get("stage_name"),
        seg.get("stage_detail"),
        seg.get("channel"),
        seg.get("strength"),
        seg.get("confidence"),
        _h(seg.get("scores")),
        _h(seg.get("accum_detail")),
        _h(seg.get("distribution_detail")),
        _h(seg.get("markup_detail")),
    ]


def _fv_field_digests(seg_list: list[dict]) -> dict:
    """factor_values 逐字段摘要: 字段名 → 该字段全历史序列的 hash"""
    fields: dict[str, list] = {}
    for seg in seg_list:
        fv = seg.get("factor_values")
        if not isinstance(fv, dict):
            continue
        for k, v in fv.items():
            fields.setdefault(k, []).append(v)
    return {k: _h(v) for k, v in sorted(fields.items())}


def _sample_codes(con, limit: int) -> list[str]:
    """跨全市场步进采样 (避免只取到 ts_code 排序前段的一类票)"""
    all_codes = [r[0] for r in con.sql(
        "select distinct ts_code from read_parquet('data/history/daily/*.parquet') order by ts_code"
    ).fetchall()]
    if not all_codes:
        return []
    if limit >= len(all_codes):
        return all_codes
    stride = max(1, len(all_codes) // limit)
    picked = all_codes[::stride][:limit]
    return picked


def build_snapshot(codes: list[str], detail: bool = False) -> dict:
    store = DataStore()
    eng = AnalysisEngine()
    snap: dict = {}

    for code in codes:
        try:
            ctx = store.get_ctx(code)
        except Exception:
            continue
        if ctx is None or not getattr(ctx, "kline", None):
            continue
        dates = [r["trade_date"] for r in ctx.kline]
        res = eng.analyze_history(ctx, dates)

        per_period: dict[str, dict] = {}
        detail_rows: dict[str, list] = {}
        for period in PERIODS:
            segs = []
            for d, v in sorted(res.items()):
                raw = v.raw if hasattr(v, "raw") else {}
                wy = raw.get("wyckoff", {})
                p3 = wy.get("3period", {})
                seg = p3.get(period, {})
                if not seg:
                    continue
                segs.append(seg)
            if not segs:
                continue
            rows = [_row(s) for s in segs]
            judge_rows = [_judge_row(s) for s in segs]
            per_period[period] = {
                "n_bars": len(rows),
                "series_sha256": _series_digest(rows),
                # 判定摘要 (不含 factor_values) —— 判定等价性比这个
                "judgment_sha256": _series_digest(judge_rows),
                "fv_fields": _fv_field_digests(segs),
            }
            if detail:
                detail_rows[period] = rows

        entry = {"summary": per_period}
        if detail:
            entry["detail"] = detail_rows
        snap[code] = entry
    return snap


def compare(path_a: str, path_b: str) -> int:
    """对比两份快照 —— 判定等价性 + factor 字段差异定位"""
    a = json.loads(Path(path_a).read_text(encoding="utf-8"))
    b = json.loads(Path(path_b).read_text(encoding="utf-8"))
    ca, cb = set(a), set(b)
    judge_diffs, fv_diffs = [], {}
    n = 0
    for code in sorted(ca & cb):
        for period in sorted(set(a[code]["summary"]) & set(b[code]["summary"])):
            pa = a[code]["summary"][period]
            pb = b[code]["summary"][period]
            n += 1
            if pa["judgment_sha256"] != pb["judgment_sha256"]:
                judge_diffs.append(f"{code}/{period}")
            fa, fb = pa["fv_fields"], pb["fv_fields"]
            for k in set(fa) | set(fb):
                if fa.get(k) != fb.get(k):
                    fv_diffs.setdefault(k, []).append(code)

    print(f"对比: A={len(ca)} 只 / B={len(cb)} 只, 交集 {len(ca & cb)} 只, 票×周期 {n}")
    if ca - cb:
        print(f"  仅 A 有: {len(ca - cb)} 只")
    if cb - ca:
        print(f"  仅 B 有: {len(cb - ca)} 只")
    if judge_diffs:
        print(f"❌ 判定摘要不一致 {len(judge_diffs)} 处: {judge_diffs[:10]}")
        return 1
    print(f"✅ 判定摘要 (judgment_sha256) 全一致 —— {n} 个票×周期")
    if fv_diffs:
        for k, v in sorted(fv_diffs.items()):
            print(f"   factor 字段差异: {k} → {len(v)} 只票")
    else:
        print("✅ factor_values 逐字段摘要全一致")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--compare", nargs=2, metavar=("A", "B"), help="对比两份快照")
    ap.add_argument("--limit", type=int, default=200, help="跨市场采样只数 (0=全部)")
    ap.add_argument("--detail", nargs="*", default=None,
                    help="输出逐 bar 明细的票 (可指定, 缺省=全部明细)")
    ap.add_argument("--detail-all", action="store_true", help="所有票都输出明细")
    args = ap.parse_args()

    if args.compare:
        raise SystemExit(compare(*args.compare))
    if not args.out:
        ap.error("--out 必填 (或用 --compare A B)")

    import duckdb
    con = duckdb.connect()
    codes = _sample_codes(con, args.limit) if args.limit else _sample_codes(con, 10 ** 9)

    detail = bool(args.detail_all)
    detail_codes = set(args.detail or [])
    snap = build_snapshot(codes, detail=detail)

    if detail_codes:
        extra = sorted(detail_codes - set(codes))
        if extra:
            snap.update(build_snapshot(extra, detail=True))

    payload = json.dumps(snap, sort_keys=True, ensure_ascii=False, default=str)
    Path(args.out).write_text(payload, encoding="utf-8")
    h = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
    n_bars = sum(p["n_bars"] for e in snap.values() for p in e["summary"].values())
    print(f"快照: {len(snap)} 只票 / {n_bars} 条判定, {len(payload)} bytes, sha256={h}")
    print(f"写入: {args.out}")


if __name__ == "__main__":
    main()
