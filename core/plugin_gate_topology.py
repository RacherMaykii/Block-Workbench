"""Bounded gate placement context; wall/redstone updates are not simulated."""
from core.plugin_connection_rules import connection_solid
from core.plugin_connection_states import FENCE_BLOCKS, WALL_BLOCKS, connection_state_error
from core.plugin_gate_states import GATE_BLOCKS, gate_facing, gate_state_error


SIDES = {'north': (0, 0, -1), 'east': (1, 0, 0),
         'south': (0, 0, 1), 'west': (-1, 0, 0)}


def gate_side(facing, direction):
    """Only the two hinge-side connections are proven in this release."""
    return (facing in {'north', 'south'}) != (direction in {'north', 'south'})


def fence_gate_connection(group, gate, direction):
    if gate_state_error(gate) or gate['states']['in_wall_bit'] != 0:
        return None
    if group == 'wood' and gate_side(gate_facing(gate), direction):
        return True
    return None


def gate_context_errors(position, state, get, box):
    def error(code, message):
        return {'code': code, 'message': message, 'pos': list(position)}

    invalid = gate_state_error(state)
    if invalid:
        return [error(*invalid)]
    if state['states']['in_wall_bit'] != 0:
        return [error('GATE_IN_WALL_UNSUPPORTED', '嵌墙栅栏门可预览，但墙体联动写入尚未核实。')]
    needed = {side: tuple(a + b for a, b in zip(position, delta)) for side, delta in SIDES.items()}
    inside = lambda pos: box is not None and all(a <= p < b for a, p, b in zip(box[0], pos, box[1]))
    if not inside(position) or any(not inside(pos) for pos in needed.values()):
        return [error('GATE_CONTEXT_OUTSIDE_REGION', '栅栏门及四向邻居必须包含在审阅区域中。')]
    below = get((position[0], position[1] - 1, position[2]))
    if below is None or below.get('name') in WALL_BLOCKS:
        return [error('GATE_CONTEXT_UNPROVEN', '栅栏门下方需已知，暂不支持门覆盖墙的状态联动。')]
    for side, pos in needed.items():
        neighbor = get(pos)
        if neighbor is None:
            return [error('GATE_CONTEXT_UNPROVEN', '栅栏门周围数据不完整，请加载包含邻域的范围。')]
        if neighbor.get('name') in FENCE_BLOCKS:
            group = 'nether' if neighbor['name'] == 'minecraft:nether_brick_fence' else 'wood'
            if not connection_state_error(neighbor) and fence_gate_connection(group, state, side) is True:
                continue
        elif connection_solid(neighbor) is not None:
            continue
        return [error('GATE_CONTEXT_UNPROVEN', '本批仅支持两侧对齐的木栅栏、空气和完整支撑方块；其他门邻接暂未核实。')]
    return []
