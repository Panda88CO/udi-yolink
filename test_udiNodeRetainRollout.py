#!/usr/bin/env python3
"""Unit tests verifying per-node retention rollout across all 29 pending device node classes."""

import importlib
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock, patch

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from test_helper import create_test_node, MockPolyglot, MockYoAccess
import dynamic_profile_data
import udiDynamicProfile
import udiNodeState

from udiYoDimmerV4 import udiYoDimmer
from udiYoOutletV4 import udiYoOutlet
from udiYoMultiOutletV4 import udiYoMultiOutlet, udiYoSubOutlet, udiYoSubUSB
from udiYoManipulatorV4 import udiYoManipulator
from udiYoThermostatV4 import udiYoThermostat, udiYoThermostatProperties
from udiYoSpeakerHubV4 import udiYoSpeakerHub
from udiYoWaterMeterControllerV4 import udiYoWaterMeterController
from udiYoWaterMeterMultiControllerV4 import udiYoWaterMeterMulti, udiYoSubWaterMeter
from udiYoWaterMeterOnlyV4 import udiYoWaterMeterOnly
from udiYoSprinklerV4 import udiYoSprinkler
from udiYoSprinkler2V4 import udiYoSprinkler2
from udiYoLock_V4 import udiYoLock, udiYoLockV2
from udiYoSirenV4 import udiYoSiren
from udiYoGarageDoorCtrlV4 import udiYoGarageDoor, STATE_OPEN
from udiYoGarageFingerCtrlV4 import udiYoGarageFinger
from udiYoDoorSensorV4 import udiYoDoorSensor
from udiYoMotionSensorV4 import udiYoMotionSensor
from udiYoLeakSensorV4 import udiYoLeakSensor
from udiYoVibrationSensorV4 import udiYoVibrationSensor
from udiYoCOSmokeSensorV4 import udiYoCOSmokeSensor
from udiYoTHsensorV4 import udiYoTHsensor
from udiYoSoilSensorV4 import udiYoSoilSensor
from udiYoPowerFailV4 import udiYoPowerFailSenor
from udiYoWaterDeptV4 import udiYoWaterDept
from udiYoHubV4 import udiYoBatteryHub, udiYoHub
from udiYoInfraredRemoterV4 import udiYoInfraredRemoter
from udiYoSmartRemoterV4 import udiYoSmartRemoter, udiRemoteKey


ALL_MIGRATED_CLASSES = [
    udiYoDimmer,
    udiYoOutlet,
    udiYoMultiOutlet,
    udiYoSubOutlet,
    udiYoSubUSB,
    udiYoManipulator,
    udiYoThermostat,
    udiYoThermostatProperties,
    udiYoSpeakerHub,
    udiYoWaterMeterController,
    udiYoWaterMeterMulti,
    udiYoSubWaterMeter,
    udiYoWaterMeterOnly,
    udiYoSprinkler,
    udiYoSprinkler2,
    udiYoLock,
    udiYoLockV2,
    udiYoSiren,
    udiYoGarageDoor,
    udiYoGarageFinger,
    udiYoDoorSensor,
    udiYoMotionSensor,
    udiYoLeakSensor,
    udiYoVibrationSensor,
    udiYoCOSmokeSensor,
    udiYoTHsensor,
    udiYoSoilSensor,
    udiYoPowerFailSenor,
    udiYoWaterDept,
    udiYoBatteryHub,
    udiYoHub,
    udiYoInfraredRemoter,
    udiYoSmartRemoter,
    udiRemoteKey,
]

SKIP_NODEDEFS = {'SETUP', 'YOIRCODE', 'YOSWITCH', 'YOSWITCHPWR', 'YOSWITCHBAT', 'YOSWITCHNOLED'}


