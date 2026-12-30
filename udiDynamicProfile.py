#!/usr/bin/env python3
"""
Dynamic profile generation and driver name resolution for udi-yolink.
Supports PG3/PG3x dynamic JSON profiles (updateJsonProfile) and static profile fallbacks.
"""
import os
import re
import json
import xml.etree.ElementTree as ET

try:
    import udi_interface
    logging = udi_interface.LOGGER
except ImportError:
    import logging
    logging.basicConfig(level=logging.INFO)

try:
    from dynamic_profile_data import DYNAMIC_EDITORS, DYNAMIC_NODEDEFS
except ImportError:
    DYNAMIC_EDITORS = None
    DYNAMIC_NODEDEFS = None

_profile_driver_names = None
_raw_nodedefs_cache = None
_raw_editors_cache = None
_dynamic_editors_cache = {}

# PG3x MQTT dynamic JSON profile packet ceiling is 32 KB (32,768 bytes).
# Reserve ~4.7 KB headroom for MQTT framing and envelope overhead.
MAX_SAFE_PROFILE_BYTES = 28000

# Known fallback labels for driver IDs not explicitly declared in primary nodeDef
DRIVER_FALLBACK_LABELS = {
    'GV21': 'On Sec',
    'GV22': 'Off Sec',
    'GV23': 'Total Schedules',
    'GV16': 'On Minute',
    'CLIHUM': 'Humidity',
    'GV4': 'Energy',
    'BATLVL': 'Battery Level',
    'GV2': 'High Temp Alarm',
    'GV11': 'High Temp Alarm Limit',
    'GV13': 'High Humidity Alarm Limit',
}

STANDARD_CMD_NAMES = {
    'DON': 'On',
    'DOF': 'Off',
    'DFON': 'Fast On',
    'DFOF': 'Fast Off',
    'FDUP': 'Fade Up',
    'FDDOWN': 'Fade Down',
    'FDSTOP': 'Fade Stop',
}

# Mapping of unit-specific variant nodeDef IDs to unified base nodeDef IDs
VARIANT_TO_BASE_NODEDEF = {
    'YOCOSMOKESENSF': 'YOCOSMOKESENS',
    'YOLEAKSENSF': 'YOLEAKSENS',
    'YOMOTIONSENSF': 'YOMOTIONSENS',
    'YOSMREMOTEF': 'YOSMREMOTE',
    'YOSOILSENSORF': 'YOSOILSENSOR',
    'YOTHSENSF': 'YOTHSENS',
    'YOTSENSF': 'YOTSENS',
    'YOTHERMPROPF': 'YOTHERMPROP',
    'YOTHERMOSTATF': 'YOTHERMOSTAT',
    'YOVIBRASENSF': 'YOVIBRASENS',
    'YOWATERMETERCTRLF': 'YOWATERMETERCTRL',
    'YOWATERMETERMULTIF': 'YOWATERMETERMULTI',
    'YOWATERMETERONLYF': 'YOWATERMETERONLY',
    'YOWATERMETERSUBL': 'YOWATERMETERSUB',
    'YOWATERMETERSUBG': 'YOWATERMETERSUB',
}


def normalize_temp_unit(unit):
    """Normalize temperature unit to 0 (Celsius) or 1 (Fahrenheit)."""
    if unit is None:
        return 0
    if isinstance(unit, str):
        u = unit.strip().upper()
        if u.startswith('F'):
            return 1
        if u.startswith('C'):
            return 0
        try:
            return 1 if int(u) == 1 else 0
        except (ValueError, TypeError):
            return 0
    try:
        return 1 if int(unit) == 1 else 0
    except (ValueError, TypeError):
        return 0


def normalize_water_unit(unit):
    """Normalize water unit to 0 (Gallon), 1 (CCF), 2 (m^3), or 3 (Liter)."""
    if unit is None:
        return 0
    if isinstance(unit, str):
        u = unit.strip().upper()
        if u.startswith('G'):
            return 0
        if u.startswith('C'):
            return 1
        if u.startswith('M'):
            return 2
        if u.startswith('L'):
            return 3
        try:
            val = int(u)
            return val if val in (0, 1, 2, 3) else 0
        except (ValueError, TypeError):
            return 0
    try:
        val = int(unit)
        return val if val in (0, 1, 2, 3) else 0
    except (ValueError, TypeError):
        return 0


def _parse_nls_file(nls_path):
    node_names = {}
    node_icons = {}
    cmd_names = {}
    cmdp_names = {}
    st_names = {}
    nls_map = {}

    if not os.path.exists(nls_path):
        return node_names, node_icons, cmd_names, cmdp_names, st_names, nls_map

    with open(nls_path, 'r', encoding='utf-8', errors='ignore') as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('#') or '=' not in line:
                continue
            k, v = line.split('=', 1)
            k, v = k.strip(), v.strip()

            m_nd = re.match(r'^ND-([\w\-]+)-NAME$', k)
            if m_nd:
                node_names[m_nd.group(1)] = v
                continue
            m_icon = re.match(r'^ND-([\w\-]+)-ICON$', k)
            if m_icon:
                node_icons[m_icon.group(1)] = v
                continue
            m_st = re.match(r'^ST-([\w\-]+)-([\w\-]+)-NAME$', k)
            if m_st:
                st_names[(m_st.group(1), m_st.group(2))] = v
                continue
            m_cmd = re.match(r'^CMD-([\w\-]+)-([\w\-]+)-NAME$', k)
            if m_cmd:
                cmd_names[(m_cmd.group(1), m_cmd.group(2))] = v
                continue
            m_cmdp = re.match(r'^CMDP-([\w\-]+)-NAME$', k)
            if m_cmdp:
                cmdp_names[m_cmdp.group(1)] = v
                continue
            m_enum = re.match(r'^([\w\-]+)-([\w\-]+)$', k)
            if m_enum:
                nls_map.setdefault(m_enum.group(1), {})[m_enum.group(2)] = v

    return node_names, node_icons, cmd_names, cmdp_names, st_names, nls_map


def _to_num(val):
    """Convert string range limit to int or float for PG3 JSON schema."""
    if val is None:
        return None
    try:
        f = float(val)
        return int(f) if f.is_integer() else f
    except (ValueError, TypeError):
        return val


