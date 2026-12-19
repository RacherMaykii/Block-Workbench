from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QPushButton, QStackedWidget, QWidget

from ui.data_browser_panel import DataBrowserPanel
from ui.portal_panel import PortalPanel
from ui.record_tool_panel import RecordToolPanel
from ui.scoreboard_panel import ScoreboardPanel
from ui.ticking_area_panel import TickingAreaPanel
from ui.world_health_panel import WorldHealthPanel


class WorldToolsPanel:
    def __init__(self, host: Any) -> None:
        self.host = host
        self.health_panel = WorldHealthPanel(host)
        self.data_browser_panel = DataBrowserPanel(host)
        self.record_panel = RecordToolPanel(host)
        self.ticking_area_panel = TickingAreaPanel(host)
        self.scoreboard_panel = ScoreboardPanel(host)
        self.portal_panel = PortalPanel(host)

    def build_page(self) -> QWidget:
        page = self.host._panel_page("世界工具")
        layout = page.layout()
        self.host.world_tool_buttons = []
        names = ("存档体检", "数据浏览器", "常加载区域", "计分板", "村庄数据", "传送门工具")
        for index, name in enumerate(names):
            button = QPushButton(name)
            button.setObjectName("subModuleButton")
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, page_index=index: self.host.switch_world_tool_page(page_index))
            layout.addWidget(button)
            self.host.world_tool_buttons.append(button)
        self.host.world_tool_buttons[0].setChecked(True)
        layout.addSpacing(12)
        self.host.world_write_hint = self.host._section_note("")
        layout.addWidget(self.host.world_write_hint)
        layout.addStretch(1)
        return page

    def build_center_page(self) -> QWidget:
        self.host.world_tool_stack = QStackedWidget()
        self.host.world_tool_stack.addWidget(self.build_health_tool_page())
        self.host.world_tool_stack.addWidget(self.build_data_browser_tool_page())
        self.host.world_tool_stack.addWidget(self.build_ticking_area_tool_page())
        self.host.world_tool_stack.addWidget(self.build_scoreboard_tool_page())
        self.host.world_tool_stack.addWidget(self.build_record_tool_page("村庄数据", "village"))
        self.host.world_tool_stack.addWidget(self.build_portal_tool_page())
        return self.host.world_tool_stack

    def build_health_tool_page(self) -> QWidget:
        return self.health_panel.build()

    def build_data_browser_tool_page(self) -> QWidget:
        return self.data_browser_panel.build()

    def build_record_tool_page(self, title: str, category: str, exportable: bool = False, destructive: bool = True) -> QWidget:
        return self.record_panel.build_record_tool_page(title, category, exportable, destructive)

    def build_ticking_area_tool_page(self) -> QWidget:
        return self.ticking_area_panel.build()

    def build_scoreboard_tool_page(self) -> QWidget:
        return self.scoreboard_panel.build()

    def build_portal_tool_page(self) -> QWidget:
        return self.portal_panel.build()

    def record_table(self):
        return self.record_panel.record_table()
