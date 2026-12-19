"""tick 录制 → 决策上下文训练样本导出（行为克隆数据源，任务 1.2）。

读 GameRecord v2 JSON（PlayerPlayBackBO.tickPlayBackRes 的落盘产物），用 Python 版
TickSimulator（对齐服务端 TickSimulator.java / 客户端 RecordState 推演语义）推演牌面状态，
在每个出牌/碰/杠决策点提取决策上下文样本，产出 JSONL 供 preprocess_bc.py 消费。

用法：
  python export_training_data.py --input record.json --output samples.jsonl --level novice

说明：
  - 决策上下文字段对齐 infer_server /discard 请求体 + action + level；
  - hand/discards 使用 type 编码（cardID//100），与 HZMJRobotAI.buildBody 一致；
  - 过（pass）动作在 tick 中不落盘，胡牌不属联合动作空间，均不产出样本（已知数据缺口）。
"""
from __future__ import annotations

import argparse
import json

from hzmj import tile as T

# 联合动作码（对齐 hzmj/game.py）
ACTION_PENG = 28
ACTION_GANG = 29

CHI_CODES = {"cl", "cm", "cr"}


class SeatState:
    """单座位牌面状态（对齐 TickSimulator.SeatState / RecordState.Position）。"""

    def __init__(self, pos):
        self.pos = pos
        self.hand = []      # 手牌 cardID，升序
        self.draw = 0       # 摸牌位 cardID；0=空
        self.river = []     # 牌河 cardID（含鸣牌置 0 坑位）
        self.melds = []     # 副露组

    def copy(self):
        s = SeatState(self.pos)
        s.hand = list(self.hand)
        s.draw = self.draw
        s.river = list(self.river)
        s.melds = [list(g) for g in self.melds]
        return s


class SimState:
    """推演会话状态（对齐 TickSimulator.SimState / RecordState 指针）。"""

    def __init__(self, seats, wall_remain=-1):
        self.seats = seats
        self.last_pos = -1
        self.last_discard_pos = -1
        self.last_discard_card = 0
        self.resume_after_claim = -1
        self.wall_remain = wall_remain

    def copy(self):
        s = SimState([seat.copy() for seat in self.seats], self.wall_remain)
        s.last_pos = self.last_pos
        s.last_discard_pos = self.last_discard_pos
        s.last_discard_card = self.last_discard_card
        s.resume_after_claim = self.resume_after_claim
        return s


def _to_int(v, default=0):
    if v is None:
        return default
    if isinstance(v, int):
        return v
    try:
        return int(v)
    except (ValueError, TypeError):
        return default


def _remove_first(lst, value):
    for i, x in enumerate(lst):
        if x == value:
            del lst[i]
            return True
    return False


def apply_tick(pre, tick):
    """推演一条 tick，返回新状态（不修改 pre）。未知短码原样返回拷贝。"""
    s = pre.copy()
    code = str(tick[0])
    try:
        if code in ("d", "gd"):
            _apply_draw(s, tick)
        elif code == "c":
            _apply_discard(s, tick)
        elif code in ("p", "g") or code in CHI_CODES:
            _apply_claim_meld(s, tick, code)
        elif code == "ag":
            _apply_an_gang(s, tick)
        elif code == "jg":
            _apply_jie_gang(s, tick)
        elif code == "bh":
            _apply_bu_hua(s, tick)
        elif code == "bd":
            _apply_bu_ding(s, tick)
        elif code == "hu":
            _apply_hu(s, tick)
        # jin / liuju / end 不改变牌面
    except Exception:
        return pre.copy()
    return s


def _apply_draw(s, tick):
    card = _to_int(tick[1])
    actor = s.last_pos
    if 0 <= actor < 4:
        s.seats[actor].draw = card
        s.last_discard_pos = -1
        s.last_discard_card = 0
        if s.wall_remain > 0:
            s.wall_remain -= 1