def _get_raw_profile_editors():
    """Extract raw editor definitions from in-code profile data or profile/editor/editors.xml."""
    global _raw_editors_cache
    if _raw_editors_cache is not None:
        return _raw_editors_cache

    if DYNAMIC_EDITORS is not None:
        _raw_editors_cache = DYNAMIC_EDITORS
        return _raw_editors_cache

    base_dir = os.path.dirname(os.path.abspath(__file__))
    xml_path = os.path.join(base_dir, 'profile', 'editor', 'editors.xml')
    nls_path = os.path.join(base_dir, 'profile', 'nls', 'en_us.txt')

    editors = []
    if os.path.exists(xml_path) and os.path.exists(nls_path):
        try:
            _, _, _, _, _, nls_map = _parse_nls_file(nls_path)
            tree = ET.parse(xml_path)
            for ed in tree.getroot().findall('.//editor'):
                eid = ed.get('id')
                if not eid:
                    continue
                ranges = []
                for r in ed.findall('.//range'):
                    r_dict = {'uom': r.get('uom', '25')}
                    if r.get('min') is not None:
                        r_dict['min'] = _to_num(r.get('min'))
                    if r.get('max') is not None:
                        r_dict['max'] = _to_num(r.get('max'))
                    if r.get('prec') is not None:
                        try:
                            r_dict['prec'] = int(r.get('prec'))
                        except (ValueError, TypeError):
                            r_dict['prec'] = 0
                    subset = r.get('subset')
                    if subset:
                        r_dict['subset'] = subset
                    nls_key = r.get('nls')
                    if nls_key and nls_key in nls_map:
                        r_dict['names'] = dict(nls_map[nls_key])
                    ranges.append(r_dict)
                editors.append({'id': eid, 'ranges': ranges})
        except Exception as e:
            logging.warning(f'Could not generate dynamic editors from XML: {e}')

    _raw_editors_cache = editors
    return _raw_editors_cache


def _get_raw_profile_nodedefs():
    """Extract raw nodedef definitions from in-code profile data or profile/nodedef/nodedefs.xml."""
    global _raw_nodedefs_cache
    if _raw_nodedefs_cache is not None:
        return _raw_nodedefs_cache

    if DYNAMIC_NODEDEFS is not None:
        _raw_nodedefs_cache = DYNAMIC_NODEDEFS
        return _raw_nodedefs_cache

    base_dir = os.path.dirname(os.path.abspath(__file__))
    xml_path = os.path.join(base_dir, 'profile', 'nodedef', 'nodedefs.xml')
    nls_path = os.path.join(base_dir, 'profile', 'nls', 'en_us.txt')

    nodedefs = []
    if os.path.exists(xml_path) and os.path.exists(nls_path):
        try:
            node_names, node_icons, cmd_names, cmdp_names, st_names, _ = _parse_nls_file(nls_path)
            tree = ET.parse(xml_path)
            for nd in tree.getroot().findall('.//nodeDef'):
                nid = nd.get('id')
                nls = nd.get('nls')
                if not nid or not nls:
                    continue
                name = node_names.get(nid, nid)
                icon = node_icons.get(nid, 'GenericCtl')

                properties = []
                for st in nd.findall('.//st'):
                    did = st.get('id')
                    ed = st.get('editor', '')
                    dname = st_names.get((nls, did)) or DRIVER_FALLBACK_LABELS.get(did, did)
                    properties.append({'id': did, 'editor': ed, 'name': dname})

                sends = []
                sends_elem = nd.find('.//sends')
                if sends_elem is not None:
                    for cmd in sends_elem.findall('.//cmd'):
                        cid = cmd.get('id')
                        cname = cmd_names.get((nls, cid)) or STANDARD_CMD_NAMES.get(cid, cid)
                        sends.append({'id': cid, 'name': cname})

                accepts = []
                accepts_elem = nd.find('.//accepts')
                if accepts_elem is not None:
                    for cmd in accepts_elem.findall('.//cmd'):
                        cid = cmd.get('id')
                        cname = cmd_names.get((nls, cid)) or STANDARD_CMD_NAMES.get(cid, cid)
                        cmd_dict = {'id': cid, 'name': cname}
                        params = []
                        for p in cmd.findall('.//p'):
                            pid = p.get('id', '')
                            ped = p.get('editor', '')
                            pname = cmdp_names.get(pid) or cname
                            if not pid:
                                pid = ped or cid or 'CMD'
                            params.append({'id': pid, 'name': pname, 'editor': ped})
                        if params:
                            cmd_dict['parameters'] = params
                        accepts.append(cmd_dict)

                nodedefs.append({
                    'id': nid,
                    'name': name,
                    'icon': icon,
                    'properties': properties,
                    'cmds': {'sends': sends, 'accepts': accepts},
                    'links': {'ctl': [], 'rsp': []}
                })
        except Exception as e:
            logging.warning(f'Could not generate dynamic nodedefs from XML: {e}')

    _raw_nodedefs_cache = nodedefs
    return _raw_nodedefs_cache


