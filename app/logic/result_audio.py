"""Correlate local GSI snapshots for optional realtime sound events."""
import time

from PySide6.QtCore import QTimer, Qt

from .kill_feedback import _count, _mapping, ammo_decreases


def is_firearm(name):
    return (isinstance(name, str) and name.startswith('weapon_')
            and not name.startswith(('weapon_knife', 'weapon_bayonet'))
            and name not in ('weapon_c4', 'weapon_hegrenade', 'weapon_smokegrenade',
                             'weapon_flashbang', 'weapon_molotov', 'weapon_incgrenade', 'weapon_decoy'))


class ResultAudioTracker:
    WAIT_MS = 450

    def __init__(self, parent, play):
        self.play = play
        self.timer = QTimer(parent)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self._no_kill)
        self.reset()

    def reset(self):
        self.cancel_shot()
        self.key = None
        self.kills = self.deaths = self.health = None
        self.death_played = False

    def cancel_shot(self, *, keep_ammo=False):
        self.timer.stop()
        if not keep_ammo:
            self.weapons = {}
        self.pending_until = None

    @staticmethod
    def _emit_fire(changes, on_fire):
        # A single snapshot can include a burst. Emit at most one unambiguous shot.
        if on_fire is None or len(changes) != 1:
            return
        old, item = changes[0]
        states = (old.get('state'), item.get('state'))
        if (is_firearm(item.get('name')) and item.get('type') not in ('Grenade', 'Knife', 'C4')
                and 'reloading' not in states and ('active' in states or 'firing' in states)):
            on_fire(item['name'])

    def observe_round_end_fire(self, packet, on_fire):
        """Only track local shots during settlement, without arming AWP results."""
        player = _mapping(packet.get('player'))
        # The phase update can arrive before the local inventory update.
        if not player:
            return
        health = _count(_mapping(player.get('state')).get('health'))
        deaths = _count(_mapping(player.get('match_stats')).get('deaths'))
        if (not self.key or not self.health or self.death_played or not health
                or self._died(health, deaths)
                or _mapping(packet.get('provider')).get('steamid') != self.key[2]
                or player.get('steamid') != self.key[2] or player.get('team') != self.key[3]
                or player.get('activity') == 'spectating'
                or player.get('spectarget') not in (None, 0, '0', -1, '-1', '')):
            self.weapons = {}
            return
        current = _mapping(player.get('weapons'))
        if not current:
            return
        previous, self.weapons = self.weapons, current
        self._emit_fire(list(ammo_decreases(self.weapons, previous)), on_fire)

    def confirm_death(self, packet):
        """Consume only explicit local death evidence, never the observed player's stats."""
        if not self.key or self.death_played:
            return False
        player = _mapping(packet.get('player'))
        provider = _mapping(packet.get('provider')).get('steamid')
        if (not provider or provider != self.key[2] or player.get('steamid') != provider
                or _mapping(packet.get('map')).get('name') != self.key[0]
                or player.get('team', self.key[3]) != self.key[3]):
            return False
        health = _count(_mapping(player.get('state')).get('health'))
        deaths = _count(_mapping(player.get('match_stats')).get('deaths'))
        if not self._died(health, deaths):
            return False
        self.death_played = True
        self.cancel_shot()
        self.play('player_death')
        return True

    def _died(self, health, deaths):
        return ((deaths is not None and self.deaths is not None and deaths > self.deaths)
                or (health == 0 and self.health is not None and self.health > 0))

    def _no_kill(self):
        if self.pending_until is not None:
            self.pending_until = None
            self.play('awp_result', miss=True)

    def observe(self, packet, *, awp, on_fire=None):
        """Return True when the dedicated AWP kill track was requested."""
        player = _mapping(packet.get('player'))
        game_map = _mapping(packet.get('map'))
        identity = player.get('steamid')
        provider = _mapping(packet.get('provider')).get('steamid')
        phase = _mapping(packet.get('round')).get('phase')
        if (not game_map.get('name') or not identity or (provider and provider != identity)
                or game_map.get('phase') == 'gameover' or phase == 'freezetime'):
            self.reset()
            return False
        if (player.get('activity') == 'spectating' or player.get('team') not in ('CT', 'T')
                or player.get('spectarget') not in (None, 0, '0', -1, '-1', '')):
            self.cancel_shot()
            if self.key and game_map.get('round') == self.key[1]:
                self.confirm_death(packet)
            return False

        stats = _mapping(player.get('match_stats'))
        health = _count(_mapping(player.get('state')).get('health'))
        kills, deaths = _count(stats.get('kills')), _count(stats.get('deaths'))
        # The round counter may advance in the same packet as the final death.
        # Keep the local baseline until that last result has been consumed.
        number = self.key[1] if phase == 'over' and self.key else game_map.get('round')
        key = (game_map['name'], number, identity, player['team'])
        if (key != self.key or (kills is not None and self.kills is not None and kills < self.kills)
                or (deaths is not None and self.deaths is not None and deaths < self.deaths)):
            self.reset()
            self.key = key
            self.death_played = health == 0

        last_health, last_kills = self.health, self.kills
        died = self._died(health, deaths)
        if health is not None:
            self.health = health
        if deaths is not None:
            self.deaths = deaths
        if kills is not None:
            self.kills = kills
        if died and not self.death_played:
            self.play('player_death')
            self.death_played = True
        if health and not died:
            self.death_played = False

        previous = self.weapons
        track_ammo = awp or on_fire is not None
        self.weapons = _mapping(player.get('weapons')) if track_ammo and self.health else {}
        if not track_ammo or died or not self.health or not last_health:
            self.timer.stop()
            self.pending_until = None
            return False

        changes = list(ammo_decreases(self.weapons, previous))
        if phase != 'over':
            self._emit_fire(changes, on_fire)
        if not awp:
            return False

        now = packet.get('_toolkit_received_at', time.monotonic())
        if self.pending_until is not None and now >= self.pending_until:
            self.timer.stop()
            self._no_kill()
        if changes:
            old, item = changes[0]
            if (len(changes) == 1 and item.get('name') == 'weapon_awp'
                    and old.get('state') != 'reloading' and item.get('state') != 'reloading'
                    and (old.get('state') == 'active' or item.get('state') == 'active')
                    and last_kills is not None):
                self.pending_until = now + self.WAIT_MS / 1000
                self.timer.start(max(1, round((self.pending_until - time.monotonic()) * 1000)))
            elif self.pending_until is not None:
                # Another inventory slot fired. Don't assign its kill to the AWP.
                self.timer.stop()
                self._no_kill()
        if self.pending_until is not None and kills is not None and last_kills is not None and kills > last_kills:
            self.timer.stop()
            self.pending_until = None
            return self.play('awp_result')
        if phase == 'over':
            self.reset()
        return False
