from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QPainter, QKeySequence
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
    QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)


class Switch(QCheckBox):
    def __init__(self, label, checked):
        super().__init__()
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setChecked(checked)
        self.setFixedSize(44, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(44, 26)

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#26353c") if self.hasFocus() else Qt.PenStyle.NoPen)
        painter.setOpacity(1 if self.isEnabled() else .45)
        painter.setBrush(QColor("#0f766e" if self.isChecked() else "#91a2ac"))
        painter.drawRoundedRect(1, 1, 42, 24, 12, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("white"))
        painter.drawEllipse(22 if self.isChecked() else 4, 4, 18, 18)
        painter.end()


def editor(field, value):
    kind = field["type"]
    if kind == "boolean":
        widget = Switch(field["label"], value)
        return widget, widget.isChecked, widget.setChecked
    if kind in ("integer", "float", "slider"):
        if kind == "slider":
            widget = QSlider(Qt.Orientation.Horizontal)
        else:
            widget = QSpinBox() if kind == "integer" else QDoubleSpinBox()
            widget.setSuffix(str(field.get("suffix", "")))
            if kind == "float":
                widget.setDecimals(6)
        widget.setRange(field["min"], field["max"])
        widget.setValue(value)
        return widget, widget.value, widget.setValue
    if kind == "enum":
        widget = QComboBox()
        widget.addItems(field["options"])
        widget.setCurrentText(value)
        return widget, widget.currentText, widget.setCurrentText
    if kind == "multiline":
        widget = QPlainTextEdit(value)
        widget.setMaximumHeight(125)
        return widget, widget.toPlainText, widget.setPlainText
    if kind == "shortcut":
        widget = QKeySequenceEdit(QKeySequence(value))
        return widget, lambda: widget.keySequence().toString(), lambda v: widget.setKeySequence(QKeySequence(v))
    line = QLineEdit(value)
    if kind == "string":
        return line, line.text, line.setText
    row = QWidget()
    layout = QHBoxLayout(row)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(line)
    button = QPushButton("选择")
    layout.addWidget(button)

    def choose():
        if kind == "directory":
            result = QFileDialog.getExistingDirectory(row, field["label"], line.text())
        elif kind == "file":
            result = QFileDialog.getOpenFileName(row, field["label"], line.text())[0]
        else:
            color = QColorDialog.getColor(QColor(line.text()), row)
            result = color.name() if color.isValid() else ""
        if result:
            line.setText(result)

    button.clicked.connect(choose)
    return row, line.text, line.setText


class SettingsForm(QWidget):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.controls = {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        layout.addLayout(form)
        group = None
        for key, field in settings.fields.items():
            if field["group"] and group != field["group"]:
                group = field["group"]
                title = QLabel(group)
                title.setTextFormat(Qt.TextFormat.PlainText)
                title.setObjectName("panelTitle")
                form.addRow(title)
            widget, get, set_value = editor(field, settings.get(key))
            self.controls[key] = get, set_value
            caption = QLabel(field["label"] + ("（重开插件生效）" if field.get("restart") else ""))
            caption.setTextFormat(Qt.TextFormat.PlainText)
            caption.setWordWrap(True)
            form.addRow(caption, widget)
        if self.controls:
            buttons = QHBoxLayout()
            for label, fn in (("恢复默认", self.defaults), ("取消", self.reload), ("应用", self.apply)):
                button = QPushButton(label)
                button.setObjectName("primaryButton" if label == "应用" else "panelButton")
                button.clicked.connect(fn)
                buttons.addWidget(button)
            buttons.insertStretch(1)
            layout.addLayout(buttons)
        else:
            layout.addWidget(QLabel("此插件未声明独立设置。"))
        layout.addStretch()

    def dirty(self):
        return any(get() != self.settings.get(k) for k, (get, _) in self.controls.items())

    def defaults(self):
        for key, (_, setter) in self.controls.items():
            setter(self.settings.fields[key]["default"])

    def reload(self):
        for key, (_, setter) in self.controls.items():
            setter(self.settings.get(key))

    def apply(self):
        previous = dict(self.settings.values)
        try:
            for key, (get, _) in self.controls.items():
                self.settings.set(key, get())
            self.settings.save()
        except Exception as exc:
            self.settings.values = previous
            QMessageBox.warning(self, "应用设置失败", str(exc))
            return False
        return True
