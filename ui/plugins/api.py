"""Small UI helpers scoped to the lifetime of one plugin page."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from .center import button


class PluginUI:
    def __init__(self, parent, status):
        self.parent = parent
        self.status = status

    def create_button(self, text, callback, *, primary=False):
        return button(text, callback, primary)

    def show_message(self, title, message):
        QMessageBox.information(self.parent, title, message)

    def show_confirmation(self, title, message):
        choice = QMessageBox.StandardButton
        return QMessageBox.question(self.parent, title, message, choice.Yes | choice.No, choice.No) == choice.Yes

    def show_notification(self, message, timeout=5000):
        self.status.showMessage(message, timeout)

    def open_directory_dialog(self, title, directory=""):
        return QFileDialog.getExistingDirectory(self.parent, title, str(directory))

    def show_progress(self, title, maximum=0):
        dialog = QProgressDialog(title, None, 0, maximum, self.parent)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(0)
        dialog.show()
        return dialog