def _apply_discard(s, tick):
    card = _to_int(tick[1])
    flag = str(tick[2]) if len(tick) > 2 else "F"
    actor = s.last_pos
    if not 0 <= actor < 4:
        return
    p = s.seats[actor]
    if flag == "T":
        p.draw = 0
    else:
        _remove_first(p.hand, card)
        if p.draw != 0:
            p.hand.append(p.draw)
            p.draw = 0
        p.hand.sort()
    p.river.append(card)
    s.last_discard_pos = actor
    s.last_discard_card = card
    nxt = s.resume_after_claim if s.resume_after_claim >= 0 else (actor + 1) % 4
    s.resume_after_claim = -1
    s.last_pos = nxt


def _apply_claim_meld(s, tick, code):
    claim = _to_int(tick[1])
    actor = _to_int(tick[2])
    if not 0 <= actor < 4:
        return
    p = s.seats[actor]
    for i in range(3, len(tick)):
        _remove_first(p.hand, _to_int(tick[i]))
    from_pos = s.last_discard_pos
    dp = s.seats[from_pos] if 0 <= from_pos < 4 else None
    if dp is not None:
        for i in range(len(dp.river) - 1, -1, -1):
            if dp.river[i] == claim:
                dp.river[i] = 0
                break
    all_cards = sorted([_to_int(tick[i]) for i in range(3, len(tick))] + [claim])
    op_type = 6 if code in CHI_CODES else (2 if code == "p" else 3)
    group = [op_type, from_pos, claim] + all_cards
    p.melds.append(group)
    s.last_pos = actor
    s.resume_after_claim = (from_pos + 2) % 4 if actor == (from_pos + 1) % 4 else (from_pos + 1) % 4
    s.last_discard_pos = -1
    s.last_discard_card = 0


def _apply_an_gang(s, tick):
    actor = _to_int(tick[2])
    if not 0 <= actor < 4:
        return
    p = s.seats[actor]
    ids = [_to_int(tick[i]) for i in range(3, min(7, len(tick)))]
    for cid in ids:
        if not _remove_first(p.hand, cid):
            if p.draw == cid:
                p.draw = 0
    ids.sort()
    p.melds.append([5, 0, 0] + ids)
    s.last_pos = actor


