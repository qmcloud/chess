"""启发式基线：对齐服务端 HZMJRobotOpCard.moDa 的「摸打」逻辑。

策略（联合动作空间）：
  - 胡牌由 env/game 自动短路，agent 不决策胡。
  - response 模式：可杠则杠、其次可碰则碰、否则过（简化启发式，作为训练对手池基线）。
  - discard 模式：smart=True 时采用「向听最优 + 点炮回避 + 攻防切换」；
                 smart=False 时退化为旧基线（打数量最少的孤张，红中尽量留）。
用于评估对比与训练对手池基线。
"""
from __future__ import annotations

import random
from typing import List, Dict

from . import tile as T
from .game import Game, ting_analysis, ACTION_PENG, ACTION_GANG, ACTION_PASS


# ---------------- 弃牌评分：向听 + 防守 + 攻防切换 ----------------

def _xiangting_of(hand: Dict[int, int], discards: Dict[int, int]) -> int:
    return ting_analysis(hand, discards).get("xiangting", 99)


def tile_danger(tile: int, all_discards: Dict[int, int],
                opp_discards: List[List[int]], opp_meld_counts: List[int],
                wall_remain: int, total_wall: int = T.TOTAL_TILES) -> float:
    """评估打出 tile 的点炮风险，返回 0.0~1.0。

    口径（可解释、无学习）：
      - 对每个对手：若该对手已打过 tile（现物）→ 对其安全（0）；否则为「生张」，
        基础风险随对手进度（已亮面子数）与牌局晚期程度上升。
      - 红中（赖子）本身不会被点炮胡，风险记 0；但它是最高价值资产，
        排序时用独立的 zhong 位放在危险度之前，保证不会主动弃红中。
      - 全场已被大量弃出的 tile 剩余少、但也更可能在别家成刻，用 scarcity 微调。
    """
    if tile == T.ZHONG:
        return 0.0
    # 晚期因子：牌墙越空，生张越危险
    late = 1.0 - max(0.0, min(1.0, wall_remain / max(1, total_wall)))
    n_opp = max(1, len(opp_discards))
    risk_sum = 0.0
    for i in range(n_opp):
        if tile in opp_discards[i]:
            continue  # 现物：该对手已弃过，相对安全
        progress = min(1.0, opp_meld_counts[i] / 4.0)  # 0~1
        risk_sum += 0.25 + 0.45 * progress + 0.30 * late
    base = risk_sum / n_opp
    # 全场稀缺性微调（剩余越少越可能在别家成刻）
    remaining = T.tiles_of(tile) - all_discards.get(tile, 0)
    scarcity = 1.0 - (remaining / T.tiles_of(tile))
    return round(min(1.0, base + scarcity * 0.15), 4)


def choose_discard(hand: Dict[int, int], legal_types: List[int], *,
                   all_discards: Dict[int, int],
                   opp_discards: List[List[int]],
                   opp_meld_counts: List[int],
                   wall_remain: int,
                   smart: bool = True) -> int:
    """返回应打出的 tile type。smart=True 启用向听+防守+攻防切换。"""
    if not smart or not legal_types:
        # 旧基线：打数量最少的孤张，红中尽量留
        return min(legal_types, key=lambda t: (0 if t != T.ZHONG else 1, hand.get(t, 0), t))

    my_xt = _xiangting_of(hand, all_discards)
    threat = sum(opp_meld_counts)  # 对手总亮面子数，作为威胁代理
    late = wall_remain < 40
    # 攻防切换：自己离听远（向听>=2）且对手有威胁/牌局晚期 → 防守优先
    defend = (my_xt >= 2) and (threat >= 1 or late)

    scored = []
    for t in legal_types:
        h2 = dict(hand)
        h2[t] = h2.get(t, 0) - 1
        if h2[t] <= 0:
            del h2[t]
        ta = ting_analysis(h2, all_discards)
        xt = ta.get("xiangting", 99)
        useful = len(ta.get("useful_tiles", []))
        danger = tile_danger(t, all_discards, opp_discards, opp_meld_counts, wall_remain)
        zhong = 1 if t == T.ZHONG else 0
        # 进攻排序：向听优先 → 有效进张多 → 不打红中 → 危险低 → 牌序
        atk_key = (xt, -useful, zhong, danger, t)
        # 防守排序：不打红中 → 危险最低 → 向听尽量不坏 → 牌序
        def_key = (zhong, danger, xt, t)
        scored.append((atk_key, def_key, t))

    if defend:
        # 防守：在「向听不劣于当前最优太多」的候选里选最安全的
        best_xt = min(s[0][0] for s in scored)
        pool = [s for s in scored if s[0][0] <= best_xt + 1] or scored
        return min(pool, key=lambda s: s[1])[2]
    return min(scored, key=lambda s: s[0])[2]


# ---------------- Agent ----------------

class HeuristicAgent:
    def __init__(self, seed: int | None = None, smart: bool = True):
        self.rng = random.Random(seed)
        self.smart = smart

    def _ctx(self, game: Game, pos: int):
        all_discards: Dict[int, int] = {}
        opp_discards: List[List[int]] = []
        opp_meld_counts: List[int] = []
        for i, p in enumerate(game.players):
            for t in p.discards:
                all_discards[t] = all_discards.get(t, 0) + 1
            if i != pos:
                opp_discards.append(list(p.discards))
                opp_meld_counts.append(len(p.melds))
        return all_discards, opp_discards, opp_meld_counts

    def step(self, game: Game, pos: int) -> int:
        """返回动作 code：0..27 出牌索引；28 碰；29 杠；30 过。"""
        if game.decision_mode == "response":
            acts = game.legal_actions()
            if ACTION_GANG in acts:
                return ACTION_GANG
            if ACTION_PENG in acts:
                return ACTION_PENG
            return ACTION_PASS
        hand = game.players[pos].hand
        legal = game.legal_discards()
        all_discards, opp_discards, opp_meld = self._ctx(game, pos)
        tile = choose_discard(hand, legal, all_discards=all_discards,
                              opp_discards=opp_discards, opp_meld_counts=opp_meld,
                              wall_remain=len(game.wall), smart=self.smart)
        return T.TYPE_TO_INDEX[tile]
