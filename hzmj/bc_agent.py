"""行为克隆（BC）策略模型：训练与推理共享，确保 torch.load 可反序列化。

放在 hzmj 包内，train_bc.py 与 infer_server.py 均 import 本模块，
使 torch.save 的 BCPolicyAgent 对象在跨进程加载时能被 pickle 正确还原。
"""
from __future__ import annotations

import torch
import torch.nn as nn


class BCPolicyNet(nn.Module):
    """状态向量 → 动作 logits 的 MLP。"""

    def __init__(self, obs_dim: int, num_actions: int, mlp_layers):
        super().__init__()
        layers = []
        prev = obs_dim
        for h in mlp_layers:
            layers.append(nn.Linear(prev, h))
            layers.append(nn.ReLU())
            prev = h
        layers.append(nn.Linear(prev, num_actions))
        self.mlp = nn.Sequential(*layers)

    def forward(self, obs):
        return self.mlp(obs)


class BCPolicyAgent:
    """rlcard 兼容策略 agent，供 infer_server 与评估脚本复用。

    eval_step(state) -> (action_id, info)，与 rlcard agent 接口一致。
    推理时对合法动作做 mask（非法动作置 -inf），取 softmax argmax。
    """
    use_raw = False

    def __init__(self, net: nn.Module):
        self.net = net

    def _pick(self, state) -> int:
        obs = state["obs"]
        legal = list(state["legal_actions"].keys())
        self.net.eval()
        with torch.no_grad():
            logits = self.net(torch.as_tensor(obs, dtype=torch.float32).unsqueeze(0))
        mask = torch.full_like(logits, -1e9)
        for a in legal:
            mask[0, a] = 0.0
        probs = torch.softmax(logits + mask, dim=1)
        return int(probs.argmax(dim=1).item())

    def eval_step(self, state):
        return self._pick(state), None

    def step(self, state):
        return self._pick(state)

    def feed(self, ts):
        pass
