"""规则引擎单元测试：牌堆、发牌、胡牌判定、番型、禁吃、赖子。"""
import unittest

from hzmj import tile as T
from hzmj.game import Game, can_hu, get_fans


class TestTile(unittest.TestCase):
    def test_wall_116(self):
        from collections import Counter
        wall = T.build_wall(__import__("random").Random(0))
        self.assertEqual(len(wall), T.TOTAL_TILES)  # 116
        c = Counter(wall)
        for t in T.SUITED_TYPES:
            self.assertEqual(c[t], 4)
        self.assertEqual(c[T.ZHONG], 8)

    def test_deal(self):
        g = Game(seed=1)
        g.deal()
        sizes = [p.hand_size() for p in g.players]
        self.assertEqual(sizes, [14, 13, 13, 13])
        total = sum(sizes) + len(g.wall)
        self.assertEqual(total, T.TOTAL_TILES)


class TestHu(unittest.TestCase):
    def _hand(self, d):
        return d

    def test_pinghu(self):
        # 11,11,11 12,13,14 21,22,23 31,32,33 + 15,15 将 -> 平胡（14张）
        hand = {11: 3, 12: 1, 13: 1, 14: 1, 21: 1, 22: 1, 23: 1,
                31: 1, 32: 1, 33: 1, 15: 2}
        self.assertTrue(can_hu(hand))
        self.assertIn("平胡", get_fans(hand))

    def test_joker_fill(self):
        # 红中补缺牌成胡：12,13 + 红中 当 14；其余成组 + 将
        hand = {11: 3, 12: 1, 13: 1, T.ZHONG: 1, 21: 1, 22: 1, 23: 1,
                31: 1, 32: 1, 33: 1, 15: 2}
        self.assertTrue(can_hu(hand))

    def test_seven_pairs(self):
        hand = {11: 2, 12: 2, 13: 2, 14: 2, 21: 2, 22: 2, 23: 2}
        self.assertTrue(can_hu(hand))
        self.assertIn("七对", get_fans(hand))

    def test_qingyise(self):
        hand = {11: 3, 12: 1, 13: 1, 14: 1, 15: 1, 16: 1, 17: 1,
                18: 1, 19: 1, 12: 1} if False else {
            11: 3, 12: 3, 13: 3, 14: 3, 15: 2}
        self.assertTrue(can_hu(hand))
        self.assertIn("清一色", get_fans(hand))

    def test_pengpeng(self):
        hand = {11: 3, 12: 3, 21: 3, 22: 3, 23: 2}
        self.assertTrue(can_hu(hand))
        self.assertIn("碰碰胡", get_fans(hand))

    def test_not_hu(self):
        hand = {11: 1, 12: 1, 13: 1, 21: 1, 22: 1, 23: 1,
                31: 1, 32: 1, 33: 1, 15: 2, 16: 1, 17: 1}  # 14 张但不成
        self.assertFalse(can_hu(hand))


class TestNoChi(unittest.TestCase):
    def test_legal_discards_only(self):
        # env/engine 不提供「吃」动作；legal_discards 仅返回手牌牌种
        g = Game(seed=2)
        g.deal()
        self.assertTrue(all(t in g.players[g.current].hand for t in g.legal_discards()))


class TestGameRun(unittest.TestCase):
    def test_random_game_finishes(self):
        # 全随机驱动（响应点可碰则随机碰/过），覆盖出牌→响应→摸牌→荒庄全链路
        import random
        g = Game(seed=3)
        g.deal()
        for _ in range(20000):
            if g.done:
                break
            acts = g.legal_actions()
            self.assertTrue(acts, "每个决策点都应存在合法动作")
            g.step(random.choice(acts))
        self.assertTrue(g.done)


if __name__ == "__main__":
    unittest.main()
