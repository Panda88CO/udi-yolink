#!/usr/bin/env python3
"""Unit tests for external RESTART command and self-healing watchdog timer."""

import importlib
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

for mod in [
    'dateutil', 'dateutil.tz', 'dateutil.parser',
    'requests', 'paho', 'paho.mqtt', 'paho.mqtt.client',
]:
    if mod not in sys.modules:
        sys.modules[mod] = MagicMock()

if 'udi_interface' not in sys.modules:
    mock_udi = MagicMock()

    class MockNode:
        def __init__(self, polyglot=None, primary=None, address=None, name=None):
            self.poly = polyglot
            self.primary = primary
            self.address = address
            self.name = name
            self.drivers = []

        def setDriver(self, *args, **kwargs):
            pass

        def reportCmd(self, *args, **kwargs):
            pass

        def reportDrivers(self):
            pass

    mock_udi.Node = MockNode
    mock_udi.LOGGER = MagicMock()
    mock_udi.node = MagicMock()
    mock_udi.node.NLOGGER = MagicMock()
    mock_udi.custom = MagicMock()
    mock_udi.custom.CLOGGER = MagicMock()
    sys.modules['udi_interface'] = mock_udi

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import udiCommonLib
import udiDynamicProfile
import udiYoLinkLocal
from udiWatchdog import YoLinkWatchdogMixin

yolink_cloud = importlib.import_module('udi-YoLink')


class _FakeThread:
    def __init__(self, alive=True):
        self._alive = alive

    def is_alive(self):
        return self._alive


class _FakePAC:
    def __init__(self, stopped=False, token_alive=True, retry_alive=True):
        self.STOP = threading.Event()
        if stopped:
            self.STOP.set()
        self._token_monitor_thread = _FakeThread(alive=token_alive)
        self._retry_thread = _FakeThread(alive=retry_alive)
        self.shut_down_called = False

    def shut_down(self):
        self.shut_down_called = True


class _FakePoly:
    def __init__(self, short_poll=60, has_restart=True):
        self.Notices = {}
        self._config = {'shortPoll': short_poll}
        self.restart_calls = 0
        self.has_restart = has_restart

    def getConfig(self):
        return dict(self._config)

    def restart(self):
        self.restart_calls += 1


class _TestController(YoLinkWatchdogMixin):
    def __init__(self, state_file, poly=None):
        self.poly = poly if poly is not None else _FakePoly()
        self.Parameters = {}
        self.nodeDefineDone = True
        self.pollStart = True
        self.yoAccess = None
        self.yoLocal = None
        self.save_names_called = False
        self._init_watchdog_state(state_file=state_file)

    def saveNodeNames(self):
        self.save_names_called = True


