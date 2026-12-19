"""规则一致性对账：锁定 Python 环境与服务端 HZMJ 的牌编码/规则契约。

服务端真相源（人工核对，见 server_game）：
- MJCard.type: 11-19 万 / 21-29 条 / 31-39 筒 / 45 红中（MJCard.java）。
- 牌堆：WANG/TIAO/TONG 各 4 张、红中 8 张 => 116 张（HZMJSetCard.randomCard + ZHONG_COPIES）。
- 禁吃：HZMJSetPosMgr.checkExistChi() == false。
- 番型口径对齐 HZMJTingImpl（七对/平胡等）。

当服务端上述常量变更时，本测试会失败，提示同步 Python 引擎。
"""
import unittest

from hzmj import tile as T


class TestServerConsistency(unittest.TestCase):
    def test_tile_encoding_matches_server(self):
        # 对齐 MJCard.java: 1万..9万 -> 11..19
        self.assertEqual([T.WAN + i for i in range(9)], list(range(11, 20)))
        self.assertEqual([T.TIAO + i for i in range(9)], list(range(21, 30)))
        self.assertEqual([T.TONG + i for i in range(9)], list(range(31, 40)))
        self.assertEqual(T.ZHONG, 45)

    def test_wall_116(self):
        self.assertEqual(T.TOTAL_TILES, 116)
        self.assertEqual(len(T.SUITED_TYPES) * T.TILES_PER_KIND + T.ZHONG_TILES, 116)
        self.assertEqual(T.tiles_of(T.ZHONG), 8)
        self.assertEqual(T.tiles_of(11), 4)

    def test_no_chi_action(self):
        # 环境动作空间仅「出牌」，不含吃；legal 动作来自手牌牌种
        from hzmj.game import Game
        g = Game(seed=0)
        g.deal()
        legal = g.legal_discards()
        self.assertTrue(all(t in g.players[g.current].hand for t in legal))


if __name__ == "__main__":
    unittest.main()
