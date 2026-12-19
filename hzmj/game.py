"""红中麻将对局引擎：发牌、摸打、碰杠、胡牌判定与番型。

仅实现四人对局的核心推演，决策点（出牌）暴露给外部 agent；
碰/杠/胡/过的响应由 ResponsePolicy 自动决定（胡牌恒为优先）。
"""
from __future__ import annotations

import random
from typing import List, Optional, Tuple, Dict

from . import tile as T

MELD_PENG = "peng"
MELD_MINGGANG = "minggang"
MELD_ANGANG = "angang"
MELD_BUGANG = "bugang"

# 联合动作空间编码：0..27 = 打出该索引对应的牌；28=碰 29=杠 30=过
ACTION_PENG = T.NUM_KINDS      # 28
ACTION_GANG = T.NUM_KINDS + 1  # 29（响应他家出牌时为明杠）
ACTION_PASS = T.NUM_KINDS + 2  # 30
NUM_ACTIONS = T.NUM_KINDS + 3  # 31


# ---------------- 胡牌判定（红中万能赖子） ----------------
from functools import lru_cache


def _to_suited_counts(hand: Dict[int, int]) -> Tuple[Tuple[int, ...], int]:
    counts = [0] * 27
    jokers = 0
    for t, c in hand.items():
        if t == T.ZHONG:
            jokers += c
        else:
            counts[T.TYPE_TO_INDEX[t]] += c
    return tuple(counts), jokers


@lru_cache(maxsize=None)
def _can_form_melds(counts: Tuple[int, ...], jokers: int) -> bool:
    """counts: 27 维万筒条计数（tuple）；判断能否用 jokers 个赖子凑成若干面子（刻/顺）。"""
    i = -1
    for k in range(27):
        if counts[k] > 0:
            i = k
            break
    if i == -1:
        return jokers % 3 == 0  # 剩余赖子自成刻
    cl = list(counts)
    rank = i % 9
    # 方案 A：以 i 为刻（real + joker 补到 3）
    for use in (3, 2, 1):
        if cl[i] >= use and (3 - use) <= jokers:
            cl[i] -= use
            if _can_form_melds(tuple(cl), jokers - (3 - use)):
                return True
            cl[i] += use
    # 方案 B：以 i 开头的顺子 i, i+1, i+2（同花色 rank<=6）
    if rank <= 6:
        j_used = 0
        cl[i] -= 1
        if cl[i + 1] >= 1:
            cl[i + 1] -= 1
        else:
            j_used += 1
        if cl[i + 2] >= 1:
            cl[i + 2] -= 1
        else:
            j_used += 1
        if j_used <= jokers and _can_form_melds(tuple(cl), jokers - j_used):
            return True
    return False


@lru_cache(maxsize=None)
def _triplets_only(counts: Tuple[int, ...], jokers: int) -> bool:
    """判断能否全部由刻子组成（无顺子）。"""
    i = -1
    for k in range(27):
        if counts[k] > 0:
            i = k
            break
    if i == -1:
        return jokers % 3 == 0
    cl = list(counts)
    for use in (3, 2, 1):
        if cl[i] >= use and (3 - use) <= jokers:
            cl[i] -= use
            if _triplets_only(tuple(cl), jokers - (3 - use)):
                return True
            cl[i] += use
    return False


def _seven_pairs(counts, jokers: int) -> bool:
    odds = sum(1 for c in counts if c % 2 == 1)
    return jokers >= odds  # 张数恰 14 时凑成 7 对（见 README 推导）


def can_hu(hand: Dict[int, int]) -> bool:
    """手牌（含赖子）是否可胡：3k+2 张，4 面子 + 1 将（七对另判）。"""
    total = sum(hand.values())
    if total % 3 != 2:
        return False
    counts, jokers = _to_suited_counts(hand)
    if total == 14 and _seven_pairs(counts, jokers):
        return True
    cl = list(counts)
    for idx in range(27):
        if cl[idx] >= 2:
            cl[idx] -= 2
            if _can_form_melds(tuple(cl), jokers):
                return True
            cl[idx] += 2
    if jokers >= 2 and _can_form_melds(counts, jokers - 2):
        return True
    return False


