"""New world wizard. All edits stay local until the user chooses Create."""
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QCheckBox, QDialog, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
    QSizePolicy, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from core.constants import RESOURCES
from core.world_creation import DEFAULT_RULES, NewWorld, creation_target, random_seed
from ui.flat_world_editor import FlatEditor

RULES = {
    "环境与生物": [
        ("dodaylightcycle", "昼夜循环"), ("doweathercycle", "天气变化"),
        ("domobspawning", "生物生成"), ("mobgriefing", "生物破坏"),
        ("dofiretick", "火焰蔓延"), ("tntexplodes", "TNT 爆炸"), ("dotiledrops", "方块掉落"),
    ],
    "玩家": [
        ("keepinventory", "死亡不掉落"), ("naturalregeneration", "自然恢复"),
        ("falldamage", "摔落伤害"), ("firedamage", "火焰伤害"), ("showdeathmessages", "死亡消息"),
    ],
    "命令": [
        ("commandblocksenabled", "启用命令方块"), ("commandblockoutput", "命令方块输出"),
        ("sendcommandfeedback", "发送命令反馈"),
    ],
}


def title(text):
    label = QLabel(text)
    label.setObjectName("panelTitle")
    return label


def button(text, fn):
    result = QPushButton(text)
    result.setAutoDefault(False)
    result.clicked.connect(fn)
    return result


def spin(minimum, maximum, value):
    widget = QSpinBox()
    widget.setRange(minimum, maximum)
    widget.setValue(value)
    return widget


def row(*widgets):
    layout = QHBoxLayout()
    layout.setSpacing(8)
    for widget in widgets:
        layout.addWidget(widget)
    return layout


class Segments(QWidget):
    def __init__(self, choices, default=0, icons=()):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.group = QButtonGroup(self)
        for i, text in enumerate(choices):
            item = QPushButton(text)
            item.setAutoDefault(False)
            item.setCheckable(True)
            item.setObjectName("segment")
            item.setProperty("edge", "first" if not i else "last" if i == len(choices) - 1 else "middle")
            if icons:
                item.setIcon(QIcon(str(RESOURCES / "app_icons" / icons[i])))
                item.setIconSize(QSize(36, 36))
                item.setMinimumHeight(50)
            self.group.addButton(item, i)
            layout.addWidget(item, 1)
        self.group.button(default).setChecked(True)

    def index(self):
        return self.group.checkedId()


class GeneratorSettings(QWidget):
    def __init__(self, flat):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.seed = QLineEdit()
        self.seed.setPlaceholderText("留空随机生成，支持 64 位有符号整数")
        layout.addLayout(row(QLabel("种子"), self.seed, button("随机", self.randomize), button("复制", self.copy)))
        if flat:
            self.editor = FlatEditor()
            layout.addWidget(self.editor)
        else:
            self.chest = QCheckBox("奖励箱")
            self.map = QCheckBox("初始地图")
            layout.addWidget(self.chest)
            layout.addWidget(self.map)
            hint = QLabel("区块由游戏首次进入时按种子生成。新建时不预生成地形，工坊中会显示空白网格。")
            hint.setWordWrap(True)
            layout.addWidget(hint)
        self.spawn = Segments(["自动", "指定坐标"])
        layout.addLayout(row(QLabel("出生点"), self.spawn))
        self.coords = QWidget()
        xyz = QHBoxLayout(self.coords)
        xyz.setContentsMargins(0, 0, 0, 0)
        self.axes = [spin(-29999984, 29999984, 0), spin(-64, 318, 64), spin(-29999984, 29999984, 0)]
        for label, value in zip("XYZ", self.axes):
            xyz.addWidget(QLabel(label))
            xyz.addWidget(value, 1)
        layout.addWidget(self.coords)
        self.coords.hide()
        self.spawn.group.button(1).toggled.connect(self.coords.setVisible)
        if not flat:
            warning = QLabel("指定坐标前请确认地形安全，工坊无法预判该位置的地表高度。")
            warning.setWordWrap(True)
            warning.hide()
            self.spawn.group.button(1).toggled.connect(warning.setVisible)
            layout.addWidget(warning)
        layout.addStretch()

    def randomize(self):
        self.seed.setText(str(random_seed()))

    def copy(self):
        if not self.seed.text().strip():
            self.randomize()
        QApplication.clipboard().setText(self.seed.text().strip())

    def seed_value(self):
        if not self.seed.text().strip():
            self.randomize()
        try:
            return int(self.seed.text().strip(), 10)
        except ValueError:
            raise ValueError("种子须为整数，或留空随机生成。") from None


