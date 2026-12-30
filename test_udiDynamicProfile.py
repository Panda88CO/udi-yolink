#!/usr/bin/env python3
"""
Unit test harness for dynamic profile generation, driver name resolution,
and deferred profile loading in udi-yolink.
"""
import sys
import unittest
from unittest.mock import MagicMock, patch
import ast
import glob
import os
import json
import xml.etree.ElementTree as ET

# Ensure mock dependencies exist if running in an environment without them installed
for mod in [
    'dateutil', 'dateutil.tz', 'dateutil.parser',
    'requests', 'paho', 'paho.mqtt', 'paho.mqtt.client'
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
    sys.modules['udi_interface'] = mock_udi

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import udiDynamicProfile
import udiYolinkLib


class TestDynamicProfileGeneration(unittest.TestCase):
    """Test dynamic JSON profile payload generation."""

    def test_dynamic_profile_payload_structure(self):
        payload = udiDynamicProfile.get_dynamic_profile_payload()
        self.assertNotIn('delete', payload)
        self.assertIn('editors', payload)
        self.assertIn('nodedefs', payload)
        self.assertIn('linkdefs', payload)

        # Optional delete section can be provided if explicitly requested
        custom_delete = {'editors': ['OLD_EDITOR']}
        del_payload = udiDynamicProfile.get_dynamic_profile_payload(delete=custom_delete)
        self.assertIn('delete', del_payload)
        self.assertEqual(del_payload['delete'], custom_delete)

    def test_dynamic_editors_content(self):
        editors = udiDynamicProfile.get_dynamic_profile_editors()
        self.assertGreaterEqual(len(editors), 100)
        # Check an editor with enum translations
        connect_ed = next((e for e in editors if e.get('id') == 'CONNECT'), None)
        self.assertIsNotNone(connect_ed)
        self.assertTrue(len(connect_ed.get('ranges', [])) > 0)
        self.assertIn('names', connect_ed['ranges'][0])

        retain_ed = next((e for e in editors if e.get('id') == 'RETAINMODE'), None)
        self.assertIsNotNone(retain_ed)
        self.assertEqual(retain_ed['ranges'][0]['names'].get('4'), 'State and Params')

        for ed in editors:
            for r in ed.get('ranges', []):
                for k, label in (r.get('names') or {}).items():
                    for bad_ch in ('&', '<', '>'):
                        self.assertNotIn(
                            bad_ch,
                            str(label),
                            f"Editor {ed.get('id')} key {k} label {label!r} contains XML-unsafe char {bad_ch!r}",
                        )

    def test_dynamic_nodedefs_content(self):
        nodedefs_unified = udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=False)
        self.assertEqual(len(nodedefs_unified), 59)
        # All variant IDs should be excluded
        unified_ids = {nd['id'] for nd in nodedefs_unified}
        for var_id in udiDynamicProfile.VARIANT_TO_BASE_NODEDEF:
            self.assertNotIn(var_id, unified_ids)

        # Full profile with variants retained
        nodedefs_all = udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=True)
        self.assertEqual(len(nodedefs_all), 74)

        # Check setup nodeDef
        setup_nd = next((nd for nd in nodedefs_unified if nd.get('id') == 'SETUP'), None)
        self.assertIsNotNone(setup_nd)
        self.assertEqual(setup_nd.get('name'), 'YoLink Setup')
        st_prop = next((p for p in setup_nd.get('properties', []) if p.get('id') == 'ST'), None)
        self.assertIsNotNone(st_prop)
        self.assertEqual(st_prop.get('name'), 'Node Server')

        # Check yowatermeterSub has full properties
        sub_nd = next((nd for nd in nodedefs_unified if nd.get('id') == 'YOWATERMETERSUB'), None)
        self.assertIsNotNone(sub_nd)
        sub_prop_ids = {p['id'] for p in sub_nd.get('properties', [])}
        self.assertIn('GV22', sub_prop_ids)
        self.assertIn('GV28', sub_prop_ids)
        self.assertIn('GV20', sub_prop_ids)

    def test_dynamic_nodedefs_parameters_have_valid_ids(self):
        """All command parameters in dynamic nodedefs must have non-empty alphanumeric string ID, editor, and name."""
        for nd in udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=True):
            for cmd in nd.get('cmds', {}).get('accepts', []):
                for p in cmd.get('parameters', []):
                    self.assertIn('id', p)
                    self.assertIsInstance(p['id'], str)
                    self.assertTrue(len(p['id']) > 0, f"Parameter ID empty in node {nd['id']} cmd {cmd['id']}")
                    self.assertTrue(p['id'].isalnum(), f"Parameter ID '{p['id']}' not alphanumeric in node {nd['id']} cmd {cmd['id']}")
                    self.assertIn('editor', p)
                    self.assertIn('name', p)
                    self.assertNotIn('init', p)

    def test_dynamic_editors_numeric_ranges(self):
        """All range min, max, prec values must be numbers (int/float), never strings."""
        for ed in udiDynamicProfile.get_dynamic_profile_editors():
            for r in ed.get('ranges', []):
                for k in ['min', 'max']:
                    if k in r:
                        self.assertIsInstance(r[k], (int, float), f"{ed['id']} {k} must be numeric, got {type(r[k])}")
                if 'prec' in r:
                    self.assertIsInstance(r['prec'], int, f"{ed['id']} prec must be int, got {type(r['prec'])}")

    def test_sends_commands_have_valid_names(self):
        """Commands under 'sends' must include a non-empty 'name' attribute in dynamic profile."""
        expected_sensor_sends = {
            'YOMOTIONSENS': {'DON': 'Motion', 'DOF': 'No Motion'},
            'YOMOTIONSENSF': {'DON': 'Motion', 'DOF': 'No Motion'},
            'YODOORSENS': {'DON': 'Open', 'DOF': 'Closed'},
            'YOLEAKSENS': {'DON': 'Water Alert Detected', 'DOF': 'Normal'},
            'YOLEAKSENSF': {'DON': 'Water Alert Detected', 'DOF': 'Normal'},
            'YOVIBRASENS': {'DON': 'Vibration Detected', 'DOF': 'Normal'},
            'YOVIBRASENSF': {'DON': 'Vibration Detected', 'DOF': 'Normal'},
            'YOCOSMOKESENS': {'DON': 'Alert Detected', 'DOF': 'Normal'},
            'YOCOSMOKESENSF': {'DON': 'Alert Detected', 'DOF': 'Normal'},
            'SETUP': {'DON': 'Heart Beat On', 'DOF': 'Heart Beat Off'},
        }

        dynamic_nds = udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=True)
        by_id = {nd['id']: nd for nd in dynamic_nds}
        for nd in dynamic_nds:
            for cmd in nd.get('cmds', {}).get('sends', []):
                self.assertIn('name', cmd, f"Nodedef '{nd['id']}' send command '{cmd['id']}' missing 'name'")
                self.assertIsInstance(cmd['name'], str)
                self.assertTrue(len(cmd['name']) > 0, f"Nodedef '{nd['id']}' send command '{cmd['id']}' has empty 'name'")

        for nid, expected_map in expected_sensor_sends.items():
            self.assertIn(nid, by_id)
            actual_map = {c['id']: c['name'] for c in by_id[nid].get('cmds', {}).get('sends', [])}
            self.assertEqual(actual_map, expected_map, f"Nodedef '{nid}' sends mismatch")

        # Also verify XML parsing path produces identical sends names
        orig_dynamic = udiDynamicProfile.DYNAMIC_NODEDEFS
        orig_cache = udiDynamicProfile._raw_nodedefs_cache
        try:
            udiDynamicProfile.DYNAMIC_NODEDEFS = None
            udiDynamicProfile._raw_nodedefs_cache = None
            xml_nds = {nd['id']: nd for nd in udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=True)}
            for nid, expected_map in expected_sensor_sends.items():
                actual_map = {c['id']: c['name'] for c in xml_nds[nid].get('cmds', {}).get('sends', [])}
                self.assertEqual(actual_map, expected_map, f"XML-parsed '{nid}' sends mismatch")
        finally:
            udiDynamicProfile.DYNAMIC_NODEDEFS = orig_dynamic
            udiDynamicProfile._raw_nodedefs_cache = orig_cache

    def test_server_json_manifest_valid(self):
        """server.json must be a valid manifest with profile_version."""
        import json
        manifest_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'server.json')
        self.assertTrue(os.path.exists(manifest_path), "server.json must exist")
        with open(manifest_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        self.assertIn('name', data)
        self.assertIn('profile_version', data)
        self.assertTrue(len(data['profile_version']) > 0)
        self.assertIn('executable', data)

    def test_dynamic_editors_fahrenheit_and_gallons(self):
        editors = udiDynamicProfile.get_dynamic_profile_editors(temp_unit=1, water_unit=0)
        by_id = {e['id']: e for e in editors}

        # Temperature editors parameterized to Fahrenheit (UOM 17), single UOM (no UOM 25)
        self.assertEqual(by_id['CELSIUS']['ranges'][0]['uom'], '17')
        self.assertEqual(by_id['CELSIUS']['ranges'][0]['max'], 221)
        self.assertEqual(len(by_id['CELSIUS']['ranges']), 1)
        self.assertEqual(by_id['FARENHEIT']['ranges'][0]['uom'], '17')
        self.assertEqual(len(by_id['FARENHEIT']['ranges']), 1)
        self.assertEqual(by_id['CELSIUSSET']['ranges'][0]['uom'], '17')
        self.assertEqual(by_id['CELSIUSSET']['ranges'][0]['min'], 40)
        self.assertEqual(by_id['ECOSET']['ranges'][0]['uom'], '17')
        self.assertEqual(by_id['ECOSET']['ranges'][0]['max'], 9)

        # Water editors parameterized to Gallons (UOM 69), single UOM (no UOM 25)
        self.assertEqual(by_id['LITER']['ranges'][0]['uom'], '69')
        self.assertEqual(len(by_id['LITER']['ranges']), 1)
        self.assertEqual(by_id['GALLON']['ranges'][0]['uom'], '69')
        self.assertEqual(len(by_id['GALLON']['ranges']), 1)
        self.assertEqual(by_id['LITERSET']['ranges'][0]['uom'], '69')
        self.assertEqual(by_id['LEAKLIMIT']['ranges'][0]['uom'], '69')
        self.assertEqual(len(by_id['LEAKLIMIT']['ranges']), 1)
        self.assertEqual(by_id['FLOW']['ranges'][0]['uom'], '69')
        self.assertEqual(by_id['FLOW']['ranges'][0]['max'], 10000000)
        self.assertEqual(len(by_id['FLOW']['ranges']), 1)

    def test_dynamic_editors_celsius_and_liters(self):
        editors = udiDynamicProfile.get_dynamic_profile_editors(temp_unit=0, water_unit=3)
        by_id = {e['id']: e for e in editors}

        # Temperature editors parameterized to Celsius (UOM 4), single UOM
        self.assertEqual(by_id['CELSIUS']['ranges'][0]['uom'], '4')
        self.assertEqual(by_id['CELSIUS']['ranges'][0]['max'], 105)
        self.assertEqual(len(by_id['CELSIUS']['ranges']), 1)
        self.assertEqual(by_id['FARENHEIT']['ranges'][0]['uom'], '4')
        self.assertEqual(len(by_id['FARENHEIT']['ranges']), 1)
        self.assertEqual(by_id['CELSIUSSET']['ranges'][0]['uom'], '4')
        self.assertEqual(by_id['CELSIUSSET']['ranges'][0]['max'], 38)
        self.assertEqual(by_id['ECOSET']['ranges'][0]['uom'], '4')
        self.assertEqual(by_id['ECOSET']['ranges'][0]['max'], 5)

        # Water editors parameterized to Liters (UOM 35), single UOM
        self.assertEqual(by_id['LITER']['ranges'][0]['uom'], '35')
        self.assertEqual(len(by_id['LITER']['ranges']), 1)
        self.assertEqual(by_id['GALLON']['ranges'][0]['uom'], '35')
        self.assertEqual(len(by_id['GALLON']['ranges']), 1)
        self.assertEqual(by_id['LITERSET']['ranges'][0]['uom'], '35')
        self.assertEqual(by_id['LITER']['ranges'][0]['max'], 10000000)
        self.assertEqual(by_id['LEAKLIMIT']['ranges'][0]['uom'], '35')
        self.assertEqual(len(by_id['LEAKLIMIT']['ranges']), 1)
        self.assertEqual(by_id['FLOW']['ranges'][0]['uom'], '35')
        self.assertEqual(by_id['FLOW']['ranges'][0]['max'], 10000000)
        self.assertEqual(len(by_id['FLOW']['ranges']), 1)

    def test_dynamic_editors_ccf_and_m3(self):
        ed_ccf = {e['id']: e for e in udiDynamicProfile.get_dynamic_profile_editors(water_unit=1)}
        self.assertEqual(ed_ccf['LITER']['ranges'][0]['uom'], '6')
        self.assertEqual(ed_ccf['GALLON']['ranges'][0]['uom'], '6')
        self.assertEqual(ed_ccf['LEAKLIMIT']['ranges'][0]['uom'], '6')
        self.assertEqual(ed_ccf['FLOW']['ranges'][0]['uom'], '6')
        self.assertEqual(ed_ccf['FLOW']['ranges'][0]['max'], 1000000)

        ed_m3 = {e['id']: e for e in udiDynamicProfile.get_dynamic_profile_editors(water_unit=2)}
        self.assertEqual(ed_m3['LITER']['ranges'][0]['uom'], '8')
        self.assertEqual(ed_m3['GALLON']['ranges'][0]['uom'], '8')
        self.assertEqual(ed_m3['LITER']['ranges'][0]['prec'], 2)
        self.assertEqual(ed_m3['LEAKLIMIT']['ranges'][0]['uom'], '8')
        self.assertEqual(ed_m3['FLOW']['ranges'][0]['uom'], '8')
        self.assertEqual(ed_m3['FLOW']['ranges'][0]['max'], 1000000)

    def test_dynamic_profile_payload_resolves_controller_units(self):
        mock_controller = MagicMock()
        mock_controller.temp_unit = 1  # Fahrenheit
        mock_controller.water_unit = 3  # Liters

        payload = udiDynamicProfile.get_dynamic_profile_payload(controller=mock_controller)
        by_id = {e['id']: e for e in payload['editors']}
        self.assertEqual(by_id['CELSIUS']['ranges'][0]['uom'], '17')
        self.assertEqual(by_id['LITER']['ranges'][0]['uom'], '35')
        self.assertEqual(len(payload['nodedefs']), 59)

    def test_normalize_units(self):
        # Temp unit normalizer
        self.assertEqual(udiDynamicProfile.normalize_temp_unit(None), 0)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit(0), 0)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit(1), 1)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit('0'), 0)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit('1'), 1)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit('C'), 0)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit('Celsius'), 0)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit('F'), 1)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit('Fahrenheit'), 1)
        self.assertEqual(udiDynamicProfile.normalize_temp_unit('unknown'), 0)

        # Water unit normalizer
        self.assertEqual(udiDynamicProfile.normalize_water_unit(None), 0)
        self.assertEqual(udiDynamicProfile.normalize_water_unit(0), 0)
        self.assertEqual(udiDynamicProfile.normalize_water_unit(1), 1)
        self.assertEqual(udiDynamicProfile.normalize_water_unit(2), 2)
        self.assertEqual(udiDynamicProfile.normalize_water_unit(3), 3)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('0'), 0)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('1'), 1)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('2'), 2)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('3'), 3)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('G'), 0)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('Gallon'), 0)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('C'), 1)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('CCF'), 1)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('M'), 2)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('m3'), 2)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('L'), 3)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('Liter'), 3)
        self.assertEqual(udiDynamicProfile.normalize_water_unit('invalid'), 0)


