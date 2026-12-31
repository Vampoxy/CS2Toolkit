"""A shared persistent download/verification view for notifications and About."""
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget, QGridLayout, QVBoxLayout, QProgressBar
from qfluentwidgets import CaptionLabel
from app.updates.releases import GITEE_REPOSITORY, GITHUB_REPOSITORY, FORK_REPOSITORY


SOURCE_NAMES = {
    'gitee': f'Gitee · {GITEE_REPOSITORY}',
    'github': f'GitHub 主仓库 · {GITHUB_REPOSITORY}',
    'fork': f'GitHub 备用仓库 · {FORK_REPOSITORY}',
}


def source_name(details):
    source = details.get('source')
    return '本地已校验缓存' if source == 'cache' else SOURCE_NAMES.get(source, '')


def _failure_text(details, responded):
    status = details.get('http_status')
    if status:
        return f'HTTP {status}'
    for error in [details, *details.get('error_chain', [])]:
        kind = str(error.get('error', '')).lower()
        if 'timeout' in kind or 'timed out' in str(error.get('message', '')).lower():
            return '超时'
    return '响应异常' if responded else '连接失败'


class UpdateSourcesView(QWidget):
    """Show the checker's actual requests, without probing unused mirrors."""
    statusChanged = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setVerticalSpacing(2)
        layout.setHorizontalSpacing(12)
        layout.setColumnStretch(1, 1)
        self.status = {}
        self.responses = {}
        for row, (key, name) in enumerate(SOURCE_NAMES.items()):
            layout.addWidget(CaptionLabel(name, self), row, 0)
            self.status[key] = CaptionLabel('未查询', self)
            layout.addWidget(self.status[key], row, 1)

    def set_status(self, source, text):
        self.status[source].setText(text)
        self.statusChanged.emit(source, text)

    def apply(self, event, details):
        source = details.get('source')
        if source not in self.status:
            return
        if event == 'source_start':
            if source == 'gitee':
                self.responses.clear()
                for key in self.status:
                    self.set_status(key, '未查询')
            self.show()
            self.set_status(source, '连接中…')
        elif event == 'http_response' and details.get('stage') == 'release_list':
            code = details.get('http_status', 0)
            if 300 <= code < 400:
                return
            result = '已响应' if 200 <= code < 300 else f'HTTP {code}'
            self.responses[source] = f"{result} · {details['elapsed_ms']} ms"
            self.set_status(source, self.responses[source])
        elif event == 'release_list_checked':
            version = details.get('latest_release') or details.get('latest_applicable') or '无适用版本'
            self.responses[source] = self.responses.get(source, '已响应') + f' · {version}'
            self.set_status(source, self.responses[source])
        elif event in ('source_error', 'archive_skip', 'fallback'):
            reason = _failure_text(details, source in self.responses)
            if event == 'source_error':
                self.set_status(source, reason)
            else:
                stage = '清单' if event == 'archive_skip' else (
                    '校验' if details.get('stage') == 'verify_archive' else '下载')
                if reason in ('响应异常', '连接失败'):
                    reason = '失败'
                response = self.responses.get(source, '已响应')
                self.set_status(source, f'{response} · {stage}{reason}')
        elif event in ('release_candidate', 'downloading', 'ready'):
            suffix = {'release_candidate': '', 'downloading': ' · 下载中', 'ready': ' · 已就绪'}
            self.set_status(source, self.responses.get(source, '已响应') + suffix[event])


class UpdateProgressView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.label = CaptionLabel(self)
        self.label.setWordWrap(True)
        self.bar = QProgressBar(self)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        layout.addWidget(self.label)
        layout.addWidget(self.bar)
        self.setMinimumWidth(200)

    def apply(self, details):
        stage = details.get('stage', 'download')
        version = details.get('version', '')
        source = source_name(details)
        if stage == 'checking':
            self.bar.setRange(0, 0)
            self.label.setText(f'正在查询 {source}…')
        elif stage == 'download':
            received = max(0, int(details.get('received_bytes', 0)))
            total = max(0, int(details.get('total_bytes', 0)))
            if total:
                percent = min(100, int(received * 100 / total))
                self.bar.setRange(0, 100)
                self.bar.setValue(percent)
                size = f'{received / 1048576:.1f} / {total / 1048576:.1f} MiB · {percent}%'
            else:
                self.bar.setRange(0, 0)
                size = f'{received / 1048576:.1f} MiB · 总大小未知'
            self.label.setText(f'正在自动下载 {version} · {size}')
        elif stage == 'ready':
            self.bar.setRange(0, 100)
            self.bar.setValue(100)
            self.label.setText(f'{version} 更新已就绪 · 完全退出工具箱后安装')
        elif stage in ('failed', 'fallback'):
            self.bar.setRange(0, 100)
            self.bar.setValue(0)
            self.label.setText('当前线路失败，正在尝试备用线路' if stage == 'fallback' else '更新失败，请查看日志')
        else:
            self.bar.setRange(0, 0)
            self.label.setText(f'{version} 已下载，正在校验更新包…')
        if source and stage != 'checking':
            self.label.setText(source + '\n' + self.label.text())
        self.show()