def _build_dynamic_unit_editors(temp_norm, water_norm):
    """
    Build parameterized editor definitions for temperature and water units.
    Each editor has a single clean UOM matching the user's selected units.
    """
    unit_editors = {}

    # Temperature editors: 0 = Celsius (uom 4), 1 = Fahrenheit (uom 17)
    if temp_norm == 1:
        temp_uom = '17'
        temp_min = -40
        temp_max = 221
        temp_prec = 1
        set_min = 40
        set_max = 100
        eco_max = 9
    else:
        temp_uom = '4'
        temp_min = -40
        temp_max = 105
        temp_prec = 1
        set_min = 5
        set_max = 38
        eco_max = 5

    temp_ranges = [
        {'uom': temp_uom, 'min': temp_min, 'max': temp_max, 'prec': temp_prec}
    ]
    temp_set_ranges = [
        {'uom': temp_uom, 'min': set_min, 'max': set_max, 'prec': 0}
    ]
    eco_set_ranges = [
        {'uom': temp_uom, 'min': 0, 'max': eco_max, 'prec': 1}
    ]

    unit_editors['CELSIUS'] = temp_ranges
    unit_editors['FARENHEIT'] = temp_ranges
    unit_editors['CELSIUSSET'] = temp_set_ranges
    unit_editors['FARENHEITSET'] = temp_set_ranges
    unit_editors['ECOSET'] = eco_set_ranges
    unit_editors['ECOSETF'] = eco_set_ranges

    # Water volume editors: 0 = Gallon (69), 1 = CCF (6), 2 = m^3 (8), 3 = Liter (35)
    if water_norm == 3:  # Liter
        w_uom = '35'
        w_max = 10000000
        w_prec = 1
        leak_max = 400
        leak_prec = 0
        run_max = 2000
    elif water_norm == 1:  # CCF
        w_uom = '6'
        w_max = 1000000
        w_prec = 1
        leak_max = 100
        leak_prec = 0
        run_max = 600
    elif water_norm == 2:  # m3
        w_uom = '8'
        w_max = 1000000
        w_prec = 2
        leak_max = 10
        leak_prec = 1
        run_max = 60
    else:  # Gallon (0)
        w_uom = '69'
        w_max = 10000000
        w_prec = 1
        leak_max = 100
        leak_prec = 0
        run_max = 600

    water_ranges = [
        {'uom': w_uom, 'min': 0, 'max': w_max, 'prec': w_prec}
    ]
    water_set_ranges = [
        {'uom': w_uom, 'min': 0, 'max': w_max, 'prec': w_prec}
    ]
    leak_ranges = [
        {'uom': w_uom, 'min': 0, 'max': leak_max, 'prec': leak_prec}
    ]
    flow_ranges = [
        {'uom': w_uom, 'min': 0, 'max': w_max, 'prec': w_prec}
    ]
    run_ranges = [
        {'uom': '44', 'min': 0, 'max': 1440, 'prec': 0},
        {'uom': w_uom, 'min': 0, 'max': run_max, 'prec': 0}
    ]

    unit_editors['LITER'] = water_ranges
    unit_editors['GALLON'] = water_ranges
    unit_editors['LITERSET'] = water_set_ranges
    unit_editors['GALLONSET'] = water_set_ranges
    unit_editors['LEAKLIMIT'] = leak_ranges
    unit_editors['FLOW'] = flow_ranges
    unit_editors['RUNNINGVALUE'] = run_ranges

    return unit_editors


def _resolve_controller_unit(controller, attr_name, getter_name):
    """Resolve temperature or water unit from controller attribute or yoAccess/yoLocal."""
    if controller is None:
        return None
    val = getattr(controller, attr_name, None)
    if val is not None:
        return val
    for access_attr in ('yoAccess', 'yoLocal'):
        access = getattr(controller, access_attr, None)
        getter = getattr(access, getter_name, None) if access is not None else None
        if callable(getter):
            try:
                val = getter()
                if val is not None:
                    return val
            except Exception:
                pass
    return None


def _extract_node_id(node, preserve_case=False):
    """Extract normalized nodeDef ID from an instantiated node object or dict."""
    if isinstance(node, dict):
        nid = node.get('nodeDefId') or node.get('id')
    else:
        nid = getattr(node, 'id', None)
    if isinstance(nid, str) and nid.strip():
        return nid.strip() if preserve_case else nid.strip().upper()
    return None


def _get_db_nodes_for_node(node):
    """Return cached or fetched PG3 DB node entries for a node instance, or [] if unavailable."""
    poly = getattr(node, 'poly', None)
    if poly is None:
        return []
    cached = getattr(poly, '_yolink_nodes_in_db', None)
    if isinstance(cached, (list, tuple)):
        return cached
    getter = getattr(poly, 'getNodesFromDb', None)
    if callable(getter):
        try:
            res = getter()
            if isinstance(res, (list, tuple)):
                return res
        except Exception as e:
            logging.debug(f"Could not read DB nodes via poly.getNodesFromDb(): {e}")
    return []


def resolve_legacy_db_nodedef_id(node, target_id):
    """
    Preserve a legacy case-differing nodeDefId from PG3 DB when the primary node has
    child sub-nodes, preventing PG3/IoX addNode HTTP 400 errors on case-only upgrades.
    """
    if not isinstance(target_id, str) or not target_id.strip():
        return target_id
    addr = getattr(node, 'address', None)
    if not isinstance(addr, str) or not addr:
        return target_id
    db_nodes = _get_db_nodes_for_node(node)
    if not db_nodes:
        return target_id
    entry = None
    for candidate in db_nodes:
        if isinstance(candidate, dict) and candidate.get('address') == addr:
            entry = candidate
            break
    if entry is None:
        return target_id
    db_id = entry.get('nodeDefId')
    if (
        isinstance(db_id, str)
        and db_id.strip()
        and db_id != target_id
        and db_id.upper() == target_id.upper()
    ):
        has_children = any(
            isinstance(o, dict) and o.get('primaryNode') == addr and o.get('address') != addr
            for o in db_nodes
        )
        if has_children:
            logging.info(
                f"Preserving legacy nodeDefId '{db_id}' for {addr} "
                "(has child sub-nodes; prevents PG3/IoX addNode HTTP 400)"
            )
            return db_id
    return target_id


