"""Validate explicit wall states against the complete reviewed final neighborhood.

Never changes a neighbor implicitly. Partial support models and unreviewed
boundary context are unsupported rather than guessed from a cube preview.
"""
from core.bedrock_db import make_chunk_key
from core.plugin_storage import writable_storage
from core.block_editor import parse_subchunk
from core.plugin_fixture_topology import fixture_errors
from core.plugin_connection_rules import connection_solid
from core.plugin_connection_states import WALL_BLOCKS, FENCE_BLOCKS, connection_state_error
from core.plugin_pane_states import PANE_BLOCKS, GLASS_PANES, pane_state_error
from core.plugin_gate_states import GATE_BLOCKS
from core.plugin_gate_topology import gate_context_errors, fence_gate_connection
from core.plugin_omitted_creation import creation_air_template


DIRECTIONS = {'north': (0, 0, -1), 'east': (1, 0, 0),
              'south': (0, 0, 1), 'west': (-1, 0, 0)}


def _offset(position, vector):
    return tuple(a + b for a, b in zip(position, vector))


def _inside(box, position):
    return box is not None and all(a <= p < b for a, p, b in zip(box[0], position, box[1]))


def _error(code, message, position):
    return {'code': code, 'message': message, 'pos': list(position)}


class _Reader:
    def __init__(self, records, state_reader):
        self.records, self.state_reader, self.cache = records, state_reader, {}

    def get(self, position):
        x, y, z = position
        coords = x // 16, y // 16, z // 16
        if coords not in self.cache:
            cx, cy, cz = coords
            key = make_chunk_key(cx, cz, None, b'/' + bytes([cy & 255]))
            try:
                raw = self.records.get(key)
                if raw is None:
                    tag, _, _ = creation_air_template(self.records, cx, cy, cz, self.state_reader)
                    self.cache[coords] = self.state_reader(tag)
                else:
                    sub = parse_subchunk(raw, cy)
                    if not writable_storage(sub, cy):
                        raise ValueError('unsupported neighbor storage')
                    self.cache[coords] = sub.storages[0]
            except Exception:
                self.cache[coords] = None
        value = self.cache[coords]
        if value is None or isinstance(value, dict):
            return value
        try:
            index = (x & 15) * 256 + (z & 15) * 16 + (y & 15)
            return self.state_reader(value.palette[value.indices[index]])
        except Exception:
            return None


def _connects(kind, neighbor, direction=None):
    if neighbor is None:
        return None
    name = neighbor.get('name')
    if name in GATE_BLOCKS:
        return fence_gate_connection(kind, neighbor, direction) if direction is not None else None
    if name in WALL_BLOCKS or name in FENCE_BLOCKS:
        if connection_state_error(neighbor):
            return None
        if kind == 'wall':
            return name in WALL_BLOCKS
        if name in WALL_BLOCKS:
            return False
        return (kind == 'nether') == (name == 'minecraft:nether_brick_fence')
    return connection_solid(neighbor)


def expected_wall_states(neighbors, above):
    """Bounded topology: full cubes/air above; no partial-shape overrides."""
    links = {direction: _connects('wall', neighbors.get(direction)) for direction in DIRECTIONS}
    cover = connection_solid(above)
    if any(value is None for value in links.values()) or cover is None:
        return None
    height = 'tall' if cover else 'short'
    values = {'wall_connection_type_' + direction: height if linked else 'none'
              for direction, linked in links.items()}
    straight = sum(links.values()) == 2 and (
        links['north'] and links['south'] or links['east'] and links['west'])
    # Actual Bedrock samples retain the post at a four-way crossing. Do not
    # transplant the Java symmetric-cross rule into this writer.
    values['wall_post_bit'] = int(not straight)
    return values


def pane_neighbor_connection(state, neighbor):
    """None means unproven, not a guessed disconnected pane."""
    if neighbor is None:
        return None
    if neighbor.get('name') in PANE_BLOCKS:
        if pane_state_error(neighbor):
            return None
        if (state['name'] in GLASS_PANES) == (neighbor['name'] in GLASS_PANES):
            return True
        return None
    return connection_solid(neighbor)


