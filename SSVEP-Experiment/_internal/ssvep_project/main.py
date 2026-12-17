import sys

from PySide6.QtUiTools import QUiLoader
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtCore import QPoint
from pathlib import Path
from PySide6.QtUiTools import QUiLoader
from page.ssvep import SSVEPPage
from page.train import TrainPage
from page.analysis import AnalysisPage

class MainWindow:

    def __init__(self):

        # 直接加载 Designer 设计的 UI
        ui_path = Path(__file__).resolve().parent / "ui" / "Launcher.ui"

        self.ui = QUiLoader().load(str(ui_path))

        self.ssvep_page = SSVEPPage()
        self.train_page = TrainPage()
        self.analysis_page = AnalysisPage()
        self.loader_page = None
        self.model_page = None
        self.sender_page = None
        self._last_model_frequency = None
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
        self.ui.trainButton.clicked.connect(self.start_train)
        self.ui.dataloadButton.clicked.connect(self.start_loader)
        self.ui.modelButton.clicked.connect(self.start_model)
        self.ui.senderButton.clicked.connect(self.start_sender)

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
        self.ssvep_page.show()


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
        self.analysis_page.show()


    def start_train(self):
        QMessageBox.information(
            self.ui, "提示", "进入模型训练"
        )
        self.train_page.show()

    def _get_loader(self):
        if self.loader_page is None:
            try:
                from page.loader import LoaderPage
            except ImportError as error:
                QMessageBox.warning(self.ui, "无法打开数据加载器", str(error))
                return
            self.loader_page = LoaderPage()
        return self.loader_page

    def start_loader(self):
        loader = self._get_loader()
        if loader is not None:
            loader.showNormal()
            loader.raise_()
            loader.activateWindow()

    def start_model(self):
        loader = self._get_loader()
        if loader is None:
            return
        if self.model_page is None:
            from page.model import ModelPage

            self.model_page = ModelPage(loader, self.start_loader)
            self.model_page.recognition_changed.connect(self.ssvep_page.set_recognized_frequency)
            self.model_page.recognition_changed.connect(self._forward_recognition_to_sender)
        self.model_page.showNormal()
        self.model_page.raise_()
        self.model_page.activateWindow()

    def _forward_recognition_to_sender(self, frequency):
        self._last_model_frequency = frequency
        if self.sender_page is not None:
            self.sender_page.receive_recognition(frequency)

    def start_sender(self):
        if self.sender_page is None:
            try:
                from page.sender import SenderPage

                self.sender_page = SenderPage()
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                QMessageBox.warning(self.ui, "无法打开发送配置", str(error))
                return
            if self._last_model_frequency is not None:
                self.sender_page.receive_recognition(self._last_model_frequency)
            QApplication.instance().aboutToQuit.connect(self.sender_page.close)
        self.sender_page.showNormal()
        self.sender_page.raise_()
        self.sender_page.activateWindow()

if __name__ == '__main__':
    app = QApplication(sys.argv)
    window = MainWindow()
    window.ui.show()
    sys.exit(app.exec())