def get_active_nodedef_ids(controller=None):
    """
    Extract the set of active nodeDef IDs for nodes instantiated or managed by controller.
    Always includes 'SETUP'.
    Prefers exact instantiated node IDs (Tier 1) or DB node IDs (Tier 2) without
    expanding unused variants, preserving exact legacy casing when present.
    Falls back to unit-aware deviceList mapping (Tier 3).
    Returns None if controller is None or has no identifiable active nodes beyond 'SETUP'.
    """
    if controller is None:
        return None

    # Tier 1: Exact IDs from instantiated live nodes
    live_ids = {'SETUP'}
    poly = getattr(controller, 'poly', None)
    if poly is not None:
        get_nodes = getattr(poly, 'getNodes', None)
        if callable(get_nodes):
            try:
                nodes = get_nodes()
                if isinstance(nodes, dict):
                    nodes_iterable = nodes.values()
                elif isinstance(nodes, (list, tuple)):
                    nodes_iterable = nodes
                else:
                    nodes_iterable = []
                for node in nodes_iterable:
                    nid = _extract_node_id(node, preserve_case=True)
                    if nid:
                        live_ids.add(nid)
            except Exception as e:
                logging.debug(f"Could not inspect poly.getNodes(): {e}")

    yolink_nodes = getattr(controller, 'yolink_nodes', None)
    if isinstance(yolink_nodes, dict):
        for node in yolink_nodes.values():
            nid = _extract_node_id(node, preserve_case=True)
            if nid:
                live_ids.add(nid)

    nodes_in_db = getattr(controller, 'nodes_in_db', None)
    if len(live_ids) > 1:
        # Belt-and-suspenders: include any legacy non-uppercase nodeDefId still in PG3 DB
        # whose uppercase form matches an active live nodeDefId.
        if isinstance(nodes_in_db, (list, tuple)):
            live_upper = {nid.upper() for nid in live_ids}
            for entry in nodes_in_db:
                if isinstance(entry, dict):
                    db_nid = entry.get('nodeDefId')
                    if isinstance(db_nid, str):
                        db_nid = db_nid.strip()
                        if db_nid and db_nid != db_nid.upper() and db_nid.upper() in live_upper:
                            live_ids.add(db_nid)
        return live_ids

    # Tier 2: Exact IDs from persisted DB nodes
    db_ids = {'SETUP'}
    if isinstance(nodes_in_db, (list, tuple)):
        for entry in nodes_in_db:
            if isinstance(entry, dict):
                nid = entry.get('nodeDefId')
                if isinstance(nid, str) and nid.strip():
                    db_ids.add(nid.strip())

    if len(db_ids) > 1:
        return db_ids

    # Tier 3: Unit-aware mapping from discovered deviceList
    device_list = getattr(controller, 'deviceList', None)
    if isinstance(device_list, (list, tuple)):
        temp_norm = normalize_temp_unit(_resolve_controller_unit(controller, 'temp_unit', 'get_temp_unit'))
        water_norm = normalize_water_unit(_resolve_controller_unit(controller, 'water_unit', 'get_water_unit'))
        f_suffix = 'F' if temp_norm == 1 else ''
        sub_wm_id = 'YOWATERMETERSUBG' if water_norm == 0 else 'YOWATERMETERSUB'
        type_to_nodedef = {
            'THSensor': [f'YOTHSENS{f_suffix}', f'YOTSENS{f_suffix}'],
            'MotionSensor': [f'YOMOTIONSENS{f_suffix}'],
            'LeakSensor': [f'YOLEAKSENS{f_suffix}'],
            'COSmokeSensor': [f'YOCOSMOKESENS{f_suffix}'],
            'VibrationSensor': [f'YOVIBRASENS{f_suffix}'],
            'DoorSensor': ['YODOORSENS'],
            'Switch': ['YOSWITCH', 'YOSWITCHPWR', 'YOSWITCHBAT', 'YOSWITCHNOLED', 'YOSCHEDULE'],
            'Outlet': ['YOOUTLET', 'YOOUTLETPWR', 'YOSCHEDULE'],
            'MultiOutlet': ['YOMULTIOUT', 'YOSUBOUT', 'YOSUBUSB', 'YOMSCHEDULE'],
            'Dimmer': ['YODIMMER', 'YOSCHEDULE'],
            'SmartRemoter': [f'YOSMREMOTE{f_suffix}', 'SMREMOTEKEY', 'SMREMOTEKEYDUAL', 'SMREMOTEKEYSINGLE'],
            'InfraredRemoter': ['YOIRREMOTE', 'YOIRCODE', 'YOIRSCHEDULE'],
            'Hub': ['YOHUB', 'YOHUBBAT'],
            'SpeakerHub': ['YOSPEAKERH'],
            'Lock': ['YOLOCK'],
            'LockV2': ['YOLOCKV2'],
            'Manipulator': ['YOMANIPU', 'YOSCHEDULE'],
            'GarageDoor': ['YOGARAGE'],
            'Finger': ['YOFINGER', 'YOGARAGE'],
            'GarageFinger': ['YOFINGER', 'YOGARAGE'],
            'PowerFailureAlarm': ['YOPWRALARM'],
            'Siren': ['YOSIREN'],
            'Sprinkler': ['YOSPRINKLER', 'YOSPRINKLERSCHEDULE'],
            'Sprinkler2': ['YOSPRINKLERV2', 'YOSPRINKLERSCHEDULE'],
            'SprinklerV2': ['YOSPRINKLERV2', 'YOSPRINKLERSCHEDULE'],
            'Thermostat': [f'YOTHERMOSTAT{f_suffix}', f'YOTHERMPROP{f_suffix}'],
            'SoilThcSensor': [f'YOSOILSENSOR{f_suffix}'],
            'WaterMeterController': [f'YOWATERMETERCTRL{f_suffix}', 'YOWMVLSCHEDULE', 'YOWMLKSCHEDULE'],
            'WaterMeterMultiController': ['YOWATERMETERMULTI', sub_wm_id, 'YOWMVLSCHEDULE', 'YOWMLKSCHEDULE'],
            'WaterMeterOnly': [f'YOWATERMETERONLY{f_suffix}'],
            'WaterDept': ['YOWATERDEPT'],
            'WaterDepthSensor': ['YOWATERDEPT'],
        }
        active_ids = {'SETUP'}
        for dev in device_list:
            if isinstance(dev, dict):
                dtype = dev.get('type')
                if dtype in type_to_nodedef:
                    active_ids.update(type_to_nodedef[dtype])
        if len(active_ids) > 1:
            return active_ids

    return None


def get_dynamic_profile_editors(temp_unit=None, water_unit=None, active_nodedefs=None, tts_messages=None):
    """Generate dynamic JSON editors structure parameterized by temp_unit, water_unit, and optional tts_messages.
    If active_nodedefs is provided, filters editors to only those referenced by active nodeDefs.
    """
    temp_norm = normalize_temp_unit(temp_unit)
    water_norm = normalize_water_unit(water_unit)
    cache_key = (temp_norm, water_norm)

    global _dynamic_editors_cache
    if _dynamic_editors_cache is not None and cache_key in _dynamic_editors_cache:
        base_result = _dynamic_editors_cache[cache_key]
    else:
        base_editors = _get_raw_profile_editors()
        unit_map = _build_dynamic_unit_editors(temp_norm, water_norm)

        result_editors = []
        seen = set()
        for ed in base_editors:
            eid = ed.get('id')
            if eid in unit_map:
                result_editors.append({'id': eid, 'ranges': unit_map[eid]})
                seen.add(eid)
            else:
                result_editors.append(dict(ed))
                seen.add(eid)

        for eid, ranges in unit_map.items():
            if eid not in seen:
                result_editors.append({'id': eid, 'ranges': ranges})

        if _dynamic_editors_cache is None:
            _dynamic_editors_cache = {}
        _dynamic_editors_cache[cache_key] = result_editors
        base_result = result_editors

    if active_nodedefs is None:
        editors_out = [dict(e) for e in base_result]
    else:
        # Collect editor IDs referenced in active_nodedefs
        used_editor_ids = set()
        for nd in active_nodedefs:
            for prop in nd.get('properties', []):
                ed_id = prop.get('editor')
                if ed_id:
                    used_editor_ids.add(ed_id)
            for cmd in nd.get('cmds', {}).get('accepts', []):
                for param in cmd.get('parameters', []):
                    ed_id = param.get('editor')
                    if ed_id:
                        used_editor_ids.add(ed_id)

        editors_out = [dict(e) for e in base_result if e.get('id') in used_editor_ids]

    if tts_messages and isinstance(tts_messages, dict):
        valid_keys = []
        for k in tts_messages:
            try:
                valid_keys.append(int(k))
            except (ValueError, TypeError):
                pass
        valid_keys.sort()
        if valid_keys:
            subset = f"{valid_keys[0]}-{valid_keys[-1]}" if len(valid_keys) > 1 else str(valid_keys[0])
            names = {str(k): str(tts_messages[k]) for k in valid_keys}
            for ed in editors_out:
                if ed.get('id') == 'MESSAGES':
                    ed['ranges'] = [{'uom': '25', 'subset': subset, 'names': names}]

    return editors_out