class TestDriverNameResolution(unittest.TestCase):
    """Test resolution and application of driver display names."""

    def test_profile_driver_names_mapping(self):
        names = udiDynamicProfile.get_profile_driver_names()
        self.assertGreaterEqual(len(names), 700)
        # Verify key nodes
        self.assertEqual(names.get(('SETUP', 'ST')), 'Node Server')
        self.assertEqual(names.get(('SETUP', 'GV1')), 'Status')
        self.assertEqual(names.get(('SETUP', 'TIME')), 'LastPoll Time')
        self.assertEqual(names.get(('YOSWITCH', 'ST')), 'Switch State')
        self.assertEqual(names.get(('YODOORSENS', 'ST')), 'Door State')

    def test_apply_profile_driver_names_basic(self):
        class DummyNode:
            id = 'YODOORSENS'
            drivers = [
                {'driver': 'ST', 'value': 0, 'uom': 25},
                {'driver': 'GV1', 'value': 99, 'uom': 25},
            ]

        node = DummyNode()
        udiDynamicProfile.apply_profile_driver_names(node)

        st = next(d for d in node.drivers if d['driver'] == 'ST')
        gv1 = next(d for d in node.drivers if d['driver'] == 'GV1')
        self.assertEqual(st['name'], 'Door State')
        self.assertEqual(gv1['name'], 'Sensor Battery Level')

    def test_apply_profile_driver_names_isolates_instances(self):
        class DummyClass:
            id = 'YOSWITCH'
            drivers = [
                {'driver': 'ST', 'value': 99, 'uom': 25},
            ]

        inst1 = DummyClass()
        inst2 = DummyClass()

        udiDynamicProfile.apply_profile_driver_names(inst1, 'YOSWITCH')
        self.assertIsNot(inst1.drivers, DummyClass.drivers)
        self.assertIsNot(inst2.drivers, inst1.drivers)

    def test_apply_profile_driver_names_variant_overrides(self):
        class DummyThermostat:
            id = 'YOTHERMOSTAT'
            drivers = [
                {'driver': 'ST', 'value': 0, 'uom': 4},
                {'driver': 'CLISPC', 'value': 22, 'uom': 4},
            ]

        c_node = DummyThermostat()
        udiDynamicProfile.apply_profile_driver_names(c_node, 'YOTHERMOSTAT')

        f_node = DummyThermostat()
        f_node.id = 'YOTHERMOSTATF'
        udiDynamicProfile.apply_profile_driver_names(f_node, 'YOTHERMOSTATF')

        self.assertEqual(c_node.drivers[0]['name'], 'Temperature')
        self.assertEqual(f_node.drivers[0]['name'], 'Temperature')

    def test_driver_fallback_labels(self):
        class DummyNode:
            id = 'unknownNode'
            drivers = [
                {'driver': 'GV21', 'value': 0, 'uom': 25},
                {'driver': 'GV22', 'value': 0, 'uom': 25},
                {'driver': 'GV4', 'value': 0, 'uom': 119},
            ]

        node = DummyNode()
        udiDynamicProfile.apply_profile_driver_names(node)
        self.assertEqual(node.drivers[0]['name'], 'On Sec')
        self.assertEqual(node.drivers[1]['name'], 'Off Sec')
        self.assertEqual(node.drivers[2]['name'], 'Energy')

    def test_apply_profile_driver_names_dynamic_uom(self):
        class DummyTempNode:
            id = 'YOTHSENS'
            temp_unit = 1  # Fahrenheit
            drivers = [
                {'driver': 'CLITEMP', 'value': 0, 'uom': 4},
            ]

        f_node = DummyTempNode()
        udiDynamicProfile.apply_profile_driver_names(f_node)
        self.assertEqual(f_node.drivers[0]['uom'], 17)

        class DummyWaterNode:
            id = 'YOWATERMETERSUB'
            water_unit = 0  # Gallons
            drivers = [
                {'driver': 'GV1', 'value': 0, 'uom': 35},
                {'driver': 'GV2', 'value': 0, 'uom': 35},
            ]

        g_node = DummyWaterNode()
        udiDynamicProfile.apply_profile_driver_names(g_node)
        self.assertEqual(g_node.drivers[0]['uom'], 69)
        self.assertEqual(g_node.drivers[1]['uom'], 69)


