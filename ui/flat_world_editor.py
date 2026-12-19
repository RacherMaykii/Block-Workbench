"""Surface-first editor for a flat world's generator, not generated chunks."""
from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHBoxLayout, QInputDialog, QLabel, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from core.biome_editor import BIOMES
from core.flat_world_layers import BLOCKS, BOTTOM, CLASSIC, FLAT_BIOMES, PRESETS, FlatLayers, personal_presets, save_preset


def swatch(color):
    pixmap = QPixmap(16, 16)
    pixmap.fill(color)
    return QIcon(pixmap)


class SearchChoice(QComboBox):
    def __init__(self):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(12)
        self.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.completer().setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.lineEdit().editingFinished.connect(self.finish)

    def finish(self):
        text = self.currentText().strip()
        matches = [i for i in range(self.count()) if text.casefold() in self.itemText(i).casefold()]
        if text and len(matches) == 1:
            self.setCurrentIndex(matches[0])
        self.setEditText(self.itemText(self.currentIndex()))


class SectionPreview(QWidget):
    layers = ()

    def paintEvent(self, event):
        if not self.layers:
            return
        painter = QPainter(self)
        y = 0
        # Keep thin surface layers visible even in deep presets.
        base = min(5, self.height() // len(self.layers))
        scale = (self.height() - base * len(self.layers)) / sum(n for _, n in self.layers)
        for block, count in self.layers:
            end = y + base + count * scale
            painter.fillRect(0, round(y), self.width(), round(end) - round(y), QColor(BLOCKS[block][1]))
            y = end
        painter.end()


class FlatEditor(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        top = QHBoxLayout()
        layout.addLayout(top)
        self.presets = QComboBox()
        self.presets.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.presets.setMinimumContentsLength(9)
        for name, flat in PRESETS.items():
            self.presets.addItem(name, flat)
        self.presets.addItem("自定义", None)
        for name, flat in personal_presets():
            self.presets.addItem("我的 · " + name, flat)
        self.presets.activated.connect(self.apply_preset)
        top.addWidget(QLabel("地形预设"))
        top.addWidget(self.presets, 1)
        save = QPushButton("保存为预设")
        save.clicked.connect(self.save)
        top.addWidget(save)
        self.biome = SearchChoice()
        for number, key, name, color in BIOMES:
            if number in FLAT_BIOMES:
                self.biome.addItem(swatch(QColor(*color)), f"{name} · {key} ({number})", number)
        biome_row = QHBoxLayout()
        layout.addLayout(biome_row)
        biome_row.addWidget(QLabel("生物群系"))
        biome_row.addWidget(self.biome, 1)
        self.biome.currentIndexChanged.connect(self.changed)

        self.summary = QLabel()
        self.summary.setObjectName("panelTitle")
        layout.addWidget(self.summary)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.section = SectionPreview()
        self.section.setFixedWidth(40)
        row.addWidget(self.section)
        self.list = QListWidget()
        self.list.setMinimumHeight(158)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setToolTip("地表在上，底层在下。拖动可调整顺序。")
        self.list.currentRowChanged.connect(self.select_layer)
        self.list.model().rowsMoved.connect(self.changed)
        row.addWidget(self.list, 1)
        edit = QHBoxLayout()
        layout.addLayout(edit)
        self.material = SearchChoice()
        for key, (name, color) in BLOCKS.items():
            self.material.addItem(swatch(QColor(color)), f"{name} · minecraft:{key}", key)
        self.material.currentIndexChanged.connect(self.edit_layer)
        self.count = QSpinBox()
        self.count.setRange(1, 382)
        self.count.valueChanged.connect(self.edit_layer)
        edit.addWidget(self.material, 1)
        edit.addWidget(QLabel("厚度"))
        edit.addWidget(self.count)
        commands = QHBoxLayout()
        layout.addLayout(commands)
        for name, command in (("添加层", "add"), ("复制层", "copy"), ("上移", "up"),
                              ("下移", "down"), ("删除层", "remove"), ("调整地表 Y", "adjust")):
            button = QPushButton(name)
            button.setObjectName("layerCommand")
            button.setAutoDefault(False)
            button.clicked.connect(lambda _, cmd=command: self.modify(cmd))
            commands.addWidget(button)
        self.load(CLASSIC)

    def value(self):
        return FlatLayers(self.biome.currentData(), tuple(
            self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())))

    def apply_preset(self, index):
        flat = self.presets.itemData(index)
        if flat:
            self.load(flat)

    def load(self, flat, selected=0):
        with QSignalBlocker(self.biome), QSignalBlocker(self.list):
            self.biome.setCurrentIndex(self.biome.findData(flat.biome))
            self.list.clear()
            for layer in flat.layers:
                item = QListWidgetItem(self.list)
                item.setData(Qt.ItemDataRole.UserRole, layer)
            self.list.setCurrentRow(selected)
        self.select_layer(selected)
        self.preview()

    def select_layer(self, index):
        item = self.list.item(index)
        if item is not None:
            key, count = item.data(Qt.ItemDataRole.UserRole)
            with QSignalBlocker(self.material), QSignalBlocker(self.count):
                self.material.setCurrentIndex(self.material.findData(key))
                self.count.setValue(count)

    def edit_layer(self):
        item = self.list.currentItem()
        if item is not None:
            item.setData(Qt.ItemDataRole.UserRole, (self.material.currentData(), self.count.value()))
            self.changed()

    def changed(self):
        self.presets.setCurrentIndex(len(PRESETS))
        self.preview()

    def preview(self):
        flat = self.value()
        self.section.layers = flat.layers
        self.section.update()
        self.summary.setText(f"地表 Y = {flat.surface}    ·    总厚度 {flat.surface - BOTTOM + 1} 格"
                             + ("    超出高度限制" if flat.surface > 317 else ""))
        y = flat.surface
        for i, (block, n) in enumerate(flat.layers):
            item = self.list.item(i)
            name, color = BLOCKS[block]
            span = str(y) if n == 1 else f"{y - n + 1} 至 {y}"
            item.setText(f"  {name}    × {n}      Y {span}")
            item.setIcon(swatch(QColor(color)))
            item.setToolTip(f"minecraft:{block}")
            y -= n

    def modify(self, cmd):
        i = self.list.currentRow()
        flat = self.value()
        layers = list(flat.layers)
        if i < 0:
            return
        if cmd in ("add", "copy"):
            layers.insert(i, ("stone", 1) if cmd == "add" else layers[i])
        elif cmd == "remove":
            if len(layers) == 1:
                return
            layers.pop(i)
            i = min(i, len(layers) - 1)
        elif cmd == "adjust":
            target, ok = QInputDialog.getInt(self, "调整地表高度", "通过改变选中层的厚度，将地表调整至 Y：",
                                             min(317, flat.surface), BOTTOM, 317)
            if not ok:
                return
            try:
                layers = flat.adjust(i, target).layers
            except ValueError as exc:
                QMessageBox.warning(self, "无法调整", str(exc))
                return
        else:
            j = i + (1 if cmd == "down" else -1)
            if not 0 <= j < len(layers):
                return
            layers[i], layers[j] = layers[j], layers[i]
            i = j
        self.presets.setCurrentIndex(len(PRESETS))
        self.load(FlatLayers(flat.biome, tuple(layers)), i)

    def save(self):
        name, ok = QInputDialog.getText(self, "保存地形预设", "预设名称")
        if not ok:
            return
        flat = self.value()
        try:
            save_preset(name, flat)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "无法保存预设", "预设已存在，请换一个名称。" if isinstance(exc, FileExistsError) else str(exc))
            return
        self.presets.addItem("我的 · " + name, flat)
        self.presets.setCurrentIndex(self.presets.count() - 1)