def get_dynamic_profile_nodedefs(include_variants=False, active_ids=None):
    """
    Generate dynamic JSON nodedefs structure.
    If active_ids is provided, only matching nodeDefs are returned.
    If include_variants is False (default), duplicate ...F and ...G/L nodeDefs are omitted,
    reducing the total nodeDef count.
    """
    raw_nodedefs = _get_raw_profile_nodedefs()

    sanitized = []
    for nd in raw_nodedefs:
        nd_copy = dict(nd)
        cmds = dict(nd_copy.get('cmds', {}))
        sends = []
        for cmd in cmds.get('sends', []):
            cmd_copy = dict(cmd)
            if not cmd_copy.get('name'):
                cid = cmd_copy.get('id', '')
                cmd_copy['name'] = STANDARD_CMD_NAMES.get(cid, cid)
            sends.append(cmd_copy)
        cmds['sends'] = sends
        accepts = []
        for cmd in cmds.get('accepts', []):
            cmd_copy = dict(cmd)
            params = []
            for p in cmd_copy.get('parameters', []):
                p_copy = dict(p)
                if not p_copy.get('id'):
                    p_copy['id'] = p_copy.get('editor') or cmd_copy.get('id') or 'CMD'
                params.append(p_copy)
            if params:
                cmd_copy['parameters'] = params
            accepts.append(cmd_copy)
        cmds['accepts'] = accepts
        nd_copy['cmds'] = cmds
        sanitized.append(nd_copy)

    if active_ids is not None:
        by_exact = {nd.get('id'): nd for nd in sanitized}
        by_upper = {(nd.get('id') or '').upper(): nd for nd in sanitized}
        result = [dict(nd) for nd in sanitized if nd.get('id') in active_ids]
        for req_id in sorted(active_ids):
            if req_id not in by_exact:
                canonical = by_upper.get(req_id.upper())
                if canonical is not None:
                    alias_nd = dict(canonical)
                    alias_nd['id'] = req_id
                    result.append(alias_nd)
        return result

    if include_variants:
        return [dict(nd) for nd in sanitized]

    return [
        dict(nd) for nd in sanitized
        if nd.get('id') not in VARIANT_TO_BASE_NODEDEF
    ]


def check_any_garage_sensor_paired(controller):
    """Check if any garage door controller in the controller has a paired door sensor."""
    if controller is None:
        return True

    poly = getattr(controller, 'poly', None)
    if poly is not None and hasattr(poly, 'getNodes') and callable(poly.getNodes):
        try:
            nodes = poly.getNodes() or {}
            for node in nodes.values():
                if getattr(node, 'paired_sensor', None) is not None:
                    return True
        except Exception:
            pass

    yolink_nodes = getattr(controller, 'yolink_nodes', None)
    if isinstance(yolink_nodes, dict):
        for node in yolink_nodes.values():
            if getattr(node, 'paired_sensor', None) is not None:
                return True

    device_list = getattr(controller, 'deviceList', None)
    if isinstance(device_list, (list, tuple)):
        has_sensor = any(isinstance(d, dict) and d.get('type') == 'DoorSensor' for d in device_list)
        has_garage = any(isinstance(d, dict) and d.get('type') in ('GarageDoor', 'Finger') for d in device_list)
        if has_sensor and has_garage:
            return True

    return False


def get_dynamic_profile_payload(
    controller=None,
    temp_unit=None,
    water_unit=None,
    include_variants=False,
    delete=None,
    active_only=False,
):
    """Return the complete dynamic profile JSON payload matching IoX/PG3 updateJsonProfile schema.
    If active_only is True, filters nodeDefs and editors to only active nodes when controller is available.
    """
    if temp_unit is None and controller is not None:
        temp_unit = _resolve_controller_unit(controller, 'temp_unit', 'get_temp_unit')
    if water_unit is None and controller is not None:
        water_unit = _resolve_controller_unit(controller, 'water_unit', 'get_water_unit')

    tts_messages = None
    if controller is not None:
        yo_access = getattr(controller, 'yoAccess', None)
        if yo_access is not None:
            tts_messages = getattr(yo_access, 'TtsMessages', None)

    active_ids = None
    if active_only and controller is not None:
        active_ids = get_active_nodedef_ids(controller)

    if active_ids is not None:
        nodedefs = get_dynamic_profile_nodedefs(include_variants=True, active_ids=active_ids)
        editors = get_dynamic_profile_editors(temp_unit=temp_unit, water_unit=water_unit, active_nodedefs=nodedefs, tts_messages=tts_messages)
    else:
        nodedefs = get_dynamic_profile_nodedefs(include_variants=include_variants)
        editors = get_dynamic_profile_editors(temp_unit=temp_unit, water_unit=water_unit, tts_messages=tts_messages)

    # If no garage door / finger is paired with a door sensor, prune DON/DOF from YOGARAGE
    has_garage_sensor = check_any_garage_sensor_paired(controller)
    if not has_garage_sensor:
        new_nodedefs = []
        for nd in nodedefs:
            if (nd.get('id') or '').upper() == 'YOGARAGE':
                nd_copy = dict(nd)
                cmds = dict(nd.get('cmds', {}))
                cmds['accepts'] = [dict(c) for c in cmds.get('accepts', []) if c.get('id') in ('TOGGLE', 'SET_TIME')]
                cmds['sends'] = []
                nd_copy['cmds'] = cmds
                new_props = []
                for prop in nd.get('properties', []):
                    p_copy = dict(prop)
                    if p_copy.get('id') == 'ST':
                        p_copy['editor'] = 'STATUS'
                        p_copy['name'] = 'Node Server Status'
                    new_props.append(p_copy)
                nd_copy['properties'] = new_props
                nd_copy['icon'] = 'Switch'
                new_nodedefs.append(nd_copy)
            else:
                new_nodedefs.append(nd)
        nodedefs = new_nodedefs

    payload = {
        'editors': editors,
        'nodedefs': nodedefs,
        'linkdefs': [],
    }
    if delete is not None:
        payload['delete'] = delete
    return payload


