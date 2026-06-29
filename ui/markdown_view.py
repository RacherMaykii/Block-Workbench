from __future__ import annotations

import html
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QTextBrowser, QVBoxLayout, QWidget

try:
    import markdown as markdown_lib
except ImportError:  # pragma: no cover - only used when dependencies are incomplete.
    markdown_lib = None

try:
    from PySide6.QtWebEngineCore import QWebEnginePage
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # pragma: no cover - fallback for minimal Qt installs.
    QWebEnginePage = None
    QWebEngineView = None


if QWebEnginePage is not None:
    class _ExternalLinkPage(QWebEnginePage):
        def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
            if navigation_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                if url.scheme() in {"http", "https", "mailto"}:
                    QDesktopServices.openUrl(url)
                    return False
            return super().acceptNavigationRequest(url, navigation_type, is_main_frame)
else:
    _ExternalLinkPage = None


class MarkdownView(QWidget):
    """Reusable Markdown display widget backed by Python-Markdown and Qt WebEngine."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("markdownView")
        self._markdown_source = ""
        self._base_path: Path | None = None
        self._web_view = None
        self._text_fallback = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        if QWebEngineView is not None and _ExternalLinkPage is not None:
            self._web_view = QWebEngineView(self)
            self._web_view.setObjectName("markdownWebView")
            self._web_view.setPage(_ExternalLinkPage(self._web_view))
            layout.addWidget(self._web_view)
        else:
            self._text_fallback = QTextBrowser(self)
            self._text_fallback.setObjectName("markdownTextFallback")
            self._text_fallback.setOpenExternalLinks(True)
            layout.addWidget(self._text_fallback)

    def set_markdown_text(self, markdown: str, base_path: Path | None = None) -> None:
        self._markdown_source = markdown
        self._base_path = base_path
        html_content = self._to_html(markdown)
        base_url = self._base_url(base_path)
        if self._web_view is not None:
            self._web_view.setHtml(html_content, base_url)
        elif self._text_fallback is not None:
            if base_path is not None:
                self._text_fallback.setSearchPaths([str(base_path)])
            self._text_fallback.setHtml(html_content)

    def load_markdown_file(self, path: Path, missing_message: str) -> None:
        if not path.exists():
            self._show_plain_text(missing_message)
            return
        try:
            markdown = path.read_text(encoding="utf-8")
        except OSError as exc:
            self._show_plain_text(f"{missing_message}\n\n{exc}")
            return
        self.set_markdown_text(markdown, path.parent)

    def _show_plain_text(self, text: str) -> None:
        escaped = html.escape(text).replace("\n", "<br>")
        html_content = self._wrap_html(f"<p>{escaped}</p>")
        if self._web_view is not None:
            self._web_view.setHtml(html_content)
        elif self._text_fallback is not None:
            self._text_fallback.setHtml(html_content)

    def _to_html(self, markdown: str) -> str:
        if markdown_lib is None:
            body = "<pre>" + html.escape(markdown) + "</pre>"
        else:
            body = markdown_lib.markdown(
                markdown,
                extensions=["extra", "sane_lists", "nl2br", "tables", "md_in_html"],
                output_format="html5",
            )
        return self._wrap_html(body)

    def _wrap_html(self, body: str) -> str:
        css = """
        html, body {
            margin: 0;
            padding: 0;
            background: #fbfdfc;
            color: #17202a;
            font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
            font-size: 14px;
            line-height: 1.55;
        }
        .markdown-body {
            box-sizing: border-box;
            width: 100%;
            padding: 14px 18px 22px 18px;
        }
        h1 { font-size: 24px; margin: 8px 0 12px 0; }
        h2 { font-size: 19px; margin: 18px 0 8px 0; }
        h3 { font-size: 16px; margin: 14px 0 6px 0; }
        p { margin: 6px 0; }
        ul, ol { margin-top: 4px; margin-bottom: 10px; padding-left: 24px; }
        li { margin: 4px 0; }
        blockquote {
            margin: 10px 0;
            color: #7f1d1d;
            background: #fff1f2;
            border: 1px solid #fecdd3;
            border-radius: 6px;
            padding: 8px 10px;
        }
        code {
            background: #eef2f3;
            border-radius: 4px;
            padding: 1px 4px;
            font-family: Consolas, "Cascadia Mono", monospace;
        }
        pre {
            background: #eef2f3;
            border-radius: 6px;
            padding: 10px;
            overflow-x: auto;
        }
        img {
            box-sizing: border-box;
            display: block;
            max-width: 100%;
            height: auto;
            margin: 10px auto 12px auto;
            border: 1px solid #dce5e8;
            border-radius: 4px;
        }
        a { color: #0f766e; text-decoration: none; }
        a:hover { text-decoration: underline; }
        table {
            border-collapse: collapse;
            width: 100%;
            margin: 8px 0 12px 0;
        }
        th, td {
            border: 1px solid #dce5e8;
            padding: 6px 8px;
        }
        th { background: #eef6f4; }
        """
        return (
            "<!doctype html><html><head><meta charset=\"utf-8\">"
            f"<style>{css}</style></head><body><main class=\"markdown-body\">{body}</main></body></html>"
        )

    @staticmethod
    def _base_url(base_path: Path | None) -> QUrl:
        if base_path is None:
            return QUrl()
        path = base_path.resolve()
        return QUrl.fromLocalFile(str(path) + "/")
