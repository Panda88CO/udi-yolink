#!/usr/bin/env python3
"""
Polyglot TEST v3 node server 


MIT License
"""

try:
    import udi_interface
    logging = udi_interface.LOGGER
    Custom = udi_interface.Custom
except ImportError:
    import logging
    logging.basicConfig(level=logging.INFO)

from os import truncate
#import udi_interface
#import sys
import time
import json
import math
import threading
#import datetime
from datetime import datetime

driver_lock = threading.Lock()

from udiDynamicProfile import apply_profile_driver_names, get_profile_driver_names, update_dynamic_profile


def set_offline_notice(self):
    poly = getattr(self, 'poly', None)
    if poly is not None and hasattr(poly, 'Notices'):
        addr = getattr(self, 'address', 'unknown')
        name = getattr(self, 'name', None)
        if not name and hasattr(self, 'node') and getattr(self.node, 'name', None):
            name = self.node.name
        if not name and hasattr(self, 'devInfo') and isinstance(self.devInfo, dict):
            name = self.devInfo.get('name')
        if not name:
            name = addr
        try:
            poly.Notices[f'offline_{addr}'] = f'Device {name} is offline'
            logging.debug(f'Set offline notice for {name} ({addr})')
        except Exception as e:
            logging.debug(f'Failed to set offline notice for {name}: {e}')

def clear_offline_notice(self):
    poly = getattr(self, 'poly', None)
    if poly is not None and hasattr(poly, 'Notices'):
        addr = getattr(self, 'address', 'unknown')
        key = f'offline_{addr}'
        try:
            if hasattr(poly.Notices, 'delete'):
                poly.Notices.delete(key)
                logging.debug(f'Cleared offline notice for {addr}')
            elif hasattr(poly.Notices, '__contains__') and key in poly.Notices:
                del poly.Notices[key]
                logging.debug(f'Cleared offline notice for {addr}')
        except Exception as e:
            logging.debug(f'Failed to clear offline notice for {addr}: {e}')

def wait_for_device_online(self, device=None, max_tries=5, sleep_sec=2):
    """Wait up to max_tries for device.check_system_online() to be True.
    If online, clears offline notice and returns True.
    If still offline after max_tries, sets offline notice and driver states (GV30=0, ST=0, GV20=2)
    and returns False so callers can safely proceed without hanging."""
    dev = device if device is not None else getattr(self, 'yoDevice', None)
    tries = 1
    while tries <= max_tries:
        try:
            if dev is not None and hasattr(dev, 'check_system_online') and dev.check_system_online():
                clear_offline_notice(self)
                return True
        except Exception as e:
            logging.debug(f'check_system_online exception: {e}')
        if tries < max_tries:
            logging.info(f'Waiting for device {getattr(self, "name", getattr(self, "address", "unknown"))} to come online... ({tries}/{max_tries})')
            time.sleep(sleep_sec)
        tries += 1
    logging.warning(f'Device {getattr(self, "name", getattr(self, "address", "unknown"))} is offline after {max_tries} checks')
    set_offline_notice(self)
    if hasattr(self, 'my_setDriver'):
        self.my_setDriver('GV30', 0)
        self.my_setDriver('ST', 0)
        self.my_setDriver('GV20', 2)
    return False

def start_done(self):
    logging.info(f'start_done called  - {self.devInfo["name"]}')
    self.system_ready = True

def configDoneHandler(self):
    logging.info(f'configDoneHandler called  - {self.devInfo["name"]}')
    self.configDone = True

def updateEpochTime(self, command=None ):
    logging.info('updateEpochTime ')
    #unit = int(command.get('value'))
    self.my_setDriver('TIME', int(time.time()))
    
def convert_temp_unit(self, tempStr):
    if tempStr.capitalize()[:1] == 'F':
        return(1)
    elif tempStr.capitalize()[:1] == 'K':
        return(2)
    else:
        return(0)
    


