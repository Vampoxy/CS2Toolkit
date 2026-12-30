import tempfile
import time
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

from tests.test_result_audio import (APP, QWidget, AddEventDialog, EventConfigWidget,
                                     IntegratedSoundPage, SoundPlayer, snapshot, pump)
from app.logic.audio_session_controller import AudioSessionController


def session(name, volume):
    control = Mock()
    control.GetMasterVolume.return_value = volume
    return SimpleNamespace(Process=SimpleNamespace(name=lambda: name, pid=10),
                           InstanceIdentifier=name, SimpleAudioVolume=control)


class FireDuckTests(unittest.TestCase):
    def wait_for_volume_change(self, sessions, count):
        # Qt opens the audio device asynchronously, especially on the first clip.
        deadline = time.monotonic() + 3
        while sessions.request_fire_reduction.call_count < count and time.monotonic() < deadline:
            pump(10)
        self.assertGreaterEqual(sessions.request_fire_reduction.call_count, count)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = str(Path(folder.name) / 'fire.wav')
        with wave.open(self.path, 'wb') as f:
            f.setparams((1, 2, 8000, 0, 'NONE', ''))
            f.writeframes(b'\0\0' * 4000)
        self.rule = dict(event='weapon_fire', weapon='weapon_ak47', sound=self.path, volume=45)

    def test_event_option_roundtrip_and_default(self):
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        dialog = AddEventDialog(parent)
        row = EventConfigWidget(parent)
        dialog.set_config(self.rule)
        self.assertFalse(dialog.fire_duck_switch.isChecked())
        self.assertTrue(dialog.fire_duck_level.isHidden())
        dialog.fire_duck_switch.setChecked(True)
        self.assertFalse(dialog.fire_duck_level.isHidden())
        self.assertEqual(dialog.fire_duck_slider.value(), 25)
        dialog.fire_duck_slider.setValue(13)
        row.set_config(dialog.get_config())
        dialog.set_config(row.get_config())
        self.assertTrue(dialog.fire_duck_switch.isChecked())
        self.assertEqual(dialog.fire_duck_slider.value(), 13)
        dialog.set_config(dict(self.rule, event='reloading'))
        self.assertTrue(dialog.fire_duck_box.isHidden())
        self.assertNotIn('fire_duck', dialog.get_config())
        dialog.set_config(self.rule)
        self.assertFalse(dialog.fire_duck_switch.isChecked())

    def test_fire_and_flash_share_one_original_in_either_order(self):
        game, other = session('CS2.exe', .8), session('other.exe', 1.)
        control = AudioSessionController(lambda: [game, other])
        self.addCleanup(control.close)
        def level(expected):
            self.assertTrue(control.wait_until_idle())
            self.assertEqual(game.SimpleAudioVolume.SetMasterVolume.call_args, call(expected, None))
        control.request_fire_reduction(25)
        level(.2)
        control.request_reduction(['cs2.exe'], 10)
        level(.1)
        control.request_fire_reduction(None)
        level(.1)
        control.request_reduction()
        level(.8)
        control.request_reduction(['cs2.exe'], 30)
        level(.3)
        control.request_fire_reduction(25)
        level(.2)
        control.request_reduction()
        level(.2)
        self.assertTrue(control.close())
        level(.8)
        other.SimpleAudioVolume.SetMasterVolume.assert_not_called()
        self.assertEqual(game.SimpleAudioVolume.GetMasterVolume.call_count, 2)

    def test_post_round_shot_releases_duck_when_next_round_starts(self):
        sessions = Mock()
        page = IntegratedSoundPage(audio_sessions=sessions)
        self.addCleanup(page.deleteLater)
        self.addCleanup(pump, 120)
        self.addCleanup(page.sound_player.stop_all)
        page._runtime_events = [dict(self.rule, fire_duck=True, fire_duck_percent=15)]
        page.process_game_state(snapshot(30, name='weapon_ak47'))
        for ammo in (30, 29):
            page.process_game_state(dict(snapshot(ammo, name='weapon_ak47'), round={'phase': 'over'}))
        self.wait_for_volume_change(sessions, 1)
        page.process_game_state(dict(snapshot(30, name='weapon_ak47'), round={'phase': 'freezetime'}))
        self.assertEqual(sessions.request_fire_reduction.call_args_list, [call(15), call(None)])

    def test_repeated_shots_natural_end_and_stop(self):
        sessions = Mock()
        page = IntegratedSoundPage(audio_sessions=sessions)
        self.addCleanup(page.deleteLater)
        self.addCleanup(pump, 120)
        self.addCleanup(page.sound_player.stop_all)
        page._runtime_events = [dict(self.rule, fire_duck=True, fire_duck_percent=15)]
        def send(n):
            page.process_game_state(snapshot(n, name='weapon_ak47'))
        send(30)
        send(29)
        self.wait_for_volume_change(sessions, 1)
        pump(180)
        send(28)
        pump(180)
        sessions.request_fire_reduction.assert_called_once_with(15)
        self.wait_for_volume_change(sessions, 2)
        self.assertEqual(sessions.request_fire_reduction.call_args_list, [call(15), call(None)])
        send(27)
        self.wait_for_volume_change(sessions, 3)
        page.sound_player.stop_all()
        self.assertEqual(sessions.request_fire_reduction.call_args_list[-2:], [call(15), call(None)])
        sessions.reset_mock()
        page._runtime_events = [self.rule]
        send(26)
        send(25)
        pump(150)
        page.sound_player.stop_all()
        sessions.request_fire_reduction.assert_not_called()

    def test_muted_and_preview_never_duck(self):
        control = Mock()
        player = SoundPlayer(audio_sessions=control)
        self.addCleanup(pump, 100)
        self.addCleanup(player.stop_all)
        player.play_sound(self.path, 0, channel='weapon_fire', fire_duck_percent=0)
        player.play_sound(self.path, 10, channel='preview', fire_duck_percent=25)
        pump(120)
        player.stop_all()
        control.request_fire_reduction.assert_not_called()

    def test_disabling_during_playback_restores_immediately(self):
        sessions = Mock()
        page = IntegratedSoundPage(audio_sessions=sessions)
        self.addCleanup(page.deleteLater)
        self.addCleanup(pump, 110)
        self.addCleanup(page.sound_player.stop_all)
        page._runtime_events = [dict(self.rule, fire_duck=True, fire_duck_percent=0)]
        for n in (4, 3):
            page.process_game_state(snapshot(n, name='weapon_ak47'))
        self.wait_for_volume_change(sessions, 1)
        sessions.request_fire_reduction.assert_called_once_with(0)
        page._runtime_events = [self.rule]
        self.assertEqual(sessions.request_fire_reduction.call_args_list, [call(0), call(None)])

    def test_old_fade_cannot_restore_over_a_new_shot(self):
        sessions = Mock()
        player = SoundPlayer(audio_sessions=sessions)
        self.addCleanup(pump, 110)
        self.addCleanup(player.stop_all)
        player.play_sound(self.path, 50, channel='weapon_fire', fire_duck_percent=25)
        self.wait_for_volume_change(sessions, 1)
        player.stop_all(120)
        player.play_sound(self.path, 50, channel='weapon_fire', fire_duck_percent=10)
        self.wait_for_volume_change(sessions, 3)
        pump(230)
        self.assertEqual(sessions.request_fire_reduction.call_args_list, [call(25), call(None), call(10)])
        player.stop_all()
        sessions.request_fire_reduction.assert_called_with(None)
