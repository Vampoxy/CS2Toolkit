import unittest
from unittest.mock import patch
from PySide6.QtCore import Qt
import test_update_controller as fixture
import test_update_desktop as desktop
import test_update_multipart as multipart
from PySide6.QtWidgets import QWidget

class MultipartProgressBridgeTests(unittest.TestCase):
    setUp=multipart.MultipartReleaseTests.setUp
    publish=multipart.MultipartReleaseTests.publish
    def test_real_client_reports_cumulative_parts_through_updater_callback(self):
        import threading
        from pathlib import Path
        for extension in ('7z','zip'):
            payload=self.publish(extension);release=next(self.client.candidates('1.6.6'));updates=[]
            self.client.progress_callback=lambda done,total:updates.append((done,total))
            self.client.download(release,Path(self.temp.name)/('merged.'+extension),threading.Event())
            self.assertEqual(updates[-1],(len(payload),len(payload)))
            self.assertEqual(sorted(updates),updates)

class UpdateProgressControllerTests(unittest.TestCase):
    setUp=fixture.UpdateControllerTests.setUp
    def test_download_progress_is_throttled_and_verified_separately_from_ready(self):
        events=[];self.updater.progress.connect(events.append);owner=self
        class Client:
            errors=[]
            def candidates(self,current):yield owner.release
            def download(self,release,destination,cancel):
                for i in range(1,1001):self.progress_callback(i,1000)
                destination.write_bytes(owner.archive.read_bytes())
            def close(self):pass
        self.updater.client_factory=Client
        fixture.UpdateControllerTests.check(self)
        self.assertEqual(events[0]['stage'],'download')
        self.assertTrue(any(e.get('received_bytes')==1000 for e in events))
        self.assertLess(len(events),10)
        self.assertEqual(events[-1]['stage'],'verify')
        self.assertEqual(self.states[-1][0],'ready')