def calculate_water_volume(self, volume, volumeunit, targetunit):
    # Placeholder for actual calculation logic
    logging.debug('calculate_water_volume - volume: {}, volumeunit: {}, targetunit: {}'.format(volume, volumeunit, targetunit)) 
    if volume is None:
        return 0
    try:
        vol = float(volume)
    except (ValueError, TypeError):
        return volume

    def _to_unit_index(u):
        if isinstance(u, int) and u in (0, 1, 2, 3):
            return u
        if isinstance(u, str):
            s = u.strip().upper()
            if s.startswith('G'):
                return 0
            if s.startswith('C'):
                return 1
            if s.startswith('M'):
                return 2
            if s.startswith('L'):
                return 3
            if s in ('0', '1', '2', '3'):
                return int(s)
        try:
            val = int(u)
            return val if val in (0, 1, 2, 3) else 0
        except (ValueError, TypeError):
            return 0

    vu = _to_unit_index(volumeunit)
    tu = _to_unit_index(targetunit)

    if vu == tu:
        return vol

    # 0 = Gallon, 1 = CCF (100 ft^3), 2 = m^3, 3 = Liter
    if vu == 0 and tu == 1:  # Gallon to CCF
        temp_volume = vol * 0.133681/100
    elif vu == 0 and tu == 2:  # Gallon to m3
        temp_volume = vol * 0.00378541
    elif vu == 0 and tu == 3:  # Gallon to Liter
        temp_volume = vol * 3.78541
    elif vu == 1 and tu == 0:  # CCF to Gallon
        temp_volume = vol * 7.48052*100
    elif vu == 1 and tu == 2:  # CCF to m3
        temp_volume = vol * 0.0283168*100
    elif vu == 1 and tu == 3:  # CCF to Liter   
        temp_volume = vol * 28.3168*100
    elif vu == 2 and tu == 0:  # m3 to Gallon
        temp_volume = vol * 264.172
    elif vu == 2 and tu == 1:  # m3 to CCF
        temp_volume = vol * 35.3147/100
    elif vu == 2 and tu == 3:  # m3 to Liter
        temp_volume = vol * 1000.0
    elif vu == 3 and tu == 0:  # Liter to Gallon
        temp_volume = vol * 0.264172
    elif vu == 3 and tu == 1:  # Liter to CCF
        temp_volume = vol * 0.0353147/100
    elif vu == 3 and tu == 2:  # Liter to m3
        temp_volume = vol * 0.001
    else:
        temp_volume = vol
    return temp_volume


def get_meter_correction_factor(self, water_ctrl, wm_index=None):
    """Return meter step-factor correction for a water meter channel (defaults to 1.0)."""
    correction_factor = 1.0
    if water_ctrl is None or not hasattr(water_ctrl, 'get_data'):
        return correction_factor
    try:
        step_factor = None
        if isinstance(wm_index, int):
            step_factor = water_ctrl.get_data('meterStepFactor', 'attributes', wm_index)
        if step_factor is None:
            step_factor = water_ctrl.get_data('meterStepFactor', 'attributes')
        if isinstance(step_factor, (int, float)) and step_factor != 0:
            correction_factor = float(step_factor)
    except Exception as e:
        logging.debug(f'get_meter_correction_factor failed for {getattr(self, "address", "unknown")}: {e}')
    return correction_factor


def apply_meter_correction(self, meter_value, correction_factor):
    """Apply meter correction factor to numeric values; passthrough for non-numeric."""
    if not isinstance(meter_value, (int, float)):
        return meter_value
    if not isinstance(correction_factor, (int, float)) or correction_factor == 0:
        correction_factor = 1.0
    return meter_value / float(correction_factor)

def convert_water_unit(self, tempStr):
    if tempStr is None:
        return 0
    if isinstance(tempStr, int):
        return tempStr if tempStr in (0, 1, 2, 3) else 0
    s = str(tempStr).strip().upper()
    if s.startswith('G'):  # Gallon
        return 0
    elif s.startswith('C'):  # CCF
        return 1
    elif s.startswith('M'):  # M^3
        return 2
    elif s.startswith('L'):  # Liter
        return 3
    elif s in ('0', '1', '2', '3'):
        return int(s)
    else:
        return 0

def save_cmd_state(self, cmd_state):
    logging.debug('save_cmd_state {} - {}'.format(cmd_state, self.address))
    try:
        cmd_state = int(cmd_state)
    except (ValueError, TypeError):
        cmd_state = 0
    temp = {}
    temp['cmd_state'] = cmd_state
    try:
        with open(str(self.address)+'.json', 'w') as file:
            json.dump(temp, file)
    except IOError as e:
        logging.error('An error occurred saving command state: {}'.format(e))
    try:
        set_node_custom(self, 'cmd_state', cmd_state)
    except Exception as e:
        logging.debug(f'Failed persisting cmd_state to customdata: {e}')