def _all_melds_are_triplets(counts, jokers: int) -> bool:
    cl = list(counts)
    for idx in range(27):
        if cl[idx] >= 2:
            cl[idx] -= 2
            if _triplets_only(tuple(cl), jokers):
                return True
            cl[idx] += 2
    if jokers >= 2 and _triplets_only(counts, jokers - 2):
        return True
    return False


def get_fans(hand: Dict[int, int]) -> List[str]:
    """返回番型列表（可叠加）。调用前应确保 can_hu=True。"""
    total = sum(hand.values())
    counts, jokers = _to_suited_counts(hand)
    fans: List[str] = []
    is_seven = total == 14 and _seven_pairs(counts, jokers)
    if is_seven:
        fans.append("七对")
    suits = {T.suit_of(t) for t, c in hand.items() if t != T.ZHONG and c > 0}
    if len(suits) == 1 and suits != {3}:
        fans.append("清一色")
    if not is_seven and _all_melds_are_triplets(counts, jokers):
        fans.append("碰碰胡")
    if not fans:
        fans.append("平胡")
    return fans


# ---------------- 听牌分析（ting / 向听数 / 有效进张） ----------------

def _copy_hand(hand: Dict[int, int]) -> Dict[int, int]:
    return {t: c for t, c in hand.items()}


def ting_analysis(hand: Dict[int, int], discards: Dict[int, int] | None = None) -> dict:
    """听牌分析。

    Args:
        hand: 当前玩家手牌 type->count（含赖子），张数应为 3k+1（出牌前）或 3k+2（摸牌后）。
        discards: 全局已知弃牌 type->count（可选），用于计算牌墙中实际可摸到的张数。

    Returns:
        dict 字段：
          - is_hu: bool      手牌是否已可胡（摸牌后直接胡的情况）
          - is_ting: bool    是否处于听牌状态（再摸一张即可胡）
          - ting_tiles: list[int]   听的牌 type 列表（摸到即可胡）
          - ting_count: int  听牌张数（牌墙中剩余可摸张数，扣除弃牌与手牌中已有的）
          - useful_tiles: list[int] 有效进张列表（摸到后向听数减少的牌）
          - xiangting: int   向听数：0=听牌，1=差一张进入听牌，2+=差多张
          - hu_if_draw: dict {tile_type: fans} 若摸到某张可胡时的番型（仅供评估用）
    """
    from . import tile as _T
    discards = discards or {}
    total = sum(hand.values())
    result = {
        "is_hu": False, "is_ting": False, "ting_tiles": [],
        "ting_count": 0, "useful_tiles": [], "xiangting": 2, "hu_if_draw": {},
    }

    # 已是胡牌型（张数 3k+2 且 can_hu）
    if total % 3 == 2 and can_hu(hand):
        result["is_hu"] = True
        result["xiangting"] = -1
        return result

    # 候选进张：所有 28 种 type，扣除"已经不可能摸到的"（手牌 + 弃牌，红中上限 8）
    def remaining(t: int) -> int:
        seen = hand.get(t, 0) + discards.get(t, 0)
        return max(0, _T.tiles_of(t) - seen)

    candidates = [t for t in _T.ALL_TYPES if remaining(t) > 0]

    # 1) 听牌检测：摸一张后 can_hu
    ting_tiles = []
    hu_if_draw = {}
    for t in candidates:
        h2 = _copy_hand(hand)
        h2[t] = h2.get(t, 0) + 1
        if can_hu(h2):
            ting_tiles.append(t)
            hu_if_draw[t] = get_fans(h2)
    if ting_tiles:
        result["is_ting"] = True
        result["ting_tiles"] = ting_tiles
        result["ting_count"] = sum(remaining(t) for t in ting_tiles)
        result["xiangting"] = 0
        result["hu_if_draw"] = hu_if_draw

    # 2) 向听数 & 有效进张（仅当尚未听牌时计算）
    if not result["is_ting"]:
        # 向听数 1 判定：是否存在「打出一张 → 进入听牌」
        # 简化：对每个候选进张 t，摸入后再判听牌距离；若摸入后 is_ting 则 useful
        useful = []
        xiangting = 2  # 默认上限
        for t in candidates:
            h2 = _copy_hand(hand)
            h2[t] = h2.get(t, 0) + 1
            # 摸入 t 后若可直接胡，已被 ting 分支覆盖；这里检查摸入后是否进入听牌（再摸一张胡）
            sub_ting = False
            for t2 in _T.ALL_TYPES:
                if t2 == t and remaining(t2) <= 1:
                    continue
                h3 = _copy_hand(h2)
                h3[t2] = h3.get(t2, 0) + 1
                if can_hu(h3):
                    sub_ting = True
                    break
            if sub_ting:
                useful.append(t)
                xiangting = 1
        result["useful_tiles"] = useful
        result["xiangting"] = xiangting
    else:
        # 已听牌时，useful_tiles 即 ting_tiles
        result["useful_tiles"] = ting_tiles

    return result


