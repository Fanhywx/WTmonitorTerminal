"""War Thunder 战术小地图终端 - 入口。"""
import shutil
import sys
from pathlib import Path


def app_root() -> Path:
    """程序根目录: 源码运行时是 main.py 所在目录, 打包成 exe 后是 **exe 所在目录**。

    冻结后 `__file__` 指向 PyInstaller 的临时解包目录(_MEIPASS), 那里只读且每次重启都变 ——
    config.yaml 与 data/(底图/方案/偏好) 必须跟着 exe 放在一起才写得进去、才带得走。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_root() -> Path:
    """**只读资源**目录(图标等): 打包后在 _MEIPASS 里; 源码运行时就是项目根。"""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) if base else ROOT


def ensure_config() -> Path:
    """保证 exe 旁边有一份可编辑的 config.yaml: 首次运行从包内拷出来。"""
    cfg = ROOT / "config.yaml"
    bundled = resource_root() / "config.yaml"
    if not bundled.is_file():
        bundled = resource_root() / "config.example.yaml"
    if not cfg.is_file():
        if bundled.is_file() and bundled != cfg:
            try:
                shutil.copyfile(bundled, cfg)
            except OSError:
                pass                      # 拷不出来就用包内那份(只读), 不阻断启动
    return cfg if cfg.is_file() else bundled


ROOT = app_root()
sys.path.insert(0, str(ROOT))

from src import diagnostics


def main() -> int:
    resources = resource_root()
    frozen = getattr(sys, "frozen", False)
    diagnostic_version = diagnostics.app_version(resources) if frozen else "source"
    phase = "imports"
    diagnostics.record(ROOT, "startup", "START_IMPORTS", phase=phase, version=diagnostic_version)
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QIcon
        from PySide6.QtWidgets import QApplication
        from src.agent.bundled_maps import install_sun_city, install_task_crops
        from src.config import load_config
        from src.ui.main_window import MainWindow
        from src.ui.theme import app_qss
        from src.updater import mark_started, read_version

        phase = "config"
        diagnostics.record(ROOT, "startup", "START_CONFIG", phase=phase, version=diagnostic_version)
        cfg = load_config(ensure_config())

        phase = "qt"
        diagnostics.record(ROOT, "startup", "START_QT", phase=phase, version=diagnostic_version)
        app = QApplication(sys.argv)
        app.setApplicationName("WTMonitorTerminal")
        icon = resources / "assets" / "app.ico"
        if not icon.is_file():
            icon = ROOT / "assets" / "app.ico"
        if icon.is_file():
            app.setWindowIcon(QIcon(str(icon)))
        app.setStyleSheet(app_qss())

        phase = "resources"
        diagnostics.record(ROOT, "startup", "START_RESOURCES", phase=phase, version=diagnostic_version)
        install_sun_city(ROOT / cfg.data_dir, resources)
        install_task_crops(ROOT / cfg.data_dir, resources)
        version = read_version(resources) if frozen else None

        phase = "window"
        diagnostics.record(ROOT, "startup", "START_WINDOW", phase=phase, version=diagnostic_version)
        win = MainWindow(cfg, root=ROOT, update_resources=resources, update_version=version,
                         diagnostic_version=diagnostic_version)
        app.aboutToQuit.connect(win.phone_mirror.stop)
        win.show()

        def notify_started():
            diagnostics.record(ROOT, "startup", "START_READY", version=diagnostic_version)
            notes = mark_started()
            if notes is not None:
                diagnostics.record(ROOT, "update-install", "UPDATE_NEW_VERSION_READY", version=diagnostic_version)
                if win.update_button is not None:
                    win.update_button.report_installed(notes)

        phase = "event-loop"
        QTimer.singleShot(0, notify_started)
        exit_code = app.exec()
        if exit_code:
            for topic in ("startup", "startup-failure"):
                diagnostics.record(ROOT, topic, "START_EXIT_NONZERO", phase=phase, version=diagnostic_version,
                                   exit_code=exit_code)
        return exit_code
    except Exception as error:
        for topic in ("startup", "startup-failure"):
            diagnostics.record(ROOT, topic, "START_FAILED", phase=phase, version=diagnostic_version, error=error)
        raise


if __name__ == "__main__":
    raise SystemExit(main())