def save_cmd_struct(self, cmd_struct):
    logging.debug('save_cmd_struct  {} - {}'.format(cmd_struct, self.address))
    try:
        with open(str(self.address)+'.json', 'w') as file:
            json.dump(cmd_struct, file)
    except IOError as e:
        logging.error('An error occurred saving command state: {}'.format(e))

def convert_timestr_to_epoch(self, timestr):
    logging.debug('convert_timestr_to_epoch - {}'.format(timestr))
    try:
        dt = datetime.strptime(timestr, "%Y-%m-%dT%H:%M:%S.%fZ")
        epoch = int(dt.timestamp())
        logging.debug('epoch time {} for  {}'.format(epoch, timestr ))

    except Exception as e:
        logging.error('Error converting time string to epoch: {}'.format(e))
        epoch = 0
    return(epoch)




def retrieve_cmd_state(self):
    logging.debug('retrieve_cmd_state - {}'.format(self.address))
    # 1. Try local JSON file
    try:
        with open(str(self.address)+'.json', 'r') as file:
            temp = json.load(file)
            if isinstance(temp, dict) and 'cmd_state' in temp:
                self.cmd_state = int(temp['cmd_state'])
                logging.debug('retrieve_cmd_state from file - state = {}'.format(self.cmd_state))
                return self.cmd_state
    except (FileNotFoundError, ValueError, KeyError, json.JSONDecodeError):
        pass
    except Exception as e:
        logging.debug(f'retrieve_cmd_state file read error: {e}')

    # 2. Try Polyglot customdata
    try:
        custom_val = get_node_custom(self, 'cmd_state')
        if custom_val is not None:
            self.cmd_state = int(custom_val)
            logging.debug('retrieve_cmd_state from customdata - state = {}'.format(self.cmd_state))
            try:
                with open(str(self.address)+'.json', 'w') as file:
                    json.dump({'cmd_state': self.cmd_state}, file)
            except Exception:
                pass
            return self.cmd_state
    except Exception as e:
        logging.debug(f'retrieve_cmd_state customdata error: {e}')

    # 3. Try PG3 database drivers
    try:
        poly = getattr(self, 'poly', None)
        if poly is not None:
            cmd_drivers = []
            node_drivers = getattr(self, 'drivers', [])
            if isinstance(node_drivers, list):
                for d in node_drivers:
                    if isinstance(d, dict) and d.get('name') == 'Command Setting':
                        drv_id = d.get('driver')
                        if drv_id and drv_id not in cmd_drivers:
                            cmd_drivers.append(drv_id)
            for fallback in ['GV2', 'GV7', 'GV9']:
                if fallback not in cmd_drivers:
                    cmd_drivers.append(fallback)

            db_val = None
            if hasattr(poly, 'db_getNodeDriver'):
                for drv in cmd_drivers:
                    try:
                        d = poly.db_getNodeDriver(self.address, drv)
                        if isinstance(d, dict):
                            val = d.get('value')
                            if val is not None and str(val).strip() != '':
                                db_val = int(val)
                                break
                        elif d is not None and str(d).strip() != '':
                            db_val = int(d)
                            break
                    except Exception:
                        pass

            if db_val is None and hasattr(poly, 'db_getNodeDrivers'):
                try:
                    drivers = poly.db_getNodeDrivers(self.address)
                    if isinstance(drivers, list):
                        for drv in cmd_drivers:
                            for d in drivers:
                                if isinstance(d, dict) and d.get('driver') == drv:
                                    val = d.get('value')
                                    if val is not None and str(val).strip() != '':
                                        db_val = int(val)
                                        break
                            if db_val is not None:
                                break
                except Exception:
                    pass

            if db_val is not None:
                self.cmd_state = db_val
                logging.debug('retrieve_cmd_state from PG3 DB - state = {}'.format(self.cmd_state))
                save_cmd_state(self, self.cmd_state)
                return self.cmd_state
    except Exception as e:
        logging.debug(f'retrieve_cmd_state DB lookup error: {e}')

    # 4. Default to 0 if no prior setting found anywhere
    self.cmd_state = 0
    save_cmd_state(self, self.cmd_state)
    logging.debug('retrieve_cmd_state - default state = {}'.format(self.cmd_state))
    return self.cmd_state


