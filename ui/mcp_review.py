"""Format and display changes for the local MCP review dialog."""
from collections import Counter

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

from core.mcp_contract import CHUNKS, DISK_ACTIONS
from core.mcp_draft import DraftTask, DraftCommit


def describe(tx):
    if isinstance(tx,(DraftTask,DraftCommit)) or getattr(tx,"draft_actions",None):
        labels = {"paint_biome":"生物群系","paste_chunks":"粘贴区块","delete_chunks":"删除区块"}
        kinds = Counter(labels.get(r.get("kind"),"方块" if "pos" in r else "其他记录") for r in tx.rows)
        summary = "，".join(f"{k} × {n}" for k,n in kinds.items())
        return f"累计 {len(tx.rows)} 项操作，涉及 {len(tx.chunks)} 个地形区块。{summary}"
    if tx.rows and "field" in tx.rows[0]:
        return "；".join(detail(row) for row in tx.rows)
    counts = Counter((r["before"],r["after"]) for r in tx.rows if "pos" in r)
    labels = {"paint_biome":"生物群系","paste_chunks":"粘贴区块","delete_chunks":"删除区块"}
    special = [f"地图画 {r['map_id']}" if "map_id" in r else f"{labels[r['kind']]} {r['chunk']}"
               for r in tx.rows if "pos" not in r]
    sample = []
    for (a,b),n in counts.most_common(3):
        if a != b:
            sample.append(f"{a} → {b} × {n}")
            continue
        row = next(r for r in tx.rows if r["before"] == r["after"] == a and "pos" in r)
        before,after = row["before_state"]["states"],row["after_state"]["states"]
        keys = sorted(k for k in before.keys() | after.keys() if before.get(k)!=after.get(k))
        change = "版本变化"
        if keys:
            key = keys[0]
            change = f"{key}: {before.get(key,'无')} → {after.get(key,'无')}"[:100]
        sample.append(f"{a} 属性变化 × {n}（首项 {change}）")
    return f"{len(tx.rows)} 项变更，涉及 {len(tx.chunks)} 个区块。" + "；".join((special+sample)[:4])


def detail(row):
    if "field" in row:
        return f"{row['field']}：{row['before']} → {row['after']}"
    if "map_id" in row:
        return f"地图画 {row['map_id']}：{row['before']} → {row['after']}"
    if "pos" in row:
        return f"{row['pos']}    {row['before_state']} → {row['after_state']}"
    label = {"paint_biome":"生物群系（全部高度）","delete_chunks":"删除区块","paste_chunks":"粘贴区块"}[row["kind"]]
    return f"{label} {row.get('origin',row['chunk'])} {row.get('size','')}    {row['before']} → {row['after']}"


def review_dialog(host, name, tx, picture):
    dialog = QDialog(host)
    disk = tx.operation in DISK_ACTIONS
    dialog.setWindowTitle("MCP · 审核本地区块库操作" if disk else "MCP · 审核临时存档修改")
    dialog.resize(810, 620 if picture is not None else 340)
    layout = QVBoxLayout(dialog)
    target = "本地区块库" if disk else "主世界安全副本"
    if isinstance(tx,DraftCommit):
        target += f" · 确认合并 {tx.draft.cursor} 步，写入 {len(tx.draft.changes)} 条记录"
    label = QLabel(f"{name}  |  {target}\n{tx.summary}")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    layout.addWidget(label)
    caption = "地图画" if tx.art else "俯视图，青色标出影响范围"
    if picture is not None:
        layout.addWidget(QLabel(f"左：修改前      右：修改后（{caption}）"))
        view = QLabel()
        view.setPixmap(QPixmap.fromImage(picture))
        layout.addWidget(view)
    changes = QPlainTextEdit()
    changes.setReadOnly(True)
    # Never bury entity, inventory or chunk deletions behind a large block fill.
    rows = tx.rows
    if len(rows)>1000 and getattr(tx,"draft_actions",None):
        priority = [r for r in rows if "field" in r or r.get("kind") in CHUNKS]
        rows = priority + [r for r in rows if "field" not in r and r.get("kind") not in CHUNKS][:1000-len(priority)]
    changes.setPlainText("\n".join(detail(r) for r in rows[:1000]))
    if len(tx.rows)>1000:
        changes.appendPlainText("仅显示 1000 项，优先展示记录与区块操作。完整明细可分页查询。")
    layout.addWidget(changes)
    warning = "本地库跨存档保留，不随世界撤销。归档后可恢复。" if disk else "只修改临时副本。"
    layout.addWidget(QLabel(warning + "5 分钟未确认将取消。"))
    buttons = QDialogButtonBox()
    apply = buttons.addButton("确认区块库操作" if disk else "应用到临时副本", QDialogButtonBox.ButtonRole.AcceptRole)
    apply.setAutoDefault(False)
    buttons.addButton("拒绝", QDialogButtonBox.ButtonRole.RejectRole).setDefault(True)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return dialog
