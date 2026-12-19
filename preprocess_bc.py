"""行为克隆训练数据预处理：决策上下文样本 → 按档位分桶的 state/action/mask 训练集。

输入：JSONL，每行一条真实玩家决策（字段对齐 infer_server /discard 请求体 + action + level）：
  {"hand":[...], "discards":[[...]x4], "melds":[...]x4, "wall_remain":int,
   "pos":int, "decision":"discard"|"response", "last_discard":int|null,
   "from_pos":int, "action":0-30, "level":"novice"|"normal"|"expert"}

输出：{out_dir}/{level}_obs.npy / {level}_action.npy / {level}_mask.npy。
复用 hzmj/env.py 的 state 提取，保证训练特征与推理一致（hz-mj-v3 / 134 维）。
"""
from __future__ import annotations

import argparse
import json
import os
from collections import defaultdict

import numpy as np

from infer_server import _build_game  # 复用决策上下文 → game state 的构建

NUM_ACTIONS = 31
DEFAULT_LEVELS = ("novice", "normal", "expert")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="决策上下文样本 JSONL")
    ap.add_argument("--out_dir", default="models/bc")
    ap.add_argument("--levels", default=",".join(DEFAULT_LEVELS),
                    help="逗号分隔的档位列表，未匹配到的样本归入 normal")
    args = ap.parse_args()
    os.makedirs(args.out_dir, exist_ok=True)

    levels = set(l.strip() for l in args.levels.split(",") if l.strip())
    obs_by_level = defaultdict(list)
    act_by_level = defaultdict(list)
    mask_by_level = defaultdict(list)
    total = 0
    skipped = 0

    with open(args.input, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            total += 1
            try:
                data = json.loads(line)
                env, _g, pos = _build_game(data)
                state = env.get_state(pos)
            except Exception:
                skipped += 1
                continue

            action = int(data.get("action", -1))
            legal = state.get("legal_actions") or {}
            # 真实玩家动作必为合法动作；异常样本直接丢弃，避免污染训练
            if action not in legal:
                skipped += 1
                continue

            level = data.get("level", "normal")
            if level not in levels:
                level = "normal"

            obs_by_level[level].append(state["obs"])
            act_by_level[level].append(action)
            mask = np.zeros(NUM_ACTIONS, dtype=np.float32)
            for a in legal:
                mask[a] = 1.0
            mask_by_level[level].append(mask)

    for level in sorted(levels):
        obs_list = obs_by_level.get(level)
        if not obs_list:
            print(f"[preprocess] level={level} no samples, skip", flush=True)
            continue
        np.save(os.path.join(args.out_dir, f"{level}_obs.npy"),
                np.asarray(obs_list, dtype=np.float32))
        np.save(os.path.join(args.out_dir, f"{level}_action.npy"),
                np.asarray(act_by_level[level], dtype=np.int64))
        np.save(os.path.join(args.out_dir, f"{level}_mask.npy"),
                np.asarray(mask_by_level[level], dtype=np.float32))
        print(f"[preprocess] level={level} samples={len(obs_list)}", flush=True)

    print(f"[preprocess] total={total} skipped={skipped}", flush=True)


if __name__ == "__main__":
    main()