def retrieve_cmd_struct(self):
    logging.debug('retrieve_cmd_state - {}'.format(self.address))
    try:
        with open(str(self.address)+'.json', 'r') as file:
            temp_struct = json.load(file)
            
    except FileNotFoundError:
        temp_struct = {}
        
    logging.debug('retrieve_cmd_state - state = {}'.format(temp_struct))
    return(temp_struct)


def extract_command_param(command, param_keys=None, allow_single_fallback=True):
    """Extract a single command parameter value from command['value'] or command['query'].

    Supports PG3x dynamic JSON profile named single-parameter commands where IoX sends
    the value inside command['query'] (e.g. {'MANCTRL.uom25': '1'} or {'MANCTRL': '1'})
    and leaves command['value'] as None. Returns None if no value is found.
    Kept distinct from udiNodeState.extract_command_value (bound method) to avoid shadowing.
    """
    if not isinstance(command, dict):
        return None
    val = command.get('value')
    if val is not None:
        return val
    query = command.get('query')
    if not isinstance(query, dict) or not query:
        return None
    if param_keys:
        keys_l = [str(k).lower() for k in param_keys]
        for target in keys_l:
            for k, v in query.items():
                if not isinstance(k, str):
                    continue
                k_l = k.lower()
                if k_l == target or k_l.startswith(target + '.uom'):
                    if v is not None:
                        return v
    if allow_single_fallback and len(query) == 1:
        return next(iter(query.values()))
    return None


def node_queue(self, data):
    if not isinstance(data, dict):
        return

    address = data.get('address')
    if address != getattr(self, 'address', None):
        return

    if 'error' in data:
        logging.warning('node_queue - addNode error for %s: %s', address, data.get('error'))
    else:
        logging.debug('node_queue - {}'.format(data))
    self.n_queue.append(address)

def wait_for_node_done(self, timeout=5.0):
    if not hasattr(self, 'n_queue') or not isinstance(self.n_queue, list):
        self.n_queue = []
    start_time = time.time()
    retried = False
    while len(self.n_queue) == 0:
        if timeout is not None and (time.time() - start_time) > timeout:
            addr = getattr(self, 'address', 'unknown')
            if not retried and hasattr(self, 'poly') and hasattr(self.poly, 'addNode'):
                logging.warning(
                    'wait_for_node_done: timeout waiting for ADDNODEDONE for %s after %ss - retrying addNode once...',
                    addr, timeout
                )
                try:
                    self.poly.addNode(self)
                except Exception as e:
                    logging.error('wait_for_node_done: error retrying addNode for %s: %s', addr, e)
                retried = True
                start_time = time.time()
                continue
            logging.warning(
                'wait_for_node_done: timeout waiting for ADDNODEDONE for %s after retry - proceeding without PG3 confirmation',
                addr
            )
            return False
        time.sleep(0.1)
    try:
        self.n_queue.pop()
    except IndexError:
        pass
    return True

def my_setDriver(self, key, value, UOM=None, force=None, type=None):
    with driver_lock:
        logging.debug(f'my_setDriver : {key} {value} {UOM} {type}')
        try:
            if any(item.get('driver') == key for item in self.drivers):
                if force is None:
                    if type in ['method']: #methods are forced so force update of data even if not changed
                        force = True  
                    else:
                        force = False     
                if value is None:
                    if type  in ['event']: 
                        logging.debug('None value passed for event update; preserving existing driver value')
                        return
                else:  
                    if key in ['GV20']: # Connection state o
                        try:
                            if self.yoAccess is not None and getattr(self.yoAccess, 'local', False):
                                logging.debug('Local connection - value + 3')
                                value = value + 3
                        except Exception as e:
                            logging.error('Local connection - yolink class not ready - continue : {}'.format(e))
                    if key == 'GV30':
                        try:
                            if value == 1:
                                clear_offline_notice(self)
                            elif value == 0 and getattr(self, 'system_ready', False):
                                set_offline_notice(self)
                        except Exception as e:
                            logging.debug(f'offline notice update failed in my_setDriver: {e}')
                    if getattr(self, 'node', None) is not None:
                        if isinstance(UOM, int):
                            self.node.setDriver(key, value, True, force, uom=UOM)
                        else:
                            self.node.setDriver(key, value, True, force)
                    if (
                        key not in ('GV20', 'GV30', 'GV29')
                        and value not in (None, '', 99, '99')
                        and not (key == 'TIME' and value == 0)
                        and isinstance(value, (str, int, float, bool))
                    ):
                        last_vals = getattr(self, '_last_driver_values', None)
                        if not isinstance(last_vals, dict):
                            last_vals = {}
                            self._last_driver_values = last_vals
                        resolved_uom = UOM if isinstance(UOM, int) else None
                        if resolved_uom is None:
                            for item in self.drivers:
                                if item.get('driver') == key and isinstance(item.get('uom'), int):
                                    resolved_uom = item['uom']
                                    break
                        entry = {'value': value}
                        if isinstance(resolved_uom, int):
                            entry['uom'] = resolved_uom
                        last_vals[key] = entry
            else:
                logging.debug(f'Passed driver {key} does not exist in {self.drivers}')

        except ValueError: #A non number was passed 
            logging.error(f'Non numeric value {value} passed to my_setDriver for {key} - leaving last known value intact')
        