def get_profile_driver_names():
    """
    Extract the mapping of (nodeDefId, driver_id) -> display name.
    1. First tries dynamic JSON profile definitions (including all variants and aliases).
    2. If not available from dynamic profiles, falls back to profile directory (nodedefs.xml + en_us.txt).
    Cached after the first load.
    """
    global _profile_driver_names
    if _profile_driver_names is not None:
        return _profile_driver_names

    _profile_driver_names = {}

    # 1. Take names from dynamic profiles if available
    try:
        for nd in get_dynamic_profile_nodedefs(include_variants=True):
            node_id = nd.get('id')
            for prop in nd.get('properties', []):
                driver_id = prop.get('id')
                name = prop.get('name')
                if node_id and driver_id and name:
                    if name == driver_id and driver_id in DRIVER_FALLBACK_LABELS:
                        name = DRIVER_FALLBACK_LABELS[driver_id]
                    _profile_driver_names[(node_id, driver_id)] = name

        # Also map variant aliases from base definitions if missing
        for var_id, base_id in VARIANT_TO_BASE_NODEDEF.items():
            for (nid, did), name in list(_profile_driver_names.items()):
                if nid == base_id and (var_id, did) not in _profile_driver_names:
                    _profile_driver_names[(var_id, did)] = name
    except Exception as e:
        logging.warning(f'Could not load driver names from dynamic profile: {e}')

    # 2. If not available from dynamic profiles, fall back to profile directory
    if not _profile_driver_names:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        xml_path = os.path.join(base_dir, 'profile', 'nodedef', 'nodedefs.xml')
        nls_path = os.path.join(base_dir, 'profile', 'nls', 'en_us.txt')
        if os.path.exists(xml_path) and os.path.exists(nls_path):
            try:
                _, _, _, st_names, _ = _parse_nls_file(nls_path)
                tree = ET.parse(xml_path)
                for node_def in tree.getroot().findall('.//nodeDef'):
                    node_id = node_def.get('id')
                    nls = node_def.get('nls')
                    if not node_id or not nls:
                        continue
                    for st in node_def.findall('.//st'):
                        driver_id = st.get('id')
                        if driver_id and (nls, driver_id) in st_names:
                            _profile_driver_names[(node_id, driver_id)] = st_names[(nls, driver_id)]

                for var_id, base_id in VARIANT_TO_BASE_NODEDEF.items():
                    for (nid, did), name in list(_profile_driver_names.items()):
                        if nid == base_id and (var_id, did) not in _profile_driver_names:
                            _profile_driver_names[(var_id, did)] = name
            except Exception as e:
                logging.warning(f'Could not load driver names from static profile: {e}')

    return _profile_driver_names


def apply_profile_driver_names(node, node_id=None):
    """
    Populate or update 'name' and dynamic 'uom' in each driver dictionary of a node instance
    using definitions extracted from dynamic or static profiles and active unit preferences.
    """
    target_id = node_id or getattr(node, 'id', None)
    if not target_id or not hasattr(node, 'drivers') or not node.drivers:
        return
    resolved_id = resolve_legacy_db_nodedef_id(node, target_id)
    if resolved_id != target_id:
        node.id = resolved_id
    lookup_id = target_id.upper()
    # Ensure instance-level drivers list does not mutate class attribute across instances
    node.drivers = [dict(d) for d in node.drivers]
    names = get_profile_driver_names()

    temp_unit = getattr(node, 'temp_unit', None)
    if temp_unit is None and hasattr(node, 'yoAccess') and hasattr(node.yoAccess, 'get_temp_unit'):
        try:
            temp_unit = node.yoAccess.get_temp_unit()
        except Exception:
            temp_unit = None

    water_unit = getattr(node, 'water_unit', None)
    if water_unit is None and hasattr(node, 'yoAccess') and hasattr(node.yoAccess, 'get_water_unit'):
        try:
            water_unit = node.yoAccess.get_water_unit()
        except Exception:
            water_unit = None

    temp_norm = normalize_temp_unit(temp_unit) if temp_unit is not None else None
    water_norm = normalize_water_unit(water_unit) if water_unit is not None else None

    for d in node.drivers:
        driver_id = d.get('driver')
        if not driver_id:
            continue
        if (lookup_id, driver_id) in names:
            d['name'] = names[(lookup_id, driver_id)]
        elif lookup_id in VARIANT_TO_BASE_NODEDEF and (VARIANT_TO_BASE_NODEDEF[lookup_id], driver_id) in names:
            d['name'] = names[(VARIANT_TO_BASE_NODEDEF[lookup_id], driver_id)]
        elif driver_id in DRIVER_FALLBACK_LABELS and 'name' not in d:
            d['name'] = DRIVER_FALLBACK_LABELS[driver_id]

        # Dynamically adjust UOM for temperature
        if temp_norm is not None:
            if temp_norm == 1 and d.get('uom') == 4:
                d['uom'] = 17
            elif temp_norm == 0 and d.get('uom') == 17:
                d['uom'] = 4

        # Dynamically adjust UOM for water volume
        if water_norm is not None:
            if d.get('uom') in (69, 35, 6, 8):
                target_uom = {0: 69, 1: 6, 2: 8, 3: 35}.get(water_norm)
                if target_uom is not None:
                    d['uom'] = target_uom


def _measure_wire_profile_bytes(payload):
    """Measure UTF-8 wire size matching udi_interface.Interface._send() MQTT JSON serialization."""
    envelope = dict(payload) if isinstance(payload, dict) else {}
    envelope['requestId'] = '00000000-0000-0000-0000-000000000000'
    return len(json.dumps({'updateprofile': envelope}).encode('utf-8'))


