"""火控指定点：固定屏幕尺寸的空心四角框。"""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import QGraphicsItem, QGraphicsItemGroup, QGraphicsPathItem


def is_fire_control(obj) -> bool:
    """8111 实测 SPI 的 type/icon 均为 point_of_interest。"""
    return not obj.is_segment and not obj.is_player and any(
        (value or "").strip().lower() == "point_of_interest"
        for value in (obj.type, obj.icon)
    )


class FireControlMarker(QGraphicsItemGroup):
    def __init__(self, red: bool = True, *, terminal: bool = False):
        super().__init__()
        self.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        self.setData(0, "terminal_fire_control" if terminal else "fire_control")
        self.setAcceptedMouseButtons(Qt.NoButton)
        self._label_origin = QPointF(29, 24) if terminal else QPointF(23, 4)
        path = QPainterPath()
        for x, y in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
            path.moveTo(x * 10, y * 18)
            path.lineTo(x * 18, y * 18)
            path.lineTo(x * 18, y * 10)
        if terminal:
            path = QTransform().rotate(45).map(path)
        for width in (3.0, 1.4):
            item = QGraphicsPathItem(path)
            pen = QPen(QColor("#101010"), width)
            pen.setCapStyle(Qt.FlatCap)
            pen.setJoinStyle(Qt.MiterJoin)
            item.setPen(pen)
            item.setBrush(Qt.NoBrush)
            item.setAcceptedMouseButtons(Qt.NoButton)
            self.addToGroup(item)
        self._ink = item
        self.set_red(red)
        self._readout = QGraphicsPathItem(self)
        self._readout.setAcceptedMouseButtons(Qt.NoButton)
        self._readout.setPen(Qt.NoPen)
        self._readout.setBrush(QColor("#f2f5fa"))
        self._readout_outline = QGraphicsPathItem(self._readout)
        self._readout_outline.setAcceptedMouseButtons(Qt.NoButton)
        self._readout_outline.setFlag(QGraphicsItem.ItemStacksBehindParent)
        outline = QPen(QColor("#101010"), 2.5)
        outline.setJoinStyle(Qt.RoundJoin)
        self._readout_outline.setPen(outline)
        self._readout.hide()

    def set_readout(self, text: str, font: QFont) -> None:
        path = QPainterPath()
        path.addText(self._label_origin, font, text)
        self._readout_outline.setPath(path)
        self._readout.setPath(path)
        self._readout.show()

    def hide_readout(self) -> None:
        self._readout.hide()

    def set_red(self, red: bool) -> None:
        pen = self._ink.pen()
        pen.setColor(QColor("#d93832" if red else "#101010"))
        self._ink.setPen(pen)