def mask2key (self, mask):
    logging.debug('mask2key : {}'.format(mask))
    if not isinstance(mask, (int, float)) or mask <= 0:
        return 0
    return(int(round(math.log2(mask),0)))
    
def daysToMask (yolink, dayList):
    daysValue = 0 
    i = 0
    for day in yolink.daysOfWeek:
        if day in dayList:
            daysValue = daysValue + pow(2,i)
        i = i+1
    return(daysValue)

def maskToDays(yolink, daysValue):
    daysList = []
    for i in range(0,7):
        mask = pow(2,i)
        if (daysValue & mask) != 0 :
            daysList.append(yolink.daysOfWeek[i])
    return(daysList)

def w_unit2ISY(self, unit):
    if isinstance(unit, int):
        return(unit)
    else:
        return(None)

def water_meter_unit2uom(self, meter_unit ):
    unit_map = {0: 69, 1: 6, 2: 8, 3: 35}
    if isinstance(meter_unit, int) and meter_unit in unit_map:
        return unit_map[meter_unit]
    if isinstance(meter_unit, str):
        s = meter_unit.strip().upper()
        if s.startswith('G') or s == '0':
            return 69  # Gallon
        if s.startswith('C') or s == '1':
            return 6   # CCF
        if s.startswith('M') or s == '2':
            return 8   # m^3
        if s.startswith('L') or s == '3':
            return 35  # Liter
    return 69

def bool2Nbr (self, data):
    if data is True:
        return(1)
    elif data is False:
        return(0)
    else:
        return(None)

def bool2ISY (self, data):
    if data is True:
        return(1)
    elif data is False:
        return(0)
    else:
        return(None)

def bool2nbr(self, type):
    if type is True:
        return (1)
    elif type is False:
        return(0)
    else:
        return(None)

def state2Nbr(self, val):
    if val == 'normal':
        return(0)
    elif val == 'alert':
        return(1)
    else:
        return(None)

def state2ISY(self, val):
    if val in ['normal', 'off' , False, 'closed', 'close']:
        return(0)
    elif val in ['alert', 'on', True, 'opened', 'open']:
        return(1)
    else:
        return(None)

def isy_value(self, value):
    if value == None:
        return (None)
    else:
        return(value)


def get_shared_customdata(poly):
    """Retrieve shared Custom('customdata') instance from polyglot or poly.customData."""
    if poly is None:
        return None
    cd = getattr(poly, 'customData', None)
    if cd is not None:
        return cd
    cd = getattr(poly, 'Data', None)
    if cd is not None:
        return cd
    try:
        cd = Custom(poly, 'customdata')
        try:
            poly.customData = cd
        except Exception:
            pass
        return cd
    except Exception as e:
        logging.debug(f'get_shared_customdata failed: {e}')
        return None


def set_node_custom(self, key, value):
    """Persist small node-level custom data using Polyglot customdata store,
    with fallback to a per-node JSON file when running without Polyglot."""
    try:
        poly = getattr(self, 'poly', None)
        if poly is not None:
            try:
                cd = get_shared_customdata(poly)
                if cd is not None:
                    cd[f"{self.address}_{key}"] = value
                    logging.debug(f'set_node_custom customdata: {self.address}_{key}={value}')
                    return
            except Exception as e:
                logging.debug(f'set_node_custom customdata failed: {e}')
        # fallback to file per-address (e.g. when running without Polyglot)
        fname = f"{self.address}_custom.json"
        try:
            try:
                with open(fname, 'r') as fh:
                    data = json.load(fh)
            except Exception:
                data = {}
            data[key] = value
            with open(fname, 'w') as fh:
                json.dump(data, fh)
            logging.debug(f'set_node_custom fallback file {fname} {key}={value}')
        except Exception as e:
            logging.error(f'Failed to write node custom data file {fname}: {e}')
    except Exception as e:
        logging.error(f'set_node_custom unexpected error: {e}')


