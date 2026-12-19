from __future__ import annotations

import json
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from core import diagnostics
from core.constants import APP_VERSION, LATEST_RELEASE_API_URL, LOG_DIR, RELEASES_URL, REPOSITORY_URL, TAGS_API_URL
from core.leveldb_backend import detect_backend
from core.settings import DIALOG_DIRECTORY_FIELDS, default_dialog_directory, dialog_directory, remember_dialog_directory, save_settings


class SettingsActionsMixin:
    def switch_settings_page(self, index: int) -> None:
        if hasattr(self, "settings_center_stack"):
            self.settings_center_stack.setCurrentIndex(index)
        if hasattr(self, "settings_sub_buttons"):
            for button_index, button in enumerate(self.settings_sub_buttons):
                button.setChecked(button_index == index)
        if index == 2 and hasattr(self, "cache_size_label"):
            self.refresh_cache_info()
        if index == 5:
            self.refresh_console_output()

    def update_leveldb_backend_controls(self) -> None:
        external = getattr(self, "backend_external_radio", None)
        enabled = bool(external and external.isChecked())
        for widget_name in (
            "external_backend_type_combo",
            "external_backend_path_edit",
            "external_backend_python_edit",
        ):
            widget = getattr(self, widget_name, None)
            if widget is not None:
                widget.setEnabled(enabled)

    def on_leveldb_backend_settings_changed(self, *_args) -> None:
        if not hasattr(self, "backend_builtin_radio"):
            return
        self.settings.leveldb_backend_mode = "external" if self.backend_external_radio.isChecked() else "builtin"
        if hasattr(self, "external_backend_type_combo"):
            self.settings.external_leveldb_backend_type = str(self.external_backend_type_combo.currentData() or "auto")
        if hasattr(self, "external_backend_path_edit"):
            self.settings.external_leveldb_backend_path = self.external_backend_path_edit.text().strip()
        if hasattr(self, "external_backend_python_edit"):
            self.settings.external_leveldb_python_path = self.external_backend_python_edit.text().strip()
        save_settings(self.settings)
        self.update_leveldb_backend_controls()

    def choose_external_leveldb_backend_path(self) -> None:
        start = self.settings.external_leveldb_backend_path or default_dialog_directory()
        directory = QFileDialog.getExistingDirectory(self, "选择外部 LevelDB 后端路径", start)
        if not directory:
            return
        self.external_backend_path_edit.setText(directory)
        self.on_leveldb_backend_settings_changed()

    def choose_external_leveldb_python_path(self) -> None:
        start = self.settings.external_leveldb_python_path or default_dialog_directory()
        path, _ = QFileDialog.getOpenFileName(self, "选择外部 Python 解释器", start, "Python (python.exe);;All Files (*)")
        if not path:
            return
        self.external_backend_python_edit.setText(path)
        self.on_leveldb_backend_settings_changed()

    def detect_leveldb_backend(self) -> None:
        self.on_leveldb_backend_settings_changed()
        result = detect_backend(
            {
                "mode": self.settings.leveldb_backend_mode,
                "external_type": self.settings.external_leveldb_backend_type,
                "external_path": self.settings.external_leveldb_backend_path,
                "external_python_path": self.settings.external_leveldb_python_path,
            }
        )
        diagnostics.log_settings(
            {
                "leveldb_backend_detection": result,
                "backend_mode": result.get("backend_mode"),
                "backend_name": result.get("backend_name"),
            }
        )
        available = result.get("backend_available") == "true"
        lines = [
            f"模式：{result.get('backend_mode', '')}",
            f"后端：{result.get('backend_name', '')}",
            f"版本：{result.get('backend_version', '') or '未知'}",
            f"能力：{result.get('backend_capabilities', '') or '无'}",
            f"状态：{'可用' if available else '不可用'}",
        ]
        error = result.get("backend_error") or ""
        if error:
            lines.append(f"错误：{error}")
        if hasattr(self, "backend_detect_result_label"):
            self.backend_detect_result_label.setText("\n".join(lines))
        self.status.showMessage("LevelDB 后端检测完成" if available else "LevelDB 后端不可用，请检查配置")

    def start_console_timer(self) -> None:
        self.console_timer = QTimer(self)
        self.console_timer.setInterval(500)
        self.console_timer.timeout.connect(self.refresh_console_output)
        self.console_timer.start()

    def refresh_console_output(self) -> None:
        if not hasattr(self, "console_output"):
            return
        text = diagnostics.text()
        if self.console_output.toPlainText() == text:
            return
        scrollbar = self.console_output.verticalScrollBar()
        at_bottom = scrollbar.value() >= scrollbar.maximum() - 4
        self.console_output.setPlainText(text)
        if at_bottom:
            scrollbar.setValue(scrollbar.maximum())

    def clear_console_output(self) -> None:
        diagnostics.clear()
        self.refresh_console_output()

    def copy_console_output(self) -> None:
        if not hasattr(self, "console_output"):
            return
        text = self.console_output.toPlainText()
        if not text:
            self.status.showMessage("控制台输出为空")
            return
        QApplication.clipboard().setText(text)
        self.status.showMessage("已复制控制台输出")

    def open_logs_directory(self) -> None:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_DIR)))

    def check_for_updates(self) -> None:
        self.status.showMessage("正在检查更新...")
        try:
            latest = self._fetch_latest_release_or_tag()
        except Exception as exc:
            diagnostics.log_exception("-", "settings", "check_for_updates", exc, {"repository": REPOSITORY_URL})
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("检查更新失败")
            box.setText(
                "无法连接到更新仓库，或 GitHub 暂时不可用。\n\n"
                f"当前版本：{APP_VERSION}\n"
                f"仓库地址：{REPOSITORY_URL}\n\n"
                f"错误信息：{exc}"
            )
            open_repo = box.addButton("打开仓库", QMessageBox.ButtonRole.ActionRole)
            box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is open_repo:
                QDesktopServices.openUrl(QUrl(REPOSITORY_URL))
            self.status.showMessage("检查更新失败")
            return

        if latest is None:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Information)
            box.setWindowTitle("检查更新")
            box.setText(
                "当前仓库还没有可用的 Release 或 Tag。\n\n"
                f"当前版本：{APP_VERSION}\n"
                f"仓库地址：{REPOSITORY_URL}"
            )
            open_repo = box.addButton("打开仓库", QMessageBox.ButtonRole.ActionRole)
            box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
            box.exec()
            if box.clickedButton() is open_repo:
                QDesktopServices.openUrl(QUrl(REPOSITORY_URL))
            self.status.showMessage("未发现发布版本")
            return

        latest_version = latest["version"]
        latest_url = latest["url"]
        source = latest["source"]
        comparison = self._compare_versions(latest_version, APP_VERSION)
        if comparison > 0:
            title = "发现新版本"
            message = (
                "发现可用的新版本。\n\n"
                f"当前版本：{APP_VERSION}\n"
                f"最新版本：{latest_version}\n"
                f"来源：{source}\n\n"
                "第一版更新功能只负责检查和打开下载页面，不会自动替换程序文件。"
            )
        elif comparison == 0:
            title = "已是最新版本"
            message = (
                "当前已经是最新版本。\n\n"
                f"当前版本：{APP_VERSION}\n"
                f"最新版本：{latest_version}\n"
                f"来源：{source}"
            )
        else:
            title = "当前版本较新"
            message = (
                "当前版本号高于仓库中的最新发布版本。\n\n"
                f"当前版本：{APP_VERSION}\n"
                f"仓库版本：{latest_version}\n"
                f"来源：{source}"
            )

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(title)
        box.setText(message)
        open_release = box.addButton("打开发布页", QMessageBox.ButtonRole.ActionRole)
        open_repo = box.addButton("打开仓库", QMessageBox.ButtonRole.ActionRole)
        box.addButton("关闭", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is open_release:
            QDesktopServices.openUrl(QUrl(latest_url or RELEASES_URL))
        elif clicked is open_repo:
            QDesktopServices.openUrl(QUrl(REPOSITORY_URL))
        self.status.showMessage("检查更新完成")

    def _fetch_latest_release_or_tag(self) -> dict[str, str] | None:
        try:
            release = self._read_json_url(LATEST_RELEASE_API_URL)
            tag_name = str(release.get("tag_name") or release.get("name") or "").strip()
            if tag_name:
                return {
                    "version": self._normalize_version(tag_name),
                    "url": str(release.get("html_url") or RELEASES_URL),
                    "source": "GitHub Release",
                }
        except HTTPError as exc:
            if exc.code != 404:
                raise
        tags = self._read_json_url(TAGS_API_URL)
        if isinstance(tags, list) and tags:
            tag = tags[0]
            tag_name = str(tag.get("name") or "").strip()
            if tag_name:
                return {
                    "version": self._normalize_version(tag_name),
                    "url": f"{REPOSITORY_URL}/releases/tag/{tag_name}",
                    "source": "GitHub Tag",
                }
        return None

    def _read_json_url(self, url: str):
        request = Request(
            url,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"Block-Workbench/{APP_VERSION}",
            },
        )
        try:
            with urlopen(request, timeout=8) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError:
            raise
        except URLError as exc:
            raise RuntimeError(str(exc.reason or exc)) from exc

    @staticmethod
    def _normalize_version(value: str) -> str:
        text = value.strip()
        if text.lower().startswith("v"):
            text = text[1:]
        return text or "0"

    @classmethod
    def _compare_versions(cls, left: str, right: str) -> int:
        def parts(value: str) -> list[int]:
            normalized = cls._normalize_version(value)
            items: list[int] = []
            for part in normalized.replace("-", ".").split("."):
                digits = "".join(ch for ch in part if ch.isdigit())
                items.append(int(digits or 0))
            return items or [0]

        left_parts = parts(left)
        right_parts = parts(right)
        length = max(len(left_parts), len(right_parts))
        left_parts.extend([0] * (length - len(left_parts)))
        right_parts.extend([0] * (length - len(right_parts)))
        return (left_parts > right_parts) - (left_parts < right_parts)

    def cleanup_old_logs_now(self) -> None:
        result = diagnostics.cleanup_logs(self.settings.log_limit_mb, self.settings.log_keep_count)
        deleted = int(result.get("deleted", 0))
        deleted_mb = int(result.get("deleted_bytes", 0)) / (1024 * 1024)
        self.status.showMessage(f"已清理 {deleted} 份旧日志，释放 {deleted_mb:.2f} MB")
        self.refresh_cache_info()

    def _dialog_directory(self, field_name: str) -> str:
        return dialog_directory(self.settings, field_name)

    def _remember_dialog_path(self, field_name: str, path: str | Path) -> None:
        if not remember_dialog_directory(self.settings, field_name, path):
            return
        save_settings(self.settings)
        self.update_path_memory_label()

    def update_path_memory_label(self) -> None:
        label = getattr(self, "path_memory_label", None)
        if label is None:
            return
        rows = [
            ("打开存档", self._dialog_directory("open_world_dir")),
            ("新建存档", self._dialog_directory("new_world_dir")),
            ("另存为", self._dialog_directory("save_as_dir")),
            ("导入地图画图像", self._dialog_directory("map_art_import_dir")),
            ("导入地图画包", self._dialog_directory("map_art_package_import_dir")),
            ("导出地图画", self._dialog_directory("map_art_export_dir")),
            ("导入插件", self._dialog_directory("plugin_import_dir")),
            ("导出区块地图", self._dialog_directory("chunk_export_dir")),
            ("导出世界工具记录", self._dialog_directory("world_tools_export_dir")),
            ("导出诊断包", self._dialog_directory("diagnostics_export_dir")),
        ]
        label.setText("\n".join(f"{name}：{path}" for name, path in rows))

    def reset_remembered_paths(self) -> None:
        default_dir = default_dialog_directory()
        for field_name in DIALOG_DIRECTORY_FIELDS:
            setattr(self.settings, field_name, default_dir)
        save_settings(self.settings)
        self.update_path_memory_label()
        self.status.showMessage("已恢复文件对话框默认路径")

    def export_diagnostic_package(self) -> None:
        default_path = Path(self._dialog_directory("diagnostics_export_dir")) / "diagnostic.zip"
        path, _ = QFileDialog.getSaveFileName(self, "导出诊断包", str(default_path), "ZIP 压缩包 (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        self._remember_dialog_path("diagnostics_export_dir", path)
        try:
            package_path = diagnostics.export_diagnostic_package(
                Path(path),
                detailed_diagnostics=False,
                include_ui_state={
                    "current_module": self.center_stack.currentIndex() if hasattr(self, "center_stack") else None,
                    "current_settings_page": self.settings_center_stack.currentIndex() if hasattr(self, "settings_center_stack") else None,
                    "loading": self.loading,
                    "rendering": self.rendering,
                    "has_world": bool(self.session and self.session.info),
                },
            )
            self.refresh_console_output()
            QMessageBox.information(self, "诊断包已导出", f"诊断包已导出：{package_path.name}")
        except Exception as exc:
            QMessageBox.critical(self, "导出诊断包失败", f"诊断包导出失败：{exc}")
