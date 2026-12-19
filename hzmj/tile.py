"""红中麻将牌编码与牌堆。

对齐服务端 server_game 的 MJCard.type 编码：
    11-19 万(wan)   21-29 条(tiao)   31-39 筒(tong)   45 红中(zhong)
牌堆共 116 张：万筒条各 36 张（1-9 各 4）+ 红中 8 张（HZMJSetCard.ZHONG_COPIES）。
"""
from __future__ import annotations

import random
from typing import List

# 各花色的 type 起点
WAN = 11   # 11..19
TIAO = 21  # 21..29
TONG = 31  # 31..39
ZHONG = 45

# 27 种万筒条 type（11..19, 21..29, 31..39）
SUITED_TYPES: List[int] = [s + n for s in (WAN, TIAO, TONG) for n in range(0, 9)]
# 红中 type
ALL_TYPES: List[int] = SUITED_TYPES + [ZHONG]  # 28 种

# 内部紧凑索引 0..27（27 花色 + 红中在末尾），用于向量化
TYPE_TO_INDEX = {t: i for i, t in enumerate(ALL_TYPES)}
INDEX_TO_TYPE = {i: t for t, i in TYPE_TO_INDEX.items()}
ZHONG_INDEX = TYPE_TO_INDEX[ZHONG]
NUM_KINDS = len(ALL_TYPES)  # 28

TILES_PER_KIND = 4
# 红中张数（对齐服务端 HZMJSetCard.ZHONG_COPIES = 8）
ZHONG_TILES = 8
TOTAL_TILES = len(SUITED_TYPES) * TILES_PER_KIND + ZHONG_TILES  # 116


def tiles_of(t: int) -> int:
    """该牌型在牌堆中的总张数：红中 8，其余 4。"""
    return ZHONG_TILES if t == ZHONG else TILES_PER_KIND

# 单局人数
NUM_PLAYERS = 4


def type_name(t: int) -> str:
    if WAN <= t <= 19:
        return f"{t - 10}万"
    if TIAO <= t <= 29:
        return f"{t - 20}条"
    if TONG <= t <= 39:
        return f"{t - 30}筒"
    if t == ZHONG:
        return "红中"
    return f"未知({t})"


def build_wall(rng: random.Random | None = None) -> List[int]:
    """构建并洗牌 116 张牌，返回 type 列表（顺序即摸牌顺序，从头摸）。"""
    rng = rng or random.Random()
    wall: List[int] = []
    for t in SUITED_TYPES:
        wall.extend([t] * TILES_PER_KIND)
    wall.extend([ZHONG] * ZHONG_TILES)
    assert len(wall) == TOTAL_TILES, f"牌堆张数错误: {len(wall)}"
    rng.shuffle(wall)
    return wall


def is_suited(t: int) -> bool:
    return t in TYPE_TO_INDEX and t != ZHONG


def suit_of(t: int) -> int:
    """返回花色组 0=万 1=条 2=筒 3=红中，用于清一色判定。"""
    if WAN <= t <= 19:
        return 0
    if TIAO <= t <= 29:
        return 1
    if TONG <= t <= 39:
        return 2
    return 3  # 红中
