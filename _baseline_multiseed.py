"""多 seed 测量参考策略（启发式专家）在 116 张牌墙下的策略质量，用于给 v3 验收线定标。

用法：python _baseline_multiseed.py [episodes]
"""
from __future__ import annotations

import json
import sys

from evaluate import run_strategy_quality
from train_dqn import HeuristicRlcardAgent

EPISODES = int(sys.argv[1]) if len(sys.argv) > 1 else 150
SEEDS = [0, 1, 2, 3]
KEYS = ["agree_top1", "agree_top3", "ting_turn_ratio", "avg_first_ting_step",
        "dianpao_rate", "zimo_win_rate", "ron_win_rate", "zhong_discard_count"]

rows = []
for s in SEEDS:
    r = run_strategy_quality(HeuristicRlcardAgent(seed=s), EPISODES, s)
    rows.append({k: r[k] for k in KEYS})
    print("seed=%d %s" % (s, {k: round(r[k], 4) for k in KEYS}), flush=True)

agg = {}
for k in KEYS:
    vals = [x[k] for x in rows]
    mean = sum(vals) / len(vals)
    var = sum((v - mean) ** 2 for v in vals) / len(vals)
    agg[k] = {"mean": mean, "std": var ** 0.5, "min": min(vals), "max": max(vals)}

out = {"model": "heuristic-expert", "episodes": EPISODES, "seeds": SEEDS,
       "per_seed": rows, "aggregate": agg}
with open("reports/v3_expert_baseline_multiseed.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print("aggregate:", json.dumps({k: {kk: round(vv, 4) for kk, vv in agg[k].items()} for k in KEYS}, ensure_ascii=False))