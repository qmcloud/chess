"""红中麻将行为克隆（BC）训练：按档位训练策略网络。

用法：
  python train_bc.py --data_dir models/bc --level novice
  python train_bc.py --data_dir models/bc --all   # 训练所有档位

产出：models/bc/{level}_final.pt + {level}_final.manifest.json。
模型为 BCPolicyAgent 对象，可被 infer_server 直接 torch.load 加载。
"""
from __future__ import annotations

import argparse
import json
import os

import numpy as np
import torch
import torch.nn as nn

from hzmj.bc_agent import BCPolicyNet, BCPolicyAgent

NUM_ACTIONS = 31
# 与 hzmj.env.FEATURE_SCHEMA 保持一致（此处不 import env，避免 BC 训练强依赖 rlcard）
SCHEMA_VERSION = "hz-mj-v3"


def load_data(data_dir, level):
    obs = np.load(os.path.join(data_dir, f"{level}_obs.npy"))
    act = np.load(os.path.join(data_dir, f"{level}_action.npy"))
    if obs.shape[0] != act.shape[0]:
        raise ValueError(f"level={level} obs/action 样本数不一致: {obs.shape[0]} vs {act.shape[0]}")
    return obs, act


def train_one(level, obs, act, args):
    obs_t = torch.from_numpy(obs.astype(np.float32))
    act_t = torch.from_numpy(act.astype(np.int64))
    net = BCPolicyNet(obs.shape[1], NUM_ACTIONS, args.mlp_layers)
    opt = torch.optim.Adam(net.parameters(), lr=args.lr)
    ce = nn.CrossEntropyLoss()
    n = obs.shape[0]
    last_loss = float("nan")
    for ep in range(args.epochs):
        net.train()
        perm = torch.randperm(n)
        for i in range(0, n, args.batch_size):
            idx = perm[i:i + args.batch_size]
            loss = ce(net(obs_t[idx]), act_t[idx])
            opt.zero_grad()
            loss.backward()
            opt.step()
            last_loss = loss.item()
        if (ep + 1) % 10 == 0 or ep == 0:
            net.eval()
            with torch.no_grad():
                pred = net(obs_t).argmax(dim=1)
                acc = (pred == act_t).float().mean().item()
            print(f"[train_bc] level={level} epoch={ep + 1}/{args.epochs} "
                  f"loss={last_loss:.4f} acc={acc:.4f}", flush=True)
    return net


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data_dir", default="models/bc")
    ap.add_argument("--level", default=None, help="训练单档，如 novice")
    ap.add_argument("--all", action="store_true", help="训练 data_dir 下所有档位")
    ap.add_argument("--save_dir", default="models/bc")
    ap.add_argument("--epochs", type=int, default=20)
    ap.add_argument("--batch_size", type=int, default=256)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--mlp_layers", nargs="+", type=int, default=[512, 256, 128])
    args = ap.parse_args()
    os.makedirs(args.save_dir, exist_ok=True)

    if args.all:
        levels = sorted(fn[: -len("_obs.npy")] for fn in os.listdir(args.data_dir)
                        if fn.endswith("_obs.npy"))
    elif args.level:
        levels = [args.level]
    else:
        raise SystemExit("必须指定 --level 或 --all")

    for level in levels:
        obs, act = load_data(args.data_dir, level)
        net = train_one(level, obs, act, args)
        net.eval()
        agent = BCPolicyAgent(net)
        model_path = os.path.join(args.save_dir, f"{level}_final.pt")
        torch.save(agent, model_path)
        manifest = {
            "model_file": f"{level}_final.pt",
            "algo": "bc",
            "level": level,
            "state_shape": [int(obs.shape[1])],
            "num_actions": NUM_ACTIONS,
            "mlp_layers": list(args.mlp_layers),
            "feature_schema_version": SCHEMA_VERSION,
            "samples": int(obs.shape[0]),
        }
        mpath = os.path.join(args.save_dir, f"{level}_final.manifest.json")
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        print(f"[train_bc] saved {model_path} samples={manifest['samples']}", flush=True)


if __name__ == "__main__":
    main()