def _apply_range_attrs(elem, range_spec):
    """Update <range> XML element attributes from a unit editor range spec."""
    changed = False
    for attr in ('uom', 'min', 'max', 'prec'):
        if attr in range_spec and range_spec[attr] is not None:
            val_str = str(range_spec[attr])
            if elem.get(attr) != val_str:
                elem.set(attr, val_str)
                changed = True
    return changed


def sync_static_profile_units(water_unit=None, profile_dir=None):
    """
    Sync water-volume editors (FLOW, LEAKLIMIT, RUNNINGVALUE) in static profile/editor/editors.xml
    to match the configured water_unit before falling back to static updateProfile().
    Preserves single-UOM per measurement editor. Returns True if editors.xml was modified.
    """
    if not isinstance(water_unit, (int, str)) or isinstance(water_unit, bool):
        return False

    base_dir = os.path.dirname(os.path.abspath(__file__))
    target_profile_dir = profile_dir or os.path.join(base_dir, 'profile')
    xml_path = os.path.join(target_profile_dir, 'editor', 'editors.xml')
    if not os.path.exists(xml_path):
        return False

    try:
        water_norm = normalize_water_unit(water_unit)
        unit_map = _build_dynamic_unit_editors(0, water_norm)
        tree = ET.parse(xml_path)
        root = tree.getroot()
        changed = False

        for ed in root.findall('editor'):
            eid = ed.get('id')
            if eid in ('FLOW', 'LEAKLIMIT'):
                ranges = ed.findall('range')
                if ranges and eid in unit_map and unit_map[eid]:
                    if _apply_range_attrs(ranges[0], unit_map[eid][0]):
                        changed = True
            elif eid == 'RUNNINGVALUE':
                ranges = ed.findall('range')
                vol_spec = unit_map.get('RUNNINGVALUE', [None, None])[1]
                if vol_spec is not None:
                    for r in ranges:
                        if r.get('uom') != '44':
                            if _apply_range_attrs(r, vol_spec):
                                changed = True
                            break

        if changed:
            tree.write(xml_path, encoding='utf-8', xml_declaration=True)
            logging.info(f"Synced static editors.xml water unit ranges to water_norm={water_norm}")
        return changed
    except Exception as e:
        logging.warning(f"Could not sync static editors.xml water units: {e}")
        return False


def split_dynamic_profile_payload(payload, max_bytes=MAX_SAFE_PROFILE_BYTES):
    """
    Split a dynamic JSON profile payload into ordered chunks whose wire size stays within
    max_bytes (under PG3x's 32KB MQTT ceiling).
    Places optional 'delete' on the first chunk and sends all 'editors' chunks before any
    'nodedefs' or 'linkdefs' chunks so referenced editors exist before nodeDefs arrive.
    """
    if _measure_wire_profile_bytes(payload) <= max_bytes:
        return [dict(payload)]

    chunks = []
    pending_delete = payload.get('delete')

    if pending_delete is not None:
        delete_only = {
            'delete': pending_delete,
            'editors': [],
            'nodedefs': [],
            'linkdefs': [],
        }
        if _measure_wire_profile_bytes(delete_only) > max_bytes:
            raise ValueError(f"Dynamic profile delete section exceeds max_bytes ({max_bytes})")

    def _make_chunk(section_name=None, items=None, with_delete=False):
        chunk = {'editors': [], 'nodedefs': [], 'linkdefs': []}
        if with_delete and pending_delete is not None:
            chunk['delete'] = pending_delete
        if section_name is not None and items is not None:
            chunk[section_name] = list(items)
        return chunk

    for section in ('editors', 'nodedefs', 'linkdefs'):
        items = payload.get(section) or []
        if not items:
            continue

        batch = []
        for item in items:
            attach_delete = (pending_delete is not None)
            candidate = _make_chunk(section, batch + [item], with_delete=attach_delete)
            if _measure_wire_profile_bytes(candidate) <= max_bytes:
                batch.append(item)
                continue

            if not batch:
                if attach_delete:
                    chunks.append(_make_chunk(with_delete=True))
                    pending_delete = None
                    single = _make_chunk(section, [item], with_delete=False)
                    if _measure_wire_profile_bytes(single) <= max_bytes:
                        batch = [item]
                        continue
                item_id = item.get('id', 'unknown')
                raise ValueError(f"Single {section} item '{item_id}' exceeds max_bytes ({max_bytes})")

            chunks.append(_make_chunk(section, batch, with_delete=attach_delete))
            if attach_delete:
                pending_delete = None

            single = _make_chunk(section, [item], with_delete=False)
            if _measure_wire_profile_bytes(single) > max_bytes:
                item_id = item.get('id', 'unknown')
                raise ValueError(f"Single {section} item '{item_id}' exceeds max_bytes ({max_bytes})")
            batch = [item]

        if batch:
            attach_delete = (pending_delete is not None)
            chunks.append(_make_chunk(section, batch, with_delete=attach_delete))
            if attach_delete:
                pending_delete = None

    if not chunks:
        if pending_delete is not None:
            return [_make_chunk(with_delete=True)]
        return [_make_chunk()]

    return chunks


def _refresh_post_profile_node_drivers(controller):
    """Force-refresh retain mode drivers on live nodes after profile update completes."""
    if controller is None:
        return
    nodes = None
    poly = getattr(controller, 'poly', None)
    if poly is not None and hasattr(poly, 'getNodes') and callable(poly.getNodes):
        try:
            candidate = poly.getNodes()
            if isinstance(candidate, dict):
                nodes = candidate
        except Exception:
            pass
    if not isinstance(nodes, dict):
        ynodes = getattr(controller, 'yolink_nodes', None)
        if isinstance(ynodes, dict):
            nodes = ynodes
    if not isinstance(nodes, dict):
        return

    for node in list(nodes.values()):
        if node is None:
            continue
        mod = getattr(type(node), '__module__', '') or ''
        if mod.startswith('unittest.mock'):
            continue
        refresh_fn = getattr(node, 'refresh_retain_driver', None)
        if callable(refresh_fn):
            try:
                refresh_fn(force=True)
            except Exception as e:
                logging.debug(f'Post-profile retain refresh failed for {getattr(node, "address", "unknown")}: {e}')


