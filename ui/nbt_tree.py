from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QTreeWidget, QTreeWidgetItem
from core.bedrock_nbt import ByteTag, DoubleTag, FloatTag, IntTag, LongTag, ShortTag, StringTag

from core.level_dat import tag_display_value


EDITABLE_TAGS = (ByteTag, ShortTag, IntTag, LongTag, FloatTag, DoubleTag, StringTag)


@dataclass
class EditTarget:
    parent: Any
    key: Any
    tag_type: type
    old_text: str


def populate_nbt_tree(tree: QTreeWidget, root_label: str, root, max_depth: int = 3) -> None:
    tree.blockSignals(True)
    tree.clear()
    tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    root_item = QTreeWidgetItem([root_label, ""])
    root_item.setData(0, Qt.ItemDataRole.UserRole, root_label)
    tree.addTopLevelItem(root_item)
    for key in sorted(root.keys()):
        _add_item(root_item, root, key, root[key], 0, max_depth)
    root_item.setExpanded(True)
    tree.resizeColumnToContents(0)
    tree.blockSignals(False)


def begin_tree_value_edit(tree: QTreeWidget, item: QTreeWidgetItem, column: int) -> None:
    if column != 1:
        return
    if not isinstance(item.data(1, Qt.ItemDataRole.UserRole), EditTarget):
        return
    tree.editItem(item, 1)


def _add_item(parent_item: QTreeWidgetItem, parent_tag, key, tag, depth: int, max_depth: int) -> None:
    item = QTreeWidgetItem([str(key), tag_display_value(tag)])
    item.setData(0, Qt.ItemDataRole.UserRole, str(key))
    parent_item.addChild(item)
    if isinstance(tag, EDITABLE_TAGS):
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        item.setData(1, Qt.ItemDataRole.UserRole, EditTarget(parent_tag, key, type(tag), tag_display_value(tag)))
        return
    if depth >= max_depth:
        return
    if hasattr(tag, "items"):
        for child_key, child_tag in tag.items():
            _add_item(item, tag, child_key, child_tag, depth + 1, max_depth)
    elif hasattr(tag, "__iter__") and not isinstance(tag, (str, bytes)):
        try:
            for index, child_tag in enumerate(list(tag)[:120]):
                _add_item(item, tag, index, child_tag, depth + 1, max_depth)
        except Exception:
            pass


def apply_tree_item_edit(tree: QTreeWidget, item: QTreeWidgetItem, column: int) -> bool:
    if column == 0:
        old_key = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(old_key, str) and item.text(0) != old_key:
            tree.blockSignals(True)
            item.setText(0, old_key)
            tree.blockSignals(False)
        return False
    if column != 1:
        return False
    target = item.data(1, Qt.ItemDataRole.UserRole)
    if not isinstance(target, EditTarget):
        return False
    text = item.text(1)
    try:
        target.parent[target.key] = _coerce(target.tag_type, text)
        target.old_text = text
        item.setData(1, Qt.ItemDataRole.UserRole, target)
        return True
    except Exception:
        tree.blockSignals(True)
        item.setText(1, target.old_text)
        tree.blockSignals(False)
        return False


def _coerce(tag_type: type, text: str):
    if tag_type is StringTag:
        return StringTag(text)
    if tag_type in (FloatTag, DoubleTag):
        return tag_type(float(text))
    return tag_type(int(text))