class TestRestartAndWatchdog(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.tmpdir.name) / '.watchdog_restarts.json'
        self.poly = _FakePoly(short_poll=60)
        self.ctrl = _TestController(self.state_file, poly=self.poly)

    def tearDown(self):
        self.ctrl._stop_watchdog()
        self.tmpdir.cleanup()

    def test_restart_command_registered_on_both_setup_classes(self):
        self.assertIn('RESTART', yolink_cloud.YoLinkSetup.commands)
        self.assertIs(yolink_cloud.YoLinkSetup.commands['RESTART'], YoLinkWatchdogMixin.restart)
        self.assertIn('RESTART', udiYoLinkLocal.YoLinkSetup.commands)
        self.assertIs(udiYoLinkLocal.YoLinkSetup.commands['RESTART'], YoLinkWatchdogMixin.restart)
        self.assertTrue(issubclass(yolink_cloud.YoLinkSetup, YoLinkWatchdogMixin))
        self.assertTrue(issubclass(udiYoLinkLocal.YoLinkSetup, YoLinkWatchdogMixin))

    def test_restart_command_clears_state_schedules_timer_and_deduplicates(self):
        self.state_file.write_text(json.dumps([1000.0, 1001.0]), encoding='utf-8')
        self.poly.Notices['watchdog'] = 'Watchdog paused'
        captured_timers = []

        class _ManualTimer:
            def __init__(self, interval, function, args=()):
                self.interval = interval
                self.function = function
                self.args = args
                self.daemon = False
                captured_timers.append(self)

            def start(self):
                pass

            def cancel(self):
                pass

        with patch('threading.Timer', side_effect=_ManualTimer):
            self.assertTrue(self.ctrl.restart())
            self.assertFalse(self.ctrl.restart())

        self.assertFalse(self.state_file.exists())
        self.assertNotIn('watchdog', self.poly.Notices)
        self.assertEqual(len(captured_timers), 1)
        self.assertEqual(captured_timers[0].interval, 2.0)

        # Manual RESTART must NOT create a 15s escalation timer
        with patch('threading.Timer', side_effect=_ManualTimer):
            captured_timers[0].function(*captured_timers[0].args)
        self.assertEqual(self.poly.restart_calls, 1)
        self.assertEqual(len(captured_timers), 1)

    def test_execute_restart_execv_fallback_without_poly_restart_and_on_error(self):
        class _LegacyPoly:
            Notices = {}

        pac = _FakePAC()
        self.ctrl.yoAccess = pac
        self.ctrl.poly = _LegacyPoly()
        with patch('udiYolinkLib.save_all_node_states') as mock_save, \
             patch('os.execv') as mock_execv:
            self.ctrl._execute_restart('IoX RESTART command', escalate_on_hang=False)
        self.assertTrue(self.ctrl.save_names_called)
        self.assertTrue(pac.shut_down_called)
        mock_save.assert_called_once_with(self.ctrl.poly)
        mock_execv.assert_called_once_with(sys.executable, [sys.executable] + sys.argv)

        # Also falls back when poly.restart() raises
        self.ctrl.poly = _FakePoly()
        self.ctrl.save_names_called = False
        with patch.object(self.ctrl.poly, 'restart', side_effect=RuntimeError('boom')), \
             patch('udiYolinkLib.save_all_node_states') as mock_save, \
             patch('os.execv') as mock_execv:
            self.ctrl._execute_restart('IoX RESTART command', escalate_on_hang=False)
        self.assertTrue(self.ctrl.save_names_called)
        mock_save.assert_called_once_with(self.ctrl.poly)
        mock_execv.assert_called_once_with(sys.executable, [sys.executable] + sys.argv)

    def test_escalation_timer_calls_execv_when_poly_restart_hangs(self):
        captured_timers = []

        class _ManualTimer:
            def __init__(self, interval, function, args=()):
                self.interval = interval
                self.function = function
                self.args = args
                self.daemon = False
                captured_timers.append(self)

            def start(self):
                pass

            def cancel(self):
                pass

        with patch('threading.Timer', side_effect=_ManualTimer):
            self.ctrl._execute_restart('watchdog: hang', escalate_on_hang=True)

        self.assertEqual(self.poly.restart_calls, 1)
        self.assertEqual(len(captured_timers), 1)
        self.assertEqual(captured_timers[0].interval, 15.0)
        with patch('udiYolinkLib.save_all_node_states'), \
             patch('os.execv') as mock_execv:
            captured_timers[0].function(*captured_timers[0].args)
        mock_execv.assert_called_once_with(sys.executable, [sys.executable] + sys.argv)

    def test_watchdog_ignores_startup_grace_and_incomplete_init(self):
        self.ctrl._watchdog_started_ts = 1000.0
        self.ctrl._last_pg3_activity_ts = 1000.0

        # Startup grace (< 300s)
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=1200.0, now_wall=2000.0))

        # Incomplete init
        self.ctrl.pollStart = False
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=5000.0, now_wall=6000.0))
        self.ctrl.pollStart = True
        self.ctrl.nodeDefineDone = False
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=5000.0, now_wall=6000.0))

    def test_watchdog_poll_timeout_and_per_device_progress(self):
        self.ctrl._watchdog_started_ts = 1000.0
        self.ctrl._last_pg3_activity_ts = 1500.0

        # Long poll actively making per-device progress (>180s total, <180s since last progress)
        self.ctrl._active_poll_started_ts = 1200.0
        self.ctrl._active_poll_progress_ts = 1480.0
        self.ctrl._active_op_name = 'systemPoll(longPoll)'
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=1500.0, now_wall=2000.0))

        # Stalled poll (>180s without progress)
        self.ctrl._active_poll_progress_ts = 1300.0
        reason = self.ctrl._check_watchdog_once(now_mono=1500.0, now_wall=2000.0)
        self.assertIsNotNone(reason)
        self.assertIn('systemPoll(longPoll)', reason)

    def test_watchdog_detects_dead_worker_threads_and_ignores_stopped(self):
        self.ctrl._watchdog_started_ts = 1000.0
        self.ctrl._last_pg3_activity_ts = 1500.0

        # Active cloud token monitor died
        self.ctrl.yoAccess = _FakePAC(stopped=False, token_alive=False, retry_alive=True)
        reason = self.ctrl._check_watchdog_once(now_mono=1500.0, now_wall=2000.0)
        self.assertIsNotNone(reason)
        self.assertIn('cloud', reason)
        self.assertIn('token monitor', reason)

        # Active local retry thread died
        self.ctrl.yoAccess = _FakePAC(stopped=False, token_alive=True, retry_alive=True)
        self.ctrl.yoLocal = _FakePAC(stopped=False, token_alive=True, retry_alive=False)
        reason = self.ctrl._check_watchdog_once(now_mono=1500.0, now_wall=2000.0)
        self.assertIsNotNone(reason)
        self.assertIn('local', reason)
        self.assertIn('retry queue', reason)

        # Stopped PAC instances are ignored
        self.ctrl.yoLocal = _FakePAC(stopped=True, token_alive=False, retry_alive=False)
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=1500.0, now_wall=2000.0))

    def test_watchdog_missed_polls_dynamic_short_poll_and_override(self):
        self.ctrl._watchdog_started_ts = 0.0
        self.ctrl._last_pg3_activity_ts = 1000.0

        # shortPoll=60 -> min threshold 900s
        self.poly._config['shortPoll'] = 60
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=1850.0, now_wall=3000.0))
        reason = self.ctrl._check_watchdog_once(now_mono=1950.0, now_wall=3100.0)
        self.assertIsNotNone(reason)
        self.assertIn('900s', reason)

        # shortPoll=600 -> threshold 1800s
        self.poly._config['shortPoll'] = 600
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=2750.0, now_wall=4000.0))
        reason = self.ctrl._check_watchdog_once(now_mono=2850.0, now_wall=4100.0)
        self.assertIsNotNone(reason)
        self.assertIn('1800s', reason)

        # Override WATCHDOG_TIMEOUT=500
        self.ctrl.Parameters['WATCHDOG_TIMEOUT'] = '500'
        reason = self.ctrl._check_watchdog_once(now_mono=1550.0, now_wall=4100.0)
        self.assertIsNotNone(reason)
        self.assertIn('500s', reason)

        # Disable with WATCHDOG_TIMEOUT=0
        self.ctrl.Parameters['WATCHDOG_TIMEOUT'] = '0'
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=9999.0, now_wall=9999.0))

    def test_watchdog_bootloop_cap_and_healthy_reset(self):
        now_wall = 10000.0
        with patch.object(self.ctrl, '_schedule_restart', return_value=True) as mock_sched:
            self.assertTrue(self.ctrl._handle_watchdog_trigger('hang 1', now_wall=now_wall))
            self.assertTrue(self.ctrl._handle_watchdog_trigger('hang 2', now_wall=now_wall + 60))
            self.assertTrue(self.ctrl._handle_watchdog_trigger('hang 3', now_wall=now_wall + 120))
            self.assertEqual(mock_sched.call_count, 3)

            self.assertFalse(self.ctrl._handle_watchdog_trigger('hang 4', now_wall=now_wall + 180))
            self.assertEqual(mock_sched.call_count, 3)
            self.assertIn('watchdog', self.poly.Notices)

        # Healthy uptime reset clears state file and notice
        self.ctrl._watchdog_started_ts = 1000.0
        self.ctrl._last_pg3_activity_ts = 1650.0
        self.assertIsNone(self.ctrl._check_watchdog_once(now_mono=1650.0, now_wall=now_wall + 700))
        self.assertFalse(self.state_file.exists())
        self.assertNotIn('watchdog', self.poly.Notices)

    def test_system_poll_marks_start_progress_and_end_even_on_exception(self):
        events = []

        class _PollNode:
            node_ready = True
            configDone = True

            def checkDataUpdate(self):
                events.append('checkDataUpdate')
                raise RuntimeError('node error')

        mock_self = MagicMock()
        mock_self.pollStart = True
        mock_self.yoAccess.online = True
        mock_self.yolink_nodes = {'setup': mock_self, 'dev1': _PollNode()}
        mock_self._mark_poll_start.side_effect = lambda pt: events.append(f'start:{pt}')
        mock_self._mark_poll_progress.side_effect = lambda: events.append('progress')
        mock_self._mark_poll_end.side_effect = lambda: events.append('end')

        with self.assertRaises(RuntimeError):
            udiCommonLib.systemPoll(mock_self, 'shortPoll')

        self.assertEqual(events[0], 'start:shortPoll')
        self.assertIn('progress', events)
        self.assertEqual(events[-1], 'end')

    def test_setup_nodedef_exposes_restart_in_dynamic_and_xml_profiles(self):
        dyn_nds = {nd['id']: nd for nd in udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=True)}
        accepts = {c['id']: c['name'] for c in dyn_nds['SETUP']['cmds']['accepts']}
        self.assertEqual(accepts.get('RESTART'), 'Restart Plugin')

        orig_dynamic = udiDynamicProfile.DYNAMIC_NODEDEFS
        orig_cache = udiDynamicProfile._raw_nodedefs_cache
        try:
            udiDynamicProfile.DYNAMIC_NODEDEFS = None
            udiDynamicProfile._raw_nodedefs_cache = None
            xml_nds = {nd['id']: nd for nd in udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=True)}
            xml_accepts = {c['id']: c['name'] for c in xml_nds['SETUP']['cmds']['accepts']}
            self.assertEqual(xml_accepts.get('RESTART'), 'Restart Plugin')
        finally:
            udiDynamicProfile.DYNAMIC_NODEDEFS = orig_dynamic
            udiDynamicProfile._raw_nodedefs_cache = orig_cache


if __name__ == '__main__':
    unittest.main()
