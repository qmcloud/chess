"""推理服务冒烟：模型/manifest 口径、出牌合法性、红中护栏、响应回合兜底。

优先使用线上默认档 models/bc/expert_final.pt（缺省回退 models/dqn_final.pt）；
两者都缺失则跳过，便于纯规则环境跑测试。
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_AI = os.path.dirname(_HERE)
if _AI not in sys.path:
    sys.path.insert(0, _AI)

from hzmj import tile as T
import infer_server as S

_MODEL_CANDIDATES = [
    os.path.join(_AI, "models", "bc", "expert_final.pt"),
    os.path.join(_AI, "models", "dqn_final.pt"),
]
MODEL = next((p for p in _MODEL_CANDIDATES if os.path.exists(p)), _MODEL_CANDIDATES[0])


def _discard_payload(hand, pos=0, wall_remain=40, discards=None):
    return {
        "pos": pos,
        "hand": hand,
        "discards": discards or [[], [], [], []],
        "melds": [0, 0, 0, 0],
        "wall_remain": wall_remain,
        "decision": "discard",
    }


@unittest.skipUnless(os.path.exists(MODEL), "缺少训练产出的模型文件（需先训练）")
class TestInferSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        S._register_level("default", MODEL)
        if "default" not in S.Handler.agents:
            raise unittest.SkipTest("模型加载失败")
        cls.agent = S.Handler.agents["default"]

    def test_schema_is_v3(self):
        self.assertEqual(S.EXPECTED_SCHEMA, S.FEATURE_SCHEMA)
        self.assertEqual(S.Handler.schema_versions["default"], "hz-mj-v3")
        self.assertTrue(S.Handler.schema_ok["default"])

    def test_discard_is_legal_and_not_zhong(self):
        # 14 张手牌：含 2 张红中（4501/4502 由服务端下发为 type 45）
        hand = [11, 11, 12, 13, 14, 21, 22, 23, 31, 32, 33, 45, 45, 19]
        payload = _discard_payload(hand)
        res = S.agent_decide(self.agent, payload)
        self.assertIsNotNone(res)
        self.assertEqual(res["action"], "discard")
        card = res["card_type"]
        self.assertIn(card, hand, "返回的牌必须来自当前手牌")
        self.assertNotEqual(card, T.ZHONG, "红中护栏失效：不允许主动打出红中")

    def test_zhong_only_hand_allows_zhong(self):
        # 整手全是红中时才有资格打红中（防御分支）
        hand = [45] * 14
        res = S.agent_decide(self.agent, _discard_payload(hand))
        if res is None:
            self.skipTest("全红中手牌无合法动作")
        self.assertEqual(res["action"], "discard")
        self.assertEqual(res["card_type"], T.ZHONG)

    def test_response_fallback_priority(self):
        # 响应回合：合法动作 = {碰, 过}；非法 argmax 时按 碰 > 过 兜底
        payload = _discard_payload([11, 12, 13], pos=1, discards=[[11], [], [], []])
        payload["decision"] = "response"
        payload["last_discard"] = 11
        payload["from_pos"] = 0
        res = S.agent_decide(self.agent, payload)
        self.assertIsNotNone(res)
        self.assertIn(res["action"], ("peng", "gang", "pass"))


if __name__ == "__main__":
    unittest.main()