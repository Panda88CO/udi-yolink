#!/usr/bin/env python3
"""Per-node state and control-parameter persistence helpers.

Primary storage uses Polyglot PG3 customData (node DB) under keys
``node_state_<address>``, mirrored atomically to ``state/<address>.json`` as a
backup. Reads fall back seamlessly to the backup JSON file, legacy
``<address>.json`` / ``<address>_custom.json`` files, and PG3 node driver DB
records (``db_getNodeDrivers`` / ``db_getNodeDriver``).
"""

import copy
import json
import os
import threading
import time

try:
    import udi_interface
    logging = udi_interface.LOGGER
except ImportError:
    import logging


STATE_DIR = 'state'
SCHEMA_VERSION = 1
RETAIN_MODES = ('off', 'passive', 'params', 'state', 'all')
RETAIN_MODE_TO_INT = {'off': 0, 'passive': 1, 'params': 2, 'state': 3, 'all': 4}
INT_TO_RETAIN_MODE = {0: 'off', 1: 'passive', 2: 'params', 3: 'state', 4: 'all'}
_CUSTOM_KEY_PREFIX = 'node_state_'
_UNKNOWN_SENTINELS = (None, '', 99, '99')
_state_lock = threading.RLock()


def _is_mock_obj(obj):
    if obj is None:
        return False
    mod = getattr(type(obj), '__module__', '') or ''
    return mod.startswith('unittest.mock')


def _is_real_scalar(val):
    if _is_mock_obj(val):
        return False
    return isinstance(val, (str, int, float, bool))


def _is_dict_like(obj):
    if obj is None or _is_mock_obj(obj):
        return False
    return isinstance(obj, dict) or (hasattr(obj, 'keys') and hasattr(obj, '__getitem__'))


def _safe_address(node):
    raw = getattr(node, 'address', None)
    if not isinstance(raw, str):
        return ''
    return raw.strip()


def _backup_filename_address(address):
    return address.replace('/', '_').replace('\\', '_').replace('..', '_')


def _state_file_path(address):
    return os.path.join(STATE_DIR, f'{_backup_filename_address(address)}.json')


def retain_mode_to_int(*args):
    """Convert retain mode name to IoX RETAINMODE index (0..4); supports bound or unbound calls."""
    if len(args) == 1:
        mode = args[0]
    elif len(args) == 2:
        mode = args[1]
    else:
        return 1
    if isinstance(mode, bool):
        return 1
    if isinstance(mode, int):
        return mode if mode in INT_TO_RETAIN_MODE else 1
    if isinstance(mode, str):
        s = mode.strip().lower()
        if s in RETAIN_MODE_TO_INT:
            return RETAIN_MODE_TO_INT[s]
        try:
            idx = int(s)
            if idx in INT_TO_RETAIN_MODE:
                return idx
        except ValueError:
            pass
    return 1