class TestRetainProfileContract(unittest.TestCase):
    def test_nodedefs_xml_has_gv29_and_setretain_on_all_targets(self):
        root = ET.parse(os.path.join(REPO_ROOT, 'profile', 'nodedef', 'nodedefs.xml')).getroot()
        target_count = 0
        switch_count = 0
        nls_prefixes = set()
        for nd in root.findall('.//nodeDef'):
            nid = nd.get('id')
            nls = nd.get('nls')
            sts = {s.get('id'): s.get('editor') for s in nd.findall('.//st')}
            accepts = {c.get('id') for c in nd.findall('.//cmds/accepts//cmd')}
            if nid.startswith('YOSWITCH'):
                switch_count += 1
                self.assertEqual(sts.get('GV10'), 'RETAINMODE', f'{nid} missing GV10=RETAINMODE')
                self.assertIn('SETRETAIN', accepts, f'{nid} missing SETRETAIN')
            elif nid not in SKIP_NODEDEFS and 'SCH' not in nid:
                target_count += 1
                self.assertEqual(sts.get('GV29'), 'RETAINMODE', f'{nid} missing GV29=RETAINMODE')
                self.assertIn('SETRETAIN', accepts, f'{nid} missing SETRETAIN')
                nls_prefixes.add(nls)
        self.assertEqual(switch_count, 4)
        self.assertEqual(target_count, 53)
        self.assertEqual(len(nls_prefixes), 32)

        nls_keys = set()
        with open(os.path.join(REPO_ROOT, 'profile', 'nls', 'en_us.txt'), 'r', encoding='utf-8') as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith('#') and '=' in s:
                    nls_keys.add(s.split('=', 1)[0].strip())
        for nls in nls_prefixes:
            self.assertIn(f'ST-{nls}-GV29-NAME', nls_keys)
            self.assertIn(f'CMD-{nls}-SETRETAIN-NAME', nls_keys)

    def test_dynamic_profile_data_matches_targets(self):
        gv29_nds = [
            nd for nd in dynamic_profile_data.DYNAMIC_NODEDEFS
            if any(p.get('id') == 'GV29' and p.get('editor') == 'RETAINMODE' for p in nd.get('properties', []))
        ]
        setretain_nds = [
            nd for nd in dynamic_profile_data.DYNAMIC_NODEDEFS
            if any(c.get('id') == 'SETRETAIN' for c in nd.get('cmds', {}).get('accepts', []))
        ]
        self.assertEqual(len(dynamic_profile_data.DYNAMIC_NODEDEFS), 74)
        self.assertEqual(len(gv29_nds), 53)
        self.assertEqual(len(setretain_nds), 57)

    def test_dynamic_profile_chunks_fit_under_limit(self):
        class MockController:
            temp_unit = 1
            water_unit = 0
            deviceList = [
                {'type': 'THSensor'}, {'type': 'Switch'}, {'type': 'Outlet'},
                {'type': 'MultiOutlet'}, {'type': 'Dimmer'}, {'type': 'SpeakerHub'},
                {'type': 'LeakSensor'}, {'type': 'MotionSensor'}, {'type': 'DoorSensor'},
                {'type': 'Manipulator'}, {'type': 'Thermostat'}, {'type': 'LockV2'},
                {'type': 'WaterMeterController'}, {'type': 'SprinklerV2'},
            ]
        pruned = udiDynamicProfile.get_dynamic_profile_payload(controller=MockController(), active_only=True)
        chunks = udiDynamicProfile.split_dynamic_profile_payload(pruned)
        self.assertGreaterEqual(len(chunks), 1)
        for ch in chunks:
            wire_bytes = udiDynamicProfile._measure_wire_profile_bytes(ch)
            self.assertLessEqual(wire_bytes, udiDynamicProfile.MAX_SAFE_PROFILE_BYTES)
            self.assertLess(wire_bytes, 32768)

    def test_all_migrated_classes_expose_retain_interface(self):
        for cls in ALL_MIGRATED_CLASSES:
            drv_ids = {d['driver'] for d in cls.drivers}
            self.assertIn('GV29', drv_ids, f'{cls.__name__} missing GV29 in drivers')
            self.assertIn('SETRETAIN', cls.commands, f'{cls.__name__} missing SETRETAIN in commands')
            for method_name in ('refresh_retain_driver', 'set_retain_mode', 'persist_state', 'apply_retained_state'):
                self.assertTrue(callable(getattr(cls, method_name, None)), f'{cls.__name__} missing {method_name}')
        self.assertIn('GV29', {d['driver'] for d in udiRemoteKey.single_press_drivers})


