"""机器人 AI 推理服务（本地 HTTP）。

加载训练好的 DQN/NFSP 模型，为服务端 HZMJRobotAI 提供决策：
    POST /discard
        请求（新格式，字段齐全时决策质量最高）：
        {
          "hand": [type,...],                 # 当前玩家手牌（必填）
          "discards": [[...],[...],[...],[...]],  # 4 家弃牌历史（可选）
          "melds":   [..],                    # 4 家已亮面子（可选，list 或 计数）
          "wall_remain": int,                 # 牌墙剩余（可选）
          "pos": int,                         # 当前玩家座位 0-3（可选，默认 0）
          "decision": "discard" | "response", # 决策模式（可选，默认 discard）
          "last_discard": type | null,        # response 模式：上家打出的牌
          "from_pos": int,                    # response 模式：出牌者座位（可选）
          "allow_zhong": bool                 # 是否允许打出红中（可选，默认 false）
        }
        旧格式兼容：仅 {"hand":[...]} 视为 discard 模式、空上下文兜底。
        返回：
          {"action":"discard","card_type": N}
          {"action":"peng"} | {"action":"gang"} | {"action":"pass"}
    GET  /health -> {"status":"ok","model":...,"schema":...}

复用 HongzhongMahjongEnv 的状态编码（_extract_state，hz-mj-v3 / 134 维），
保证推理输入与训练严格一致；manifest 的 feature_schema_version 不匹配时
/discard 返回 503，触发服务端机器人回退启发式。

用法：
    python infer_server.py --model models/v2/nfsp_final.pt --host 127.0.0.1 --port 9911
"""
from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import torch

from hzmj.env import HongzhongMahjongEnv, FEATURE_SCHEMA
from hzmj import tile as T
from hzmj.bc_agent import BCPolicyAgent  # noqa: F401  # 确保 torch.load 可反序列化 BC 模型

# 特征口径版本（8 红中牌墙）：与训练产物 manifest 的 feature_schema_version 必须一致
EXPECTED_SCHEMA = FEATURE_SCHEMA

# 联合动作码（与 hzmj/game.py 保持一致）
ACTION_PENG = 28
ACTION_GANG = 29
ACTION_PASS = 30


def _manifest_candidates(model_path: str):
    return [
        os.path.splitext(model_path)[0] + ".manifest.json",
        model_path + ".manifest.json",
    ]


def load_agent(path: str):
    """返回 (agent, manifest)。manifest 缺失则为空 dict。"""
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    agent = torch.load(path, weights_only=False)
    manifest = {}
    for cand in _manifest_candidates(path):
        if os.path.exists(cand):
            with open(cand, encoding="utf-8") as f:
                manifest = json.load(f)
            break
    return agent, manifest


def _build_game(data: dict):
    """根据请求字段构造一个与训练一致的 game state，返回 (env, g, pos)。"""
    env = HongzhongMahjongEnv({"seed": 0})
    g = env.game
    pos = int(data.get("pos", 0))
    pos = max(0, min(pos, 3))

    # 清空四家状态，避免 init_game 发牌残留干扰特征
    for pl in g.players:
        pl.hand = {}
        pl.discards = []
        pl.melds = []

    # 当前玩家手牌
    cp = g.players[pos]
    for t in data.get("hand", []) or []:
        ti = int(t)
        cp.hand[ti] = cp.hand.get(ti, 0) + 1

    # 各家弃牌
    discards = data.get("discards")
    if isinstance(discards, list) and len(discards) == 4:
        for i, ds in enumerate(discards):
            if isinstance(ds, list):
                g.players[i].discards = [int(x) for x in ds]

    # 各家面子（_extract_state 只用到 len(melds)）
    melds = data.get("melds")
    if isinstance(melds, list) and len(melds) == 4:
        for i, ms in enumerate(melds):
            if isinstance(ms, int):
                g.players[i].melds = [None] * ms
            elif isinstance(ms, list):
                g.players[i].melds = list(ms)

    # 牌墙剩余
    if "wall_remain" in data and data["wall_remain"] is not None:
        wr = int(data["wall_remain"])
        if wr <= 0:
            g.wall = []
        elif wr < len(g.wall):
            g.wall = g.wall[:wr]
        else:
            g.wall = g.wall + [0] * (wr - len(g.wall))

    g.current = pos
    decision = data.get("decision", "discard")
    g.decision_mode = decision if decision in ("discard", "response") else "discard"

    if g.decision_mode == "response":
        ld = data.get("last_discard")
        from_pos = int(data.get("from_pos", (pos - 1) % 4))
        g.last_discard = (from_pos, int(ld)) if ld is not None else None
        g.response_order = [pos]
        g.response_idx = 0
    else:
        g.last_discard = None
        g.response_order = []
        g.response_idx = 0

    return env, g, pos


