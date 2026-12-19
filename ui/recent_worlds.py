"""Recent saves: read metadata off the GUI thread; open only through the session guard."""
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout,
)

from core.constants import RESOURCES, directory_size_bytes


def is_world(path):
    return (path / "level.dat").is_file() and (path / "db").is_dir()


class _Result(QObject):
    ready = Signal(int, str, str, str, QImage, bool)


class _Inspect(QRunnable):
    def __init__(self, generation, path, result):
        super().__init__()
        self.generation, self.path, self.result = generation, path, result

    def run(self):
        path = Path(self.path)
        name = path.name or self.path
        detail = "存档不可用"
        image = QImage()
        available = False
        try:
            available = is_world(path)
            if available:
                stamp = datetime.fromtimestamp((path / "level.dat").stat().st_mtime)
                size = directory_size_bytes(path / "db")
                amount = f"{size / 1024:.0f} KB" if size < 1048576 else f"{size / 1048576:.1f} MB"
                detail = f"修改于 {stamp:%Y-%m-%d %H:%M}    ·    数据库 {amount}"
                try:
                    with (path / "levelname.txt").open(encoding="utf-8-sig", errors="replace") as file:
                        name = " ".join(file.read(256).split()) or name
                except OSError:
                    pass
                reader = QImageReader(str(path / "world_icon.jpeg"))
                if reader.size().isValid():
                    reader.setScaledSize(reader.size().scaled(224, 128, Qt.AspectRatioMode.KeepAspectRatio))
                    image = reader.read()
            else:
                detail = "缺少 level.dat 或 db 目录" if path.is_dir() else "找不到存档目录"
        except (OSError, ValueError, OverflowError):
            detail = "无法读取存档信息"
        self.result.ready.emit(self.generation, self.path, name, detail, image, available)


