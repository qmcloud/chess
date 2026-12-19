"""听牌上限探针：一个「只求最快听牌」的贪心策略，用于检验 v3 验收线
ting_turn_ratio >= 0.30 在 116 张牌墙下是否可达（参考策略实测约 0.20）。

用法：python _ting_ceiling.py [episodes]
"""
from __future__ import annotations

import json
import sys
from collections import OrderedDict

from evaluate import run_strategy_quality, _hand_from_obs, _merged_discards_from_obs
from hzmj import tile as T
from hzmj.game import ting_analysis


class TingFirstAgent:
    """每步选「打出后即听牌」的牌；否则选打出后向听数最小的牌。"""

    def eval_step(self, state):
        hand = _hand_from_obs(state["obs"])
        merged = _merged_discards_from_obs(state["obs"])
        legal = list((state.get("legal_actions") or OrderedDict()).keys())
        best_aid, best_key = None, None
        for aid in legal:
            t = T.INDEX_TO_TYPE.get(aid)
            if t is None or hand.get(t, 0) <= 0:
                continue
            h2 = dict(hand)
            h2[t] -= 1
            if h2[t] <= 0:
                del h2[t]
            ta = ting_analysis(h2, merged)
            key = (0 if ta.get("is_ting") else 1, ta.get("xiangting", 99),
                   0 if t != T.ZHONG else 1, -len(ta.get("useful_tiles", [])))
            if best_key is None or key < best_key:
                best_aid, best_key = aid, key
        if best_aid is None:
            aid = legal[0]
        else:
            aid = best_aid
        return aid, {}


EPISODES = int(sys.argv[1]) if len(sys.argv) > 1 else 150
rows = []
for s in [0, 1, 2]:
    r = run_strategy_quality(TingFirstAgent(), EPISODES, s)
    rows.append({k: r[k] for k in ("ting_turn_ratio", "avg_first_ting_step",
                                   "dianpao_rate", "zhong_discard_count")})
    print("seed=%d %s" % (s, {k: round(v, 4) for k, v in rows[-1].items()}), flush=True)
mean = sum(x["ting_turn_ratio"] for x in rows) / len(rows)
print("ting-first mean ting_turn_ratio = %.4f" % mean)
with open("reports/v3_ting_ceiling.json", "w", encoding="utf-8") as f:
    json.dump({"model": "ting-first-greedy", "episodes": EPISODES,
               "per_seed": rows, "mean_ting_turn_ratio": mean}, f,
              ensure_ascii=False, indent=1)