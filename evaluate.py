"""评估训练好的 DQN/NFSP 智能体：胜率、和牌率、番型分布、对随机/启发式基线胜率，
以及策略质量（与听牌分析 Top-K 推荐的一致率）、听牌效率、点炮率等。

用法：
    python evaluate.py --model models/v2/nfsp_final.pt --episodes 1000 --report report.json --seeds 0,1,2
"""
from __future__ import annotations

import argparse
import json
import os
from collections import OrderedDict

import numpy as np

from rlcard.agents import DQNAgent
from rlcard.utils import set_seed

from hzmj.env import HongzhongMahjongEnv
from hzmj.game import ting_analysis
from hzmj import tile as T
from train_dqn import RandomAgent, HeuristicRlcardAgent
import config


def make_agent(model_path, num_actions, state_shape):
    import torch
    if model_path and os.path.exists(model_path):
        return torch.load(model_path, weights_only=False)
    return DQNAgent(
        num_actions=num_actions, state_shape=state_shape,
        mlp_layers=config.TRAIN["mlp_layers"], device="cpu",
        replay_memory_size=100, replay_memory_init_size=1,
        save_path=".", save_every=10**9,
    )


def run_games(env, episodes):
    win = 0
    hu_total = 0
    fan_dist = {}
    payoff_sum = 0.0
    for _ in range(episodes):
        traj, payoffs = env.run(is_training=False)
        g = env.game
        if g.winner == 0:
            win += 1
        if g.winner is not None:
            hu_total += 1
            for f in (g.win_info.get("fans") or ["平胡"]):
                fan_dist[f] = fan_dist.get(f, 0) + 1
        payoff_sum += payoffs[0]
    return {
        "episodes": episodes,
        "win_rate": win / episodes,
        "hu_rate": hu_total / episodes,
        "avg_payoff": payoff_sum / episodes,
        "fan_distribution": fan_dist,
    }


def _hand_from_obs(obs):
    return {T.INDEX_TO_TYPE[i]: int(obs[i]) for i in range(T.NUM_KINDS) if obs[i] > 0}


def _merged_discards_from_obs(obs):
    return {T.INDEX_TO_TYPE[i]: int(obs[28 + i]) for i in range(T.NUM_KINDS) if obs[28 + i] > 0}


def reference_rank(hand_counts, discards_counts):
    """对每个可弃牌，模拟弃掉后算 xiangting（越小越接近听），返回由优到劣的 type 列表。"""
    scored = []
    for t in list(hand_counts.keys()):
        h2 = dict(hand_counts)
        h2[t] -= 1
        if h2[t] <= 0:
            del h2[t]
        ta = ting_analysis(h2, discards_counts)
        scored.append((t, ta.get("xiangting", 99), -len(ta.get("useful_tiles", [])), t))
    scored.sort(key=lambda x: (x[1], x[2], x[3]))
    return [s[0] for s in scored]