def get_node_custom(self, key):
    """Retrieve node-level custom data. Returns None if not found."""
    try:
        poly = getattr(self, 'poly', None)
        if poly is not None:
            try:
                cd = get_shared_customdata(poly)
                if cd is not None:
                    val = cd.get(f"{self.address}_{key}")
                    if val is not None:
                        logging.debug(f'get_node_custom customdata: {self.address}_{key}={val}')
                        return val
            except Exception as e:
                logging.debug(f'get_node_custom customdata failed: {e}')
        fname = f"{self.address}_custom.json"
        try:
            with open(fname, 'r') as fh:
                data = json.load(fh)
            if key in data:
                logging.debug(f'get_node_custom fallback file {fname} {key}={data[key]}')
                return data[key]
        except Exception:
            return None
    except Exception as e:
        logging.error(f'get_node_custom unexpected error: {e}')
    return None


def checkNameSync(self):
    """Called during longPoll to detect ISY-side node renames and re-apply saved names.
    Uses lazy instance attributes so no per-class __init__ changes are needed."""
    now = time.time()
    if not hasattr(self, '_name_sync_last'):
        self._name_sync_last = 0
        self._name_sync_saved = None
    if now - self._name_sync_last < 30:
        return
    self._name_sync_last = now
    node = getattr(self, 'node', None)
    if node is None:
        return
    try:
        if self._name_sync_saved is None:
            self._name_sync_saved = get_node_custom(self, 'saved_name')
        if self._name_sync_saved and hasattr(self, 'poly'):
            valid_name = self.poly.getValidName(self._name_sync_saved)
            if valid_name != self._name_sync_saved:
                self._name_sync_saved = valid_name
                set_node_custom(self, 'saved_name', valid_name)
        if self._name_sync_saved:
            if getattr(node, 'name', None) != self._name_sync_saved:
                try:
                    node.rename(self._name_sync_saved)
                    logging.info(f'checkNameSync: renamed {self.address} to {self._name_sync_saved}')
                except Exception as e:
                    logging.debug(f'checkNameSync: rename failed for {self.address}: {e}')
        else:
            name = getattr(node, 'name', None)
            if name:
                if hasattr(self, 'poly'):
                    name = self.poly.getValidName(name)
                set_node_custom(self, 'saved_name', name)
                self._name_sync_saved = name
    except Exception as e:
        logging.debug(f'checkNameSync error for {self.address}: {e}')


def saveCurrentNodeNames(self):
    """Persist current Polyglot node names through the setup controller.
    This reuses YoLinkSetup.saveNodeNames() so UPDATE and STOP follow the
    same persistence path as longPoll."""
    try:
        poly = getattr(self, 'poly', None)
        if poly is None:
            return False

        setup_node = None
        try:
            setup_node = poly.getNode('setup')
        except Exception:
            setup_node = None

        if setup_node is None:
            try:
                setup_node = poly.getNodes().get('setup')
            except Exception:
                setup_node = None

        if setup_node is not None and hasattr(setup_node, 'saveNodeNames'):
            setup_node.saveNodeNames()
            return True
    except Exception as e:
        logging.debug(f'saveCurrentNodeNames error for {getattr(self, "address", "unknown")}: {e}')
    return False
    
def daylist2bin(self, daylist):
    sum = 0
    if 'sun' in daylist:
        sum = sum + 1
    if 'mon' in daylist:
        sum = sum + 2       
    if 'tue' in daylist:
        sum = sum + 4
    if 'wed' in daylist:
        sum = sum + 8
    if 'thu' in daylist:
        sum = sum + 16
    if 'fri' in daylist:
        sum = sum + 32
    if 'sat' in daylist:
        sum = sum + 64
    return(sum)