def dianpao_risk(hand: Dict[int, int], tile: int) -> float:
    """评估打出 tile 的点炮风险：返回 0.0~1.0 的风险分。

    简化口径：遍历其他玩家可能的手牌组合成本太高，此处用"该 tile 在剩余牌中越稀有、
    且自己手牌中该花色集中度越低，点炮概率越高"的启发式近似，作为 reward shaping 的惩罚信号。
    精确判定需服务端配合，训练侧用此近似足以引导 agent 规避明显危险牌。
    """
    from . import tile as _T
    if tile == _T.ZHONG:
        return 0.0  # 赖子不会被点炮胡（规则上赖子可替代，但打出赖子本身是低效而非点炮风险）
    remaining = _T.tiles_of(tile) - hand.get(tile, 0)
    # 剩余越少，说明越可能在别人家凑成刻/顺，打出被胡的概率越高
    scarcity = 1.0 - (remaining / _T.tiles_of(tile))
    return round(scarcity * 0.6, 4)  # 上限 0.6，保留给终局奖励主导


# ---------------- 玩家状态 ----------------

class Player:
    def __init__(self, pos: int):
        self.pos = pos
        self.hand: Dict[int, int] = {}   # type -> count（暗牌，含赖子）
        self.melds: List[Tuple[str, int]] = []  # (meld_type, tile_type)
        self.discards: List[int] = []    # 自己打出的牌
        self.is_dealer = False

    def hand_size(self) -> int:
        return sum(self.hand.values())

    def add_tile(self, t: int):
        self.hand[t] = self.hand.get(t, 0) + 1

    def remove_tile(self, t: int) -> bool:
        if self.hand.get(t, 0) > 0:
            self.hand[t] -= 1
            if self.hand[t] == 0:
                del self.hand[t]
            return True
        return False

    def counts_vec(self) -> List[int]:
        vec = [0] * T.NUM_KINDS
        for t, c in self.hand.items():
            vec[T.TYPE_TO_INDEX[t]] += c
        return vec


# ---------------- 对局 ----------------

