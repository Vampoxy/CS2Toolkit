from PySide6.QtWidgets import QWidget, QHBoxLayout, QVBoxLayout, QStackedWidget
from PySide6.QtCore import Qt
from qfluentwidgets import (BodyLabel, CheckBox, MessageBoxBase, PushButton,
                           SegmentedWidget, SubtitleLabel, TitleLabel)

from ...logic.launch_manager import LaunchManager
from ...logic.personalization_restore import LABELS, restore_personalization
from .video_page import VideoPage
from .sound_page import SoundPage
from .font_page import FontPage
from .start_button_page import StartButtonPage


class RestoreDialog(MessageBoxBase):
    def __init__(self, parent, font_only=False):
        super().__init__(parent)
        self.widget.setFixedWidth(414)
        self.font_only = font_only
        self.checks = {}
        header = QHBoxLayout()
        header.addWidget(SubtitleLabel('恢复默认字体' if font_only else '恢复默认个性化', self))
        header.addStretch()
        self.viewLayout.addLayout(header)
        if not font_only:
            self.select_all = PushButton('全选', self)
            header.addWidget(self.select_all)
            self.select_all.clicked.connect(self._toggle_all)
            for kind, label in LABELS.items():
                check = CheckBox(label, self)
                self.checks[kind] = check
                self.viewLayout.addWidget(check)
                check.toggled.connect(self._refresh)
        note = BodyLabel(
            ('恢复替换前的字体和默认缩放，停止自动应用当前字体。' if font_only else
             '只还原所选项目的原文件备份，保留预设和其他设置。')
            + '\n\n旧版无备份时，仅移出能确认的工具箱字体文件和配置。缺失的原文件需通过 Steam 验证游戏完整性补回。', self)
        note.setWordWrap(True)
        self.viewLayout.addWidget(note)
        self.yesButton.setText('恢复默认字体' if font_only else '还原所选')
        self.cancelButton.setText('取消')
        self._refresh()

    def selected(self):
        return ['font'] if self.font_only else [k for k, box in self.checks.items() if box.isChecked()]

    def _toggle_all(self):
        select = len(self.selected()) != len(self.checks)
        for box in self.checks.values():
            box.setChecked(select)

    def _refresh(self):
        self.yesButton.setEnabled(bool(self.selected()))
        if not self.font_only:
            self.select_all.setText('取消全选' if len(self.selected()) == len(self.checks) else '全选')


class CustomizePage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.parent_window = parent
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 10, 20, 20)
        layout.setSpacing(15)

        header = QHBoxLayout()
        header.addWidget(TitleLabel("个性化"))
        header.addStretch()
        self.restore_btn = PushButton("恢复默认", self)
        header.addWidget(self.restore_btn)
        layout.addLayout(header)
        self.restore_btn.clicked.connect(lambda: self._restore(False))

        self.pivot = SegmentedWidget(self)
        self.stacked_widget = QStackedWidget(self)

        self.video_page = VideoPage(self.parent_window)
        self.sound_page = SoundPage(self.parent_window)
        self.font_page = FontPage(self.parent_window)
        self.font_page.restore_font_btn.clicked.connect(lambda: self._restore(True))
        self.start_button_page = StartButtonPage(self.parent_window)

        # Remove titles from child pages to avoid duplicate titles
        # Since we use TitleLabel, we can just hide the first widget if it is a TitleLabel
        for page in [self.video_page, self.sound_page, self.font_page]:
            child_layout = page.layout()
            if child_layout and child_layout.count() > 0:
                first_item = child_layout.itemAt(0).widget()
                if isinstance(first_item, TitleLabel):
                    first_item.hide()

        self.addSubInterface(self.video_page, 'videoInterface', '开屏动画')
        self.addSubInterface(self.start_button_page, 'startButtonInterface', '开始按钮')
        self.addSubInterface(self.sound_page, 'soundInterface', '启动音效')
        self.addSubInterface(self.font_page, 'fontInterface', '全局字体')

        layout.addWidget(self.pivot)
        layout.addWidget(self.stacked_widget)

        self.pivot.setCurrentItem('videoInterface')
        self.stacked_widget.setCurrentIndex(0)

        # Connect pivot changes to stacked widget
        self.pivot.currentItemChanged.connect(
            lambda k: self.stacked_widget.setCurrentWidget(self.findChild(QWidget, k))
        )

    def _message(self, title, content):
        box = MessageBoxBase(self.parent_window)
        box.widget.setFixedWidth(470)
        box.viewLayout.addWidget(SubtitleLabel(title, box))
        text = BodyLabel(box)
        text.setTextFormat(Qt.PlainText)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        text.setWordWrap(True)
        text.setFixedWidth(422)
        text.setText(content)
        box.viewLayout.addWidget(text)
        box.cancelButton.hide()
        box.yesButton.setText('知道了')
        box.exec()

    def _restore(self, font_only):
        window = self.parent_window
        dialog = RestoreDialog(window, font_only)
        if not dialog.exec():
            return
        if LaunchManager.is_cs2_running():
            self._message('请先退出 CS2', '游戏仍在运行。请完全退出游戏后再还原，以免文件被占用。')
            return
        self.setCursor(Qt.WaitCursor)
        try:
            results = restore_personalization(window.steam_path, window.config_manager, dialog.selected())
        finally:
            self.unsetCursor()
        lines = []
        for kind, (status, detail) in results.items():
            if status == 'failed':
                detail = '还原失败，' + detail[:100]
            lines.append(f'{LABELS[kind]}：{detail}')
            if status == 'restored' or (status == 'verify' and kind == 'font'):
                self._clear_selection(kind)
        window.update_home_status()
        if any(status == 'verify' for status, _ in results.values()):
            lines.append('\n请在 Steam 库中右键 Counter-Strike 2，选择「属性」\n→「已安装文件」→「验证游戏文件的完整性」。')
        self._message('还原结果', '\n'.join(lines))

    def _clear_selection(self, kind):
        window = self.parent_window
        if kind == 'font':
            self.font_page.font_entry.clear()
            self.font_page.scale_slider.setValue(100)
            window.font_path = ''
            window.update_font_info('')
        elif kind == 'video':
            self.video_page.video_entry.clear()
            window.video_path = ''
        elif kind == 'start_button':
            self.start_button_page.video_entry.clear()
        elif kind == 'sound':
            self.sound_page.sound_entry.clear()
            window.sound_path = ''
            window.update_sound_info('')

    def addSubInterface(self, widget, objectName, text):
        widget.setObjectName(objectName)
        self.stacked_widget.addWidget(widget)
        self.pivot.addItem(
            routeKey=objectName,
            text=text,
            onClick=lambda: self.stacked_widget.setCurrentWidget(widget)
        )
