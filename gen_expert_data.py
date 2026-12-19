"""用启发式基线（smart 策略）自博弈生成「专家」行为克隆样本。

产出格式与 train_bc.py / preprocess_bc.py 一致：
    {out_dir}/{level}_obs.npy    float32 [N, STATE_DIM]
    {out_dir}/{level}_action.npy int64   [N]

用途：DQN 自博弈在稀疏收益下收敛慢（agree_top1 长期停滞在 ~0.09），
先用专家策略做行为克隆拿到可用策略，再按需微调。

用法：
    python gen_expert_data.py --games 400 --level expert --out_dir models/bc
    python gen_expert_data.py --games 400 --level expert --out_dir models/bc --append
"""
from __future__ import annotations

import argparse
import os
import time

import numpy as np

from hzmj.env import HongzhongMahjongEnv
from train_dqn import HeuristicRlcardAgent


def gen(games, seed0, smart, append_out):
    """跑 games 局 4 家启发式自博弈，逐决策点采集 (obs, action)。"""
    obs_list, act_list = ([], [])
    t0 = time.time()
    for gi in range(games):
        seed = seed0 + gi
        env = HongzhongMahjongEnv({"seed": seed})
        agents = [HeuristicRlcardAgent(seed=seed + i, smart=smart) for i in range(4)]
        state, pid = env.reset()
        steps = 0
        while not env.is_over() and steps < 400:
            steps += 1
            legal = state.get("legal_actions") or {}
            a = agents[pid].eval_step(state)[0]
            if a in legal:
                obs_list.append(np.asarray(state["obs"], dtype=np.float32))
                act_list.append(int(a))
            state, pid = env.step(a)
        if (gi + 1) % 20 == 0:
            dt = time.time() - t0
            print(f"[gen] games={gi + 1}/{games} samples={len(act_list)} "
                  f"{dt / (gi + 1):.2f}s/game", flush=True)
    return obs_list, act_list


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=400)
    ap.add_argument("--level", default="expert")
    ap.add_argument("--out_dir", default=os.path.join("models", "bc"))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--legacy", action="store_true", help="使用旧基线（smart=False）")
    ap.add_argument("--append", action="store_true", help="追加到已有样本文件")
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    obs_list, act_list = gen(args.games, args.seed, not args.legacy, args.append)
    obs = np.asarray(obs_list, dtype=np.float32)
    act = np.asarray(act_list, dtype=np.int64)

    obs_path = os.path.join(args.out_dir, f"{args.level}_obs.npy")
    act_path = os.path.join(args.out_dir, f"{args.level}_action.npy")
    if args.append and os.path.exists(obs_path) and os.path.exists(act_path):
        obs = np.concatenate([np.load(obs_path), obs], axis=0)
        act = np.concatenate([np.load(act_path), act], axis=0)
    np.save(obs_path, obs)
    np.save(act_path, act)
    print(f"[gen] saved {obs_path} shape={obs.shape} / {act_path} shape={act.shape}", flush=True)


if __name__ == "__main__":
    main()
