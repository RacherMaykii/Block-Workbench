"""Create a new Bedrock world without copying a player, chunks or world identity."""
from __future__ import annotations

import secrets
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from core.bedrock_nbt import ByteTag, CompoundTag, IntTag, ListTag, LongTag, NamedTag, StringTag
from core.constants import APP_WORKSPACE
from core.flat_world_layers import CLASSIC, FlatLayers
from core.level_dat import LevelDatInfo, get_string, read_level_dat, write_level_dat
from core.leveldb_backend import open_leveldb
from core.world_save_paths import publish_new_world, require_world_directory, validate_name, world_targets

DEFAULT_RULES = {
    "dodaylightcycle": True, "doweathercycle": True, "domobspawning": True,
    "mobgriefing": True, "keepinventory": False, "naturalregeneration": True,
    "falldamage": True, "firedamage": True, "dofiretick": True, "tntexplodes": True,
    "dotiledrops": True, "commandblocksenabled": True, "commandblockoutput": True,
    "sendcommandfeedback": True, "showdeathmessages": True,
}


def random_seed():
    return secrets.randbits(64) - (1 << 63)


@dataclass(frozen=True)
class NewWorld:
    name: str = "新的世界"
    flat: FlatLayers | None = CLASSIC
    seed: int = field(default_factory=random_seed)
    mode: int = 1
    difficulty: int = 0
    cheats: bool = True
    coordinates: bool = True
    multiplayer: bool = False
    bonus_chest: bool = False
    starting_map: bool = False
    spawn: tuple[int, int, int] | None = None
    spawn_radius: int = 10
    time: int = 1000
    tick_speed: int = 1
    rules: dict[str, bool] = field(default_factory=lambda: DEFAULT_RULES.copy())

    def validate(self):
        validate_name(self.name)
        if not -(1 << 63) <= self.seed < (1 << 63):
            raise ValueError("种子超出 64 位有符号整数范围。")
        if self.mode not in range(3) or self.difficulty not in range(4):
            raise ValueError("游戏模式或难度无效。")
        if self.time not in range(24000) or not 0 <= self.tick_speed <= 4096 or not 0 <= self.spawn_radius <= 128:
            raise ValueError("时间、随机刻速度或出生半径无效。")
        if self.flat is not None:
            self.flat.validate()
        if self.spawn is not None:
            x, y, z = self.spawn
            if max(abs(x), abs(z)) > 29999984 or not -64 <= y <= 318:
                raise ValueError("出生点超出主世界范围。")
            if self.flat is not None and y <= self.flat.surface:
                raise ValueError(f"出生点应高于地表 Y={self.flat.surface}。")
        if self.rules.keys() != DEFAULT_RULES.keys() or any(type(v) is not bool for v in self.rules.values()):
            raise ValueError("游戏规则无效。")

    def level_tag(self):
        self.validate()
        # Version fields form one profile, from the local 1.26.21 Bedrock saves.
        x, y, z = self.spawn or (0, 32767, 0)
        ints = {
            "StorageVersion": 10, "WorldVersion": 1, "NetworkVersion": 975,
            "Generator": 2 if self.flat else 1, "GameType": self.mode, "Difficulty": self.difficulty,
            "SpawnX": x, "SpawnY": y, "SpawnZ": z, "spawnradius": self.spawn_radius,
            "LimitedWorldOriginX": x, "LimitedWorldOriginY": y, "LimitedWorldOriginZ": z,
            "randomtickspeed": self.tick_speed, "daylightCycle": int(self.rules["dodaylightcycle"]),
        }
        flags = {
            **self.rules, "MultiplayerGame": self.multiplayer, "MultiplayerGameIntent": self.multiplayer,
            "LANBroadcast": self.multiplayer, "LANBroadcastIntent": self.multiplayer,
            "cheatsEnabled": self.cheats, "commandsEnabled": self.cheats,
            "hasBeenLoadedInCreative": self.mode == 1, "showcoordinates": self.coordinates,
            "bonusChestEnabled": not self.flat and self.bonus_chest, "bonusChestSpawned": False,
            "startWithMapEnabled": not self.flat and self.starting_map, "spawnMobs": True,
        }
        root = CompoundTag({
            **{key: IntTag(value) for key, value in ints.items()},
            **{key: ByteTag(int(value)) for key, value in flags.items()},
            "LevelName": StringTag(self.name), "RandomSeed": LongTag(self.seed),
            "Time": LongTag(self.time), "currentTick": LongTag(0), "LastPlayed": LongTag(int(time.time())),
            "baseGameVersion": StringTag("*"), "InventoryVersion": StringTag("1.26.21"),
            "lastOpenedWithVersion": ListTag(map(IntTag, (1, 26, 21, 1, 0))),
            "MinimumCompatibleClientVersion": ListTag(map(IntTag, (1, 26, 20, 0, 0))),
        })
        if self.flat:
            root["FlatWorldLayers"] = StringTag(self.flat.encode())
        return NamedTag(root)


def creation_target(parent: Path, name: str) -> Path:
    validate_name(name)
    parent = parent.resolve(strict=True)
    if not parent.is_dir() or parent.is_relative_to(APP_WORKSPACE.resolve()):
        raise ValueError("请选择临时工作区以外的存档父目录。")
    if any((p / "level.dat").exists() or (p / "CURRENT").is_file() for p in (parent, *parent.parents)):
        raise ValueError("不能在已有存档或数据库中创建新世界。")
    return next(world_targets(Path(name), parent))


def create_world(parent: Path, options: NewWorld) -> Path:
    tag = options.level_tag()
    target = creation_target(parent, options.name)
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".bw-create-") as temp:
        # Validate the real folder name against the active backend before publishing.
        world = Path(temp) / target.name
        world.mkdir()
        write_level_dat(LevelDatInfo(world / "level.dat", 10, tag, b""))
        db_path = world / "db"
        open_leveldb(db_path, create_if_missing=True).close()
        db = open_leveldb(db_path, create_if_missing=False)
        try:
            if next(db.iterate(), None) is not None:
                raise ValueError("新建数据库包含意外数据。")
        finally:
            db.close()
        require_world_directory(world)
        info = read_level_dat(world)
        if get_string(info, "LevelName") != options.name or info.root.payload_bytes() != tag.compound.payload_bytes():
            raise ValueError("新建存档回读校验失败。")
        return publish_new_world(world, Path(options.name), target.parent)
