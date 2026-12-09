"""PR 评审回归: 重连可重复触发 / 断线清掉投放倒计时 / 长方形格子纵向距离不缩水。"""
from __future__ import annotations

import os
import sys

# 无显示服务器的 CI 上也能跑: 必须在建 QApplication 之前设置
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from src.agent.mapinfo import MapInfo
from src.agent.mapobj import MapObj
from src.agent.telemetry import Attitude, StateSample
from src.ui.main_window import MainWindow
from src.ui.map_view import MapView


class FakeWin:
    cfg = None
    _map_locked = False

    def persist_schemes(self):
        return True


class _Button:
    def __init__(self):
        self.busy = []

    def set_busy(self, value):
        self.busy.append(value)


class _Bar:
    def showMessage(self, *args, **kwargs):
        pass


class _Timer:
    def __init__(self):
        self.running = False

    def start(self):
        self.running = True

    def stop(self):
        self.running = False


class _OldPoller:
    def isRunning(self):
        return False

    def wait(self, ms=None):
        return True


def test_reconnect_twice() -> None:
    fake = types.SimpleNamespace()
    old = _OldPoller()
    fake._retiring_poller = old
    fake._reconnect_busy_until = 0.0
    fake._reconnect_deadline = 0.0
    fake._reconnect_timer = _Timer()
    fake._online = True
    fake.reconnect_button = _Button()
    fake.created = []
    fake._create_poller = lambda prev=None: fake.created.append(prev)
    fake._refresh_context = lambda: None
    fake.statusBar = lambda: _Bar()

    MainWindow._poll_reconnect(fake)
    assert fake.created == [old], fake.created                        # 旧线程被交接
    assert fake._retiring_poller is None, "重建后没清 _retiring_poller，第二次点刷新会被挡住"
    print("test_reconnect_twice OK")


def test_offline_clears_countdown() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    mv = MapView(FakeWin())
    mv.resize(620, 620)
    info = MapInfo(valid=True, grid_zero=(0.0, 0.0), grid_size=(100000.0, 100000.0),
                   grid_steps=(100000.0, 100000.0))
    img = QImage(512, 512, QImage.Format_RGB32)
    img.fill(QColor("#33475b"))
    mv.load_image(img, new_scene=True, map_info=info)
    mv.set_attitude(Attitude(valid=True, vario=0.0))
    mv.set_telemetry(StateSample(valid=True, altitude_m=500.0, tas_kmh=720.0))
    player = lambda x, y: MapObj(type="aircraft", icon="player", color="yellow", x=x, y=y)
    bomb = lambda x, y: MapObj(type="bombing_point", icon="bombing_point", color="#fa0C00", x=x, y=y)
    mv.set_map_objects([player(0.5, 0.42), bomb(0.5, 0.30)])
    mv.set_map_objects([player(0.5, 0.40), bomb(0.5, 0.30)])
    mv._set_bomb_target_at(mv.mapFromScene(QPointF(0.5 * 512, 0.30 * 512)))
    assert mv._bomb_items and mv._bomb_items[0].time_text(), "倒计时没出来，前置条件不成立"
    mv.set_online(False)
    assert mv._bomb_items[0].time_text() == "", "断线后还挂着投放倒计时"
    print("test_offline_clears_countdown OK")


def test_non_square_grid_y_scale() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    mv = MapView(FakeWin())
    mv.resize(620, 620)
    info = MapInfo(valid=True, grid_zero=(0.0, 0.0), grid_size=(4000.0, 4000.0),
                   grid_steps=(1000.0, 2000.0))
    # 直接喂标定结果: x 每格 125 px、y 每格 250 px。真实比例两轴都是 8 m/px。
    mv._radio_info = info
    mv._fixed_grid.step = (125.0, 250.0)
    scale = mv._metres_per_pixel()
    assert scale is not None
    mx, my = scale
    assert abs(mx - 8.0) < 1e-6, f"x 比例 {mx}"
    assert abs(my - 8.0) < 1e-6, f"y 比例 {my}（旧算法拿 x 的 1000 m 除 y 的 250 px，会算成 4 m/px）"
    print("test_non_square_grid_y_scale OK", (round(mx, 3), round(my, 3)))


def test_bearing_uses_grid_aspect() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    mv = MapView(FakeWin())
    mv.resize(620, 620)
    info = MapInfo(valid=True, grid_zero=(0.0, 0.0), grid_size=(4000.0, 4000.0),
                   grid_steps=(1000.0, 4000.0))
    mv._radio_info = info
    mv._fixed_grid.step = (125.0, 250.0)      # x 8 m/px, y 16 m/px
    mv._img_w = mv._img_h = 512
    player = types.SimpleNamespace(x=0.5, y=0.5)
    # 向东 100 px、向北 100 px: 真实位移 800 m / 1600 m → 方位 26.565°
    bearing = mv._bearing_deg(player, 0.5 + 100 / 512, 0.5 - 100 / 512)
    assert abs(bearing - 26.565) < 0.05, f"方位 {bearing}（旧算法按正方形算会得 45°）"
    print("test_bearing_uses_grid_aspect OK", round(bearing, 3))


if __name__ == "__main__":
    test_reconnect_twice()
    test_offline_clears_countdown()
    test_non_square_grid_y_scale()
    test_bearing_uses_grid_aspect()
    print("ALL OK")
