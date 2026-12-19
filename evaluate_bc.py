"""BC 模型评估：对比启发式胜率 + 在验证数据上的动作一致率，产出 report.json。

用法：
  python evaluate_bc.py --model models/bc/novice_final.pt \
      --data_dir models/bc --level novice --episodes 100
"""
from __future__ import annotations

import argparse
import json
import os

import numpy as np
import torch
from rlcard.utils import set_seed, tournament

from hzmj.env import HongzhongMahjongEnv
from hzmj.bc_agent import BCPolicyAgent
from train_dqn import HeuristicRlcardAgent


def action_accuracy(agent, obs, act, mask):
    """在给定样本上计算模型（合法动作 mask 后 argmax）与真实动作的一致率。"""
    agent.net.eval()
    obs_t = torch.from_numpy(obs.astype(np.float32))
    act_t = torch.from_numpy(act.astype(np.int64))
    mask_t = torch.from_numpy(mask.astype(np.float32))
    with torch.no_grad():
        logits = agent.net(obs_t)
        logits = logits.masked_fill(mask_t == 0, -1e9)
        pred = logits.argmax(dim=1)
    correct = (pred == act_t).sum().item()
    return correct / obs.shape[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="BC 模型路径 {level}_final.pt")
    ap.add_argument("--data_dir", default=None, help="验证数据目录，用于算动作一致率")
    ap.add_argument("--level", default=None, help="验证数据档位")
    ap.add_argument("--out", default=None, help="report.json 输出路径")
    ap.add_argument("--episodes", type=int, default=100)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    set_seed(args.seed)
    agent = torch.load(args.model, weights_only=False)
    if not isinstance(agent, BCPolicyAgent):
        raise SystemExit(f"unexpected model type: {type(agent)}")

    report = {"model": args.model, "episodes": args.episodes, "seed": args.seed}

    # 动作一致率（若提供验证数据）
    if args.data_dir and args.level:
        obs = np.load(os.path.join(args.data_dir, f"{args.level}_obs.npy"))
        act = np.load(os.path.join(args.data_dir, f"{args.level}_action.npy"))
        mask = np.load(os.path.join(args.data_dir, f"{args.level}_mask.npy"))
        report["action_accuracy"] = action_accuracy(agent, obs, act, mask)
        report["val_samples"] = int(obs.shape[0])

    # 与启发式对战的平均收益
    env = HongzhongMahjongEnv(config={"seed": args.seed})
    env.set_agents([agent] + [HeuristicRlcardAgent(seed=args.seed + i) for i in range(1, 4)])
    payoffs = tournament(env, args.episodes)
    report["avg_payoff"] = float(payoffs[0])
    report["opponents"] = ["heuristic", "heuristic", "heuristic"]

    out = args.out or os.path.splitext(args.model)[0] + ".report.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"[evaluate_bc] {report} -> {out}", flush=True)


if __name__ == "__main__":
    main()
