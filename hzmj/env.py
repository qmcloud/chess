"""RLcard 风格的红中麻将环境（继承 rlcard.envs.Env）。

v3 特征 schema (hz-mj-v3, STATE_DIM=134)：
  [0:28]    当前玩家手牌计数
  [28:56]   全局弃牌合并计数（各家弃牌总和，与 v1 兼容信号）
  [56:60]   各家已亮面子数（4 玩家，归一化 /4）
  [60:88]   各家弃牌存在性分组（4 玩家 × 7 组：万低/万高/条低/条高/筒低/筒高/赖子）
  [88]      牌墙剩余比例（分母为 116 张总牌数）
  [89]      赖子数比例（分母为红中总张数 8）
  [90]      可胡 flag
  [91:119]  听牌 one-hot（28 种牌中哪些是听牌）
  [119]     听牌张数归一化
  [120]     是否听牌 flag
  [121:134] 搭子质量特征（花色集中度 3 + 顺子潜力 9 + 刻子潜力 1 = 13）
"""
from __future__ import annotations

from collections import OrderedDict
from typing import List

import numpy as np

from rlcard.envs import Env

from . import tile as T
from .game import Game, ting_analysis, dianpao_risk

try:
    import config as _cfg
    _REWARD = getattr(_cfg, "REWARD", {})
except Exception:
    _REWARD = {}
# shaping 各分量权重（可由 config.REWARD 覆盖）
W_TING = _REWARD.get("w_ting", 0.5)
W_JINZHANG = _REWARD.get("w_jinzhang", 0.3)
W_FAN = _REWARD.get("w_fan", 0.2)
W_DIANPAO = _REWARD.get("w_dianpao", 0.5)
SHAPING_ENABLED = _REWARD.get("enabled", True)

STATE_DIM = 134  # 特征维度
# 特征口径版本：8 红中牌墙（116 张）与 obs[89] 归一化分母变更，与旧模型不兼容
FEATURE_SCHEMA = "hz-mj-v3"

# 弃牌分组索引：7 组 × 4 玩家 = 28，位于 [60:88]
def _discard_group_index(t: int) -> int:
    """将 28 种牌映射到 7 个存在性分组：万低(1-3)/万高(4-9)/条低/条高/筒低/筒高/赖子。"""
    if t == T.ZHONG:
        return 6
    if T.WAN <= t <= 19:
        return 0 if (t - 10) <= 3 else 1
    if T.TIAO <= t <= 29:
        return 2 if (t - 20) <= 3 else 3
    if T.TONG <= t <= 39:
        return 4 if (t - 30) <= 3 else 5
    return 6


