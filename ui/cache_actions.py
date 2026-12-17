from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import QMessageBox, QProgressDialog

from core.cache_manager import reset_cache_index
from core.constants import BIOME_CACHE, CHUNK_LIBRARY, ITEM_ICONS_ROOT, LOG_DIR, MAP_CACHE_ROOT, directory_size_bytes
from core.settings import save_settings
from ui.workers import CacheClearWorker, CacheSizeWorker


class CacheActionsMixin:
    def on_cache_settings_changed(self) -> None:
        if hasattr(self, "auto_cache_cleanup_checkbox"):
            self.settings.auto_cache_cleanup = self.auto_cache_cleanup_checkbox.isChecked()
        if hasattr(self, "cache_limit_spin"):
            self.settings.cache_limit_mb = self.cache_limit_spin.value()
        if hasattr(self, "auto_log_cleanup_checkbox"):
            self.settings.auto_log_cleanup = self.auto_log_cleanup_checkbox.isChecked()
        if hasattr(self, "log_limit_spin"):
            self.settings.log_limit_mb = self.log_limit_spin.value()
        if hasattr(self, "log_keep_spin"):
            self.settings.log_keep_count = self.log_keep_spin.value()
        save_settings(self.settings)

    def on_cache_write_toggled(self, enabled: bool) -> None:
        self.settings.cache_write_enabled = enabled
        save_settings(self.settings)

    def on_safe_operation_mode_toggled(self, enabled: bool) -> None:
        self.settings.safe_operation_mode = enabled
        for checkbox_name in ("safe_operation_checkbox", "settings_safe_operation_checkbox"):
            checkbox = getattr(self, checkbox_name, None)
            if checkbox is not None and checkbox.isChecked() != enabled:
                checkbox.blockSignals(True)
                checkbox.setChecked(enabled)
                checkbox.blockSignals(False)
        save_settings(self.settings)
        self.update_actions()

    def on_chunk_read_mode_changed(self) -> None:
        if not hasattr(self, "chunk_read_mode_combo"):
            return
        mode = self.chunk_read_mode_combo.currentData()
        if mode not in {"fast", "balanced", "strict"}:
            mode = "balanced"
        self.settings.chunk_read_mode = mode
        save_settings(self.settings)
        self.status.showMessage("区块读取速度设置已保存，下次加载区块地图时生效")

    def on_worker_count_changed(self) -> None:
        if not hasattr(self, "worker_count_combo"):
            return
        value = int(self.worker_count_combo.currentData() or 0)
        self.settings.worker_count = value
        save_settings(self.settings)
        label = "自动推荐" if value == 0 else f"{value} 线程"
        self.status.showMessage(f"多线程数量已设置为 {label}，下次加载区块地图时生效")

    def refresh_cache_info(self) -> None:
        if not hasattr(self, "cache_size_label"):
            return
        if self._thread_is_running(self.cache_size_thread):
            return
        self.cache_size_label.setText("正在计算")
        if hasattr(self, "refresh_cache_button"):
            self._set_button_available(self.refresh_cache_button, False, "正在计算缓存大小，请稍候。")
        if hasattr(self, "clear_cache_button"):
            self._set_button_available(self.clear_cache_button, False, "正在计算缓存大小，请稍候。")
        if hasattr(self, "clear_chunk_library_button"):
            self._set_button_available(self.clear_chunk_library_button, False, "正在计算区块库大小，请稍候。")
        if hasattr(self, "clear_biome_cache_button"):
            self._set_button_available(self.clear_biome_cache_button, False, "正在计算生物群系缓存大小，请稍候。")
        if hasattr(self, "clear_item_icons_cache_button"):
            self._set_button_available(self.clear_item_icons_cache_button, False, "正在计算物品图标缓存大小，请稍候。")
        if hasattr(self, "cleanup_logs_button"):
            self._set_button_available(self.cleanup_logs_button, False, "正在计算日志大小，请稍候。")
        self.cache_size_thread = QThread(self)
        self.cache_size_worker = CacheSizeWorker()
        self.cache_size_worker.moveToThread(self.cache_size_thread)
        self.cache_size_thread.started.connect(self.cache_size_worker.run)
        self.cache_size_worker.finished.connect(self.on_cache_size_ready)
        self.cache_size_worker.failed.connect(self.on_cache_size_failed)
        self.cache_size_worker.finished.connect(self.cache_size_thread.quit)
        self.cache_size_worker.failed.connect(self.cache_size_thread.quit)
        self.cache_size_thread.finished.connect(self.cache_size_worker.deleteLater)
        self.cache_size_thread.finished.connect(self.cache_size_thread.deleteLater)
        self.cache_size_thread.finished.connect(lambda: setattr(self, "cache_size_thread", None))
        self.cache_size_thread.finished.connect(lambda: setattr(self, "cache_size_worker", None))
        self.cache_size_thread.start()

    def on_cache_size_ready(self, sizes: object) -> None:
        if isinstance(sizes, dict):
            size_bytes = int(sizes.get("map_cache", 0))
            biome_bytes = int(sizes.get("biome_cache", 0))
            item_icons_bytes = int(sizes.get("item_icons", 0))
            library_bytes = int(sizes.get("chunk_library", 0))
            log_bytes = int(sizes.get("logs", 0))
        else:
            size_bytes = int(sizes)
            biome_bytes = directory_size_bytes(BIOME_CACHE)
            item_icons_bytes = directory_size_bytes(ITEM_ICONS_ROOT)
            library_bytes = directory_size_bytes(CHUNK_LIBRARY)
            log_bytes = directory_size_bytes(LOG_DIR)
        size_mb = size_bytes / (1024 * 1024)
        biome_mb = biome_bytes / (1024 * 1024)
        item_icons_mb = item_icons_bytes / (1024 * 1024)
        library_mb = library_bytes / (1024 * 1024)
        log_mb = log_bytes / (1024 * 1024)
        if hasattr(self, "cache_size_label"):
            limit_text = f" / {self.settings.cache_limit_mb} MB" if self.settings.auto_cache_cleanup else ""
            self.cache_size_label.setText(f"{size_mb:.2f} MB{limit_text}")
        if hasattr(self, "chunk_library_size_label"):
            self.chunk_library_size_label.setText(f"{library_mb:.2f} MB")
        if hasattr(self, "biome_cache_size_label"):
            self.biome_cache_size_label.setText(f"{biome_mb:.2f} MB")
        if hasattr(self, "item_icons_cache_size_label"):
            self.item_icons_cache_size_label.setText(f"{item_icons_mb:.2f} MB")
        if hasattr(self, "log_size_label"):
            limit_text = f" / {self.settings.log_limit_mb} MB" if self.settings.auto_log_cleanup else ""
            self.log_size_label.setText(f"{log_mb:.2f} MB{limit_text}")
        if hasattr(self, "refresh_cache_button"):
            self._set_button_available(self.refresh_cache_button, True)
        if hasattr(self, "clear_cache_button"):
            self._set_button_available(self.clear_cache_button, size_bytes > 0, "当前没有地图预览缓存可清除。")
        if hasattr(self, "clear_chunk_library_button"):
            self._set_button_available(self.clear_chunk_library_button, library_bytes > 0, "当前区块库为空。")
        if hasattr(self, "clear_biome_cache_button"):
            self._set_button_available(self.clear_biome_cache_button, biome_bytes > 0, "当前没有生物群系缓存可清除。")
        if hasattr(self, "clear_item_icons_cache_button"):
            self._set_button_available(self.clear_item_icons_cache_button, item_icons_bytes > 0, "当前没有物品图标缓存可清除。")
        if hasattr(self, "cleanup_logs_button"):
            self._set_button_available(self.cleanup_logs_button, log_bytes > 0, "当前没有旧日志可清理。")

    def on_cache_size_failed(self, message: str) -> None:
        if hasattr(self, "cache_size_label"):
            self.cache_size_label.setText("计算失败")
        if hasattr(self, "log_size_label"):
            self.log_size_label.setText("计算失败")
        if hasattr(self, "refresh_cache_button"):
            self._set_button_available(self.refresh_cache_button, True)
        if hasattr(self, "clear_cache_button"):
            self._set_button_available(self.clear_cache_button, directory_size_bytes(MAP_CACHE_ROOT) > 0, "当前没有地图预览缓存可清除。")
        if hasattr(self, "clear_chunk_library_button"):
            self._set_button_available(self.clear_chunk_library_button, directory_size_bytes(CHUNK_LIBRARY) > 0, "当前区块库为空。")
        if hasattr(self, "clear_biome_cache_button"):
            self._set_button_available(self.clear_biome_cache_button, directory_size_bytes(BIOME_CACHE) > 0, "当前没有生物群系缓存可清除。")
        if hasattr(self, "clear_item_icons_cache_button"):
            self._set_button_available(self.clear_item_icons_cache_button, directory_size_bytes(ITEM_ICONS_ROOT) > 0, "当前没有物品图标缓存可清除。")
        if hasattr(self, "cleanup_logs_button"):
            self._set_button_available(self.cleanup_logs_button, directory_size_bytes(LOG_DIR) > 0, "当前没有旧日志可清理。")
        self.status.showMessage(f"缓存大小计算失败：{message}")

    def clear_map_preview_cache(self) -> None:
        if self._thread_is_running(self.cache_clear_thread):
            return
        size_bytes = directory_size_bytes(MAP_CACHE_ROOT)
        if size_bytes <= 0:
            self.refresh_cache_info()
            return
        size_mb = size_bytes / (1024 * 1024)
        result = QMessageBox.question(self, "清除地图缓存", f"确定清除地图预览缓存吗？\n当前占用约 {size_mb:.2f} MB。")
        if result != QMessageBox.StandardButton.Yes:
            return
        self.start_cache_clear_worker(MAP_CACHE_ROOT, "地图缓存", reset_index=True)

    def clear_chunk_library(self) -> None:
        if self._thread_is_running(self.cache_clear_thread):
            return
        size_bytes = directory_size_bytes(CHUNK_LIBRARY)
        if size_bytes <= 0:
            self.refresh_cache_info()
            return
        size_mb = size_bytes / (1024 * 1024)
        result = QMessageBox.question(
            self,
            "清空区块库",
            f"确定清空区块库吗？这会删除所有已保存的区块包。\n当前占用约 {size_mb:.2f} MB。",
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        self.start_cache_clear_worker(CHUNK_LIBRARY, "区块库", reset_index=False)

    def clear_biome_preview_cache(self) -> None:
        if self._thread_is_running(self.cache_clear_thread):
            return
        size_bytes = directory_size_bytes(BIOME_CACHE)
        if size_bytes <= 0:
            self.refresh_cache_info()
            return
        size_mb = size_bytes / (1024 * 1024)
        result = QMessageBox.question(
            self,
            "清除生物群系缓存",
            f"确定清除生物群系预览缓存和未应用草稿吗？\n当前占用约 {size_mb:.2f} MB。",
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        self.biome_result = None
        self.biome_view.reset()
        self.start_cache_clear_worker(BIOME_CACHE, "生物群系缓存", reset_index=False)

    def clear_item_icons_cache(self) -> None:
        if self._thread_is_running(self.cache_clear_thread):
            return
        size_bytes = directory_size_bytes(ITEM_ICONS_ROOT)
        if size_bytes <= 0:
            self.refresh_cache_info()
            return
        size_mb = size_bytes / (1024 * 1024)
        result = QMessageBox.question(
            self,
            "清除物品图标缓存",
            f"确定清除物品图标缓存吗？\n当前占用约 {size_mb:.2f} MB。",
        )
        if result != QMessageBox.StandardButton.Yes:
            return
        self.start_cache_clear_worker(ITEM_ICONS_ROOT, "物品图标缓存", reset_index=False)

    def start_cache_clear_worker(self, root: Path, display_name: str, reset_index: bool = False) -> None:
        self._cache_clear_reset_index = reset_index
        self._cache_clear_display_name = display_name
        self.cache_clear_dialog = QProgressDialog(f"正在清除{display_name}...", "", 0, 100, self)
        self.cache_clear_dialog.setWindowTitle(f"清除{display_name}")
        self.cache_clear_dialog.setCancelButton(None)
        self.cache_clear_dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
        self.cache_clear_dialog.setMinimumDuration(0)
        self.cache_clear_dialog.setAutoClose(False)
        self.cache_clear_dialog.setAutoReset(False)
        self.cache_clear_dialog.show()
        if hasattr(self, "clear_cache_button"):
            self._set_button_available(self.clear_cache_button, False, "正在清除缓存，请稍候。")
        if hasattr(self, "clear_chunk_library_button"):
            self._set_button_available(self.clear_chunk_library_button, False, "正在清除缓存，请稍候。")
        if hasattr(self, "clear_biome_cache_button"):
            self._set_button_available(self.clear_biome_cache_button, False, "正在清除缓存，请稍候。")
        self.cache_clear_thread = QThread(self)
        self.cache_clear_worker = CacheClearWorker(root, display_name)
        self.cache_clear_worker.moveToThread(self.cache_clear_thread)
        self.cache_clear_thread.started.connect(self.cache_clear_worker.run)
        self.cache_clear_worker.progress.connect(self.on_cache_clear_progress)
        self.cache_clear_worker.finished.connect(self.on_cache_clear_finished)
        self.cache_clear_worker.failed.connect(self.on_cache_clear_failed)
        self.cache_clear_worker.finished.connect(self.cache_clear_thread.quit)
        self.cache_clear_worker.failed.connect(self.cache_clear_thread.quit)
        self.cache_clear_thread.finished.connect(self.cache_clear_worker.deleteLater)
        self.cache_clear_thread.finished.connect(self.cache_clear_thread.deleteLater)
        self.cache_clear_thread.finished.connect(lambda: setattr(self, "cache_clear_thread", None))
        self.cache_clear_thread.finished.connect(lambda: setattr(self, "cache_clear_worker", None))
        self.cache_clear_thread.start()

    def on_cache_clear_progress(self, percent: int, message: str) -> None:
        if self.cache_clear_dialog is not None:
            self.cache_clear_dialog.setValue(percent)
            self.cache_clear_dialog.setLabelText(message)
        self.status.showMessage(message)

    def on_cache_clear_finished(self) -> None:
        if getattr(self, "_cache_clear_reset_index", False):
            reset_cache_index()
        if self.cache_clear_dialog is not None:
            self.cache_clear_dialog.close()
            self.cache_clear_dialog = None
        self.refresh_cache_info()
        if not getattr(self, "_cache_clear_reset_index", False):
            self.refresh_library()
        display_name = getattr(self, "_cache_clear_display_name", "缓存")
        self.status.showMessage(f"已清除{display_name}")

    def on_cache_clear_failed(self, message: str) -> None:
        if self.cache_clear_dialog is not None:
            self.cache_clear_dialog.close()
            self.cache_clear_dialog = None
        if hasattr(self, "clear_cache_button"):
            self._set_button_available(self.clear_cache_button, True)
        if hasattr(self, "clear_chunk_library_button"):
            self._set_button_available(self.clear_chunk_library_button, True)
        if hasattr(self, "clear_biome_cache_button"):
            self._set_button_available(self.clear_biome_cache_button, True)
        if hasattr(self, "clear_item_icons_cache_button"):
            self._set_button_available(self.clear_item_icons_cache_button, True)
        QMessageBox.critical(self, "清除失败", message)