class NewWorldDialog(QDialog):
    def __init__(self, parent, directory):
        super().__init__(parent)
        self.directory = Path(directory)
        self.setWindowTitle("新建空白存档")
        self.setObjectName("newWorld")
        self.resize(820, min(722, self.screen().availableGeometry().height() - 70))
        self.setMinimumSize(650, 440)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 18, 18, 16)
        outer.setSpacing(14)
        self.body = QHBoxLayout()
        outer.addLayout(self.body, 1)
        self.reset()
        footer = QHBoxLayout()
        outer.addLayout(footer)
        footer.addWidget(button("恢复默认", self.reset))
        footer.addStretch()
        footer.addWidget(button("取消", self.reject))
        self.create = button("创建存档", self.submit)
        self.create.setObjectName("primaryButton")
        footer.addWidget(self.create)

    def reset(self):
        while self.body.count():
            widget = self.body.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        sidebar = QWidget()
        sidebar.setFixedWidth(134)
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(0, 4, 10, 0)
        left.setSpacing(8)
        left.addWidget(title("新建存档"))
        left.addSpacing(6)
        self.body.addWidget(sidebar)
        self.pages = QStackedWidget()
        self.body.addWidget(self.pages, 1)
        self.nav = QButtonGroup(sidebar)
        for i, (name, build) in enumerate((("基本设置", self.basic), ("世界生成", self.generation),
                                          ("游戏规则", self.game_rules), ("高级设置", self.advanced))):
            nav = QPushButton(name)
            nav.setAutoDefault(False)
            nav.setObjectName("subModuleButton")
            nav.setCheckable(True)
            self.nav.addButton(nav, i)
            left.addWidget(nav)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            page = QFrame()
            page.setObjectName("creationPage")
            content = QVBoxLayout(page)
            content.setContentsMargins(16, 16, 16, 16)
            content.setSpacing(14)
            build(content)
            content.addStretch()
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        left.addStretch()
        self.nav.idClicked.connect(self.pages.setCurrentIndex)
        self.nav.button(0).setChecked(True)
        self.kind.group.button(1).toggled.connect(lambda checked: self.generators.setCurrentIndex(int(checked)))
        self.name.setFocus()
        self.name.selectAll()
        self.update_target()

    def basic(self, layout):
        layout.addWidget(title("存档名称"))
        self.name = QLineEdit("新的世界")
        self.name.setMaxLength(64)
        layout.addWidget(self.name)
        layout.addWidget(title("世界类型"))
        self.kind = Segments(["自定义超平坦", "无限世界"], icons=("chunk_s.png", "map_s.png"))
        layout.addWidget(self.kind)
        layout.addWidget(button("配置地形、种子和出生点", self.show_generator))
        self.mode = Segments(["生存", "创造", "冒险"], 1)
        self.difficulty = Segments(["和平", "简单", "普通", "困难"])
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(12)
        form.addRow("游戏模式", self.mode)
        form.addRow("游戏难度", self.difficulty)
        layout.addLayout(form)
        self.cheats = QCheckBox("允许作弊")
        self.cheats.setChecked(True)
        self.coordinates = QCheckBox("显示坐标")
        self.coordinates.setChecked(True)
        self.multiplayer = QCheckBox("多人游戏")
        layout.addLayout(row(self.cheats, self.coordinates, self.multiplayer))
        layout.addWidget(title("保存位置"))
        self.folder = QLineEdit()
        self.folder.setReadOnly(True)
        layout.addLayout(row(self.folder, button("选择父目录", self.browse)))
        self.target = QLabel()
        self.target.setTextFormat(Qt.TextFormat.PlainText)
        self.target.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.target.setWordWrap(True)
        layout.addWidget(self.target)
        self.name.textChanged.connect(self.update_target)
        self.auto_open = QCheckBox("创建后打开区块地图")
        self.auto_open.setChecked(True)
        layout.addWidget(self.auto_open)

    def browse(self):
        path = QFileDialog.getExistingDirectory(self, "选择新存档的父目录", str(self.directory))
        if path:
            self.directory = Path(path)
            self.update_target()

    def update_target(self):
        self.folder.setText(str(self.directory))
        try:
            target = creation_target(self.directory, self.name.text())
            text = f"将新建文件夹：{target.name}"
            self.target.setToolTip(str(target))
        except (ValueError, OSError) as exc:
            text = str(exc)
            self.target.setToolTip("")
        self.target.setText(text)

    def show_generator(self):
        self.nav.button(1).click()

    def generation(self, layout):
        self.generators = QStackedWidget()
        for flat in (True, False):
            self.generators.addWidget(GeneratorSettings(flat))
        layout.addWidget(self.generators)
        self.generators.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        self.generators.setMinimumHeight(self.generators.minimumSizeHint().height())

    def game_rules(self, layout):
        self.checks = {}
        layout.addLayout(row(button("建筑预设", lambda: self.apply_rules(True)),
                             button("生存预设", lambda: self.apply_rules(False))))
        for group, fields in RULES.items():
            layout.addWidget(title(group))
            grid = QGridLayout()
            grid.setVerticalSpacing(12)
            layout.addLayout(grid)
            for i, (key, label) in enumerate(fields):
                check = QCheckBox(label)
                check.setChecked(DEFAULT_RULES[key])
                self.checks[key] = check
                grid.addWidget(check, i // 2, i % 2)

    def apply_rules(self, building):
        rules = DEFAULT_RULES.copy()
        if building:
            rules.update(keepinventory=True, dodaylightcycle=False, doweathercycle=False,
                         domobspawning=False, mobgriefing=False, dofiretick=False, tntexplodes=False)
        for key, check in self.checks.items():
            check.setChecked(rules[key])

    def advanced(self, layout):
        layout.addWidget(title("初始时间"))
        self.time = Segments(["清晨", "正午", "傍晚", "午夜"])
        layout.addWidget(self.time)
        form = QFormLayout()
        self.radius = spin(0, 128, 10)
        self.ticks = spin(0, 4096, 1)
        form.addRow("出生半径（格）", self.radius)
        form.addRow("随机刻速度", self.ticks)
        layout.addLayout(form)
        note = QLabel("存档格式：基岩版 1.26.21。创建时不复制已有存档的玩家、建筑或资源包。")
        note.setWordWrap(True)
        layout.addWidget(note)

    def submit(self):
        try:
            creation_target(self.directory, self.name.text())
        except (ValueError, OSError) as exc:
            self.nav.button(0).click()
            QMessageBox.warning(self, "请检查存档名称或父目录", str(exc))
            return
        gen = self.generators.currentWidget()
        infinite = bool(self.kind.index())
        try:
            self.options = NewWorld(
                name=self.name.text(), flat=None if infinite else gen.editor.value(), seed=gen.seed_value(),
                mode=self.mode.index(), difficulty=self.difficulty.index(), cheats=self.cheats.isChecked(),
                coordinates=self.coordinates.isChecked(), multiplayer=self.multiplayer.isChecked(),
                bonus_chest=infinite and gen.chest.isChecked(), starting_map=infinite and gen.map.isChecked(),
                spawn=tuple(v.value() for v in gen.axes) if gen.spawn.index() else None,
                spawn_radius=self.radius.value(), tick_speed=self.ticks.value(),
                time=(1000, 6000, 12000, 18000)[self.time.index()],
                rules={key: check.isChecked() for key, check in self.checks.items()},
            )
            self.options.validate()
        except ValueError as exc:
            self.show_generator()
            QMessageBox.warning(self, "请检查世界生成设置", str(exc))
            return
        self.accept()