def run_strategy_quality(agent, episodes, seed):
    """逐局记录 seat0 每步弃牌决策，与 ting_analysis Top-K 推荐对比，并统计听牌/点炮指标。"""
    env = HongzhongMahjongEnv({"seed": seed})
    opp = [HeuristicRlcardAgent(seed=seed + 1 + i) for i in range(3)]

    n_decisions = agree_top1 = agree_top3 = 0
    rank_pct_sum = 0.0
    total_turns = ting_turns = 0
    first_ting_steps = []
    dianpao = zimo_win = ron_win = 0
    zhong_discard = 0
    fan_counts = []
    games_done = 0

    for _ in range(episodes):
        env.set_agents([agent] + opp)
        state, pid = env.reset()
        first_ting = None
        turns = 0
        while not env.is_over():
            if pid == 0:
                turns += 1
                obs = state["obs"]
                hand = _hand_from_obs(obs)
                if env.game.decision_mode == "discard" and hand:
                    merged = _merged_discards_from_obs(obs)
                    order = reference_rank(hand, merged)
                    action_id, _ = agent.eval_step(state)
                    legal = state.get("legal_actions") or OrderedDict()
                    chosen = None
                    if 0 <= action_id < T.NUM_KINDS and action_id in legal:
                        chosen = T.INDEX_TO_TYPE[action_id]
                        if chosen in order:
                            r = order.index(chosen)
                            n_decisions += 1
                            rank_pct_sum += r / max(1, len(order))
                            if r == 0:
                                agree_top1 += 1
                            if r < 3:
                                agree_top3 += 1
                    # 红中（赖子）弃牌计数：验收要求机器人恒不打红中
                    if chosen == T.ZHONG:
                        zhong_discard += 1
                    # 听牌效率：出牌后的手牌是否已听。
                    # 出牌决策时手牌为 3k+2 张，按 ting_analysis 定义（再摸一张成胡）
                    # 恒不可能是听牌，必须用「打出后的 3k+1 手牌」判定。
                    if chosen is not None:
                        h_after = dict(hand)
                        h_after[chosen] -= 1
                        if h_after[chosen] <= 0:
                            del h_after[chosen]
                        if ting_analysis(h_after, merged).get("is_ting", False):
                            ting_turns += 1
                            if first_ting is None:
                                first_ting = turns
                    state, pid = env.step(action_id)
                else:
                    action_id, _ = agent.eval_step(state)
                    state, pid = env.step(action_id)
            else:
                a = opp[pid - 1].eval_step(state)[0]
                state, pid = env.step(a)
        total_turns += turns
        if first_ting is not None:
            first_ting_steps.append(first_ting)
        g = env.game
        if g.winner is not None:
            if g.winner == 0:
                if g.win_info.get("zimo"):
                    zimo_win += 1
                else:
                    ron_win += 1
                fan_counts.append(len(g.win_info.get("fans") or ["平胡"]))
            elif not g.win_info.get("zimo") and g.win_info.get("dianpao_from") == 0:
                dianpao += 1
        games_done += 1

    n = max(1, n_decisions)
    return {
        "episodes": episodes,
        "decisions": n_decisions,
        "agree_top1": agree_top1 / n,
        "agree_top3": agree_top3 / n,
        "avg_rank_percentile": rank_pct_sum / n,
        "avg_first_ting_step": float(np.mean(first_ting_steps)) if first_ting_steps else None,
        "ting_turn_ratio": ting_turns / max(1, total_turns),
        "zhong_discard_count": zhong_discard,
        "zimo_win_rate": zimo_win / episodes,
        "ron_win_rate": ron_win / episodes,
        "dianpao_rate": dianpao / episodes,
        "avg_fan_count": float(np.mean(fan_counts)) if fan_counts else 0.0,
    }


def run_single(agent, env, args, seed):
    report = {"seed": seed}
    set_seed(seed)
    for name, opponents in [
        ("vs_random", [RandomAgent(env.num_actions, seed=seed),
                       RandomAgent(env.num_actions, seed=seed + 1),
                       RandomAgent(env.num_actions, seed=seed + 2)]),
        ("vs_heuristic", [HeuristicRlcardAgent(seed=seed + i) for i in range(1, 4)]),
    ]:
        env.set_agents([agent] + list(opponents))
        report[name] = run_games(env, args.episodes)
    report["strategy_quality"] = run_strategy_quality(agent, args.episodes, seed)
    return report


def _aggregate(values):
    arr = np.asarray(values, dtype=float)
    return {"mean": float(arr.mean()), "std": float(arr.std()), "n": int(arr.size)}


def _merge_reports(reports, numeric_keys):
    merged = {}
    for key in numeric_keys:
        vals = [r.get(key) for r in reports if isinstance(r.get(key), (int, float))]
        if vals:
            merged[key] = _aggregate(vals)
    return merged


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--episodes", type=int, default=1000)
    ap.add_argument("--report", default="report.json")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--seeds", default=None, help="多 seed 评估，逗号分隔，如 0,1,2")
    args = ap.parse_args()

    seeds = [int(s) for s in args.seeds.split(",")] if args.seeds else [args.seed]
    env = HongzhongMahjongEnv({"seed": seeds[0]})
    agent = make_agent(args.model, env.num_actions, env.state_shape[0])

    reports = [run_single(agent, env, args, s) for s in seeds]

    strategy_keys = ["agree_top1", "agree_top3", "avg_rank_percentile",
                     "avg_first_ting_step", "ting_turn_ratio", "zhong_discard_count",
                     "zimo_win_rate", "ron_win_rate", "dianpao_rate", "avg_fan_count"]
    sq_reports = [r["strategy_quality"] for r in reports]
    strategy_quality = _merge_reports(sq_reports, strategy_keys)
    strategy_quality["per_seed"] = sq_reports

    report = {
        "model": args.model,
        "seeds": seeds,
        "per_seed_reports": reports,
        "strategy_quality": strategy_quality,
    }
    # 基线胜率聚合（vs_heuristic.win_rate / vs_random.win_rate）
    for base in ("vs_random", "vs_heuristic"):
        vals = [r[base]["win_rate"] for r in reports]
        report[base] = {"win_rate": _aggregate(vals)}

    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"[saved] {args.report}")


if __name__ == "__main__":
    main()
