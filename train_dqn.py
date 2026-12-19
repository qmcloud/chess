"""红中麻将 DQN 自博弈训练（CPU）。

用法：
    python train_dqn.py --episodes 20000 --save_dir models
断点续训：--load <checkpoint.pt>
"""
from __future__ import annotations

import argparse
import json
import os
import random

import numpy as np

from rlcard.agents import DQNAgent
from rlcard.utils import set_seed, tournament, reorganize, Logger, plot_curve

from hzmj.env import HongzhongMahjongEnv, FEATURE_SCHEMA
from hzmj.heuristic import HeuristicAgent
import config


class RandomAgent:
    """随机出牌对手（用于评估对比/填充）。"""
    use_raw = False

    def __init__(self, num_actions, seed=None):
        self.rng = random.Random(seed)
        self.num_actions = num_actions

    def step(self, state):
        return self.rng.choice(list(state["legal_actions"].keys()))

    def eval_step(self, state):
        return self.step(state), None

    def feed(self, ts):
        pass


class HeuristicRlcardAgent:
    """把启发式包装成 rlcard agent 接口，用于评估与对手池基线。支持联合动作空间。

    smart=True 使用「向听最优 + 点炮回避 + 攻防切换」；smart=False 退化为旧基线。
    """
    use_raw = False

    def __init__(self, seed=None, smart=True):
        self.impl = HeuristicAgent(seed=seed, smart=smart)
        self.smart = smart

    def _pick(self, state):
        from hzmj import tile as T
        from hzmj.game import ACTION_PENG, ACTION_GANG, ACTION_PASS
        from hzmj.heuristic import choose_discard
        raw = state.get("raw_obs", {})
        legal_codes = state.get("raw_legal_actions", [])
        if raw.get("decision_mode") == "response":
            if ACTION_GANG in legal_codes:
                return ACTION_GANG
            if ACTION_PENG in legal_codes:
                return ACTION_PENG
            return ACTION_PASS
        hand = raw.get("hand", {})
        if not self.smart:
            def key(idx):
                t = T.INDEX_TO_TYPE.get(idx, idx)
                return (0 if t != T.ZHONG else 1, hand.get(t, 0), t)
            return min((a for a in legal_codes if a < T.NUM_KINDS), key=key)
        # 智能弃牌：向听 + 点炮回避 + 攻防切换
        pos = raw.get("current_player", 0)
        players_discards = raw.get("players_discards") or [[] for _ in range(T.NUM_PLAYERS)]
        players_meld = raw.get("players_meld_counts") or [0] * T.NUM_PLAYERS
        all_discards: dict = {}
        for dl in players_discards:
            for t in dl:
                all_discards[t] = all_discards.get(t, 0) + 1
        opp_discards = [players_discards[i] for i in range(T.NUM_PLAYERS) if i != pos]
        opp_meld = [players_meld[i] for i in range(T.NUM_PLAYERS) if i != pos]
        legal_types = [T.INDEX_TO_TYPE[a] for a in legal_codes if a < T.NUM_KINDS]
        tile = choose_discard(hand, legal_types, all_discards=all_discards,
                              opp_discards=opp_discards, opp_meld_counts=opp_meld,
                              wall_remain=raw.get("wall_remain", 0), smart=True)
        return T.TYPE_TO_INDEX[tile]

    def step(self, state):
        return self._pick(state)

    def eval_step(self, state):
        return self.step(state), None

    def feed(self, ts):
        pass


from hzmj import tile as T  # noqa: E402


