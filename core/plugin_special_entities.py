"""Read-only Bedrock block-entity identities. No placement or NBT mutation."""
from core.bedrock_nbt import ByteTag, CompoundTag, IntTag
from core.plugin_cube_states import COLORS, PLANK_SPECIES

# Each ID must match the block at the entity coordinate, including variants.
# None of these names are automatically added to the writable catalog.
_NAMES = {
    "daylightdetector": ("阳光探测器", "daylight_detector daylight_detector_inverted"),
    "beehive": ("蜂巢或蜂箱", "bee_nest beehive"),
    "beacon": ("信标", "beacon"),
    "bed": ("床", "bed"),
    "music": ("音符盒", "noteblock"),
    "conduit": ("潮涌核心", "conduit"),
    "hopper": ("漏斗", "hopper"),
    "lectern": ("讲台", "lectern"),
    "dropper": ("投掷器", "dropper"),
    "dispenser": ("发射器", "dispenser"),
    "shelf": ("置物架", " ".join(f"{wood}_shelf" for wood in PLANK_SPECIES)),
    "lodestone": ("磁石", "lodestone"),
    "comparator": ("红石比较器", "unpowered_comparator powered_comparator"),
    "campfire": ("营火", "campfire soul_campfire"),
    "brewingstand": ("酿造台", "brewing_stand"),
    "skull": ("头颅", "skull player_head skeleton_skull wither_skeleton_skull "
              "zombie_head dragon_head creeper_head piglin_head"),
    "bell": ("钟", "bell"),
    "crafter": ("合成器", "crafter"),
    "jukebox": ("唱片机", "jukebox"),
    "craftingtable": ("工作台", "crafting_table"),
    "enchanttable": ("附魔台", "enchanting_table"),
    "shulkerbox": ("潜影盒", " ".join(f"{c}_shulker_box" for c in (*COLORS, "undyed"))),
    "enderchest": ("末影箱", "ender_chest"),
    "brushableblock": ("可疑方块", "suspicious_gravel suspicious_sand"),
    "mobspawner": ("刷怪笼", "mob_spawner"),
    "coppergolemstatue": ("铜傀儡像", " ".join(
        wax + stage + "copper_golem_statue" for wax in ("", "waxed_")
        for stage in ("", "exposed_", "weathered_", "oxidized_"))),
}
SPECIAL_BLOCKS = {kind: {"minecraft:" + n for n in names.split()}
                  for kind, (_, names) in _NAMES.items()}
LABELS = {kind: title for kind, (title, _) in _NAMES.items()}
LABELS.update(chest="箱子", sign="告示牌", hangingsign="悬挂式告示牌", barrel="木桶",
              flowerpot="花盆", decoratedpot="饰纹陶罐", sporeblossom="孢子花",
              itemframe="物品展示框", glowitemframe="荧光物品展示框", banner="旗帜",
              chiseledbookshelf="雕纹书架", cauldron="炼药锅", furnace="熔炉",
              blastfurnace="高炉", smoker="烟熏炉")
# Position alone cannot prove the area affected by these records.
SENSITIVE = {"commandblock": "命令方块", "pistonarm": "活塞", "movingblock": "移动方块",
             "structureblock": "结构方块", "jigsawblock": "拼图方块", "endportal": "末地传送门",
             "endgateway": "末地折跃门", "netherreactor": "下界反应核"}


class ProtectionError(ValueError):
    """Reason safe to put into exported diagnostics (never include NBT text)."""


def bed_partner(root, pos):
    fields = root.get("states")
    if not isinstance(fields, CompoundTag):
        raise ProtectionError("床缺少状态")
    direction, head = fields.get("direction"), fields.get("head_piece_bit")
    if (type(direction) is not IntTag or direction.py_int not in range(4)
            or type(head) is not ByteTag or head.py_int not in (0, 1)):
        raise ProtectionError("床朝向或床头状态异常")
    dx, dz = ((0, 1), (-1, 0), (0, -1), (1, 0))[direction.py_int]
    x, y, z = pos
    step = -1 if head.py_int else 1
    return (x + dx*step, y, z + dz*step), direction.py_int, head.py_int


def reason(exc):
    if isinstance(exc, ProtectionError):
        return str(exc)
    if isinstance(exc, KeyError):
        return "缺少邻接记录或子区块"
    reasons = {
        "unsupported storage": "子区块版本或附加存储层无法核验",
        "entity and block mismatch": "方块类型与实体记录不匹配",
        "conflicting coordinates": "实体坐标冲突或越界",
        "invalid coordinate": "实体坐标格式异常",
        "non-exact entity parse": "实体记录无法无损读回",
    }
    if isinstance(exc, ValueError):
        if "chest" in str(exc) or "pair" in str(exc) or "partner" in str(exc):
            return "箱子配对或邻接关系未核验"
        return reasons.get(str(exc), "实体记录无法完整核验")
    return "实体记录无法完整核验"