class TestCodebaseDriverIntegrity(unittest.TestCase):
    """Test that all node classes in the codebase define 'name' on all drivers."""

    def test_all_node_classes_have_named_drivers(self):
        node_files = sorted(glob.glob('udiYo*.py') + glob.glob('udi-YoLink.py'))
        total_drivers = 0
        unnamed = []

        for f in node_files:
            if f in ('udiDynamicProfile.py', 'udiYolinkLib.py', 'dynamic_profile_data.py'):
                continue
            with open(f, 'r') as fp:
                tree = ast.parse(fp.read(), filename=f)

            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    for item in node.body:
                        if isinstance(item, ast.Assign):
                            for target in item.targets:
                                if isinstance(target, ast.Name) and target.id in ('drivers', 'single_press_drivers'):
                                    if isinstance(item.value, ast.List):
                                        for elt in item.value.elts:
                                            if isinstance(elt, ast.Dict):
                                                total_drivers += 1
                                                keys = [k.value for k in elt.keys if isinstance(k, ast.Constant)]
                                                if 'name' not in keys:
                                                    unnamed.append((f, node.name, keys))

        self.assertGreaterEqual(total_drivers, 430)
        self.assertEqual(unnamed, [], f"Found drivers without 'name': {unnamed}")


class TestDeferredProfileLoading(unittest.TestCase):
    """Test update_dynamic_profile deferral behavior."""

    def test_update_dynamic_profile_calls_updateJsonProfile(self):
        controller = MagicMock()
        controller.poly = MagicMock()
        controller.poly.updateJsonProfile = MagicMock()
        controller.poly.updateProfile = MagicMock()

        udiDynamicProfile.update_dynamic_profile(controller)

        self.assertGreaterEqual(controller.poly.updateJsonProfile.call_count, 1)
        for c in controller.poly.updateJsonProfile.call_args_list:
            args, _kwargs = c
            self.assertIsInstance(args[0], dict)
            self.assertIn('nodedefs', args[0])
            self.assertIn('editors', args[0])
            self.assertLessEqual(
                udiDynamicProfile._measure_wire_profile_bytes(args[0]),
                udiDynamicProfile.MAX_SAFE_PROFILE_BYTES,
            )
            self.assertEqual(args[1], {"waitResponse": True})
        # Static profile upload should NOT be called when dynamic JSON update succeeds
        controller.poly.updateProfile.assert_not_called()

    def test_update_dynamic_profile_refreshes_node_retain_driver_after_push(self):
        events = []

        class SwitchLikeNode:
            id = 'YOSWITCH'
            address = 'sw_post'

            def refresh_retain_driver(self, force=True):
                events.append(('refresh_retain_driver', force))

        controller = MagicMock()
        controller.poly = MagicMock()
        controller.poly.getNodes.return_value = {'sw_post': SwitchLikeNode()}
        controller.poly.updateJsonProfile.side_effect = lambda *_args, **_kwargs: events.append(('updateJsonProfile',))

        udiDynamicProfile.update_dynamic_profile(controller)

        self.assertIn(('updateJsonProfile',), events)
        self.assertIn(('refresh_retain_driver', True), events)
        last_push_idx = max(i for i, e in enumerate(events) if e[0] == 'updateJsonProfile')
        refresh_idx = events.index(('refresh_retain_driver', True))
        self.assertGreater(refresh_idx, last_push_idx)

    def test_update_dynamic_profile_fallback_on_json_error(self):
        controller = MagicMock()
        controller.poly = MagicMock()
        controller.poly.updateJsonProfile.side_effect = Exception("updateJsonProfile unsupported")
        controller.poly.updateProfile = MagicMock()

        udiDynamicProfile.update_dynamic_profile(controller)

        controller.poly.updateProfile.assert_called_once()

    def test_update_dynamic_profile_fallback_when_pruned_exceeds_safe_limit(self):
        """When an atomic entry exceeds MAX_SAFE_PROFILE_BYTES (28KB / 32KB ceiling), fall back directly to updateProfile."""
        controller = MagicMock()
        controller.poly = MagicMock()
        controller.poly.updateJsonProfile = MagicMock()
        controller.poly.updateProfile = MagicMock()

        with patch.object(udiDynamicProfile, 'get_active_nodedef_ids', return_value={'SETUP', 'YOTHSENS'}), \
             patch.object(udiDynamicProfile, 'get_dynamic_profile_payload') as mock_payload:
            # Return a payload with an oversized single editor > 28KB
            mock_payload.return_value = {'nodedefs': [{'id': 'BIG'}], 'editors': [{'id': 'ED', 'desc': 'x' * 65000}]}
            udiDynamicProfile.update_dynamic_profile(controller)

        controller.poly.updateJsonProfile.assert_not_called()
        controller.poly.updateProfile.assert_called_once()

    def test_get_active_nodedef_ids_extraction(self):
        """Test exact extraction of active nodeDef IDs from live nodes without variant bloat."""
        controller = MagicMock()
        node_setup = MagicMock()
        node_setup.id = 'SETUP'
        node_th = MagicMock()
        node_th.id = 'YOTHSENS'
        node_sw = MagicMock()
        node_sw.id = 'YOSWITCH'
        controller.poly.getNodes.return_value = {
            'setup': node_setup,
            'th1': node_th,
            'sw1': node_sw,
        }
        controller.yolink_nodes = None
        controller.nodes_in_db = None
        controller.deviceList = None

        active_ids = udiDynamicProfile.get_active_nodedef_ids(controller)
        self.assertEqual(active_ids, {'SETUP', 'YOTHSENS', 'YOSWITCH'})
        self.assertNotIn('YOTHSENSF', active_ids)
        self.assertNotIn('YOSWITCHPWR', active_ids)
        self.assertNotIn('YOSCHEDULE', active_ids)

    def test_get_active_nodedef_ids_nodes_in_db_fallback(self):
        """When only SETUP is live, fall back to exact nodes_in_db nodeDefIds without expanding variants."""
        controller = MagicMock()
        node_setup = MagicMock()
        node_setup.id = 'SETUP'
        controller.poly.getNodes.return_value = {'setup': node_setup}
        controller.yolink_nodes = None
        controller.nodes_in_db = [
            {'address': 'setup', 'nodeDefId': 'SETUP'},
            {'address': 'wm1', 'nodeDefId': 'YOWATERMETERCTRL'},
            {'address': 'th1', 'nodeDefId': 'YOTHSENS'},
            {'address': 'sw1', 'nodeDefId': 'YOSWITCH'},
        ]
        controller.deviceList = [{'type': 'THSensor'}, {'type': 'WaterMeterController'}]

        active_ids = udiDynamicProfile.get_active_nodedef_ids(controller)
        self.assertEqual(active_ids, {'SETUP', 'YOWATERMETERCTRL', 'YOTHSENS', 'YOSWITCH'})
        self.assertNotIn('YOWATERMETERCTRLF', active_ids)
        self.assertNotIn('YOTHSENSF', active_ids)
        self.assertNotIn('YOSCHEDULESEC', active_ids)

    def test_get_active_nodedef_ids_devicelist_unit_aware(self):
        """When only deviceList is available, select matching temp and water variants only."""
        class LocalOnlyAccess:
            def __init__(self, t, w):
                self._t = t
                self._w = w
            def get_temp_unit(self):
                return self._t
            def get_water_unit(self):
                return self._w

        class DeviceListController:
            def __init__(self, t, w):
                self.poly = None
                self.yolink_nodes = None
                self.nodes_in_db = None
                self.yoAccess = None
                self.yoLocal = LocalOnlyAccess(t, w)
                self.deviceList = [
                    {'type': 'THSensor'},
                    {'type': 'WaterMeterController'},
                    {'type': 'WaterMeterMultiController'},
                    {'type': 'LockV2'},
                    {'type': 'SprinklerV2'},
                ]

        ids_cl = udiDynamicProfile.get_active_nodedef_ids(DeviceListController('C', 'Liter'))
        self.assertIn('YOTHSENS', ids_cl)
        self.assertNotIn('YOTHSENSF', ids_cl)
        self.assertIn('YOWATERMETERCTRL', ids_cl)
        self.assertNotIn('YOWATERMETERCTRLF', ids_cl)
        self.assertIn('YOWATERMETERSUB', ids_cl)
        self.assertNotIn('YOWATERMETERSUBG', ids_cl)
        self.assertIn('YOLOCKV2', ids_cl)
        self.assertNotIn('YOLOCK', ids_cl)
        self.assertIn('YOSPRINKLERV2', ids_cl)

        ids_fg = udiDynamicProfile.get_active_nodedef_ids(DeviceListController(1, 0))
        self.assertIn('YOTHSENSF', ids_fg)
        self.assertNotIn('YOTHSENS', ids_fg)
        self.assertIn('YOWATERMETERCTRLF', ids_fg)
        self.assertNotIn('YOWATERMETERCTRL', ids_fg)
        self.assertIn('YOWATERMETERSUBG', ids_fg)
        self.assertNotIn('YOWATERMETERSUB', ids_fg)

    def test_large_hybrid_installation_pruned_profile_under_60kb_with_liters(self):
        """28-nodeDef hybrid installation chunks cleanly under 28KB wire bytes and sends Liter FLOW editor."""
        user_nodedefs = [
            'SETUP', 'SMREMOTEKEYDUAL', 'YODIMMER', 'YODOORSENS', 'YOGARAGE', 'YOHUB',
            'YOHUBBAT', 'YOLOCKV2', 'YOMANIPU', 'YOMOTIONSENS', 'YOMSCHEDULE', 'YOMULTIOUT',
            'YOOUTLET', 'YOOUTLETPWR', 'YOSCHEDULE', 'YOSIREN', 'YOSMREMOTE', 'YOSPEAKERH',
            'YOSPRINKLERSCHEDULE', 'YOSPRINKLERV2', 'YOSUBOUT', 'YOSUBUSB', 'YOSWITCH',
            'YOTHSENS', 'YOTSENS', 'YOWATERMETERCTRL', 'YOWMLKSCHEDULE', 'YOWMVLSCHEDULE',
        ]
        live_nodes = {}
        for idx, nid in enumerate(user_nodedefs):
            n = MagicMock()
            n.id = nid
            live_nodes[f'addr_{idx}'] = n

        controller = MagicMock()
        controller.temp_unit = 0  # Celsius
        controller.water_unit = 3  # Liter
        controller.yoAccess.TtsMessages = None
        controller.poly.getNodes.return_value = live_nodes
        controller.nodes_in_db = [{'nodeDefId': nid} for nid in user_nodedefs]
        controller.deviceList = [
            {'type': 'THSensor'}, {'type': 'Switch'}, {'type': 'Outlet'},
            {'type': 'MultiOutlet'}, {'type': 'Dimmer'}, {'type': 'DoorSensor'},
            {'type': 'MotionSensor'}, {'type': 'GarageDoor'}, {'type': 'Hub'},
            {'type': 'LockV2'}, {'type': 'Manipulator'}, {'type': 'Siren'},
            {'type': 'SmartRemoter'}, {'type': 'SpeakerHub'}, {'type': 'SprinklerV2'},
            {'type': 'WaterMeterController'},
        ]
        controller.poly.updateJsonProfile = MagicMock()
        controller.poly.updateProfile = MagicMock()

        active_ids = udiDynamicProfile.get_active_nodedef_ids(controller)
        self.assertEqual(active_ids, set(user_nodedefs))
        self.assertEqual(len(active_ids), 28)

        pruned = udiDynamicProfile.get_dynamic_profile_payload(controller=controller, active_only=True)
        pruned_bytes = len(json.dumps(pruned, separators=(',', ':')).encode('utf-8'))
        self.assertLess(pruned_bytes, 50000)

        udiDynamicProfile.update_dynamic_profile(controller)

        self.assertEqual(controller.poly.updateJsonProfile.call_count, 3)
        controller.poly.updateProfile.assert_not_called()

        sent_chunks = [c[0][0] for c in controller.poly.updateJsonProfile.call_args_list]
        for ch in sent_chunks:
            wire_bytes = udiDynamicProfile._measure_wire_profile_bytes(ch)
            self.assertLessEqual(wire_bytes, udiDynamicProfile.MAX_SAFE_PROFILE_BYTES)
            self.assertLess(wire_bytes, 32768)

        # Editors must all arrive before any nodeDef is sent
        seen_nodedef = False
        all_editors = []
        all_nodedefs = []
        for ch in sent_chunks:
            if ch.get('editors'):
                self.assertFalse(seen_nodedef, "Editors arrived after nodeDefs")
                all_editors.extend(ch['editors'])
            if ch.get('nodedefs'):
                seen_nodedef = True
                all_nodedefs.extend(ch['nodedefs'])

        editors_by_id = {e['id']: e for e in sent_chunks[0]['editors']}
        self.assertIn('FLOW', editors_by_id)
        self.assertEqual(editors_by_id['FLOW']['ranges'], [
            {'uom': '35', 'min': 0, 'max': 10000000, 'prec': 1}
        ])
        self.assertGreaterEqual(editors_by_id['FLOW']['ranges'][0]['max'], 390264.7)
        self.assertEqual(editors_by_id['LEAKLIMIT']['ranges'], [
            {'uom': '35', 'min': 0, 'max': 400, 'prec': 0}
        ])

        self.assertEqual({e['id'] for e in all_editors}, {e['id'] for e in pruned['editors']})
        self.assertEqual({nd['id'] for nd in all_nodedefs}, set(user_nodedefs))

        nodedefs_by_id = {nd['id']: nd for nd in all_nodedefs}
        self.assertIn('YOWATERMETERCTRL', nodedefs_by_id)
        wm_props = {p['id']: p['editor'] for p in nodedefs_by_id['YOWATERMETERCTRL']['properties']}
        self.assertEqual(wm_props['GV1'], 'FLOW')

    def test_active_only_payload_reduces_size(self):
        """Active-only dynamic profile payload for small installs fits within one 28KB wire chunk."""
        controller = MagicMock()
        node_setup = MagicMock()
        node_setup.id = 'SETUP'
        node_th = MagicMock()
        node_th.id = 'YOTHSENS'
        node_outlet = MagicMock()
        node_outlet.id = 'YOOUTLETPWR'
        controller.poly.getNodes.return_value = {
            'setup': node_setup,
            'th1': node_th,
            'out1': node_outlet,
        }
        controller.yolink_nodes = None
        controller.nodes_in_db = None
        controller.deviceList = None
        controller.temp_unit = 1
        controller.water_unit = 0

        # Full payload exceeds a single safe chunk
        full_payload = udiDynamicProfile.get_dynamic_profile_payload(controller=controller, active_only=False)
        full_wire_bytes = udiDynamicProfile._measure_wire_profile_bytes(full_payload)
        self.assertGreater(full_wire_bytes, udiDynamicProfile.MAX_SAFE_PROFILE_BYTES)

        # Active-only pruned payload fits in one chunk
        pruned_payload = udiDynamicProfile.get_dynamic_profile_payload(controller=controller, active_only=True)
        pruned_wire_bytes = udiDynamicProfile._measure_wire_profile_bytes(pruned_payload)
        self.assertLessEqual(pruned_wire_bytes, udiDynamicProfile.MAX_SAFE_PROFILE_BYTES)
        self.assertLess(pruned_wire_bytes, full_wire_bytes)

        # NodeDefs in pruned payload must include active nodes
        pruned_nids = {nd['id'] for nd in pruned_payload['nodedefs']}
        self.assertIn('SETUP', pruned_nids)
        self.assertIn('YOTHSENS', pruned_nids)
        self.assertIn('YOOUTLETPWR', pruned_nids)

        # All editors used by pruned nodeDefs must be present in pruned editors
        pruned_eids = {ed['id'] for ed in pruned_payload['editors']}
        for nd in pruned_payload['nodedefs']:
            for prop in nd.get('properties', []):
                if prop.get('editor'):
                    self.assertIn(prop['editor'], pruned_eids)

    def test_split_dynamic_profile_payload_small_single_chunk(self):
        """Payloads already within MAX_SAFE_PROFILE_BYTES remain a single chunk."""
        payload = {
            'editors': [{'id': 'STATUS', 'ranges': [{'uom': '25', 'subset': '0,1'}]}],
            'nodedefs': [{'id': 'SETUP', 'name': 'Setup', 'icon': 'GenericCtl', 'properties': [], 'cmds': {'sends': [], 'accepts': []}}],
            'linkdefs': [],
        }
        chunks = udiDynamicProfile.split_dynamic_profile_payload(payload)
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0]['editors'][0]['id'], 'STATUS')
        self.assertEqual(chunks[0]['nodedefs'][0]['id'], 'SETUP')

    def test_split_dynamic_profile_payload_preserves_delete_on_first_chunk_only(self):
        """When multi-chunk split occurs, optional 'delete' section is sent only on chunk 1."""
        full_payload = udiDynamicProfile.get_dynamic_profile_payload(
            temp_unit=0,
            water_unit=3,
            include_variants=False,
            delete={'nodedefs': ['OLDNODE']},
        )
        chunks = udiDynamicProfile.split_dynamic_profile_payload(full_payload)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0].get('delete'), {'nodedefs': ['OLDNODE']})
        for idx, ch in enumerate(chunks):
            self.assertLessEqual(
                udiDynamicProfile._measure_wire_profile_bytes(ch),
                udiDynamicProfile.MAX_SAFE_PROFILE_BYTES,
            )
            if idx > 0:
                self.assertNotIn('delete', ch)

    def test_update_dynamic_profile_mid_chunk_failure_falls_back_to_static(self):
        """If chunk 2 fails during updateJsonProfile, abort remaining chunks and fall back cleanly."""
        controller = MagicMock()
        controller.temp_unit = 0
        controller.water_unit = 3
        controller.poly = MagicMock()
        controller.poly.updateProfile = MagicMock()

        call_counter = {'count': 0}
        def fail_on_second(payload, options=None):
            call_counter['count'] += 1
            if call_counter['count'] == 2:
                raise RuntimeError("MQTT timeout on chunk 2")

        controller.poly.updateJsonProfile.side_effect = fail_on_second

        with patch.object(udiDynamicProfile, 'get_active_nodedef_ids', return_value=None), \
             patch.object(udiDynamicProfile, 'sync_static_profile_units', return_value=True) as mock_sync:
            udiDynamicProfile.update_dynamic_profile(controller)

        self.assertEqual(controller.poly.updateJsonProfile.call_count, 2)
        mock_sync.assert_called_once()
        controller.poly.updateProfile.assert_called_once()

    def test_sync_static_profile_units_updates_water_editors_in_temp_dir(self):
        """sync_static_profile_units updates FLOW, LEAKLIMIT, RUNNINGVALUE while keeping single-UOM invariant."""
        import tempfile
        import shutil

        src_ed = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'profile', 'editor', 'editors.xml')
        with tempfile.TemporaryDirectory() as tmpdir:
            ed_dir = os.path.join(tmpdir, 'editor')
            os.makedirs(ed_dir, exist_ok=True)
            dst_ed = os.path.join(ed_dir, 'editors.xml')
            shutil.copy2(src_ed, dst_ed)

            # Liter (3) -> UOM 35
            self.assertTrue(udiDynamicProfile.sync_static_profile_units(water_unit=3, profile_dir=tmpdir))
            # Idempotent second call
            self.assertFalse(udiDynamicProfile.sync_static_profile_units(water_unit='L', profile_dir=tmpdir))

            tree = ET.parse(dst_ed)
            editors = {e.get('id'): e.findall('range') for e in tree.getroot().findall('editor')}
            self.assertEqual(len(editors['FLOW']), 1)
            self.assertEqual(editors['FLOW'][0].attrib['uom'], '35')
            self.assertEqual(editors['FLOW'][0].attrib['max'], '10000000')
            self.assertEqual(editors['FLOW'][0].attrib['prec'], '1')

            self.assertEqual(len(editors['LEAKLIMIT']), 1)
            self.assertEqual(editors['LEAKLIMIT'][0].attrib['uom'], '35')
            self.assertEqual(editors['LEAKLIMIT'][0].attrib['max'], '400')
            self.assertEqual(editors['LEAKLIMIT'][0].attrib['prec'], '0')

            self.assertEqual([r.attrib['uom'] for r in editors['RUNNINGVALUE']], ['44', '35'])
            self.assertEqual(editors['RUNNINGVALUE'][1].attrib['max'], '2000')

            # CCF (1) and m3 (2) and Gallon (0)
            self.assertTrue(udiDynamicProfile.sync_static_profile_units(water_unit=1, profile_dir=tmpdir))
            tree = ET.parse(dst_ed)
            flow_r = tree.getroot().find("./editor[@id='FLOW']/range")
            self.assertEqual(flow_r.attrib['uom'], '6')
            self.assertEqual(flow_r.attrib['max'], '1000000')

            self.assertTrue(udiDynamicProfile.sync_static_profile_units(water_unit=2, profile_dir=tmpdir))
            tree = ET.parse(dst_ed)
            flow_r = tree.getroot().find("./editor[@id='FLOW']/range")
            self.assertEqual(flow_r.attrib['uom'], '8')
            self.assertEqual(flow_r.attrib['prec'], '2')

            self.assertTrue(udiDynamicProfile.sync_static_profile_units(water_unit=0, profile_dir=tmpdir))
            tree = ET.parse(dst_ed)
            flow_r = tree.getroot().find("./editor[@id='FLOW']/range")
            self.assertEqual(flow_r.attrib['uom'], '69')
            self.assertEqual(flow_r.attrib['max'], '10000000')

    def test_update_dynamic_profile_writes_debug_dump_files(self):
        """update_dynamic_profile must write debug json file and log size metrics."""
        controller = MagicMock()
        controller.poly = MagicMock()
        controller.poly.updateJsonProfile = MagicMock()
        controller.poly.updateProfile = MagicMock()

        udiDynamicProfile.update_dynamic_profile(controller)

        base_dir = os.path.dirname(os.path.abspath(__file__))
        debug_path = os.path.join(base_dir, 'profile_payload_debug.json')
        self.assertTrue(os.path.exists(debug_path))
        with open(debug_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        self.assertIn('editors', data)
        self.assertIn('nodedefs', data)


class TestWaterUnitConversions(unittest.TestCase):
    """Test full 4x4 matrix and helper conversions for water units."""

    def test_calculate_water_volume_full_matrix(self):
        # 0 = Gallon, 1 = CCF, 2 = m^3, 3 = Liter
        calc = lambda vol, vu, tu: udiYolinkLib.calculate_water_volume(None, vol, vu, tu)

        # Gallon (0) conversions
        self.assertAlmostEqual(calc(100, 0, 1), 0.133681, places=5)
        self.assertAlmostEqual(calc(1000, 0, 2), 3.78541, places=4)
        self.assertAlmostEqual(calc(10, 0, 3), 37.8541, places=3)
        self.assertEqual(calc(50, 0, 0), 50)

        # CCF (1) conversions
        self.assertAlmostEqual(calc(1, 1, 0), 748.052, places=3)
        self.assertAlmostEqual(calc(1, 1, 2), 2.83168, places=4)
        self.assertAlmostEqual(calc(1, 1, 3), 2831.68, places=2)
        self.assertEqual(calc(50, 1, 1), 50)

        # m^3 (2) conversions
        self.assertAlmostEqual(calc(1, 2, 0), 264.172, places=3)
        self.assertAlmostEqual(calc(1, 2, 1), 0.353147, places=5)
        self.assertAlmostEqual(calc(1, 2, 3), 1000.0, places=1)
        self.assertEqual(calc(50, 2, 2), 50)

        # Liter (3) conversions
        self.assertAlmostEqual(calc(1000, 3, 0), 264.172, places=3)
        self.assertAlmostEqual(calc(1000, 3, 1), 0.353147, places=5)
        self.assertAlmostEqual(calc(1000, 3, 2), 1.0, places=4)
        self.assertEqual(calc(50, 3, 3), 50)

    def test_calculate_water_volume_string_and_edge_inputs(self):
        calc = lambda vol, vu, tu: udiYolinkLib.calculate_water_volume(None, vol, vu, tu)

        # String units
        self.assertAlmostEqual(calc('1000', 'Liter', 'Gallon'), 264.172, places=3)
        self.assertAlmostEqual(calc('1000', 'L', 'G'), 264.172, places=3)
        self.assertAlmostEqual(calc('1000', '3', '0'), 264.172, places=3)
        self.assertAlmostEqual(calc('1', 'm3', 'Liter'), 1000.0, places=1)
        self.assertAlmostEqual(calc('1', 'CCF', 'Gallon'), 748.052, places=3)

        # Edge cases
        self.assertEqual(calc(None, 0, 3), 0)
        self.assertEqual(calc('invalid', 0, 3), 'invalid')

    def test_convert_water_unit_mappings(self):
        conv = lambda s: udiYolinkLib.convert_water_unit(None, s)
        self.assertEqual(conv(0), 0)
        self.assertEqual(conv(1), 1)
        self.assertEqual(conv(2), 2)
        self.assertEqual(conv(3), 3)
        self.assertEqual(conv('G'), 0)
        self.assertEqual(conv('Gallon'), 0)
        self.assertEqual(conv('C'), 1)
        self.assertEqual(conv('CCF'), 1)
        self.assertEqual(conv('M'), 2)
        self.assertEqual(conv('m3'), 2)
        self.assertEqual(conv('L'), 3)
        self.assertEqual(conv('Liter'), 3)
        self.assertEqual(conv('0'), 0)
        self.assertEqual(conv('1'), 1)
        self.assertEqual(conv('2'), 2)
        self.assertEqual(conv('3'), 3)
        self.assertEqual(conv(None), 0)
        self.assertEqual(conv('unknown'), 0)

    def test_water_meter_unit2uom(self):
        uom_fn = lambda u: udiYolinkLib.water_meter_unit2uom(None, u)
        self.assertEqual(uom_fn(0), 69)
        self.assertEqual(uom_fn(1), 6)
        self.assertEqual(uom_fn(2), 8)
        self.assertEqual(uom_fn(3), 35)
        self.assertEqual(uom_fn('0'), 69)
        self.assertEqual(uom_fn('1'), 6)
        self.assertEqual(uom_fn('2'), 8)
        self.assertEqual(uom_fn('3'), 35)
        self.assertEqual(uom_fn('G'), 69)
        self.assertEqual(uom_fn('C'), 6)
        self.assertEqual(uom_fn('M'), 8)
        self.assertEqual(uom_fn('L'), 35)

    def test_dynamic_profile_all_four_water_units(self):
        for unit_val, expected_uom in [(0, '69'), (1, '6'), (2, '8'), (3, '35')]:
            editors = udiDynamicProfile.get_dynamic_profile_editors(water_unit=unit_val)
            by_id = {e['id']: e for e in editors}
            self.assertEqual(by_id['LITER']['ranges'][0]['uom'], expected_uom)
            self.assertEqual(by_id['GALLON']['ranges'][0]['uom'], expected_uom)
            self.assertEqual(by_id['LITERSET']['ranges'][0]['uom'], expected_uom)
            self.assertEqual(by_id['GALLONSET']['ranges'][0]['uom'], expected_uom)

    def test_apply_profile_driver_names_all_four_water_units(self):
        for unit_val, expected_uom in [(0, 69), (1, 6), (2, 8), (3, 35)]:
            mock_node = MagicMock()
            mock_node.id = 'YOWATERMETERSUB'
            mock_node.water_unit = unit_val
            mock_node.temp_unit = 0
            mock_node.drivers = [
                {'driver': 'GV1', 'value': 0, 'uom': 69},
                {'driver': 'GV10', 'value': 0, 'uom': 35},
                {'driver': 'GV2', 'value': 0, 'uom': 6},
            ]
            udiDynamicProfile.apply_profile_driver_names(mock_node)
            for d in mock_node.drivers:
                self.assertEqual(d['uom'], expected_uom)


class TestProfileSchemaAndValidation(unittest.TestCase):
    """Test schema validity and integrity of static and dynamic profile definitions."""

    def test_nodedefs_xml_no_cmd_editor_attribute(self):
        """IoX schema violation: <cmd> in accepts/sends must not have an 'editor' attribute."""
        xml_path = os.path.join(os.path.dirname(__file__), 'profile', 'nodedef', 'nodedefs.xml')
        self.assertTrue(os.path.exists(xml_path), f"File not found: {xml_path}")
        tree = ET.parse(xml_path)
        violations = []
        for nd in tree.findall('.//nodeDef'):
            nid = nd.get('id')
            for cmd in nd.findall('.//cmds/accepts/cmd') + nd.findall('.//cmds/sends/cmd'):
                if 'editor' in cmd.attrib:
                    violations.append((nid, cmd.get('id'), cmd.attrib))
        self.assertEqual(violations, [], f"Illegal editor attribute found on <cmd> elements: {violations}")

    def test_dynamic_nodedefs_no_cmd_editor_attribute(self):
        """Dynamic JSON profile commands must not contain an 'editor' attribute."""
        dynamic_nodedefs = udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=True)
        violations = []
        for nd in dynamic_nodedefs:
            nid = nd.get('id')
            for cmd in nd.get('cmds', {}).get('accepts', []) + nd.get('cmds', {}).get('sends', []):
                if 'editor' in cmd:
                    violations.append((nid, cmd.get('id'), cmd))
        self.assertEqual(violations, [], f"Illegal editor key found in dynamic nodeDef cmds: {violations}")

    def test_onoff_devices_nodedef_structure(self):
        """On/off devices (switches, outlets, manipulators) must have valid ST drivers and commands."""
        dynamic_nodedefs = {nd['id']: nd for nd in udiDynamicProfile.get_dynamic_profile_nodedefs(include_variants=True)}
        expected_editors = {
            'YOSWITCH': ('ST', 'SWSTATE', ['DON', 'DOF']),
            'YOOUTLET': ('ST', 'SWSTATE', ['DON', 'DOF']),
            'YOOUTLETPWR': ('ST', 'SWSTATE', ['DON', 'DOF']),
            'YOSUBOUT': ('ST', 'SWSTATE', ['DON', 'DOF']),
            'YOSUBUSB': ('ST', 'USBSTATE', ['DON', 'DOF']),
            'YOMANIPU': ('ST', 'MANSTATE', ['MOPEN', 'MCLOSE']),
        }
        for node_id, (st_prop, expected_editor, expected_cmds) in expected_editors.items():
            self.assertIn(node_id, dynamic_nodedefs, f"Missing nodeDef {node_id}")
            nd = dynamic_nodedefs[node_id]
            props = {p.get('id'): p.get('editor') for p in nd.get('properties', [])}
            self.assertIn(st_prop, props, f"NodeDef {node_id} missing property {st_prop}")
            self.assertEqual(props[st_prop], expected_editor, f"NodeDef {node_id} property {st_prop} editor mismatch")
            accept_cmds = [c.get('id') for c in nd.get('cmds', {}).get('accepts', [])]
            for cmd in expected_cmds:
                self.assertIn(cmd, accept_cmds, f"NodeDef {node_id} missing command {cmd}")

    def test_all_editor_nls_keys_exist_in_en_us(self):
        """Every editor subset entry in editors.xml must have a corresponding NLS key in en_us.txt."""
        base_dir = os.path.dirname(__file__)
        nls_path = os.path.join(base_dir, 'profile', 'nls', 'en_us.txt')
        ed_path = os.path.join(base_dir, 'profile', 'editor', 'editors.xml')

        nls_keys = set()
        with open(nls_path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    nls_keys.add(line.split('=', 1)[0].strip())

        tree = ET.parse(ed_path)
        missing_keys = []
        for ed in tree.findall('.//editor'):
            for r in ed.findall('range'):
                nls = r.get('nls')
                subset = r.get('subset')
                if nls and subset:
                    for part in subset.split(','):
                        part = part.strip()
                        if '-' in part and not part.startswith('-'):
                            start, end = part.split('-', 1)
                            for i in range(int(start), int(end) + 1):
                                k = f"{nls}-{i}"
                                if k not in nls_keys:
                                    missing_keys.append(k)
                        else:
                            k = f"{nls}-{part}"
                            if k not in nls_keys:
                                missing_keys.append(k)
        self.assertEqual(missing_keys, [], f"Missing NLS keys in en_us.txt: {missing_keys}")

    def test_dynamic_profile_compact_size(self):
        """Dynamic profile pruned payload chunks with typical devices must stay strictly under 32KB."""
        class MockController:
            temp_unit = 1
            water_unit = 0
            deviceList = [
                {'type': 'THSensor'}, {'type': 'Switch'}, {'type': 'Outlet'},
                {'type': 'MultiOutlet'}, {'type': 'SpeakerHub'}, {'type': 'LeakSensor'},
                {'type': 'MotionSensor'}, {'type': 'DoorSensor'}, {'type': 'Manipulator'}
            ]
        c = MockController()
        pruned = udiDynamicProfile.get_dynamic_profile_payload(controller=c, active_only=True)
        chunks = udiDynamicProfile.split_dynamic_profile_payload(pruned)
        self.assertGreaterEqual(len(chunks), 1)
        for ch in chunks:
            wire_bytes = udiDynamicProfile._measure_wire_profile_bytes(ch)
            self.assertLessEqual(wire_bytes, udiDynamicProfile.MAX_SAFE_PROFILE_BYTES)
            self.assertLess(wire_bytes, 32768, f"Dynamic profile chunk {wire_bytes} exceeds 32KB limit")


class TestLegacyCasePreservationAndAliases(unittest.TestCase):
    """Tests for preserving legacy lowercase nodeDefIds on primary nodes with children."""

    def _sample_db(self):
        return [
            {'address': '8b4c010006ad4f', 'nodeDefId': 'yomanipu', 'primaryNode': '8b4c010006ad4f'},
            {'address': '010006ad4f_sch', 'nodeDefId': 'YOSCHEDULE', 'primaryNode': '8b4c010006ad4f'},
            {'address': '8b4c01000b514b', 'nodeDefId': 'yooutlet', 'primaryNode': '8b4c01000b514b'},
            {'address': '01000b514b_sch', 'nodeDefId': 'YOSCHEDULE', 'primaryNode': '8b4c01000b514b'},
            {'address': '8b4c010009e7c2', 'nodeDefId': 'yooutletPwr', 'primaryNode': '8b4c010009e7c2'},
            {'address': '010009e7c2_sch', 'nodeDefId': 'YOSCHEDULE', 'primaryNode': '8b4c010009e7c2'},
            {'address': '8b4c01000b3903', 'nodeDefId': 'yosmremoteF', 'primaryNode': '8b4c01000b3903'},
            {'address': '01000b3903key0', 'nodeDefId': 'SMREMOTEKEYSINGLE', 'primaryNode': '8b4c01000b3903'},
            {'address': '8b4c020007503c', 'nodeDefId': 'yoleaksensF', 'primaryNode': '8b4c020007503c'},
        ]

    def _make_node(self, addr, nid, db_nodes, cached=True):
        node = MagicMock()
        node.address = addr
        node.id = nid
        node.temp_unit = 1
        node.water_unit = 0
        node.drivers = [
            {'driver': 'ST', 'value': 0, 'uom': 25},
            {'driver': 'GV0', 'value': 0, 'uom': 25},
            {'driver': 'BATLVL', 'value': 0, 'uom': 25},
        ]
        poly = MagicMock()
        if cached:
            poly._yolink_nodes_in_db = db_nodes
        else:
            poly._yolink_nodes_in_db = None
            poly.getNodesFromDb.return_value = db_nodes
        node.poly = poly
        return node

    def test_preserves_legacy_id_for_primary_nodes_with_children(self):
        db_nodes = self._sample_db()
        cases = [
            ('8b4c010006ad4f', 'YOMANIPU', 'yomanipu', 'Manipulator State'),
            ('8b4c01000b514b', 'YOOUTLET', 'yooutlet', 'Outlet State'),
            ('8b4c010009e7c2', 'YOOUTLETPWR', 'yooutletPwr', 'Outlet State'),
            ('8b4c01000b3903', 'YOSMREMOTEF', 'yosmremoteF', 'Remote Type'),
        ]
        for addr, canonical, expected_legacy, expected_st_name in cases:
            with self.subTest(addr=addr):
                node = self._make_node(addr, canonical, db_nodes)
                resolved = udiDynamicProfile.resolve_legacy_db_nodedef_id(node, canonical)
                self.assertEqual(resolved, expected_legacy)

                udiDynamicProfile.apply_profile_driver_names(node, canonical)
                self.assertEqual(node.id, expected_legacy)
                st_driver = next(d for d in node.drivers if d['driver'] == 'ST')
                self.assertEqual(st_driver.get('name'), expected_st_name)

    def test_childless_and_new_nodes_keep_canonical_uppercase_id(self):
        db_nodes = self._sample_db()
        childless = self._make_node('8b4c020007503c', 'YOLEAKSENSF', db_nodes)
        udiDynamicProfile.apply_profile_driver_names(childless, 'YOLEAKSENSF')
        self.assertEqual(childless.id, 'YOLEAKSENSF')

        brand_new = self._make_node('8b4c0999999999', 'YOMANIPU', db_nodes)
        udiDynamicProfile.apply_profile_driver_names(brand_new, 'YOMANIPU')
        self.assertEqual(brand_new.id, 'YOMANIPU')

    def test_magicmock_getNodesFromDb_is_ignored(self):
        node = MagicMock()
        node.address = '8b4c010006ad4f'
        node.id = 'YOMANIPU'
        node.poly = MagicMock()
        node.poly._yolink_nodes_in_db = None
        # getNodesFromDb returns a MagicMock (not a list/tuple)
        self.assertEqual(
            udiDynamicProfile.resolve_legacy_db_nodedef_id(node, 'YOMANIPU'),
            'YOMANIPU',
        )

    def test_active_profile_emits_exact_case_legacy_nodedefs_and_editors(self):
        controller = MagicMock()
        controller.temp_unit = 1
        controller.water_unit = 0
        controller.yoAccess.TtsMessages = None
        controller.nodes_in_db = self._sample_db()
        live = {}
        for addr, nid in [
            ('setup', 'SETUP'),
            ('8b4c010006ad4f', 'yomanipu'),
            ('8b4c01000b514b', 'yooutlet'),
            ('8b4c010009e7c2', 'yooutletPwr'),
            ('8b4c01000b3903', 'yosmremoteF'),
        ]:
            n = MagicMock()
            n.id = nid
            live[addr] = n
        controller.poly.getNodes.return_value = live
        controller.yolink_nodes = None

        active_ids = udiDynamicProfile.get_active_nodedef_ids(controller)
        self.assertTrue({'SETUP', 'yomanipu', 'yooutlet', 'yooutletPwr', 'yosmremoteF'}.issubset(active_ids))

        payload = udiDynamicProfile.get_dynamic_profile_payload(controller=controller, active_only=True)
        nd_by_id = {nd['id']: nd for nd in payload['nodedefs']}
        ed_ids = {ed['id'] for ed in payload['editors']}

        for expected in ('yomanipu', 'yooutlet', 'yooutletPwr', 'yosmremoteF'):
            self.assertIn(expected, nd_by_id)

        ym = nd_by_id['yomanipu']
        props = {p['id']: p['editor'] for p in ym['properties']}
        self.assertEqual(props.get('ST'), 'MANSTATE')
        self.assertIn('GV0', props)
        self.assertIn('BATLVL', props)
        accepts = {c['id'] for c in ym['cmds']['accepts']}
        self.assertTrue({'MOPEN', 'MCLOSE', 'MANCTRL', 'DELAYCTRL'}.issubset(accepts))
        for needed_ed in ('MANSTATE', 'MANCTRL', 'SWSTATE', 'SWCTRL'):
            self.assertIn(needed_ed, ed_ids)

    def test_belt_and_suspenders_emits_both_uppercase_and_legacy_db_id(self):
        controller = MagicMock()
        controller.temp_unit = 1
        controller.water_unit = 0
        controller.yoAccess.TtsMessages = None
        controller.nodes_in_db = [
            {'address': '8b4c010006ad4f', 'nodeDefId': 'yomanipu', 'primaryNode': '8b4c010006ad4f'},
        ]
        n_setup = MagicMock()
        n_setup.id = 'SETUP'
        n_man = MagicMock()
        n_man.id = 'YOMANIPU'
        controller.poly.getNodes.return_value = {'setup': n_setup, '8b4c010006ad4f': n_man}
        controller.yolink_nodes = None

        active_ids = udiDynamicProfile.get_active_nodedef_ids(controller)
        self.assertIn('YOMANIPU', active_ids)
        self.assertIn('yomanipu', active_ids)

        payload = udiDynamicProfile.get_dynamic_profile_payload(controller=controller, active_only=True)
        nd_ids = {nd['id'] for nd in payload['nodedefs']}
        self.assertIn('YOMANIPU', nd_ids)
        self.assertIn('yomanipu', nd_ids)


if __name__ == '__main__':
    unittest.main()