class UpdateProgressWidgetTests(unittest.TestCase):
    def test_source_status_tracks_response_time_version_and_failure_type(self):
        from app.ui.update_progress import UpdateSourcesView
        view = UpdateSourcesView()
        self.addCleanup(view.deleteLater)
        view.apply('source_start', {'source':'gitee'})
        self.assertIn('连接中', view.status['gitee'].text())
        self.assertEqual(view.status['fork'].text(), '未查询')
        view.apply('http_response', {'source':'gitee','stage':'release_list','elapsed_ms':125,'http_status':200})
        view.apply('release_list_checked', {'source':'gitee','latest_applicable':'1.7.6'})
        for text in ('已响应','125 ms','1.7.6'):
            self.assertIn(text, view.status['gitee'].text())
        view.apply('source_error', {'source':'github','error':'ReadTimeout'})
        self.assertIn('超时', view.status['github'].text())
        view.apply('source_error', {'source':'fork','http_status':403,'error':'HTTPError'})
        self.assertIn('403', view.status['fork'].text())
        view.apply('source_start', {'source':'gitee'})
        self.assertEqual(view.status['github'].text(), '未查询')
        self.assertEqual(view.status['fork'].text(), '未查询')

    def test_nested_timeout_and_invalid_response_are_distinct_from_unqueried_sources(self):
        from app.ui.update_progress import UpdateSourcesView
        view = UpdateSourcesView()
        self.addCleanup(view.deleteLater)
        view.apply('source_start', {'source':'gitee'})
        view.apply('source_error', {'source':'gitee', 'error':'ConnectionError',
                                    'error_chain':[{'error':'ReadTimeoutError'}]})
        self.assertIn('超时', view.status['gitee'].text())
        view.apply('source_start', {'source':'github'})
        view.apply('http_response', {'source':'github', 'stage':'release_list',
                                    'elapsed_ms':47, 'http_status':200})
        view.apply('source_error', {'source':'github', 'error':'JSONDecodeError'})
        self.assertIn('响应异常', view.status['github'].text())
        self.assertEqual(view.status['fork'].text(), '未查询')

    def test_archive_error_after_successful_query_keeps_response_timing(self):
        from app.ui.update_progress import UpdateSourcesView
        view = UpdateSourcesView()
        self.addCleanup(view.deleteLater)
        view.apply('source_start', {'source':'gitee'})
        view.apply('http_response', {'source':'gitee','stage':'release_list','elapsed_ms':73,'http_status':200})
        view.apply('release_list_checked', {'source':'gitee','latest_applicable':'1.7.7'})
        view.apply('http_response', {'source':'gitee','stage':'checksum','elapsed_ms':352,'http_status':200})
        view.apply('archive_skip', {'source':'gitee','error':'ConnectTimeout'})
        for text in ('73 ms', '1.7.7', '清单超时'):
            self.assertIn(text, view.status['gitee'].text())
        view.apply('release_candidate', {'source':'gitee'})
        self.assertNotIn('超时', view.status['gitee'].text())

    def test_source_notice_follows_auto_and_manual_checks_and_download_switch(self):
        from PySide6.QtWidgets import QLabel
        case = desktop.UpdateDesktopTests('test_manual_check_starts_same_updater_without_browser_dialog')
        case.setUp()
        self.addCleanup(case.doCleanups)
        window = case.window
        for manual in (False, True):
            window._update_manual = manual
            window.auto_updater.diagnostic.emit('source_start', {'source':'gitee'})
            bar = window._update_check_bar
            self.assertIn('手动' if manual else '自动', bar.titleLabel.text())
            labels = ' '.join(label.text() for label in bar.findChildren(QLabel))
            for repo in ('clover23333/CS2-ToolKit', 'Vampoxy/CS2Toolkit', 'wdsj-cmd/CS2Toolkit'):
                self.assertIn(repo, labels)
            window.auto_updater.diagnostic.emit('source_error', {'source':'gitee','error':'ConnectTimeout'})
            window.auto_updater.diagnostic.emit('source_start', {'source':'github'})
            self.assertIs(window._update_check_bar, bar)
            self.assertIn('超时', window.about_tab.update_sources.status['gitee'].text())
            window._update_status('current', {'source':'github','version':'1.7.7'})
            self.assertIsNone(window._update_check_bar)
        window.auto_updater.diagnostic.emit('source_start', {'source':'gitee'})
        window._update_check_bar.close()
        desktop.gsi_fixture.APP.processEvents()
        window.auto_updater.diagnostic.emit('source_start', {'source':'github'})
        self.assertIn('连接中', window.about_tab.update_sources.status['github'].text())
        with patch.object(window.tray_icon, 'showMessage'):
            window._update_status('downloading', {'version':'1.7.7','source':'github'})
            self.assertIn('Vampoxy', window._update_download_progress.label.text())
            window._update_status('fallback', {'source':'github','error':'ReadTimeout'})
            window._update_status('downloading', {'version':'1.7.7','source':'fork'})
            self.assertIn('wdsj-cmd', window._update_download_progress.label.text())
            self.assertIn('超时', window.about_tab.update_sources.status['github'].text())
            window._update_status('ready', {'source':'fork','version':'1.7.7'})
            self.assertIn('wdsj-cmd', window.about_tab.update_progress.label.text())

    def test_known_size_shows_percentage_and_unknown_size_is_indeterminate(self):
        from app.ui.update_progress import UpdateProgressView
        widget=UpdateProgressView();self.addCleanup(widget.deleteLater)
        widget.apply({'stage':'download','received_bytes':5*1048576,'total_bytes':20*1048576,'version':'1.7.0'})
        self.assertEqual(widget.bar.value(),25);self.assertIn('5.0 / 20.0',widget.label.text())
        widget.apply({'stage':'verify','version':'1.7.0'})
        self.assertEqual(widget.bar.maximum(),0);self.assertIn('校验',widget.label.text())
        widget.apply({'stage':'download','received_bytes':100,'total_bytes':0})
        self.assertEqual(widget.bar.maximum(),0)
    def test_progress_survives_dismissed_notification_and_never_claims_success_early(self):
        from app.main_window import CS2Tool
        case=desktop.UpdateDesktopTests('test_manual_check_starts_same_updater_without_browser_dialog')
        case.setUp();self.addCleanup(case.doCleanups)
        window=case.window
        with patch.object(window.tray_icon,'showMessage'):
            window._update_status('downloading',{'version':'1.7.0'})
            window._update_progress({'stage':'download','version':'1.7.0','received_bytes':50,'total_bytes':100})
            self.assertEqual(window.about_tab.update_progress.bar.value(),50)
            window._update_download_bar.close()
            window._update_progress({'stage':'verify','version':'1.7.0'})
            self.assertIn('校验',window.about_tab.update_progress.label.text())
            window._update_status('ready',{'version':'1.7.0'})
            self.assertIn('就绪',window.about_tab.update_progress.label.text())

if __name__=='__main__':unittest.main()