class TestRetainBehaviors(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_cwd = os.getcwd()
        os.chdir(self.tmpdir.name)
        self.state_dir_patch = patch.object(
            udiNodeState,
            'STATE_DIR',
            os.path.join(self.tmpdir.name, 'state'),
        )
        self.state_dir_patch.start()

    def tearDown(self):
        self.state_dir_patch.stop()
        os.chdir(self.orig_cwd)
        self.tmpdir.cleanup()

    def test_dimmer_active_restore_and_blink_recovery(self):
        node, poly, _ = create_test_node(udiYoDimmer, model_name='YS5710', dev_type='Dimmer', address='dim01')
        node.set_retain_mode({'value': 4})  # all
        node.yoDimmer = MagicMock()
        node.yoDimmer.check_system_online.return_value = True
        node.yoDimmer.get_data.side_effect = lambda k, *a: {
            ('state',): 'on', ('brightness',): 72, ('status', 'led'): 'off'
        }.get((k, *a))
        node.persist_state(power='on', brightness=72, led_status=0)

        # Simulate power loss restoring device to off/brightness 10/led on
        node.yoDimmer.get_data.side_effect = lambda k, *a: {
            ('state',): 'off', ('brightness',): 10, ('status', 'led'): 'on'
        }.get((k, *a))
        node.yoDimmer.setBrightness.reset_mock()
        node.yoDimmer.set_attributes.reset_mock()
        self.assertTrue(node.apply_retained_state(reason='startup'))
        node.yoDimmer.setBrightness.assert_called_once_with(72)
        node.yoDimmer.set_attributes.assert_called_once_with({'led': {'status': 'off'}})

    def test_outlet_passive_and_active_restore(self):
        node, poly, _ = create_test_node(udiYoOutlet, model_name='YS6803', dev_type='Outlet', address='out01')
        self.assertIn('GV29', {d['driver'] for d in node.drivers})
        node.set_retain_mode({'value': 3})  # state
        node.persist_state(power='on', on_delay=5)
        node.yoOutlet = MagicMock()
        node.yoOutlet.check_system_online.return_value = True
        node.yoOutlet.get_data.return_value = 'closed'
        self.assertTrue(node.apply_retained_state(reason='reconnect'))
        node.yoOutlet.setState.assert_called_once_with('open')

    def test_multi_outlet_children_restore_via_parent(self):
        poly = MockPolyglot()
        mock_dev = MagicMock()
        mock_dev.getMultiOutPortState.return_value = 'OFF'
        mock_dev.getMultiOutUsbState.return_value = 'OFF'
        with patch.object(udiYoSubOutlet, 'wait_for_node_done', return_value=None):
            sub_o = udiYoSubOutlet(poly, 'mo01', 'mo01_o0', 'Outlet-1', 0, mock_dev)
        with patch.object(udiYoSubUSB, 'wait_for_node_done', return_value=None):
            sub_u = udiYoSubUSB(poly, 'mo01', 'mo01_u0', 'USB-0', 0, mock_dev)
        sub_o.node = MagicMock()
        sub_u.node = MagicMock()
        sub_o.set_retain_mode({'value': 3})
        sub_u.set_retain_mode({'value': 3})
        sub_o.persist_state(power='on')
        sub_u.persist_state(power='on')

        self.assertTrue(sub_o.apply_retained_state(reason='startup'))
        self.assertTrue(sub_u.apply_retained_state(reason='startup'))
        mock_dev.setMultiOutState.assert_called_once_with(0, 'ON')
        mock_dev.setUsbState.assert_called_once_with(0, 'ON')

    def test_manipulator_and_water_meter_valve_restore(self):
        manip, _, _ = create_test_node(udiYoManipulator, model_name='YS5001', dev_type='Manipulator', address='man01')
        manip.set_retain_mode({'value': 3})
        manip.persist_state(valve='closed')
        manip.yoManipulator = MagicMock()
        manip.yoManipulator.check_system_online.return_value = True
        manip.yoManipulator.get_data.return_value = 'open'
        self.assertTrue(manip.apply_retained_state(reason='startup'))
        manip.yoManipulator.setState.assert_called_once_with('closed')

        wm, _, _ = create_test_node(udiYoWaterMeterController, model_name='YS5008', dev_type='WaterMeterController', address='wm01')
        wm.set_retain_mode({'value': 3})
        wm.persist_state(valve='closed')
        wm.yoWaterCtrl = MagicMock()
        wm.yoWaterCtrl.check_system_online.return_value = True
        wm.yoWaterCtrl.get_data.return_value = 'open'
        self.assertTrue(wm.apply_retained_state(reason='startup'))
        wm.yoWaterCtrl.setValveState.assert_called_once_with('closed')

    def test_thermostat_and_properties_active_restore(self):
        poly = MockPolyglot()
        yo_access = MockYoAccess(temp_unit=0, water_unit=0)
        dev_info = {
            'modelName': 'YS4003',
            'name': 'TestThermostat',
            'type': 'Thermostat',
            'deviceId': 'd88b4c01000001',
            'token': 'mock_token',
        }
        with patch.object(
            udiYoThermostat,
            'wait_for_node_done',
            lambda self: setattr(self, 'sub_nodes_ready', True),
        ):
            tstat = udiYoThermostat(poly, 'th01', 'th01', 'TestThermostat', yo_access, dev_info)
        tstat.node_ready = True
        tstat.system_ready = True
        tstat.configDone = True
        tstat.node = MagicMock()
        tstat.set_retain_mode({'value': 4})  # all
        tstat.persist_state(mode='heat', fan='auto', sche='hold', low_temp_c=21.0, high_temp_c=24.0, eco_mode='off')
        tstat.yoThermostat = MagicMock()
        tstat.yoThermostat.check_system_online.return_value = True
        tstat.yoThermostat.get_data.side_effect = lambda k, *a: {
            ('mode', 'state'): 'off',
            ('fan', 'state'): 'on',
            ('sche', 'state'): 'run',
            ('lowTemp', 'state'): 18.0,
            ('highTemp', 'state'): 26.0,
            ('mode', 'eco'): 'on',
        }.get((k, *a))
        self.assertTrue(tstat.apply_retained_state(reason='startup'))
        tstat.yoThermostat.setMode.assert_called_once_with('heat')
        tstat.yoThermostat.setFan.assert_called_once_with('auto')
        tstat.yoThermostat.setScheduleMode.assert_called_once_with('hold')
        tstat.yoThermostat.setLowTemp.assert_called_once_with(21.0)
        tstat.yoThermostat.setHighTemp.assert_called_once_with(24.0)
        tstat.yoThermostat.setECO.assert_called_once_with(mode='off', lowTemp=None, highTemp=None)

        with patch.object(udiYoThermostatProperties, 'wait_for_node_done', return_value=None):
            props = udiYoThermostatProperties(poly, 'th01', 'th01_tpr', 'Props', tstat)
        props.node = MagicMock()
        props.set_retain_mode({'value': 2})  # params
        props._retained_props = {'mute': True, 'menuLock': False}
        props.persist_state(force=True)
        tstat.yoThermostat.get_data.side_effect = lambda k, *a: {'mute': False, 'menuLock': False} if k == 'properties' else None
        self.assertTrue(props.apply_retained_state(reason='startup'))
        tstat.yoThermostat.setProperties.assert_called_once_with(mute=True)

    def test_speakerhub_restores_mute_and_beep_without_playing(self):
        hub, _, _ = create_test_node(udiYoSpeakerHub, model_name='YS1604', dev_type='SpeakerHub', address='spk01')
        hub.set_retain_mode({'value': 2})  # params
        hub.mute = True
        hub.beepEnabled = False
        hub.persist_state(force=True)
        hub.yoSpeakerHub = MagicMock()
        hub.yoSpeakerHub.check_system_online.return_value = True
        hub.yoSpeakerHub.mute = False
        hub.yoSpeakerHub.beepEnabled = True
        self.assertTrue(hub.apply_retained_state(reason='startup'))
        hub.yoSpeakerHub.setMute.assert_called_once_with(True)
        hub.yoSpeakerHub.setBeepEnable.assert_called_once_with(False)
        hub.yoSpeakerHub.playAudio.assert_not_called()

    def test_lock_only_restores_in_state_or_all_mode(self):
        lock, _, _ = create_test_node(udiYoLockV2, model_name='YS7606', dev_type='LockV2', address='lk01')
        lock.yoLock = MagicMock()
        lock.yoLock.check_system_online.return_value = True
        lock.yoLock.get_data.return_value = 'unlocked'
        lock.persist_state(lock='locked')

        # Default passive mode MUST NOT actuate lock
        self.assertFalse(lock.apply_retained_state(reason='startup'))
        lock.yoLock.setState.assert_not_called()

        # Opt-in state mode restores lock
        lock.set_retain_mode({'value': 3})
        self.assertTrue(lock.apply_retained_state(reason='startup'))
        lock.yoLock.setState.assert_called_once_with('LOCK')

    def test_leak_sensor_and_water_depth_param_restore(self):
        leak, _, _ = create_test_node(udiYoLeakSensor, model_name='YS7903', dev_type='LeakSensor', address='leak01')
        leak.set_retain_mode({'value': 2})
        leak.persist_state(beep=False)
        leak.yoLeakSensor = MagicMock()
        leak.yoLeakSensor.check_system_online.return_value = True
        leak.yoLeakSensor.get_data.return_value = True
        self.assertTrue(leak.apply_retained_state(reason='startup'))
        leak.yoLeakSensor.setAttributes.assert_called_once_with({'beep': False})

        wd, _, _ = create_test_node(udiYoWaterDept, model_name='YS7905', dev_type='WaterDepthSensor', address='wd01')
        wd.set_retain_mode({'value': 2})
        wd.persist_state(low_alarm=100, high_alarm=800)
        wd.yoWaterDept = MagicMock()
        wd.yoWaterDept.check_system_online.return_value = True
        wd.yoWaterDept.get_data.side_effect = lambda k, *a: 50 if k == 'low' else 900
        self.assertTrue(wd.apply_retained_state(reason='startup'))
        wd.yoWaterDept.setAttributes.assert_called_once_with({'low': 100, 'high': 800})

    def test_safety_nodes_never_actuate_in_all_mode(self):
        gdoor, _, _ = create_test_node(udiYoGarageDoor, model_name='YS4906', dev_type='GarageDoor', address='gd01')
        gdoor.set_retain_mode({'value': 4})
        gdoor.persist_state(travel_time=22, door_state=STATE_OPEN)
        gdoor.yoDoorControl = MagicMock()
        self.assertFalse(gdoor.apply_retained_state(reason='startup'))
        gdoor.yoDoorControl.toggleDevice.assert_not_called()

        gfin, _, _ = create_test_node(udiYoGarageFinger, model_name='YS4908', dev_type='Finger', address='gf01')
        gfin.set_retain_mode({'value': 4})
        gfin.persist_state(travel_time=18, door_state=STATE_OPEN)
        gfin.yoDoorControl = MagicMock()
        self.assertFalse(gfin.apply_retained_state(reason='reconnect'))
        gfin.yoDoorControl.toggleDevice.assert_not_called()

        siren, _, _ = create_test_node(udiYoSiren, model_name='YS7103', dev_type='Siren', address='sr01')
        siren.set_retain_mode({'value': 4})
        siren.yoSiren = MagicMock()
        self.assertFalse(siren.apply_retained_state(reason='startup'))
        siren.yoSiren.setState.assert_not_called()

        spr2, _, _ = create_test_node(udiYoSprinkler2, model_name='YS4103', dev_type='SprinklerV2', address='sp01')
        spr2.set_retain_mode({'value': 4})
        spr2.persist_state(water_mode='manual', manual_method='duration', manual_amount=15)
        spr2.yoSprinkler = MagicMock()
        spr2.yoSprinkler.check_system_online.return_value = True
        self.assertTrue(spr2.apply_retained_state(reason='startup'))
        spr2.yoSprinkler.setDevice.assert_not_called()
        spr2.yoSprinkler.setAttributes.assert_called_once_with({'params': {'manualWater': {'type': 'duration', 'value': 15}}})

    def test_sensor_and_remotekey_passive_restore_and_shutdown_flush(self):
        door, poly, _ = create_test_node(udiYoDoorSensor, model_name='YS7704', dev_type='DoorSensor', address='dr01')
        door.my_setDriver('ST', 1, 25)
        door.my_setDriver('GV2', 2, 25)
        door.cmd_state = 2
        door.persist_state(force=True)

        # New instance restores driver & cmd_state passively
        door2, _, _ = create_test_node(udiYoDoorSensor, model_name='YS7704', dev_type='DoorSensor', address='dr01')
        self.assertEqual(door2.cmd_state, 2)
        self.assertTrue(door2.has_retained_driver('ST'))

        # udiRemoteKey mirrors cmd_struct
        rpoly = MockPolyglot()
        with patch.object(udiRemoteKey, 'wait_for_node_done', return_value=None):
            rk = udiRemoteKey(rpoly, 'sr01', 'sr01key0', 'Key 1', 0)
        rk.node = MagicMock()
        rk.short_cmdtype({'value': 3})
        saved = udiNodeState.load_node_state(rk)
        self.assertEqual(saved['params'].get('short_press'), 3)

        # save_all_node_states flushes all live nodes
        rpoly.nodes['dr01'] = door2
        flushed = udiNodeState.save_all_node_states(rpoly)
        self.assertGreaterEqual(flushed, 1)


if __name__ == '__main__':
    unittest.main()