def _apply_jie_gang(s, tick):
    card = _to_int(tick[1])
    actor = _to_int(tick[2])
    if not 0 <= actor < 4:
        return
    p = s.seats[actor]
    if p.draw == card:
        p.draw = 0
    else:
        _remove_first(p.hand, card)
    typ = card // 100
    for g in p.melds:
        if len(g) >= 4 and g[0] == 2 and all(_to_int(x) // 100 == typ for x in g[3:]):
            g[0] = 4
            g.append(card)
            break
    s.last_pos = actor


def _apply_bu_hua(s, tick):
    flower = _to_int(tick[1])
    actor = _to_int(tick[2])
    if not 0 <= actor < 4:
        return
    p = s.seats[actor]
    if p.draw == flower:
        p.draw = 0
    else:
        _remove_first(p.hand, flower)
    p.river.append(flower)
    s.last_pos = actor


def _apply_bu_ding(s, tick):
    card = _to_int(tick[1])
    actor = _to_int(tick[2])
    if not 0 <= actor < 4:
        return
    p = s.seats[actor]
    if p.draw == 0:
        p.draw = card
    else:
        p.hand.append(card)
        p.hand.sort()
    s.last_pos = actor


def _apply_hu(s, tick):
    actor = _to_int(tick[1])
    from_pos = _to_int(tick[3])
    hu_card = _to_int(tick[4])
    if not 0 <= actor < 4:
        return
    p = s.seats[actor]
    if from_pos != actor:
        if from_pos == actor:
            pass
        elif _to_int(tick[2]) == 9:
            pass  # 抢杠胡不动牌河
        else:
            dp = s.seats[from_pos] if 0 <= from_pos < 4 else None
            if dp is not None:
                for i in range(len(dp.river) - 1, -1, -1):
                    if dp.river[i] == hu_card:
                        dp.river[i] = 0
                        break
            s.last_discard_pos = -1
            s.last_discard_card = 0
    if p.draw == 0:
        p.draw = hu_card
    s.last_pos = actor


def _hand_types(seat):
    """出牌决策时的完整手牌（type 列表，含摸牌）。"""
    cards = list(seat.hand)
    if seat.draw != 0:
        cards.append(seat.draw)
    return [c // 100 for c in cards]


def _river_types(seat):
    return [c // 100 for c in seat.river if c != 0]


def _make_context(sim, actor):
    """构造决策上下文字典（不含 action/level）。"""
    return {
        "hand": _hand_types(sim.seats[actor]),
        "discards": [_river_types(sim.seats[i]) for i in range(4)],
        "melds": [len(sim.seats[i].melds) for i in range(4)],
        "wall_remain": sim.wall_remain,
        "pos": actor,
    }


def _extract_decisions(record, level, level_map):
    samples = []
    for round_data in record.get("game_round", {}).values():
        seats = [SeatState(i) for i in range(4)]
        total_tiles = 0
        for i in range(4):
            tiles = [int(x) for x in round_data.get(f"p{i}_tiles", [])]
            seats[i].hand = sorted(tiles)
            total_tiles += len(tiles)
        wall = max(0, T.TOTAL_TILES - total_tiles)
        sim = SimState(seats, wall)
        sim.last_pos = int(round_data.get("start_player_index", 0))

        for tick in round_data.get("action_ticks", []):
            if not tick:
                continue
            code = str(tick[0])
            sample = None
            if code == "c":
                actor = sim.last_pos
                idx = T.TYPE_TO_INDEX.get(_to_int(tick[1]) // 100)
                if 0 <= actor < 4 and idx is not None:
                    ctx = _make_context(sim, actor)
                    ctx["decision"] = "discard"
                    ctx["last_discard"] = None
                    ctx["from_pos"] = 0
                    ctx["action"] = idx
                    sample = ctx
            elif code == "p":
                actor = _to_int(tick[2])
                claim = _to_int(tick[1])
                if 0 <= actor < 4 and sim.last_discard_pos >= 0:
                    ctx = _make_context(sim, actor)
                    ctx["decision"] = "response"
                    ctx["last_discard"] = claim // 100
                    ctx["from_pos"] = sim.last_discard_pos
                    ctx["action"] = ACTION_PENG
                    sample = ctx
            elif code == "g":
                actor = _to_int(tick[2])
                claim = _to_int(tick[1])
                if 0 <= actor < 4 and sim.last_discard_pos >= 0:
                    ctx = _make_context(sim, actor)
                    ctx["decision"] = "response"
                    ctx["last_discard"] = claim // 100
                    ctx["from_pos"] = sim.last_discard_pos
                    ctx["action"] = ACTION_GANG
                    sample = ctx

            if sample is not None:
                # 段位标签：按座位映射（脱敏后仅保留档位，不含 playerId）
                sample["level"] = level_map.get(str(sample["pos"]), level)
                samples.append(sample)
            sim = apply_tick(sim, tick)
    return samples


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True, help="GameRecord v2 JSON 路径")
    ap.add_argument("--output", required=True, help="决策上下文 JSONL 输出路径")
    ap.add_argument("--level", default="normal", help="样本档位标签（novice/normal/expert），未匹配座位映射时的默认档")
    ap.add_argument("--level-map", default=None,
                    help='座位→档位映射 JSON，如 \'{"0":"novice","1":"expert"}\'，由 Java 导出侧按 mjPoint 分桶后提供')
    args = ap.parse_args()

    level_map = {}
    if args.level_map:
        level_map = {str(k): v for k, v in json.loads(args.level_map).items()}

    with open(args.input, encoding="utf-8") as f:
        record = json.load(f)

    samples = _extract_decisions(record, args.level, level_map)
    with open(args.output, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    print(f"[export] samples={len(samples)} level={args.level} -> {args.output}", flush=True)


if __name__ == "__main__":
    main()
