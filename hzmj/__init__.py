"""红中麻将（HZMJ）规则引擎与 RLcard 环境。"""
from .tile import (
    WAN, TIAO, TONG, ZHONG, SUITED_TYPES, ALL_TYPES, TYPE_TO_INDEX,
    INDEX_TO_TYPE, ZHONG_INDEX, NUM_KINDS, TILES_PER_KIND, TOTAL_TILES,
    NUM_PLAYERS, build_wall, type_name, suit_of, is_suited,
)
from .game import (
    Player, Game, can_hu, get_fans,
    MELD_PENG, MELD_MINGGANG, MELD_ANGANG, MELD_BUGANG,
)

__all__ = [
    "WAN", "TIAO", "TONG", "ZHONG", "SUITED_TYPES", "ALL_TYPES",
    "TYPE_TO_INDEX", "INDEX_TO_TYPE", "ZHONG_INDEX", "NUM_KINDS",
    "TILES_PER_KIND", "TOTAL_TILES", "NUM_PLAYERS", "build_wall",
    "type_name", "suit_of", "is_suited", "Player", "Game", "can_hu",
    "get_fans", "MELD_PENG", "MELD_MINGGANG", "MELD_ANGANG", "MELD_BUGANG",
]