class Game:
    def __init__(self, seed: Optional[int] = None):
        self.rng = random.Random(seed)
        self.players = [Player(i) for i in range(T.NUM_PLAYERS)]
        self.wall: List[int] = []
        self.current = 0
        self.last_discard: Optional[Tuple[int, int]] = None  # (from_pos, tile)
        self.winner: Optional[int] = None
        self.win_info: Optional[dict] = None
        self.done = False
        self.allow_step_back = False
        self.np_random = None  # 由 Env.seed 注入
        # 决策状态机：'discard'=当前玩家需出牌；'response'=当前玩家需对 last_discard 选 碰/杠/过
        self.decision_mode = "discard"
        self.response_order: List[int] = []  # 待响应的玩家序列（逆时针）
        self.response_idx = 0

    # ---- rlcard game 接口 ----
    def get_num_players(self) -> int:
        return T.NUM_PLAYERS

    def get_num_actions(self) -> int:
        return NUM_ACTIONS  # 31：28 出牌 + 碰 + 杠 + 过

    def get_player_id(self) -> int:
        return self.current

    def is_over(self) -> bool:
        return self.done

    def init_game(self):
        self.deal()
        self.decision_mode = "discard"
        self.check_zimo()  # 天胡
        return self.get_state(self.current), self.current

    def get_state(self, pos: int) -> dict:
        return {
            "current_player": pos,
            "hand": dict(self.players[pos].hand),
            "decision_mode": self.decision_mode,
            "legal_actions": self.legal_actions(),
            "wall_remain": len(self.wall),
            "last_discard": self.last_discard,
            "players_discards": [list(p.discards) for p in self.players],
            "players_meld_counts": [len(p.melds) for p in self.players],
        }

    def get_legal_actions(self, state: dict | None = None) -> List[int]:
        return self.legal_actions()

    def step(self, action: int):
        """执行一个联合动作。action: 0..27 出牌；28 碰；29 杠；30 过。"""
        if self.decision_mode == "discard":
            tile = T.INDEX_TO_TYPE.get(action, action)
            assert tile in self.players[self.current].hand, f"非法出牌 {tile}"
            self.play_discard(tile)
            self._after_discard()
        else:  # response 模式
            self._handle_response(action)
        if not self.done and self.decision_mode == "discard":
            self.check_zimo()
        return self.get_state(self.current), self.current

    # ---- 发牌 ----
    def deal(self):
        # 重置所有玩家状态（Game 对象跨局复用）
        for p in self.players:
            p.hand = {}
            p.melds = []
            p.discards = []
            p.is_dealer = False
        self.wall = T.build_wall(self.rng)
        self.current = 0
        self.last_discard = None
        self.winner = None
        self.win_info = None
        self.done = False
        self.decision_mode = "discard"
        self.response_order = []
        self.response_idx = 0
        for _ in range(13):
            for p in range(T.NUM_PLAYERS):
                self.players[p].add_tile(self.wall.pop(0))
        # 庄家 0 多摸一张
        self.players[0].is_dealer = True
        self.players[0].add_tile(self.wall.pop(0))
        self.current = 0

    # ---- 当前玩家合法动作 ----
    def legal_discards(self) -> List[int]:
        return sorted(self.players[self.current].hand.keys())

    def legal_actions(self) -> List[int]:
        """返回当前决策点的合法动作 code 列表。"""
        if self.decision_mode == "discard":
            return [T.TYPE_TO_INDEX[t] for t in self.legal_discards()]
        # response 模式：根据 last_discard 判定该玩家可碰/可杠
        actions = [ACTION_PASS]
        if self.last_discard is not None:
            _, tile = self.last_discard
            pl = self.players[self.current]
            if pl.hand.get(tile, 0) >= 2:
                actions.append(ACTION_PENG)
            if pl.hand.get(tile, 0) >= 3:
                actions.append(ACTION_GANG)
        return actions

    def can_hu_now(self, pos: int) -> bool:
        return can_hu(self.players[pos].hand)

    def _draw(self, pos: int):
        if self.wall:
            self.players[pos].add_tile(self.wall.pop(0))

    # ---- 执行出牌（agent 决策） ----
    def play_discard(self, tile: int) -> dict:
        """当前玩家打出 tile。返回转移信息。"""
        p = self.current
        assert self.players[p].remove_tile(tile), f"非法出牌 {tile}，手牌 {self.players[p].hand}"
        self.players[p].discards.append(tile)
        self.last_discard = (p, tile)
        return {"discard": tile, "from": p}

    # ---- 出牌后：判定点炮胡（自动），否则设置响应决策点 ----
    def _after_discard(self):
        """当前玩家出牌后调用。点炮胡自动终止；否则把可碰/杠的玩家设为响应决策点。"""
        from_pos, tile = self.last_discard
        order = [(from_pos + 1 + d) % T.NUM_PLAYERS for d in range(T.NUM_PLAYERS - 1)]
        # 1) 点炮胡：优先（自动短路，不由 agent 决策）
        for pos in order:
            pl = self.players[pos]
            pl.add_tile(tile)
            if can_hu(pl.hand):
                self.winner = pos
                self.win_info = {"fans": get_fans(pl.hand), "zimo": False, "dianpao_from": from_pos}
                pl.remove_tile(tile)
                self.done = True
                return
            pl.remove_tile(tile)
        # 2) 收集可碰/杠的响应者（保持逆时针顺序），交给 agent 逐个决策
        responders = []
        for pos in order:
            pl = self.players[pos]
            if pl.hand.get(tile, 0) >= 2:  # 可碰或可杠
                responders.append(pos)
        if responders:
            self.response_order = responders
            self.response_idx = 0
            self.current = responders[0]
            self.decision_mode = "response"
        else:
            # 无人响应 → 下家摸牌
            self.last_discard = None
            nxt = (from_pos + 1) % T.NUM_PLAYERS
            self.current = nxt
            self._draw(nxt)
            self.decision_mode = "discard"
            # 摸牌后先判自摸（含最后一张），再判荒庄
            if can_hu(self.players[nxt].hand):
                self.winner = nxt
                self.win_info = {"fans": get_fans(self.players[nxt].hand), "zimo": True}
                self.done = True
            elif not self.wall:
                self.done = True
                self.win_info = {"draw": True}

    def _handle_response(self, action: int):
        """response 模式下处理 agent 的 碰/杠/过 决策。"""
        assert self.decision_mode == "response" and self.last_discard is not None
        from_pos, tile = self.last_discard
        pos = self.current
        pl = self.players[pos]
        if action == ACTION_PENG and pl.hand.get(tile, 0) >= 2:
            pl.remove_tile(tile); pl.remove_tile(tile)
            pl.melds.append((MELD_PENG, tile))
            self.last_discard = None
            self.response_order = []
            self.current = pos
            self.decision_mode = "discard"  # 碰后该玩家需出牌（下一步 agent 决策）
        elif action == ACTION_GANG and pl.hand.get(tile, 0) >= 3:
            pl.remove_tile(tile); pl.remove_tile(tile); pl.remove_tile(tile)
            pl.melds.append((MELD_MINGGANG, tile))
            self._draw(pos)  # 杠后补摸一张
            self.last_discard = None
            self.response_order = []
            self.current = pos
            self.decision_mode = "discard"
        else:  # PASS（或非法动作兜底为过）
            self.response_idx += 1
            if self.response_idx < len(self.response_order):
                self.current = self.response_order[self.response_idx]
                # 仍在 response 模式
            else:
                # 全部过 → 下家摸牌
                self.last_discard = None
                self.response_order = []
                nxt = (from_pos + 1) % T.NUM_PLAYERS
                self.current = nxt
                self._draw(nxt)
                self.decision_mode = "discard"
        # 摸牌后（杠补摸/全部过摸牌）若牌墙空，先判自摸再判荒庄
        if self.decision_mode == "discard" and not self.wall and not self.done:
            if can_hu(self.players[self.current].hand):
                self.winner = self.current
                self.win_info = {"fans": get_fans(self.players[self.current].hand), "zimo": True}
                self.done = True
            else:
                self.done = True
                self.win_info = {"draw": True}

    def _heuristic_discard(self, pos: int) -> int:
        """简易弃牌：打数量最少的非赖子牌（启发式基线用）。"""
        hand = self.players[pos].hand
        return min(hand.keys(), key=lambda t: (0 if t != T.ZHONG else 1, hand[t], t))

    # ---- 自摸检测（在摸牌后、出牌前由 env 检查） ----
    def check_zimo(self) -> bool:
        p = self.current
        if can_hu(self.players[p].hand):
            self.winner = p
            self.win_info = {"fans": get_fans(self.players[p].hand), "zimo": True}
            self.done = True
            return True
        return False