def build_agent(algo, env, save_dir):
    """按 algo 构建训练 agent（dqn 或 nfsp）。"""
    state_shape = env.state_shape[0]
    num_actions = env.num_actions
    if algo == "nfsp":
        from rlcard.agents import NFSPAgent
        return NFSPAgent(
            num_actions=num_actions,
            state_shape=state_shape,
            hidden_layers_sizes=config.TRAIN["mlp_layers"],
            reservoir_buffer_capacity=config.TRAIN["nfsp_buffer_size"],
            anticipatory_param=config.TRAIN["nfsp_anticipatory_param"],
            batch_size=config.TRAIN["nfsp_batch_size"],
            train_every=config.TRAIN["train_every"],
            rl_learning_rate=config.TRAIN["learning_rate"],
            sl_learning_rate=config.TRAIN["learning_rate"],
            min_buffer_size_to_learn=config.TRAIN["replay_memory_init_size"],
            q_replay_memory_size=config.TRAIN["replay_memory_size"],
            q_replay_memory_init_size=config.TRAIN["replay_memory_init_size"],
            q_update_target_estimator_every=config.TRAIN["update_target_estimator_every"],
            q_discount_factor=config.TRAIN["discount_factor"],
            q_epsilon_start=config.TRAIN["epsilon_start"],
            q_epsilon_end=config.TRAIN["epsilon_end"],
            q_epsilon_decay_steps=config.TRAIN["epsilon_decay_steps"],
            q_batch_size=config.TRAIN["batch_size"],
            q_train_every=config.TRAIN["train_every"],
            q_mlp_layers=config.TRAIN["mlp_layers"],
            evaluate_with="average_policy",
            device="cpu",
            save_path=save_dir,
            save_every=config.TRAIN["save_every"],
        )
    # 默认 dqn
    return DQNAgent(
        replay_memory_size=config.TRAIN["replay_memory_size"],
        replay_memory_init_size=config.TRAIN["replay_memory_init_size"],
        update_target_estimator_every=config.TRAIN["update_target_estimator_every"],
        discount_factor=config.TRAIN["discount_factor"],
        epsilon_start=config.TRAIN["epsilon_start"],
        epsilon_end=config.TRAIN["epsilon_end"],
        epsilon_decay_steps=config.TRAIN["epsilon_decay_steps"],
        batch_size=config.TRAIN["batch_size"],
        num_actions=num_actions,
        state_shape=state_shape,
        train_every=config.TRAIN["train_every"],
        mlp_layers=config.TRAIN["mlp_layers"],
        learning_rate=config.TRAIN["learning_rate"],
        device="cpu",
        save_path=save_dir,
        save_every=config.TRAIN["save_every"],
    )


def snapshot_agent(agent):
    """深拷贝当前 agent 作为对手池快照（失败则返回 None）。

    对手只参与 eval_step（前向推理），不需要 replay buffer；深拷贝前清空
    各类经验回放缓冲，避免对手池随训练累积把内存吃光（长训练 OOM 根因）。
    """
    import copy
    try:
        snap = copy.deepcopy(agent)
    except Exception:
        return None
    # 顶层缓冲（NFSP 的 reservoir_buffer 等）
    for buf_name in ("reservoir_buffer", "sl_memory", "rl_memory"):
        buf = getattr(snap, buf_name, None)
        if buf is not None and hasattr(buf, "clear"):
            try:
                buf.clear()
            except Exception:
                pass
    # 子策略（NFSP.policy/average_policy 或 DQN）的 replay memory
    for sub_name in ("policy", "average_policy", "rl_agent", "sl_agent"):
        sub = getattr(snap, sub_name, None)
        if sub is None:
            continue
        mem = getattr(sub, "memory", None)
        if mem is not None and hasattr(mem, "clear"):
            try:
                mem.clear()
            except Exception:
                pass
    return snap