def prep_schedule(self, query):
    logging.debug('prep_schedule {} '.format(query))
    params = {}
    onH = 25
    onM = 0     
    onS = 0
    offH = 25
    offM = 0   
    offS = 0
    include_sec = False
    #query = command.get("query")
    if 'port.uom25' in query:
        port = int(query.get('port.uom25'))-1
        params['ch'] = port
    schedule_selected = int(query.get('index.uom25'))
    tmp = int(query.get('active.uom25'))
    activated = (tmp == 1)
    if 'onH.uom19' in query:
        onH = int(query.get('onH.uom19'))
    if 'onM.uom44' in query:    
        onM = int(query.get('onM.uom44'))
    if 'offH.uom19' in query:
        offH = int(query.get('offH.uom19'))
    if 'offM.uom44' in query:    
        offM = int(query.get('offM.uom44'))  
    if 'onS.' in query:
        include_sec = True
        if 'onS.uom57' in query:            
            onS = int(query.get('onS.uom57'))
        else:
            onS = 0
    if 'offS.' in query:            
        include_sec = True  
        if 'offS.uom57' in query:            
            offS = int(query.get('onS.uom57'))
        else:
            offS = 0
          
    binDays = int(query.get('bindays.uom25'))

    
    params['index'] = str(schedule_selected )
    params['isValid'] = activated 
    params['on'] = str(onH)+':'+str(onM)
    params['off'] = str(offH)+':'+str(offM)
    if include_sec:
        params['on'] = params['on'] + ':' + str(onS)
        params['off'] =  params['off'] + ':' + str(offS)

    params['week'] = binDays
    #self.yolink.setSchedule(self.schedule_selected, params)
    return(schedule_selected, params)

def activate_schedule(self, query):
    logging.info('activate_schedule {}'.format(query))       
    #query = command.get("query")
    schedule_selected = int(query.get('index.uom25'))
    tmp = int(query.get('active.uom25'))
    activated = (tmp == 1)
    #self.yolink.activateSchedule(schedule_selected, activated)
    return(activated, schedule_selected)

def check_name_in_drivers(self,  name):
    logging.debug('check_name_in_drivers: {}'.format(name))
    found = False
    for drv in enumerate(self.node.drivers):
        logging.debug('check_name_in_drivers: {}'.format(drv))
        if drv['driver'] == name:
            found = True
    return(found)


def update_schedule_data(self, sch_info, selected_schedule):
    logging.info('update_schedule_data {}'.format(sch_info)) 

    def check_name_in_drivers( name):
        found = False
        for indx, drv in enumerate(self.node.drivers):
            if drv['driver'] == name:
                found = True
                return(found)
        return(found)
    if sch_info:
        if 'ch' in sch_info:
            self.my_setDriver('GV12', int(sch_info['ch']))

        self.my_setDriver('GV13', selected_schedule)
        if sch_info['isValid']:
            self.my_setDriver('GV14', 1)
        else:
            self.my_setDriver('GV14', 0)
        timestr = sch_info['on']
        timelist =  timestr.split(':')
        if len(timelist) == 2:
            hour = int(timelist[0])
            minute = int(timelist[1])
            if hour == 25:
                self.my_setDriver('GV15', 98, 25)
                self.my_setDriver('GV16', 98, 25)
            else:
                self.my_setDriver('GV15', int(hour),19)
                self.my_setDriver('GV16', int(minute), 44)
        elif len(timelist) == 3:
            hour = int(timelist[0])
            minute = int(timelist[1])
            second = int(timelist[2])
            if hour == 25:
                self.my_setDriver('GV15', 98, 25)
                self.my_setDriver('GV16', 98, 25)
                self.my_setDriver('GV21', 98, 25)
            else:
                self.my_setDriver('GV15', hour, 19)
                self.my_setDriver('GV16', minute, 44)
                self.my_setDriver('GV21', second, 57)

        timestr = sch_info['off']
        logging.debug('timestr : {}'.format(timestr))
        timelist =  timestr.split(':')
        if len(timelist) == 2:
            hour = int(timelist[0])
            minute = int(timelist[1])
            if hour == 25:
                self.my_setDriver('GV17', 98, 25)
                self.my_setDriver('GV18', 98, 25)
            else:
                self.my_setDriver('GV17', int(hour), 19)
                self.my_setDriver('GV18', int(minute), 44)
        elif len(timelist) == 3:
            hour = int(timelist[0])
            minute = int(timelist[1])
            second = int(timelist[2])     
            if hour == 25:
                self.my_setDriver('GV17', 98, 25)
                self.my_setDriver('GV18', 98, 25)
                self.my_setDriver('GV22', 98, 25)
            else:
                self.my_setDriver('GV17', hour, 19)
                self.my_setDriver('GV18', minute, 44)
                self.my_setDriver('GV22', second, 57)
        self.my_setDriver('GV19',  int(sch_info['week']))

    else:
        logging.debug('No schdule exist for the selected index')
        if check_name_in_drivers('GV12'):
            self.my_setDriver('GV12', 99, 25)
        self.my_setDriver('GV13', selected_schedule) 
        self.my_setDriver('GV14', 99)
        self.my_setDriver('GV15', 99, 25)
        self.my_setDriver('GV16', 99, 25)
        self.my_setDriver('GV17', 99, 25)
        self.my_setDriver('GV18', 99, 25)
        self.my_setDriver('GV19', 0)
        if check_name_in_drivers('GV10'):
            self.my_setDriver('GV10', 99, 25)
            self.my_setDriver('GV11', 99, 25)


