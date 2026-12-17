"""Validate paired doors, attachments and affected neighbors without implicit edits."""
from core.plugin_connection_rules import connection_solid
from core.plugin_fixture_states import (
    FIXTURES, DOORS, LADDER, CHAINS, LANTERNS, PLANTS, SOILS, fixture_error,
)

UP, DOWN = (0, 1, 0), (0, -1, 0)
BACK = {2: (0, 0, 1), 3: (0, 0, -1), 4: (1, 0, 0), 5: (-1, 0, 0)}


def _add(p, delta):
    return tuple(a + b for a, b in zip(p, delta))


def _support(pos, state):
    name, v = state["name"], state["states"]
    if name in CHAINS:
        return None
    if name == LADDER:
        return _add(pos, BACK[v["facing_direction"]])
    if name in LANTERNS and v["hanging"]:
        return _add(pos, UP)
    return _add(pos, DOWN)


def _door_pair(state, other):
    if not other or state["name"] != other["name"] or state["version"] != other["version"]:
        return False
    v = state["states"]
    return other["states"] == {**v, "upper_block_bit": 1 - v["upper_block_bit"]}


def fixture_errors(changes, lookup, box):
    overlay = {tuple(c["pos"]): c["after"] for c in changes}
    errors = []

    def inside(p):
        return box is not None and all(a <= n < b for a, n, b in zip(box[0], p, box[1]))

    def final(p):
        return overlay[p] if p in overlay else lookup(p)

    def fail(code, message, p):
        errors.append({"code": code, "message": message, "pos": list(p)})

    # Validate the old pair as well, including removal or a change of material.
    affected = set(overlay)
    for c in changes:
        p, old = tuple(c["pos"]), c["before"]
        if old["name"] in FIXTURES:
            error = fixture_error(old)
            if error:
                fail(*error, p)
                continue
            if old["name"] in DOORS:
                partner = _add(p, DOWN if old["states"]["upper_block_bit"] else UP)
                if partner not in overlay or not inside(partner) or not _door_pair(old, lookup(partner)):
                    fail("DOOR_PAIR_REQUIRED", "修改或拆除门必须同时提交原门匹配的上下两格。", p)
        if old["name"] != "minecraft:air":
            affected.update(_add(p, delta) for delta in (*BACK.values(), UP, DOWN))

    for p in sorted(affected):
        state = final(p)
        if not state or state["name"] not in FIXTURES:
            continue
        error = fixture_error(state)
        if error:
            fail(*error, p)
            continue
        support = _support(p, state)
        if p not in overlay and support not in overlay:
            continue
        if not inside(p) or (support and not inside(support)):
            fail("FIXTURE_CONTEXT_OUTSIDE_REGION", "请将装饰方块及受影响的支撑位置一起纳入选区。", p)
            continue
        if state["name"] in DOORS:
            upper = state["states"]["upper_block_bit"]
            pair = _add(p, DOWN if upper else UP)
            if not inside(pair) or not _door_pair(state, final(pair)) or (p in overlay and pair not in overlay):
                fail("DOOR_PAIR_REQUIRED", "门需上下成对，材质、版本、方向、开合及铰链必须匹配。", p)
                continue
            if upper:
                continue
        if support is None:
            continue
        base = final(support)
        if state["name"] in PLANTS and (not base or base["name"] not in SOILS):
            fail("PLANT_SOIL_REQUIRED", f"花草下方 {support} 需要草方块、泥土、砂土、缠根泥土、灰化土或苔藓块。", p)
            continue
        if state["name"] in LANTERNS and state["states"]["hanging"]:
            if base and base["name"] in CHAINS and base["states"] == {"pillar_axis": "y"}:
                continue
        if connection_solid(base) is not True:
            fail("FIXTURE_SUPPORT_REQUIRED", f"请在 {support} 提供已核实的完整支撑面，悬挂灯笼也可连接竖向锁链。", p)
    return errors