def int_to_retain_mode(*args):
    """Convert IoX RETAINMODE value (0..4 or mode string) to canonical mode; None if invalid."""
    if len(args) == 1:
        val = args[0]
    elif len(args) == 2:
        val = args[1]
    else:
        return None
    if _is_mock_obj(val) or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return INT_TO_RETAIN_MODE.get(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in RETAIN_MODE_TO_INT:
            return s
        try:
            return INT_TO_RETAIN_MODE.get(int(s))
        except ValueError:
            return None
    return None


def _normalize_retain_mode(raw, default='passive'):
    if _is_mock_obj(raw):
        return default
    if isinstance(raw, bool):
        return 'all' if raw else 'passive'
    if isinstance(raw, int):
        if raw == 1:
            return 'all'
        if raw == 0:
            return 'passive'
        return default
    if isinstance(raw, str):
        s = raw.strip().lower()
        if s in ('off', 'none', 'disable', 'disabled'):
            return 'off'
        if s in ('passive', 'false', 'no', '0'):
            return 'passive'
        if s in ('params', 'param', 'parameters'):
            return 'params'
        if s == 'state':
            return 'state'
        if s in ('all', 'both', 'active', 'true', 'yes', '1'):
            return 'all'
    return default


def _iter_custom_param_dicts(node):
    poly = getattr(node, 'poly', None)
    if poly is None:
        return

    sources = []
    if hasattr(poly, 'getCustomParams') and callable(poly.getCustomParams):
        try:
            cp = poly.getCustomParams()
            if _is_dict_like(cp):
                sources.append(cp)
        except Exception:
            pass

    if hasattr(poly, 'customParams'):
        try:
            cp = getattr(poly, 'customParams', None)
            if _is_dict_like(cp):
                sources.append(cp)
        except Exception:
            pass

    primary = getattr(node, 'primary', None)
    if isinstance(primary, str) and primary and hasattr(poly, 'getNode') and callable(poly.getNode):
        try:
            primary_node = poly.getNode(primary)
            if primary_node is not None and not _is_mock_obj(primary_node):
                p_params = getattr(primary_node, 'Parameters', None)
                if _is_dict_like(p_params):
                    sources.append(p_params)
        except Exception:
            pass

    for src in sources:
        try:
            keys = list(src.keys())
        except Exception:
            continue
        for key in keys:
            if not isinstance(key, str):
                continue
            try:
                val = src[key]
            except Exception:
                continue
            if _is_real_scalar(val):
                yield key, val


def get_node_retain_mode(node):
    """Resolve per-node retention mode: 'off' | 'passive' | 'params' | 'state' | 'all'."""
    addr = _safe_address(node)

    # First check explicit per-node retain_mode persisted in node state record (IoX SETRETAIN)
    cached = getattr(node, '_retained_state_record', None)
    if isinstance(cached, dict):
        cached_mode = cached.get('retain_mode')
        if isinstance(cached_mode, str) and cached_mode in RETAIN_MODES:
            return cached_mode
    elif addr:
        rec = _read_customdata(node, addr)
        if rec is None:
            rec = _read_backup_file(_state_file_path(addr), node)
        if isinstance(rec, dict):
            rec_mode = rec.get('retain_mode')
            if isinstance(rec_mode, str) and rec_mode in RETAIN_MODES:
                return rec_mode

    target_key = f'retain_state_{addr.lower()}' if addr else None
    nodes_list_raw = None
    default_raw = None

    for key, val in _iter_custom_param_dicts(node):
        kl = key.strip().lower()
        if target_key and kl == target_key:
            return _normalize_retain_mode(val, default='passive')
        if kl == 'retain_state_nodes' and nodes_list_raw is None:
            nodes_list_raw = val
        elif kl == 'retain_state_default' and default_raw is None:
            default_raw = val

    if isinstance(nodes_list_raw, str) and nodes_list_raw.strip() and addr:
        tokens = [
            tok.strip().lower()
            for tok in nodes_list_raw.replace(';', ',').split(',')
            if tok.strip()
        ]
        if addr.lower() in tokens or '*' in tokens:
            return 'all'

    if default_raw is not None:
        return _normalize_retain_mode(default_raw, default='passive')

    return 'passive'


def _empty_record(node):
    node_id = getattr(node, 'id', '')
    if not isinstance(node_id, str):
        node_id = ''
    return {
        'schema_version': SCHEMA_VERSION,
        'node_id': node_id,
        'address': _safe_address(node),
        'updated_at': 0,
        'state': {},
        'params': {},
        'drivers': {},
    }


def _normalize_record(raw, node):
    if _is_mock_obj(raw):
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            return None
    if not isinstance(raw, dict):
        return None

    record = _empty_record(node)
    if isinstance(raw.get('schema_version'), int):
        record['schema_version'] = raw['schema_version']
    if isinstance(raw.get('node_id'), str) and raw.get('node_id'):
        record['node_id'] = raw['node_id']
    if isinstance(raw.get('address'), str) and raw.get('address'):
        record['address'] = raw['address']
    if isinstance(raw.get('updated_at'), (int, float)):
        record['updated_at'] = int(raw['updated_at'])
    retain_mode = raw.get('retain_mode')
    if isinstance(retain_mode, str) and retain_mode.strip().lower() in RETAIN_MODES:
        record['retain_mode'] = retain_mode.strip().lower()

    if isinstance(raw.get('state'), dict):
        for k, v in raw['state'].items():
            if isinstance(k, str) and _is_real_scalar(v):
                record['state'][k] = v

    if isinstance(raw.get('params'), dict):
        for k, v in raw['params'].items():
            if isinstance(k, str) and _is_real_scalar(v):
                record['params'][k] = v

    if isinstance(raw.get('drivers'), dict):
        for drv, entry in raw['drivers'].items():
            if not isinstance(drv, str):
                continue
            if isinstance(entry, dict):
                val = entry.get('value')
                uom = entry.get('uom')
                if _is_real_scalar(val) and val not in _UNKNOWN_SENTINELS:
                    item = {'value': val}
                    if isinstance(uom, int):
                        item['uom'] = uom
                    record['drivers'][drv] = item
            elif _is_real_scalar(entry) and entry not in _UNKNOWN_SENTINELS:
                record['drivers'][drv] = {'value': entry}

    return record


def _get_customdata_store(poly):
    if poly is None:
        return None
    try:
        from udiYolinkLib import get_shared_customdata
        cd = get_shared_customdata(poly)
        if _is_mock_obj(cd):
            return None
        return cd
    except Exception as e:
        logging.debug(f'udiNodeState: get_shared_customdata failed: {e}')
        return None


def _read_customdata(node, address):
    cd = _get_customdata_store(getattr(node, 'poly', None))
    if cd is None or not address:
        return None
    key = f'{_CUSTOM_KEY_PREFIX}{address}'
    try:
        val = cd.get(key) if hasattr(cd, 'get') else cd[key]
    except KeyError:
        return None
    except Exception as e:
        logging.debug(f'udiNodeState: customData read error for {address}: {e}')
        return None
    return _normalize_record(val, node)


def _write_customdata(node, address, record):
    cd = _get_customdata_store(getattr(node, 'poly', None))
    if cd is None or not address:
        return False
    key = f'{_CUSTOM_KEY_PREFIX}{address}'
    try:
        cd[key] = json.dumps(record, separators=(',', ':'))
        return True
    except Exception as e:
        logging.debug(f'udiNodeState: customData write error for {address}: {e}')
        return False


def _read_backup_file(path, node):
    if not path:
        return None
    try:
        with open(path, 'r') as fh:
            data = json.load(fh)
        return _normalize_record(data, node)
    except FileNotFoundError:
        return None
    except Exception as e:
        logging.debug(f'udiNodeState: backup read failed for {path}: {e}')
        return None


def _write_backup_file(path, record):
    if not path:
        return False
    parent = os.path.dirname(path) or '.'
    tmp_path = f'{path}.tmp.{os.getpid()}.{threading.get_ident()}'
    try:
        os.makedirs(parent, exist_ok=True)
        with open(tmp_path, 'w') as fh:
            json.dump(record, fh, indent=2, sort_keys=True)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except Exception:
                pass
        os.replace(tmp_path, path)
        return True
    except Exception as e:
        logging.debug(f'udiNodeState: backup write failed for {path}: {e}')
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass
        return False


def _read_legacy_files(address, legacy_keys=None):
    if not address:
        return {}
    safe_addr = _backup_filename_address(address)
    params = {}
    for fname in (f'{safe_addr}.json', f'{safe_addr}_custom.json'):
        try:
            with open(fname, 'r') as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                continue
            for k, v in data.items():
                if not isinstance(k, str) or not _is_real_scalar(v):
                    continue
                if legacy_keys is None or k in legacy_keys:
                    params[k] = v
        except FileNotFoundError:
            continue
        except Exception as e:
            logging.debug(f'udiNodeState: legacy read skipped for {fname}: {e}')
    return params


def _coerce_db_number(raw):
    if isinstance(raw, bool):
        return int(raw)
    if isinstance(raw, (int, float)):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        try:
            return float(s) if '.' in s else int(s)
        except ValueError:
            return raw
    return None


def _read_pg3_drivers(node, address, driver_map):
    if not address or not isinstance(driver_map, dict) or not driver_map:
        return None
    poly = getattr(node, 'poly', None)
    if poly is None:
        return None

    raw_values = {}
    if hasattr(poly, 'db_getNodeDrivers') and callable(poly.db_getNodeDrivers):
        try:
            db_drivers = poly.db_getNodeDrivers(address)
            if isinstance(db_drivers, list):
                for item in db_drivers:
                    if not isinstance(item, dict):
                        continue
                    drv = item.get('driver')
                    val = item.get('value')
                    if isinstance(drv, str) and drv in driver_map and _is_real_scalar(val):
                        if val not in _UNKNOWN_SENTINELS and str(val).strip() != '':
                            raw_values[drv] = (val, item.get('uom'))
        except Exception as e:
            logging.debug(f'udiNodeState: db_getNodeDrivers error for {address}: {e}')

    if hasattr(poly, 'db_getNodeDriver') and callable(poly.db_getNodeDriver):
        for drv in driver_map:
            if drv in raw_values:
                continue
            try:
                entry = poly.db_getNodeDriver(address, drv)
                if isinstance(entry, dict):
                    val = entry.get('value')
                    uom = entry.get('uom')
                else:
                    val = entry
                    uom = None
                if _is_real_scalar(val) and val not in _UNKNOWN_SENTINELS and str(val).strip() != '':
                    raw_values[drv] = (val, uom)
            except Exception:
                pass

    if not raw_values:
        return None

    record = _empty_record(node)
    for drv, (raw_val, raw_uom) in raw_values.items():
        coerced = _coerce_db_number(raw_val)
        if coerced in _UNKNOWN_SENTINELS:
            continue
        spec = driver_map.get(drv) or {}
        uom = raw_uom if isinstance(raw_uom, int) else spec.get('uom')
        drv_entry = {'value': coerced}
        if isinstance(uom, int):
            drv_entry['uom'] = uom
        record['drivers'][drv] = drv_entry

        section = spec.get('section')
        key = spec.get('key')
        transform = spec.get('transform')
        if section in ('state', 'params') and isinstance(key, str) and key:
            mapped_val = coerced
            if callable(transform):
                try:
                    mapped_val = transform(coerced)
                except Exception:
                    mapped_val = None
            if mapped_val is not None and key not in record[section]:
                record[section][key] = mapped_val

    if not record['drivers'] and not record['state'] and not record['params']:
        return None
    record['updated_at'] = int(time.time())
    return record


def load_node_state(self, driver_map=None, legacy_keys=None):
    """Load retained state/params/drivers for a node via ordered fallback.

    Order:
    1. PG3 customData (node DB)
    2. state/<address>.json backup file (backfills customData)
    3. Legacy <address>.json / <address>_custom.json files
    4. PG3 node driver DB (db_getNodeDrivers / db_getNodeDriver)
    5. Empty default record
    """
    address = _safe_address(self)
    if not address:
        return _empty_record(self)

    with _state_lock:
        record = _read_customdata(self, address)
        if record is not None:
            self._retained_state_record = copy.deepcopy(record)
            return copy.deepcopy(record)

        backup_path = _state_file_path(address)
        record = _read_backup_file(backup_path, self)
        if record is not None:
            _write_customdata(self, address, record)
            self._retained_state_record = copy.deepcopy(record)
            return copy.deepcopy(record)

        legacy_params = _read_legacy_files(address, legacy_keys=legacy_keys)
        if legacy_params:
            record = _empty_record(self)
            record['params'].update(legacy_params)
            record['updated_at'] = int(time.time())
            _write_customdata(self, address, record)
            _write_backup_file(backup_path, record)
            self._retained_state_record = copy.deepcopy(record)
            return copy.deepcopy(record)

        record = _read_pg3_drivers(self, address, driver_map)
        if record is not None:
            _write_customdata(self, address, record)
            _write_backup_file(backup_path, record)
            self._retained_state_record = copy.deepcopy(record)
            return copy.deepcopy(record)

        record = _empty_record(self)
        self._retained_state_record = copy.deepcopy(record)
        return copy.deepcopy(record)


def set_node_retain_mode(self, mode):
    """Persist per-node retention mode to customData and state/<address>.json."""
    norm = int_to_retain_mode(mode)
    if norm is None:
        return None

    address = _safe_address(self)
    if not address:
        return norm

    with _state_lock:
        cached = getattr(self, '_retained_state_record', None)
        if isinstance(cached, dict):
            record = _normalize_record(cached, self) or _empty_record(self)
        else:
            record = load_node_state(self)

        record['retain_mode'] = norm
        record['updated_at'] = int(time.time())
        node_id = getattr(self, 'id', '')
        if isinstance(node_id, str) and node_id:
            record['node_id'] = node_id
        record['address'] = address

        backup_path = _state_file_path(address)
        _write_customdata(self, address, record)
        _write_backup_file(backup_path, record)
        self._retained_state_record = copy.deepcopy(record)
        return norm


def save_node_state(self, state=None, params=None, drivers=None, merge=True, force=False):
    """Persist node state, params, and drivers to customData and state/<address>.json."""
    address = _safe_address(self)
    if not address:
        return False

    with _state_lock:
        cached = getattr(self, '_retained_state_record', None)
        if merge and isinstance(cached, dict):
            record = _normalize_record(cached, self) or _empty_record(self)
        elif merge:
            record = load_node_state(self)
        else:
            record = _empty_record(self)

        prev_snapshot = (
            record.get('retain_mode'),
            copy.deepcopy(record['state']),
            copy.deepcopy(record['params']),
            copy.deepcopy(record['drivers']),
        )

        if isinstance(state, dict):
            for k, v in state.items():
                if isinstance(k, str) and _is_real_scalar(v) and v not in _UNKNOWN_SENTINELS:
                    record['state'][k] = v

        if isinstance(params, dict):
            for k, v in params.items():
                if isinstance(k, str) and _is_real_scalar(v) and v not in _UNKNOWN_SENTINELS:
                    record['params'][k] = v

        if isinstance(drivers, dict):
            for drv, entry in drivers.items():
                if not isinstance(drv, str):
                    continue
                if isinstance(entry, dict):
                    val = entry.get('value')
                    uom = entry.get('uom')
                    if _is_real_scalar(val) and val not in _UNKNOWN_SENTINELS:
                        item = {'value': val}
                        if isinstance(uom, int):
                            item['uom'] = uom
                        record['drivers'][drv] = item
                elif _is_real_scalar(entry) and entry not in _UNKNOWN_SENTINELS:
                    existing_uom = None
                    if isinstance(record['drivers'].get(drv), dict):
                        existing_uom = record['drivers'][drv].get('uom')
                    item = {'value': entry}
                    if isinstance(existing_uom, int):
                        item['uom'] = existing_uom
                    record['drivers'][drv] = item

        new_snapshot = (
            record.get('retain_mode'),
            record['state'],
            record['params'],
            record['drivers'],
        )
        backup_path = _state_file_path(address)
        if not force and new_snapshot == prev_snapshot and os.path.exists(backup_path):
            self._retained_state_record = copy.deepcopy(record)
            return False

        record['updated_at'] = int(time.time())
        node_id = getattr(self, 'id', '')
        if isinstance(node_id, str) and node_id:
            record['node_id'] = node_id
        record['address'] = address

        _write_customdata(self, address, record)
        _write_backup_file(backup_path, record)
        self._retained_state_record = copy.deepcopy(record)
        return True


def restore_node_drivers(self, record, allowed_drivers=None):
    """Passively populate IoX node drivers from a retained state record."""
    if not isinstance(record, dict):
        return {}
    drivers = record.get('drivers')
    if not isinstance(drivers, dict):
        return {}
    if not hasattr(self, 'my_setDriver') or not callable(self.my_setDriver):
        return {}

    restored = {}
    for drv, entry in drivers.items():
        if allowed_drivers is not None and drv not in allowed_drivers:
            continue
        if isinstance(entry, dict):
            val = entry.get('value')
            uom = entry.get('uom')
        else:
            val = entry
            uom = None
        if not _is_real_scalar(val) or val in _UNKNOWN_SENTINELS:
            continue
        try:
            if isinstance(uom, int):
                self.my_setDriver(drv, val, uom)
            else:
                self.my_setDriver(drv, val)
            restored[drv] = val
        except Exception as e:
            logging.debug(f'udiNodeState: failed restoring driver {drv} on {_safe_address(self)}: {e}')
    return restored


def save_all_node_states(poly):
    """Flush retained state across all registered Polyglot nodes during shutdown."""
    if poly is None or not hasattr(poly, 'getNodes') or not callable(poly.getNodes):
        return 0
    try:
        nodes = poly.getNodes()
    except Exception as e:
        logging.debug(f'udiNodeState: save_all_node_states getNodes failed: {e}')
        return 0
    if not _is_dict_like(nodes):
        return 0

    flushed = 0
    for node in list(nodes.values()):
        if node is None or _is_mock_obj(node):
            continue
        persist_fn = getattr(node, 'persist_state', None)
        if callable(persist_fn):
            try:
                persist_fn(force=True)
                flushed += 1
            except Exception as e:
                logging.debug(f'udiNodeState: persist_state failed for {_safe_address(node)}: {e}')
    if flushed:
        logging.info(f'udiNodeState: flushed retained state for {flushed} node(s) during shutdown')
    return flushed


_RETAIN_EXCLUDED_DRIVERS = frozenset(('GV20', 'GV30', 'GV29'))


def extract_command_value(self, command, query_prefix='RETAINMODE'):
    """Extract a scalar command value from command['value'] or command['query']."""
    if not isinstance(command, dict):
        return None
    raw_val = command.get('value')
    if raw_val is None:
        query = command.get('query')
        if isinstance(query, dict):
            raw_val = query.get(f'{query_prefix}.uom25')
            if raw_val is None:
                prefix_upper = str(query_prefix).upper()
                for k, v in query.items():
                    if isinstance(k, str) and k.upper().startswith(prefix_upper):
                        raw_val = v
                        break
            if raw_val is None and query:
                raw_val = next(iter(query.values()), None)
    return raw_val


def init_retain_tracking(self):
    """Idempotently initialize per-node retention runtime state attributes."""
    if not isinstance(getattr(self, '_retained_state', None), dict):
        self._retained_state = {}
    if not hasattr(self, '_was_offline'):
        self._was_offline = False
    if not hasattr(self, '_last_active_restore_ts'):
        self._last_active_restore_ts = 0.0
    if not hasattr(self, '_restoring_state'):
        self._restoring_state = False
    if not isinstance(getattr(self, '_last_driver_values', None), dict):
        self._last_driver_values = {}


def get_retain_driver_id(self):
    """Return the driver ID storing the retain mode for this node."""
    drv_id = getattr(self, '_RETAIN_DRIVER_ID', 'GV29')
    return drv_id if isinstance(drv_id, str) and drv_id else 'GV29'


def has_retained_driver(self, driver_id='ST'):
    """Return True if a non-sentinel retained value exists for driver_id when mode != 'off'."""
    if get_node_retain_mode(self) == 'off':
        return False
    retained = getattr(self, '_retained_state', None)
    if not isinstance(retained, dict):
        return False
    drivers = retained.get('drivers')
    if isinstance(drivers, dict) and driver_id in drivers:
        entry = drivers[driver_id]
        val = entry.get('value') if isinstance(entry, dict) else entry
        if _is_real_scalar(val) and val not in _UNKNOWN_SENTINELS:
            return True
    if driver_id == 'ST':
        state = retained.get('state')
        if isinstance(state, dict) and state:
            for val in state.values():
                if _is_real_scalar(val) and val not in _UNKNOWN_SENTINELS:
                    return True
    return False


def refresh_retain_driver(self, force=True):
    """Report the node's retain mode driver (GV29 by default) to IoX/eisy-ui."""
    mode = get_node_retain_mode(self)
    drv_id = get_retain_driver_id(self)
    if hasattr(self, 'my_setDriver') and callable(self.my_setDriver):
        self.my_setDriver(drv_id, retain_mode_to_int(mode), 25, force=force)


def collect_retained_drivers(self, extra_drivers=None, exclude=None):
    """Collect last reported valid driver values for passive retention."""
    drv_id = get_retain_driver_id(self)
    excluded = set(_RETAIN_EXCLUDED_DRIVERS)
    excluded.add(drv_id)
    if exclude:
        excluded.update(exclude)

    collected = {}
    last_vals = getattr(self, '_last_driver_values', None)
    if isinstance(last_vals, dict):
        for drv, entry in last_vals.items():
            if not isinstance(drv, str) or drv in excluded:
                continue
            if isinstance(entry, dict):
                val = entry.get('value')
                uom = entry.get('uom')
            else:
                val = entry
                uom = None
            if not _is_real_scalar(val) or val in _UNKNOWN_SENTINELS:
                continue
            if drv == 'TIME' and val == 0:
                continue
            item = {'value': val}
            if isinstance(uom, int):
                item['uom'] = uom
            collected[drv] = item

    if isinstance(extra_drivers, dict):
        for drv, entry in extra_drivers.items():
            if not isinstance(drv, str) or drv in excluded:
                continue
            if isinstance(entry, dict):
                val = entry.get('value')
                uom = entry.get('uom')
            else:
                val = entry
                uom = None
            if not _is_real_scalar(val) or val in _UNKNOWN_SENTINELS:
                continue
            if drv == 'TIME' and val == 0:
                continue
            item = {'value': val}
            if isinstance(uom, int):
                item['uom'] = uom
            collected[drv] = item

    return collected


def load_and_restore_retained_state(self):
    """Load persisted node state, update retain mode driver, restore attrs and drivers."""
    init_retain_tracking(self)
    driver_map = getattr(self, '_RETAIN_DRIVER_MAP', None)
    legacy_keys = getattr(self, '_RETAIN_LEGACY_KEYS', None)
    record = load_node_state(self, driver_map=driver_map, legacy_keys=legacy_keys)
    self._retained_state = record if isinstance(record, dict) else {}
    refresh_retain_driver(self, force=True)
    if get_node_retain_mode(self) == 'off':
        return {}

    restore_attrs = getattr(self, '_restore_retained_attrs', None)
    if callable(restore_attrs):
        try:
            restore_attrs(
                self._retained_state.get('state', {}),
                self._retained_state.get('params', {}),
            )
        except Exception as e:
            logging.debug(f'udiNodeState: _restore_retained_attrs failed for {_safe_address(self)}: {e}')

    allowed_fn = getattr(self, '_get_retain_allowed_drivers', None)
    if callable(allowed_fn):
        allowed = allowed_fn()
    elif getattr(self, '_RETAIN_ALLOWED_DRIVERS', None) is not None:
        allowed = getattr(self, '_RETAIN_ALLOWED_DRIVERS')
    else:
        drv_id = get_retain_driver_id(self)
        excluded = set(_RETAIN_EXCLUDED_DRIVERS)
        excluded.add(drv_id)
        allowed = tuple(
            d.get('driver')
            for d in getattr(self, 'drivers', ())
            if isinstance(d, dict) and d.get('driver') and d.get('driver') not in excluded
        )

    restore_node_drivers(self, self._retained_state, allowed_drivers=allowed)
    return self._retained_state


def persist_state(self, force=False, **overrides):
    """Persist node state, params, and tracked drivers according to retain mode."""
    if get_node_retain_mode(self) == 'off':
        return False

    init_retain_tracking(self)
    state_payload = {}
    params_payload = {}
    extra_drivers = None

    snap_fn = getattr(self, '_collect_retain_snapshot', None)
    if callable(snap_fn):
        snap = snap_fn(**overrides)
        if isinstance(snap, tuple):
            if len(snap) == 2:
                state_payload, params_payload = snap
            elif len(snap) >= 3:
                state_payload, params_payload, extra_drivers = snap[0], snap[1], snap[2]

    drivers_payload = collect_retained_drivers(self, extra_drivers=extra_drivers)
    saved = save_node_state(
        self,
        state=state_payload if isinstance(state_payload, dict) else {},
        params=params_payload if isinstance(params_payload, dict) else {},
        drivers=drivers_payload,
        merge=True,
        force=force,
    )
    cached = getattr(self, '_retained_state_record', None)
    if isinstance(cached, dict):
        self._retained_state = cached
    return saved


def set_retain_mode(self, command):
    """Handle IoX SETRETAIN command and persist the updated retention mode."""
    logging.debug(f'set_retain_mode {command}')
    raw_val = extract_command_value(self, command, 'RETAINMODE')
    mode = int_to_retain_mode(raw_val)
    if mode is None:
        logging.error(f'{type(self).__name__} set_retain_mode invalid value in command: {command}')
        return
    saved_mode = set_node_retain_mode(self, mode)
    if saved_mode is None:
        return
    cached = getattr(self, '_retained_state_record', None)
    if isinstance(cached, dict):
        self._retained_state = cached
    refresh_retain_driver(self, force=True)
    if saved_mode != 'off':
        persist_fn = getattr(self, 'persist_state', None)
        if callable(persist_fn):
            persist_fn(force=True)
        else:
            persist_state(self, force=True)
    logging.info(f'{type(self).__name__} ({_safe_address(self)}) retain mode set to {saved_mode}')


def apply_retained_state(self, reason='startup'):
    """Actively reconcile retained state/params on startup, reconnect, or power restore."""
    init_retain_tracking(self)
    mode = get_node_retain_mode(self)
    if mode not in ('params', 'state', 'all'):
        return False
    if reason in ('reconnect', 'power_restore') and (time.time() - self._last_active_restore_ts) < 30.0:
        return False

    reconcile_fn = getattr(self, '_reconcile_retained_state', None)
    if not callable(reconcile_fn):
        return False

    retained = self._retained_state if isinstance(self._retained_state, dict) else {}
    state = retained.get('state', {}) if isinstance(retained.get('state'), dict) else {}
    params = retained.get('params', {}) if isinstance(retained.get('params'), dict) else {}

    self._restoring_state = True
    try:
        reconciled = reconcile_fn(mode, state, params, reason)
        if reconciled:
            self._last_active_restore_ts = time.time()
            detail = ', '.join(str(item) for item in reconciled) if isinstance(reconciled, (list, tuple)) else str(reconciled)
            logging.info(
                '%s (%s) active restore (%s, mode=%s): %s',
                type(self).__name__,
                _safe_address(self),
                reason,
                mode,
                detail,
            )
        return bool(reconciled)
    finally:
        self._restoring_state = False


def handle_retained_recovery(self, device, message_type=None, message_action=None, check_blink=False):
    """Detect reconnect/reinit/power-blink recovery and trigger active restore when needed."""
    init_retain_tracking(self)
    recovered_from_offline = bool(getattr(self, '_was_offline', False))
    reinit_event = (
        (isinstance(message_action, str) and message_action.lower() == 'setinitstate')
        or (getattr(device, 'reinit_detected', False) is True)
    )
    if getattr(device, 'reinit_detected', False) is True:
        device.reinit_detected = False

    brief_power_blink = False
    is_report = (
        message_type == 'event'
        and isinstance(message_action, str)
        and message_action.lower() == 'report'
    )
    if check_blink and is_report and not recovered_from_offline and not reinit_event:
        detect_fn = getattr(self, '_detect_power_blink', None)
        if callable(detect_fn):
            try:
                brief_power_blink = bool(
                    detect_fn(device, get_node_retain_mode(self), self._retained_state)
                )
            except Exception as e:
                logging.debug(f'udiNodeState: _detect_power_blink failed for {_safe_address(self)}: {e}')

    if recovered_from_offline:
        self._was_offline = False
        apply_retained_state(self, reason='reconnect')
    elif reinit_event or brief_power_blink:
        apply_retained_state(self, reason='power_restore')

    return bool(
        getattr(self, '_restoring_state', False)
        or recovered_from_offline
        or reinit_event
        or brief_power_blink
    )
