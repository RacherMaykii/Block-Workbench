"""Bounded visual comparison of affected top-view tiles or map art."""
from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QImage, QPainter, QPen


def compare(tx):
    if not tx.rows:
        return None
    canvas = QImage(760, 248, QImage.Format.Format_RGB32)
    canvas.fill(QColor("#eff3f5"))
    painter = QPainter(canvas)
    try:
        for side,tiles in enumerate((tx.old_images,tx.images)):
            left = side*384
            if tx.art:
                mid,old,new = tx.art[-1]
                image = new if side else old
                if image is not None:
                    painter.drawImage(QRect(left+68,4,240,240),image)
                continue
            if not tiles:
                continue
            xx,zz = zip(*tiles)
            w,h = max(xx)-min(xx)+1,max(zz)-min(zz)+1
            unit = min(368/w,240/h)
            x0,z0 = left+(376-w*unit)/2,(248-h*unit)/2
            for (cx,cz),image in tiles.items():
                x,z = x0+(cx-min(xx))*unit,z0+(cz-min(zz))*unit
                if image is not None:
                    painter.drawImage(QRect(round(x),round(z),round(x+unit)-round(x),round(z+unit)-round(z)),image)
            if side:
                painter.setPen(QPen(QColor("#00d6ce"),1))
                painter.setBrush(QColor(0,174,155,55))
                seen = set()
                for row in tx.rows:
                    if "pos" in row:
                        x,_,z = row["pos"]
                        a,b = 1,1
                    elif "chunk" in row:
                        x,z = row.get("origin",[v*16 for v in row["chunk"]])
                        a,b = row.get("size",[16,16])
                    else:
                        continue
                    if (x,z,a,b) in seen:
                        continue
                    seen.add((x,z,a,b))
                    painter.drawRect(int(x0+(x/16-min(xx))*unit),int(z0+(z/16-min(zz))*unit),
                                     max(1,int(a*unit/16)),max(1,int(b*unit/16)))
    finally:
        painter.end()
    return canvas