def update_dynamic_profile(controller, include_variants=False):
    """
    Push dynamic JSON profile to IoX/PG3 via updateJsonProfile once nodes are done initializing.
    Automatically prunes to active nodeDefs when available and splits payloads into ordered
    chunks under MAX_SAFE_PROFILE_BYTES (for PG3x's 32KB MQTT ceiling).
    Falls back to static updateProfile (syncing editors.xml water units first) if
    updateJsonProfile is unavailable, cannot chunk an atomic entry, or fails.
    """
    base_dir = os.path.dirname(os.path.abspath(__file__))
    profile_dir = os.path.join(base_dir, 'profile')

    def _clear_profile_notice():
        if controller is None:
            return
        if hasattr(controller, 'remove_notice'):
            try:
                controller.remove_notice("profile")
                return
            except Exception:
                pass
        poly = getattr(controller, 'poly', None)
        if poly is not None and hasattr(poly, 'Notices') and 'profile' in poly.Notices:
            try:
                poly.Notices.delete('profile')
            except Exception:
                pass

    def _fallback_to_static_profile():
        poly = getattr(controller, 'poly', None) if controller is not None else None
        water_unit = _resolve_controller_unit(controller, 'water_unit', 'get_water_unit')
        sync_static_profile_units(water_unit=water_unit, profile_dir=profile_dir)
        static_updater = getattr(poly, 'updateProfile', None) if poly is not None else None
        if os.path.isdir(profile_dir) and callable(static_updater):
            try:
                static_updater()
                logging.info("Static profile updated successfully via updateProfile fallback")
                return True
            except Exception as e:
                logging.error(f"updateProfile fallback failed: {e}")
                return False
        return False

    updater = getattr(controller.poly, "updateJsonProfile", None) if controller and hasattr(controller, 'poly') else None
    if not callable(updater):
        logging.info("updateJsonProfile is not available; falling back to static updateProfile")
        ok = _fallback_to_static_profile()
        if ok:
            _refresh_post_profile_node_drivers(controller)
        _clear_profile_notice()
        return

    # 1. Generate full dynamic JSON profile payload
    payload = get_dynamic_profile_payload(controller=controller, include_variants=include_variants)
    payload_json = json.dumps(payload, separators=(',', ':'))
    payload_bytes = len(payload_json.encode('utf-8'))
    payload_wire_bytes = _measure_wire_profile_bytes(payload)

    logging.info(
        f"Dynamic JSON profile payload generated: {payload_bytes} bytes compact / {payload_wire_bytes} wire bytes "
        f"({len(payload.get('nodedefs', []))} nodedefs, "
        f"{len(payload.get('editors', []))} editors, "
        f"{len(payload.get('linkdefs', []))} linkdefs)"
    )

    # Save full payload dump for debugging
    debug_file = os.path.join(base_dir, 'profile_payload_debug.json')
    try:
        with open(debug_file, 'w', encoding='utf-8') as f:
            f.write(payload_json)
        logging.debug(f"Saved full dynamic profile payload debug dump to {debug_file}")
    except Exception as err:
        logging.debug(f"Could not write {debug_file}: {err}")

    # 2. Generate active-node pruned profile when available
    active_ids = get_active_nodedef_ids(controller)
    pruned_payload = None

    if active_ids is not None:
        pruned_payload = get_dynamic_profile_payload(controller=controller, active_only=True)
        pruned_json = json.dumps(pruned_payload, separators=(',', ':'))
        pruned_bytes = len(pruned_json.encode('utf-8'))
        pruned_wire_bytes = _measure_wire_profile_bytes(pruned_payload)
        logging.info(
            f"Active-node pruned profile generated: {pruned_bytes} bytes compact / {pruned_wire_bytes} wire bytes "
            f"({len(pruned_payload.get('nodedefs', []))} nodedefs, "
            f"{len(pruned_payload.get('editors', []))} editors)"
        )
        pruned_debug_file = os.path.join(base_dir, 'profile_payload_pruned_debug.json')
        try:
            with open(pruned_debug_file, 'w', encoding='utf-8') as f:
                json.dump(pruned_payload, f, indent=2)
            logging.debug(f"Saved active-node profile debug dump to {pruned_debug_file}")
        except Exception:
            pass

    target_payload = pruned_payload if pruned_payload is not None else payload

    # 3. Split payload into chunks under PG3x's 32KB MQTT ceiling
    try:
        chunks = split_dynamic_profile_payload(target_payload, max_bytes=MAX_SAFE_PROFILE_BYTES)
    except ValueError as e:
        logging.warning(
            f"Dynamic profile could not be split under {MAX_SAFE_PROFILE_BYTES} wire bytes ({e}); "
            "skipping updateJsonProfile and falling back directly to static updateProfile"
        )
        ok = _fallback_to_static_profile()
        if ok:
            _refresh_post_profile_node_drivers(controller)
        _clear_profile_notice()
        return ok

    # 4. Send chunks sequentially via updateJsonProfile
    json_ok = True
    total_chunks = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        chunk_wire_bytes = _measure_wire_profile_bytes(chunk)
        logging.info(
            f"Sending dynamic JSON profile chunk {idx}/{total_chunks} to PG3 via updateJsonProfile "
            f"({chunk_wire_bytes} wire bytes, {len(chunk.get('editors', []))} editors, "
            f"{len(chunk.get('nodedefs', []))} nodedefs)..."
        )
        try:
            updater(dict(chunk), {"waitResponse": True})
        except TypeError:
            try:
                updater(dict(chunk))
            except Exception as e:
                logging.warning(
                    f"updateJsonProfile failed on chunk {idx}/{total_chunks}: {e}; "
                    f"size was {chunk_wire_bytes} wire bytes"
                )
                json_ok = False
                break
        except Exception as e:
            logging.warning(
                f"updateJsonProfile failed on chunk {idx}/{total_chunks}: {e}; "
                f"size was {chunk_wire_bytes} wire bytes"
            )
            json_ok = False
            break

    if json_ok:
        logging.info(f"Dynamic JSON profile updated successfully via updateJsonProfile ({total_chunks} chunk(s))")
        _refresh_post_profile_node_drivers(controller)
    else:
        logging.warning(
            f"Dynamic JSON profile update failed (chunked into {total_chunks} chunk(s)); "
            "falling back to static updateProfile"
        )
        if _fallback_to_static_profile():
            _refresh_post_profile_node_drivers(controller)

    _clear_profile_notice()