def send_rel_temp_to_isy(self, temperature, stateVar):
    logging.debug('convert_temp_to_isy - {}'.format(temperature))
    logging.debug('ISYunit={}, Mess_unit={}'.format(self.ISY_temp_unit , self.messana_temp_unit ))
    if self.ISY_temp_unit == 0: # Celsius in ISY
        if self.messana_temp_unit == 'Celsius' or self.messana_temp_unit == 0:
            self.my_setDriver(stateVar, round(temperature,1), 4)
        else: # messana = Farenheit
            self.my_setDriver(stateVar, round(temperature*5/9,1), 17)
    else : # Farenheit in ISY
        if self.messana_temp_unit == 'Celsius' or self.messana_temp_unit == 0:
            self.my_setDriver(stateVar, round((temperature*9/5),1),  4)
        else:
            self.my_setDriver(stateVar, round(temperature,1), 17)



def send_temp_to_isy (self, temperature, stateVar):
    logging.debug('convert_temp_to_isy - {}'.format(temperature))
    logging.debug('ISYunit={}, Mess_unit={}'.format(self.ISY_temp_unit , self.messana_temp_unit ))
    if self.ISY_temp_unit == 0: # Celsius in ISY
        if self.messana_temp_unit == 'Celsius' or self.messana_temp_unit == 0:
            self.my_setDriver(stateVar, round(temperature,1),  4)
        else: # messana = Farenheit
            self.my_setDriver(stateVar, round((temperature-32)*5/9,1),  17)
    else: # Farenheit in ISY
        if self.messana_temp_unit == 'Celsius' or self.messana_temp_unit == 0:
            self.my_setDriver(stateVar, round((temperature*9/5+32),1), 4)
        else:
            self.my_setDriver(stateVar, round(temperature,1),  17)


def runCmd(self, command):
    """
    Route commands received from IoX/Polyglot.
    Executes command if defined in self.commands.
    Silently absorbs scene commands (DON, DOF, DFON, DFOF) on sensors/nodes
    that do not define them, preventing 'command DOF not defined' errors while
    keeping them hidden as executable GUI commands.
    """
    if not isinstance(command, dict):
        return
    cmd = command.get('cmd')
    if not cmd:
        return
    commands = getattr(self, 'commands', {})
    if cmd in commands:
        handler = commands[cmd]
        try:
            handler(self, command)
        except TypeError:
            handler(command)
    elif cmd in ('DON', 'DOF', 'DFON', 'DFOF'):
        logging.debug(f'node {getattr(self, "address", "unknown")} absorbed scene command {cmd}')
    else:
        logging.error(f'node {getattr(self, "address", "unknown")} command {cmd} not defined')


from udiNodeState import (
    load_node_state,
    save_node_state,
    get_node_retain_mode,
    set_node_retain_mode,
    retain_mode_to_int,
    int_to_retain_mode,
    restore_node_drivers,
    save_all_node_states,
    extract_command_value,
    init_retain_tracking,
    get_retain_driver_id,
    has_retained_driver,
    refresh_retain_driver,
    collect_retained_drivers,
    load_and_restore_retained_state,
    persist_state,
    set_retain_mode,
    apply_retained_state,
    handle_retained_recovery,
)