class _Elided(QLabel):
    def __init__(self, style, mode=Qt.TextElideMode.ElideRight):
        super().__init__()
        self.mode, self.full = mode, ""
        self.setObjectName(style)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def display(self, text):
        self.full = text
        self.setToolTip(text)
        self.setText(self.fontMetrics().elidedText(text, self.mode, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.display(self.full)


class _WorldRow(QFrame):
    def __init__(self, path, panel):
        super().__init__()
        self.path = path
        self.setObjectName("worldRow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(14)
        self.cover = QLabel()
        self.cover.setObjectName("worldCover")
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(112, 64)
        self.cover.setPixmap(QIcon(str(RESOURCES / "app_icons/chest_close_s.png")).pixmap(44, 44))
        layout.addWidget(self.cover)
        info = QVBoxLayout()
        info.setSpacing(3)
        self.name = _Elided("worldName")
        self.name.display(Path(path).name or path)
        self.detail = _Elided("worldDetail")
        self.detail.display("正在读取存档信息…")
        location = _Elided("worldPath", Qt.TextElideMode.ElideMiddle)
        location.display(path)
        for label in (self.name, self.detail, location):
            info.addWidget(label)
        layout.addLayout(info, 1)
        self.open_button = QPushButton("打开")
        self.open_button.setObjectName("worldOpen")
        self.open_button.setFixedSize(76, 34)
        self.open_button.clicked.connect(lambda: panel.activate(path))
        layout.addWidget(self.open_button)
        more = QPushButton("•••")
        more.setAccessibleName("更多操作")
        more.setToolTip("更多操作")
        more.setObjectName("worldMore")
        more.setFixedSize(34, 34)
        more.clicked.connect(lambda: panel.menu(path, more.mapToGlobal(more.rect().bottomLeft())))
        layout.addWidget(more)
        # The viewport handles selection, double clicks and context menus for the full row.
        for label in self.findChildren(QLabel):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setToolTip(path)

    def describe(self, name, detail, image, available):
        self.name.display(name)
        self.detail.display(detail)
        if not available:
            self.detail.setStyleSheet("color: #ae521c")
            self.open_button.setText("重新关联")
        if not image.isNull():
            pixmap = QPixmap.fromImage(image).scaled(
                self.cover.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.cover.setPixmap(pixmap)


class RecentList(QListWidget):
    requested = Signal(str)

    def mouseDoubleClickEvent(self, event):
        item = self.itemAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton and item is not None:
            event.accept()
            self.setCurrentItem(item)
            self.requested.emit(item.data(Qt.ItemDataRole.UserRole))
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem() and not self.currentItem().isHidden():
            if not event.isAutoRepeat():
                self.requested.emit(self.currentItem().data(Qt.ItemDataRole.UserRole))
            event.accept()
            return
        super().keyPressEvent(event)


class RecentWorlds(QFrame):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.generation = 0
        self.result = _Result()
        self.result.ready.connect(self.describe, Qt.ConnectionType.QueuedConnection)
        self.setObjectName("mapPanel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        header = QHBoxLayout()
        title = QLabel("最近打开")
        title.setObjectName("panelTitle")
        header.addWidget(title)
        self.count = QLabel()
        self.count.setObjectName("mutedText")
        header.addWidget(self.count)
        header.addStretch()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索名称或路径")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(265)
        self.search.setMinimumWidth(80)
        self.search.textChanged.connect(self.filter_rows)
        self.search.returnPressed.connect(self.open_first)
        header.addWidget(self.search, 1)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.refresh)
        header.addWidget(refresh)
        self.clear_button = QPushButton("清除历史")
        self.clear_button.clicked.connect(self.forget_all)
        header.addWidget(self.clear_button)
        layout.addLayout(header)
        self.list = RecentList()
        self.list.setObjectName("recentWorlds")
        self.list.setSpacing(3)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.context_menu)
        self.list.requested.connect(self.activate)
        layout.addWidget(self.list, 1)
        self.empty = QPushButton()
        self.empty.setObjectName("entryAction")
        self.empty.clicked.connect(self.empty_action)
        layout.addWidget(self.empty, 1, Qt.AlignmentFlag.AlignCenter)
        self.refresh()

    def refresh(self):
        self.generation += 1
        self.list.clear()
        self.rows = {}
        for path in self.host.settings.recent_worlds:
            if path in self.rows:
                continue
            item = QListWidgetItem(self.list)
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, path)
            row = _WorldRow(path, self)
            item.setSizeHint(QSize(0, max(90, row.sizeHint().height())))
            self.list.setItemWidget(item, row)
            self.rows[path] = item, row
            QThreadPool.globalInstance().start(_Inspect(self.generation, path, self.result))
        self.filter_rows()

    def describe(self, generation, path, name, detail, image, available):
        if generation != self.generation or path not in self.rows:
            return
        item, row = self.rows[path]
        item.setData(Qt.ItemDataRole.AccessibleTextRole, f"{name}，{detail}，{path}")
        row.describe(name, detail, image, available)
        self.filter_rows()

    def filter_rows(self):
        query = self.search.text().strip().casefold()
        shown = 0
        for path, (item, row) in self.rows.items():
            matches = query in path.casefold() or query in row.name.full.casefold()
            item.setHidden(not matches)
            shown += int(matches)
        if self.list.currentItem() and self.list.currentItem().isHidden():
            self.list.setCurrentRow(-1)
        self.list.setVisible(shown > 0)
        self.empty.setVisible(not shown)
        self.empty.setText("没有匹配的存档，清空搜索" if self.rows else "打开存档文件夹")
        self.clear_button.setEnabled(bool(self.rows) and not query)
        self.search.setEnabled(bool(self.rows))
        self.count.setText(f"{shown} / {len(self.rows)}" if query else f"{shown} 个")

    def empty_action(self):
        if self.rows:
            self.search.clear()
        else:
            self.host.open_world()

    def open_first(self):
        for path, (item, _) in self.rows.items():
            if not item.isHidden():
                self.activate(path)
                break

    def activate(self, path):
        if self.host.content_busy():
            self.host.status.showMessage("请等待当前任务完成。", 4000)
            return
        if not is_world(Path(path)):
            self.relink(path)
            return
        self.host.open_session_only(Path(path))

    def forget_all(self):
        if QMessageBox.question(self, "清除历史", "清除全部最近打开记录？不会删除任何存档文件。",
                                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.host.settings.recent_worlds.clear()
            self.save_history()

    def save_history(self):
        self.host.persist_workspace()
        if not self.host.settings.recent_worlds:
            self.search.clear()
        self.refresh()

    def relink(self, path):
        old = Path(path)
        directory = old.parent if old.parent.is_dir() else Path(self.host._dialog_directory("open_world_dir"))
        choice = QFileDialog.getExistingDirectory(self, f"重新关联存档：{old.name}", str(directory))
        if not choice:
            return
        target = Path(choice)
        if not is_world(target):
            QMessageBox.warning(self, "无法关联", "请选择包含 level.dat 和 db 目录的存档文件夹。")
            return
        history = self.host.settings.recent_worlds
        history[:] = [str(target) if p == path else p for p in history if p == path or Path(p) != target]
        self.search.clear()
        self.save_history()
        self.host.status.showMessage(f"已重新关联：{target}", 5000)

    def context_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is not None:
            self.menu(item.data(Qt.ItemDataRole.UserRole), self.list.viewport().mapToGlobal(pos))

    def menu(self, path, pos):
        self.list.setCurrentItem(self.rows[path][0])
        menu = QMenu(self)
        open_action = menu.addAction("打开存档")
        directory = menu.addAction("打开所在文件夹")
        copy = menu.addAction("复制路径")
        relink = menu.addAction("重新关联…")
        menu.addSeparator()
        remove = menu.addAction("从最近打开中移除")
        open_action.setEnabled(is_world(Path(path)))
        directory.setEnabled(Path(path).is_dir())
        choice = menu.exec(pos)
        menu.deleteLater()
        if choice == open_action:
            self.activate(path)
        elif choice == directory:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
                QMessageBox.warning(self, "打开失败", "无法打开存档目录。")
        elif choice == copy:
            QApplication.clipboard().setText(path)
            self.host.status.showMessage("已复制存档路径", 3000)
        elif choice == relink:
            self.relink(path)
        elif choice == remove:
            self.host.settings.recent_worlds[:] = [p for p in self.host.settings.recent_worlds if p != path]
            self.save_history()
            self.host.status.showMessage("已移除历史记录，存档文件未删除。", 4000)
