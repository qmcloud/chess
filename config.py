"""训练与评估超参（hz-mj-v3，8 红中牌墙 116 张）。"""

TRAIN = {
    "episodes": 100000,
    "evaluate_every": 1000,
    "eval_episodes": 200,
    "save_dir": "models",
    "log_dir": "logs",
    "algo": "nfsp",  # 默认算法：nfsp | dqn
    # DQN / NFSP 通用
    "replay_memory_size": 8000,
    "replay_memory_init_size": 500,
    "update_target_estimator_every": 1000,
    "discount_factor": 0.99,
    "epsilon_start": 1.0,
    "epsilon_end": 0.1,
    "epsilon_decay_steps": 200000,
    "batch_size": 32,
    "train_every": 1,
    "mlp_layers": [512, 256, 128],
    "learning_rate": 0.0001,
    "save_every": 5000,
    # NFSP 专用
    "nfsp_anticipatory_param": 0.1,
    "nfsp_buffer_size": 8000,
    "nfsp_batch_size": 32,
    # 对手池
    "opponent_pool_size": 8,
    "opponent_pool_ratio": 0.5,  # 每局另外 3 家中从对手池采样的概率
}

# 奖励 shaping 权重（env.py 读取）
REWARD = {
    "enabled": True,
    "w_ting": 0.5,       # 进入听牌 / 听牌张数变化
    "w_jinzhang": 0.3,   # 有效进张数变化
    "w_fan": 0.2,        # 番型（花色集中）潜力
    "w_dianpao": 0.5,    # 点炮风险惩罚
}