def _context_errors(position, state, get, box):
    """Check one connection block against either original or final neighbors."""
    if state is None:
        return []
    if state.get('name') in GATE_BLOCKS:
        return gate_context_errors(position, state, get, box)
    if state.get('name') not in WALL_BLOCKS | FENCE_BLOCKS | PANE_BLOCKS:
        return []
    pane = state['name'] in PANE_BLOCKS
    invalid = pane_state_error(state) if pane else connection_state_error(state)
    if invalid:
        return [_error(*invalid, position)]
    wall = state['name'] in WALL_BLOCKS
    needed = {direction: _offset(position, delta) for direction, delta in DIRECTIONS.items()}
    if wall:
        needed['above'] = _offset(position, (0, 1, 0))
    if not _inside(box, position) or any(not _inside(box, pos) for pos in needed.values()):
        return [_error('CONNECTION_CONTEXT_OUTSIDE_REGION',
                       '连接方块需要完整邻域；请扩大选区包含四邻居，墙还需包含上方一格。', position)]
    neighborhood = {key: get(pos) for key, pos in needed.items()}
    if pane:
        if any(pane_neighbor_connection(state, neighbor) is None for neighbor in neighborhood.values()):
            return [_error('PANE_CONTEXT_UNPROVEN',
                           '玻璃板/铁栏杆需同组连接、空气或已核实完整支撑面；混合墙、栅栏、门或未知形状暂不支持。', position)]
        return []
    if wall:
        expected = expected_wall_states(neighborhood, neighborhood['above'])
        if expected is None:
            return [_error('CONNECTION_CONTEXT_UNPROVEN',
                           '墙附近含未核实的支撑形状（如叠墙、栅栏门或半格覆盖），暂不支持该处写入。', position)]
        if state['states'] != expected:
            issue = _error('WALL_CONNECTION_MISMATCH',
                           '墙连接与邻域不一致；请把邻墙同步调整包含在同一候选中，程序不会自动修改。', position)
            issue['expected_states'] = expected
            return [issue]
        return []
    group = 'nether' if state['name'] == 'minecraft:nether_brick_fence' else 'wood'
    if any(_connects(group, neighbor, side) is None for side, neighbor in neighborhood.items()):
        return [_error('CONNECTION_CONTEXT_UNPROVEN',
                       '栅栏附近含未核实的连接形状；暂不支持该处写入。', position)]
    return []


def connection_topology_errors(records, changes, state_reader, box):
    """Validate neighbors; caller has already enforced Overworld-only export."""
    reader = _Reader(records, state_reader)
    overlay = {tuple(change['pos']): change['after'] for change in changes}

    def final(position):
        return overlay[position] if position in overlay else reader.get(position)

    affected = set(overlay)
    errors = fixture_errors(changes, reader.get, box)
    for change in changes:
        position = tuple(change['pos'])
        names = {change['before']['name'], change['after']['name']}
        direct = bool(names & (WALL_BLOCKS | FENCE_BLOCKS | PANE_BLOCKS | GATE_BLOCKS))
        if names & PANE_BLOCKS:
            below = reader.get(_offset(position, (0, -1, 0)))
            if below is None:
                errors.append(_error('PANE_CONTEXT_UNPROVEN',
                                     '薄板修改需要读到下方一格，才能检查是否影响墙的覆盖状态。', position))
            if change['before']['name'] in PANE_BLOCKS:
                original_neighbors = [reader.get(_offset(position, delta)) for delta in DIRECTIONS.values()]
                if any(pane_neighbor_connection(change['before'], neighbor) is None
                       for neighbor in original_neighbors) or (below and below['name'] in WALL_BLOCKS):
                    errors.append(_error('PANE_CONTEXT_UNPROVEN',
                                         '原薄板含未核实的邻接或下墙覆盖关系；删除/替换也不能跳过原场地校验。', position))
        before_support, after_support = connection_solid(change['before']), connection_solid(change['after'])
        support_changed = before_support is None or after_support is None or before_support != after_support
        if not direct and not support_changed:
            continue
        for delta in DIRECTIONS.values():
            neighbor_pos = _offset(position, delta)
            neighbor = final(neighbor_pos)
            if neighbor is None or (direct and not _inside(box, neighbor_pos)):
                errors.append(_error('CONNECTION_CONTEXT_OUTSIDE_REGION',
                                     '修改连接或支撑面需要已知四向邻域；请扩大选区或先加载周边区块。', position))
                break
            if names & WALL_BLOCKS and neighbor['name'].endswith('fence_gate'):
                errors.append(_error('GATE_NEIGHBOR_UPDATE_UNSUPPORTED',
                                     '墙旁栅栏门可能需要同步 in_wall 状态，本阶段尚不支持该邻居更新。', position))
                break
    for position in overlay:
        affected.update(_offset(position, delta) for delta in DIRECTIONS.values())
        affected.add(_offset(position, (0, -1, 0)))
    for position in sorted(affected):
        original = reader.get(position)
        errors.extend(_context_errors(position, original, reader.get, box))
        state = final(position)
        errors.extend(_context_errors(position, state, final, box))
    return errors