class HongzhongMahjongEnv(Env):
    def __init__(self, config: dict | None = None):
        config = dict(config or {})
        config.setdefault("seed", None)
        config.setdefault("allow_step_back", False)
        self.name = "hongzhong-mahjong"
        self.game = Game(seed=config.get("seed"))
        super().__init__(config)
        self.state_shape = [[STATE_DIM] for _ in range(self.num_players)]
        self.action_shape = [None for _ in range(self.num_players)]
        # 上一步的听牌状态缓存，用于 shaping 奖励的差分计算
        self._last_ting_state: dict | None = None

    def _extract_state(self, state: dict) -> dict:
        pos = state["current_player"]
        g = self.game
        p = g.players[pos]
        obs = np.zeros(STATE_DIM, dtype=np.float32)

        # [0:28] 手牌计数
        obs[:T.NUM_KINDS] = p.counts_vec()

        # [28:56] 全局弃牌合并计数
        discard_vec = [0] * T.NUM_KINDS
        for pl in g.players:
            for t in pl.discards:
                discard_vec[T.TYPE_TO_INDEX[t]] += 1
        obs[T.NUM_KINDS:2 * T.NUM_KINDS] = discard_vec

        # [56:60] 各家面子数归一化
        for i, pl in enumerate(g.players):
            obs[56 + i] = min(len(pl.melds), 4) / 4.0

        # [60:88] 各家弃牌存在性分组 (4玩家 × 7组)
        for i, pl in enumerate(g.players):
            for t in pl.discards:
                grp = _discard_group_index(t)
                obs[60 + i * 7 + grp] = 1.0

        # [88] 牌墙剩余比例
        obs[88] = state.get("wall_remain", len(g.wall)) / float(T.TOTAL_TILES)

        # [89] 赖子数比例
        obs[89] = p.hand.get(T.ZHONG, 0) / float(T.ZHONG_TILES)

        # [90] 可胡 flag
        obs[90] = 1.0 if g.can_hu_now(pos) else 0.0

        # [91:119] 听牌 one-hot + [119] 听牌张数 + [120] is_ting
        merged_discards = {t: discard_vec[T.TYPE_TO_INDEX[t]] for t in T.ALL_TYPES if discard_vec[T.TYPE_TO_INDEX[t]] > 0}
        ta = ting_analysis(p.hand, merged_discards)
        for t in ta.get("ting_tiles", []):
            obs[91 + T.TYPE_TO_INDEX[t]] = 1.0
        obs[119] = min(ta.get("ting_count", 0), 12) / 12.0
        obs[120] = 1.0 if ta.get("is_ting", False) else 0.0

        # [121:134] 搭子质量：花色集中度(3) + 顺子潜力(9) + 刻子潜力(1)
        suit_counts = [0, 0, 0]  # 万/条/筒
        for t, c in p.hand.items():
            if t == T.ZHONG:
                continue
            suit_counts[T.suit_of(t)] += c
        total_suited = sum(suit_counts) or 1
        obs[121] = suit_counts[0] / total_suited
        obs[122] = suit_counts[1] / total_suited
        obs[123] = suit_counts[2] / total_suited
        # 顺子潜力：每花色连续 3 张的组数（万/条/筒 各 3 段：1-3,4-6,7-9 → 9 维）
        seq_idx = 124
        for suit_base in (T.WAN, T.TIAO, T.TONG):
            for seg_start in (0, 3, 6):
                has_seq = all(p.hand.get(suit_base + seg_start + k, 0) > 0 for k in range(3))
                obs[seq_idx] = 1.0 if has_seq else 0.0
                seq_idx += 1
        # 刻子潜力：手牌中是否有 >=2 张同牌（成对/刻趋势），用最大对数比例
        pair_count = sum(1 for c in p.hand.values() if c >= 2)
        obs[133] = min(pair_count, 4) / 4.0

        legal = OrderedDict()
        la = g.legal_actions()
        for a in la:
            legal[a] = None
        extracted = {
            "obs": obs,
            "legal_actions": legal,
            "raw_obs": state,
            "raw_legal_actions": la,
            "action_record": self.action_recorder,
            "ting_analysis": ta,
        }
        return extracted

    def get_payoffs(self) -> np.ndarray:
        g = self.game
        payoffs = [0.0] * self.num_players
        if g.winner is not None:
            zimo = g.win_info.get("zimo", False)
            fans = g.win_info.get("fans", ["平胡"])
            base = 1.0
            if "清一色" in fans:
                base *= 4
            elif "碰碰胡" in fans or "七对" in fans:
                base *= 2
            if zimo:
                for i in range(self.num_players):
                    payoffs[i] = base * 3 if i == g.winner else -base
            else:
                payoffs[g.winner] = base
                fp = g.win_info.get("dianpao_from")
                if fp is not None:
                    payoffs[fp] = -base
        return np.array(payoffs)

    def _shaping_step_reward(self, player: int, prev_hand: dict, tile_discarded: int,
                              new_hand: dict, discards: dict) -> float:
        """计算单步 shaping 奖励（出牌决策后）。返回有限浮点数。"""
        if not SHAPING_ENABLED:
            return 0.0
        r = 0.0
        ta_prev = ting_analysis(prev_hand, discards)
        ta_new = ting_analysis(new_hand, discards)
        # 1) 听牌进度：进入听牌 +0.5，听牌张数增加 +0.1/张，脱离听牌 -0.3
        if ta_new["is_ting"] and not ta_prev["is_ting"]:
            r += W_TING
        elif ta_prev["is_ting"] and not ta_new["is_ting"]:
            r -= W_TING * 0.6
        if ta_new["is_ting"]:
            delta = ta_new["ting_count"] - ta_prev["ting_count"]
            r += 0.1 * delta * W_TING
        # 2) 有效进张数变化
        delta_jz = len(ta_new["useful_tiles"]) - len(ta_prev["useful_tiles"])
        r += W_JINZHANG * (delta_jz / 14.0)
        # 3) 番型潜力：花色集中度向单一收敛（清一色方向）给小奖励
        def suit_conc(hand):
            sc = [0, 0, 0]
            for t, c in hand.items():
                if t != T.ZHONG:
                    sc[T.suit_of(t)] += c
            tot = sum(sc) or 1
            return max(sc) / tot
        r += W_FAN * (suit_conc(new_hand) - suit_conc(prev_hand))
        # 4) 点炮风险惩罚（打出的牌越危险越惩罚）
        r -= W_DIANPAO * dianpao_risk(prev_hand, tile_discarded)
        return float(r)

    def run(self, is_training=False):
        """覆盖 rlcard Env.run：终局奖励由 super 处理；每步 shaping 在 reorganize 后由 apply_shaping 注入。"""
        return super().run(is_training=is_training)

    def apply_shaping(self, trajectories, payoffs):
        """对 reorganize 后的 transitions 注入每步 shaping 奖励。

        reorganize 产出的每条 transition 结构为 [state, next_state, reward, ..., done]（list）。
        本方法读取 transition 中的 state/next_state 字典，计算该步 shaping 并累加到 reward 字段。
        训练循环在 reorganize 之后调用本方法。
        """
        if not SHAPING_ENABLED:
            return trajectories, payoffs
        g = self.game
        for pid, traj in enumerate(trajectories):
            for trans in traj:
                # trans: [state_dict, next_state_dict, reward, (next_next_state), done]
                state = trans[0]
                if not isinstance(state, dict):
                    continue
                raw = state.get("raw_obs", {})
                hand_before = raw.get("hand", {})
                # 该步的动作：从 next_state 的 raw_obs 对比推断打出的牌，或从 action_record 取
                action = None
                ar = state.get("action_record")
                if ar and len(ar) > 0:
                    last = ar[-1]
                    # action_record 元素可能是 (player, action) 或 action
                    action = last[1] if isinstance(last, (list, tuple)) and len(last) >= 2 else last
                discarded_tile = None
                if isinstance(action, int) and 0 <= action < T.NUM_KINDS:
                    discarded_tile = T.INDEX_TO_TYPE[action]
                if not hand_before or discarded_tile is None or discarded_tile not in hand_before:
                    continue
                new_hand = dict(hand_before)
                new_hand[discarded_tile] = new_hand[discarded_tile] - 1
                if new_hand[discarded_tile] <= 0:
                    del new_hand[discarded_tile]
                discards = {}
                for pl in g.players:
                    for t in pl.discards:
                        discards[t] = discards.get(t, 0) + 1
                shaping = self._shaping_step_reward(pid, hand_before, discarded_tile, new_hand, discards)
                trans[2] = trans[2] + shaping
        return trajectories, payoffs

    def _decode_action(self, action_id: int) -> int:
        # 出牌动作 0..27 由 game.step 内部映射为 tile type；碰/杠/过(28..30)原样透传
        return action_id

    def _get_legal_actions(self) -> OrderedDict:
        legal = OrderedDict()
        for a in self.game.legal_actions():
            legal[a] = None
        return legal

    def get_perfect_information(self):
        return {}
