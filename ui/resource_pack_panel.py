"""Opt-in resource installation. The current process keeps its original asset root."""
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QThread, QTimer, QUrl, Signal, Slot, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox,
                               QProgressBar, QScrollArea, QVBoxLayout)

from core import resource_packs as packs
from core.constants import PACK_ID, VANILLA_ASSETS
from core.settings import save_settings


class InstallJob(QThread):
    progress = Signal(str, int)

    def __init__(self, source, parent):
        super().__init__(parent)
        self.source = source
        self.outcome = ""
        self.last = 0.0

    def report(self, text, done, total):
        if self.isInterruptionRequested():
            raise packs.Cancelled()
        now = monotonic()
        if now - self.last >= 0.1 or total and done == total:
            self.last = now
            self.progress.emit(text, int(done * 100 / total) if total else -1)

    def run(self):
        try:
            packs.install(self.source, report=self.report)
            self.outcome = "安装完成。请关闭并重新打开方块工坊，使新资源生效。"
        except packs.Cancelled:
            self.outcome = "已取消，原有资源未更改。"
        except Exception as exc:
            self.outcome = f"安装失败：{exc}"


class ResourcePackPanel(QScrollArea):
    material_missing = Signal()

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.prompted = False
        self.material_missing.connect(self.on_material_missing, Qt.ConnectionType.QueuedConnection)
        self.job = None
        self.setObjectName("settingsScrollArea")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QFrame()
        body.setObjectName("settingsBody")
        self.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        def group(title):
            box = host._group(title)
            layout.addWidget(box)
            column = QVBoxLayout(box)
            column.setSpacing(10)
            heading = QLabel(title)
            heading.setObjectName("panelTitle")
            column.addWidget(heading)
            return column

        current = group("原版资源包")
        self.state = QLabel()
        self.state.setObjectName("metricValue")
        self.state.setWordWrap(True)
        self.state.setTextFormat(Qt.TextFormat.PlainText)
        current.addWidget(self.state)
        self.path = host._section_note("")
        self.path.setTextFormat(Qt.TextFormat.PlainText)
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        current.addWidget(self.path)
        current.addWidget(host._section_note("未安装时可正常打开存档。部分方块将使用备用颜色，物品图标和材质预览可能缺失。"))
        self.reminders = QCheckBox("需要资源包但尚未安装时提醒我")
        self.reminders.setChecked(host.settings.resource_pack_reminders)
        self.reminders.toggled.connect(self.save_reminders)
        current.addWidget(self.reminders)
        self.open_folder = host._action_button("打开资源目录", self.open_directory)
        current.addWidget(self.open_folder, 0, Qt.AlignmentFlag.AlignLeft)

        source = group("下载与安装")
        source.addWidget(host._section_note(f"Mojang / Bedrock Samples · {packs.VERSION} · 完整版"))
        row = QHBoxLayout()
        self.download = host._action_button("下载并安装", self.confirm_download)
        self.download.setObjectName("primaryButton")
        row.addWidget(self.download)
        row.addWidget(host._action_button("打开下载页", lambda: QDesktopServices.openUrl(
            QUrl(f"{packs.RELEASE}/tag/{packs.VERSION}"))))
        row.addWidget(host._action_button("Minecraft 使用条款", lambda: QDesktopServices.openUrl(
            QUrl("https://www.minecraft.net/en-us/eula"))))
        row.addStretch()
        source.addLayout(row)
        source.addWidget(host._section_note("离线安装支持完整 ZIP、.mcpack 或已解压的资源包文件夹。只导入方块、物品等贴图及索引。"))
        row = QHBoxLayout()
        self.archive = host._action_button("选择资源包文件", self.pick_file)
        self.folder = host._action_button("选择文件夹", self.pick_directory)
        row.addWidget(self.archive)
        row.addWidget(self.folder)
        row.addStretch()
        source.addLayout(row)
        self.message = host._section_note("")
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        source.addWidget(self.message)
        progress = QHBoxLayout()
        self.bar = QProgressBar()
        self.cancel = host._action_button("取消", self.stop)
        progress.addWidget(self.bar, 1)
        progress.addWidget(self.cancel)
        source.addLayout(progress)
        layout.addStretch()
        self.refresh()

    def refresh(self):
        meta = packs.installed()
        if meta:
            pending = " · 重启后生效" if meta["id"] != PACK_ID else " · 已启用"
            status = f"{meta['name']} · {meta['count']:,} 张贴图{pending}"
        elif PACK_ID == "local":
            status = "正在使用本地开发资源"
        else:
            status = "尚未安装"
        self.directory = VANILLA_ASSETS if not meta and PACK_ID == "local" else packs.ROOT
        self.state.setText(status)
        self.path.setText(str(self.directory))
        self.open_folder.setEnabled(self.directory.is_dir())
        for button in (self.download, self.archive, self.folder):
            button.setEnabled(self.job is None)
        self.bar.setVisible(self.job is not None)
        self.cancel.setVisible(self.job is not None)
        self.cancel.setEnabled(True)

    def save_reminders(self, enabled):
        self.host.settings.resource_pack_reminders = enabled
        try:
            save_settings(self.host.settings)
        except OSError as exc:
            QMessageBox.warning(self.host, "设置未保存", f"提醒设置仅本次生效：{exc}")

    @Slot()
    def on_material_missing(self):
        if self.prompted or not self.host.isVisible():
            return
        if QApplication.activeModalWidget() is not None:
            QTimer.singleShot(500, self, self.on_material_missing)
            return
        self.prompt_if_needed()

    def prompt_if_needed(self):
        """Return False when the user chose to leave the current action for Settings."""
        if (PACK_ID != "none" or self.prompted or not self.reminders.isChecked()
                or self.job is not None or packs.installed()):
            return True
        self.prompted = True
        box = QMessageBox(self.host)
        box.setWindowTitle("原版资源包")
        box.setText("<b>尚未安装原版资源包</b>")
        box.setInformativeText(
            "继续使用简化显示时，部分方块会使用备用颜色，物品图标或材质预览可能缺失。\n\n"
            "选择下载将从 Mojang 的 GitHub 发布页获取 Bedrock Samples 并校验 SHA-256。"
            "资源受 Minecraft 使用条款约束，安装后需重启方块工坊。")
        never = QCheckBox("不再提醒", box)
        box.setCheckBox(never)
        download = box.addButton("下载并安装", QMessageBox.ButtonRole.AcceptRole)
        settings = box.addButton("前往资源包设置", QMessageBox.ButtonRole.ActionRole)
        skip = box.addButton("暂时跳过", QMessageBox.ButtonRole.RejectRole)
        for button in box.buttons():
            button.setMinimumWidth(button.fontMetrics().horizontalAdvance(button.text()) + 34)
        box.setDefaultButton(skip)
        box.setEscapeButton(skip)
        box.exec()
        if never.isChecked():
            self.reminders.setChecked(False)
        choice = box.clickedButton()
        if choice not in (download, settings):
            return True
        self.host.switch_module(self.host.settings_index)
        self.host.switch_settings_page(self.host.settings_center_stack.indexOf(self))
        if choice is download:
            self.start(None)
        return False

    def open_directory(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.directory)))

    def confirm_download(self):
        if QMessageBox.question(self, "下载原版资源", "将从 Mojang 的 GitHub 发布页下载 Bedrock Samples，"
                "并校验 SHA-256。资源受 Minecraft 使用条款约束。确认继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self.start(None)

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择完整资源包", "", "Bedrock 资源包 (*.zip *.mcpack)")
        if path:
            self.start(Path(path))

    def pick_directory(self):
        path = QFileDialog.getExistingDirectory(self, "选择资源包文件夹")
        if path:
            self.start(Path(path))

    def start(self, source):
        if self.job is not None:
            return
        self.job = InstallJob(source, self)
        self.job.progress.connect(self.update_progress)
        self.job.finished.connect(self.complete)
        self.update_progress("准备安装", -1)
        self.refresh()
        self.job.start()

    def update_progress(self, text, percent):
        if self.job and not self.job.isInterruptionRequested():
            self.message.setText(text)
            self.bar.setRange(0, 100 if percent >= 0 else 0)
            self.bar.setValue(max(0, percent))

    def stop(self):
        if self.job:
            self.job.requestInterruption()
            self.cancel.setEnabled(False)
            self.message.setText("正在取消，请等待当前文件处理结束。")

    def complete(self):
        job, self.job = self.job, None
        self.message.setText(job.outcome)
        job.deleteLater()
        self.refresh()