def sample_opponents(agent, pool, ratio, rng):
    """返回 4 个 seat agent：seat0=训练 agent；其余 3 家按 ratio 从 pool 或当前 agent 采样。"""
    seats = [agent]
    for _ in range(3):
        if pool and rng.random() < ratio:
            seats.append(rng.choice(pool))
        else:
            seats.append(agent)
    return seats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=config.TRAIN["episodes"])
    ap.add_argument("--algo", default=config.TRAIN["algo"], choices=["dqn", "nfsp"])
    ap.add_argument("--save_dir", default=config.TRAIN["save_dir"])
    ap.add_argument("--log_dir", default=config.TRAIN["log_dir"])
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--evaluate_every", type=int, default=config.TRAIN["evaluate_every"])
    ap.add_argument("--eval_episodes", type=int, default=config.TRAIN["eval_episodes"])
    ap.add_argument("--load", default=None, help="从 checkpoint 续训")
    ap.add_argument("--start_ep", type=int, default=0, help="本次训练的起始 episode 编号（断点续跑用）")
    ap.add_argument("--checkpoint_every", type=int, default=8000, help="每多少 episode 存一次 checkpoint")
    args = ap.parse_args()

    set_seed(args.seed)
    os.makedirs(args.save_dir, exist_ok=True)
    os.makedirs(args.log_dir, exist_ok=True)

    # 抑制 rlcard 每步 INFO 日志（降低 I/O 与内存压力）
    import logging
    logging.getLogger().setLevel(logging.WARNING)

    env = HongzhongMahjongEnv({"seed": args.seed})
    eval_env = HongzhongMahjongEnv({"seed": args.seed + 1})

    agent = build_agent(args.algo, env, args.save_dir)
    if args.load and os.path.exists(args.load):
        import torch
        agent = torch.load(args.load, weights_only=False)
        agent.save_path = args.save_dir
        print(f"[load] checkpoint {args.load}")

    pool_rng = random.Random(args.seed + 7)
    opponent_pool = []
    pool_size = config.TRAIN["opponent_pool_size"]
    pool_ratio = config.TRAIN["opponent_pool_ratio"]

    env.set_agents(sample_opponents(agent, opponent_pool, pool_ratio, pool_rng))
    eval_env.set_agents([agent] + [HeuristicRlcardAgent(seed=args.seed + i) for i in range(1, 4)])

    ckpt_path = os.path.join(args.save_dir, "checkpoint.pt")
    total_ep = args.start_ep + args.episodes

    def save_checkpoint(cur_ep):
        """存 checkpoint：agent 全量 + 进度 json，供分块续跑恢复。"""
        import torch
        torch.save(agent, ckpt_path)
        with open(os.path.join(args.save_dir, "checkpoint.json"), "w", encoding="utf-8") as f:
            json.dump({"last_ep": cur_ep, "algo": args.algo}, f, ensure_ascii=False)

    with Logger(args.log_dir) as logger:
        for ep in range(args.start_ep, total_ep):
            # 每局重新采样对手，增加策略多样性
            env.set_agents(sample_opponents(agent, opponent_pool, pool_ratio, pool_rng))
            trajectories, payoffs = env.run(is_training=True)
            trajectories = reorganize(trajectories, payoffs)
            # 注入每步 shaping 奖励
            trajectories, payoffs = env.apply_shaping(trajectories, payoffs)
            for tr in trajectories:
                for ts in tr:
                    agent.feed(ts)
            del trajectories, payoffs
            # 定期回收，避免长训练工作集膨胀导致 OOM
            if ep % 200 == 0:
                import gc
                gc.collect()
            # 定期把当前策略快照加入对手池
            if ep > 0 and ep % config.TRAIN["save_every"] == 0:
                snap = snapshot_agent(agent)
                if snap is not None:
                    opponent_pool.append(snap)
                    if len(opponent_pool) > pool_size:
                        opponent_pool.pop(0)
                    print(f"[ep {ep}] opponent_pool size = {len(opponent_pool)}", flush=True)
            if ep % args.evaluate_every == 0:
                avg = tournament(eval_env, args.eval_episodes)[0]
                print(f"[ep {ep}] avg payoff(agent) vs heuristic = {avg:.4f}", flush=True)
                logger.log_performance(env.timestep, avg)
            # 分块 checkpoint：内存随训练累积，定期存盘以便分块重启续跑
            if args.checkpoint_every > 0 and (ep + 1) % args.checkpoint_every == 0:
                save_checkpoint(ep + 1)
                print(f"[ep {ep + 1}] checkpoint saved -> {ckpt_path}", flush=True)

        import torch
        save_checkpoint(total_ep)
        final_name = f"{args.algo}_final.pt"
        final = os.path.join(args.save_dir, final_name)
        torch.save(agent, final)
        manifest = {
            "model_file": final_name,
            "algo": f"rlcard.{args.algo.upper()}Agent",
            "state_shape": env.state_shape[0],
            "num_actions": env.num_actions,
            "mlp_layers": config.TRAIN["mlp_layers"],
            "feature_schema_version": FEATURE_SCHEMA,
            "obs_dim": env.state_shape[0][0] if isinstance(env.state_shape[0], list) else env.state_shape[0],
            "episodes_trained": total_ep,
        }
        with open(os.path.join(args.save_dir, f"{args.algo}_final.manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        print(f"[save] {final}", flush=True)
        try:
            plot_curve(args.log_dir)
        except Exception as e:
            print(f"[warn] plot_curve: {e}")


if __name__ == "__main__":
    main()