def _fallback_action(legal, g, pos):
    """argmax 落在非法动作时的安全回退。

    - 响应回合（碰/杠/过）：按 杠 > 碰 > 过 的固定优先级；
    - 出牌回合：先剔除红中（赖子），再用启发式弃牌打分选最优；仍无候选才取最小索引。
    """
    if not legal:
        return None
    if any(a >= T.NUM_KINDS for a in legal):
        for a in (ACTION_GANG, ACTION_PENG, ACTION_PASS):
            if a in legal:
                return a
        return next(iter(legal))
    zhong_idx = T.TYPE_TO_INDEX[T.ZHONG]
    cands = [a for a in legal if a != zhong_idx] or list(legal)
    try:
        from hzmj.heuristic import choose_discard

        all_discards = {}
        opp_discards, opp_melds = [], []
        for i, pl in enumerate(g.players):
            for t in pl.discards:
                all_discards[t] = all_discards.get(t, 0) + 1
            if i != pos:
                opp_discards.append(list(pl.discards))
                opp_melds.append(len(pl.melds))
        legal_types = [T.INDEX_TO_TYPE[a] for a in cands]
        tile = choose_discard(g.players[pos].hand, legal_types,
                              all_discards=all_discards,
                              opp_discards=opp_discards,
                              opp_meld_counts=opp_melds,
                              wall_remain=len(g.wall))
        return T.TYPE_TO_INDEX[tile]
    except Exception:
        # 启发式异常不影响服务，退回最小索引（旧行为）
        return next(iter(legal))


def agent_decide(agent, data: dict):
    """返回联合动作 dict；无合法动作返回 None。"""
    env, g, pos = _build_game(data)
    state = env.get_state(pos)
    legal = state["legal_actions"]  # OrderedDict action_id -> None
    if not legal:
        return None

    # 弃牌模式：红中（赖子）除非别无选择否则不允许打出，与服务端护栏双保险
    if g.decision_mode == "discard" and not data.get("allow_zhong", False):
        zhong_idx = T.TYPE_TO_INDEX[T.ZHONG]
        if zhong_idx in legal and len(legal) > 1:
            del legal[zhong_idx]
    if not legal:
        return None

    action_id, _ = agent.eval_step(state)
    if action_id not in legal:
        # 非法动作：先剔除红中，再用启发式选牌（旧实现为打最小牌，容易丢赖子）
        action_id = _fallback_action(legal, g, pos)
        if action_id is None:
            return None

    if action_id == ACTION_PENG:
        return {"action": "peng"}
    if action_id == ACTION_GANG:
        return {"action": "gang"}
    if action_id == ACTION_PASS:
        return {"action": "pass"}
    return {"action": "discard", "card_type": int(T.INDEX_TO_TYPE[action_id])}


class Handler(BaseHTTPRequestHandler):
    agents = {}             # level -> agent
    model_paths = {}        # level -> model path
    schema_ok = {}          # level -> bool
    schema_versions = {}    # level -> version
    default_level = "default"

    def _send(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/health"):
            ok_levels = [l for l, ok in self.schema_ok.items() if ok]
            self._send(200, {
                "status": "ok" if ok_levels else "degraded",
                "levels": ok_levels,
                "default_level": self.default_level,
                "schema": {l: self.schema_versions[l] for l in ok_levels},
            })
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.startswith("/discard"):
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8"))
            level = data.get("level", self.default_level)
            agent = self.agents.get(level)
            if agent is None:
                # 请求了未加载的档位 → 拒绝，触发服务端回退
                self._send(503, {"error": "level not loaded", "level": level,
                                 "available": list(self.agents.keys())})
                return
            if not self.schema_ok.get(level, False):
                # 该档 manifest schema 不匹配 → 拒绝服务，触发服务端回退
                self._send(503, {"error": "feature_schema_version mismatch",
                                 "expected": EXPECTED_SCHEMA,
                                 "actual": self.schema_versions.get(level)})
                return
            res = agent_decide(agent, data)
            if res is None:
                self._send(500, {"error": "no legal action"})
            else:
                self._send(200, res)
        except Exception as e:
            self._send(500, {"error": str(e)})

    def log_message(self, *args):
        pass  # 静默访问日志


def _register_level(level, path):
    """加载单档模型并注册到 Handler；加载失败仅告警跳过，不中断启动。"""
    try:
        agent, manifest = load_agent(path)
    except Exception as e:
        print(f"[infer_server] skip level={level} path={path} load failed: {e}", flush=True)
        return
    schema = manifest.get("feature_schema_version")
    Handler.agents[level] = agent
    Handler.model_paths[level] = path
    Handler.schema_versions[level] = schema
    Handler.schema_ok[level] = (schema == EXPECTED_SCHEMA)
    print(f"[infer_server] loaded level={level} path={path} schema={schema!r}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=None,
                    help="单模型路径（默认档，向后兼容）")
    ap.add_argument("--models", default=None,
                    help="多档映射 level=path,level=path（如 novice=.../novice_final.pt,expert=.../expert_final.pt）")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=9911)
    args = ap.parse_args()

    if args.models:
        for pair in args.models.split(","):
            pair = pair.strip()
            if not pair or "=" not in pair:
                continue
            level, path = pair.split("=", 1)
            _register_level(level.strip(), path.strip())
    elif args.model:
        _register_level("default", args.model)
    else:
        _register_level("default", os.path.join("models", "bc", "expert_final.pt"))

    if not Handler.agents:
        raise SystemExit("[infer_server] no model loaded, abort")
    Handler.default_level = next(iter(Handler.agents))
    ok_levels = [l for l, ok in Handler.schema_ok.items() if ok]
    print(f"[infer_server] levels={list(Handler.agents.keys())} ready={ok_levels} "
          f"default={Handler.default_level} listening on {args.host}:{args.port}", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
