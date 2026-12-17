
import sys

from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtCore import QPoint
from pathlib import Path
from PySide6.QtUiTools import QUiLoader


class MainWindow:

    def __init__(self):

        # 直接加载 Designer 设计的 UI
        ui_path = Path(__file__).resolve().parent / "ui" / "Launcher.ui"

        self.ui = QUiLoader().load(str(ui_path))

        # 当前选中的功能
        self.current_mode = "SSVEP"

        # 功能标识、显示名称和对应函数
        self.modes = {
            "SSVEP": ("SSVEP 实验", self.start_ssvep),
            "MI": ("MI 实验", self.start_mi),
            "P300": ("P300 实验", self.start_p300),
            "Analysis": ("数据分析", self.start_analysis)
        }

        # 初始化菜单
        self.init_menu()

        # 初始化主按钮文字
        self.update_button()

        # 连接信号与槽
        self.ui.menuButton.clicked.connect(self.show_menu)
        self.ui.actionButton.clicked.connect(self.execute_action)

    def init_menu(self):
        """初始化菜单"""

        # 创建菜单
        self.menu = QMenu(self.ui)

        # 创建互斥动作组
        self.action_group = QActionGroup(self.ui)
        self.action_group.setExclusive(True)

        # 遍历字典，创建菜单项
        for key, (title, func) in self.modes.items():

            action = QAction(title, self.menu)

            # 保存菜单项对应的功能标识
            action.setData(key)

            # 允许菜单项保持选中
            action.setCheckable(True)

            # 添加到互斥动作组
            self.action_group.addAction(action)

            # 设置默认选中项
            action.setChecked(key == self.current_mode)

            # 将菜单项添加到菜单
            self.menu.addAction(action)

        # 连接菜单项点击信号
        self.menu.triggered.connect(self.select_mode)

        # 设置菜单 QSS
        self.menu.setStyleSheet("""
            QMenu {
                background-color: #FFFFFF;
                color: #344054;
                border: 1px solid #D5DAE5;
                border-radius: 6px;
                padding: 5px;
                font-family: "Microsoft YaHei";
                font-size: 14px;
            }

            QMenu::item {
                background-color: transparent;
                padding: 10px 24px 10px 30px;
                border-radius: 4px;
            }

            QMenu::item:selected {
                background-color: #E5E9FA;
                color: #454FA5;
            }

            QMenu::item:checked {
                color: #454FA5;
            }

            QMenu::indicator {
                width: 16px;
                height: 16px;
            }

            QMenu::separator {
                height: 1px;
                background-color: #D5DAE5;
                margin: 4px 8px;
            }
        """)

    def show_menu(self):
        """向上弹出菜单"""

        frame = self.ui.actionFrame

        # 菜单宽度至少与外部 QFrame 相同
        self.menu.setMinimumWidth(frame.width())

        # 确保菜单样式已经应用
        self.menu.ensurePolished()

        # 获取菜单高度
        menu_height = self.menu.sizeHint().height()

        # 获取 QFrame 左上角的全局坐标
        position = frame.mapToGlobal(QPoint(0, 0))

        # 将菜单移动到 QFrame 上方
        position.setY(position.y() - menu_height - 4)

        # 显示菜单
        self.menu.popup(position)

    def select_mode(self, action):
        """选择菜单中的功能"""

        # 保存当前选择
        self.current_mode = action.data()

        # 更新按钮显示
        self.update_button()

    def update_button(self):
        """更新主按钮文字"""

        title = self.modes[self.current_mode][0]

        self.ui.actionButton.setText(
            f"启动功能\n{title}"
        )

    def execute_action(self):
        """执行当前选择对应的功能"""

        # 获取对应的函数
        func = self.modes[self.current_mode][1]

        # 执行函数
        func()

    def start_ssvep(self):
        QMessageBox.information(
            self.ui, "提示", "启动 SSVEP 实验"
        )

    def start_mi(self):
        QMessageBox.information(
            self.ui, "提示", "启动 MI 实验"
        )

    def start_p300(self):
        QMessageBox.information(
            self.ui, "提示", "启动 P300 实验"
        )

    def start_analysis(self):
        QMessageBox.information(
            self.ui, "提示", "进入数据分析"
        )


if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = MainWindow()
    window.ui.show()
    sys.exit(app.exec())
