#!/usr/bin/env python3
"""
Polyglot TEST v3 node server 


MIT License
"""
import importlib
import time
import threading
from yolinkDoorSensorV3 import YoLinkDoorSensor

try:
    udi_interface = importlib.import_module('udi_interface')
except ImportError:
    from udi_interface_fallback import udi_interface

logging = udi_interface.LOGGER
Custom = udi_interface.Custom


class udiYoDoorSensor(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, save_cmd_state,
        retrieve_cmd_state, node_queue, wait_for_node_done, checkNameSync,
        apply_profile_driver_names, set_offline_notice, clear_offline_notice,
        wait_for_device_online, runCmd, init_retain_tracking,
        has_retained_driver, refresh_retain_driver,
        load_and_restore_retained_state, persist_state, set_retain_mode,
        apply_retained_state,
    )

    id = 'YODOORSENS'

    _RETAIN_DRIVER_MAP = {
        'GV2': {'section': 'params', 'key': 'cmd_state', 'uom': 25, 'transform': lambda v: int(v)},
    }

    drivers = [ {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Door State (Legacy)'}, 
            {'driver': 'GV1', 'value': 99, 'uom': 25, 'name': 'Sensor Battery Level'}, 
            {'driver': 'GV2', 'value': 0, 'uom': 25, 'name': 'Command Setting'},     
            {'driver': 'GV3', 'value': 0, 'uom': 151, 'name': 'Last State Change'},
            {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Door State'},
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},
            {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'}, 
            {'driver': 'TIME', 'value': 0, 'uom': 151, 'name': 'Last device update'}, ]


    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        #super(YoLinkSW, self).__init__( csName, csid, csseckey, devInfo,  self.updateStatus, )
        #  
        self.devInfo =  deviceInfo   
        self.yoAccess = yoAccess
        self.name = name
        self.yoDoorSensor = None
        self.node_ready = False
        self.configDone = False
        self.system_ready = False
        self._update_lock = threading.Lock()
        self._state_callbacks = []
        self._state_callbacks_lock = threading.Lock()
        self.last_state = 99
        self.cmd_state =  self.retrieve_cmd_state()
        self.init_retain_tracking()
        logging.debug('udiYoDoorSensor INIT - {}'.format(deviceInfo['name']))
        self.n_queue = []
        


        #polyglot.subscribe(polyglot.POLL, self.poll)
        polyglot.subscribe(polyglot.START, self.start, self.address)
        polyglot.subscribe(polyglot.STOP, self.stop)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.poly.subscribe(self.poly.CONFIGDONE, self.configDoneHandler)


        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status = None, rename = True)
        self.wait_for_node_done()
        self.node = self.poly.getNode(address)
        self.load_and_restore_retained_state()
        self.adr_list = []
        self.adr_list.append(address)        
        self.node_ready = True







    def start(self):
        logging.info('start - udiYoDoorSensor')
        while not self.node_ready or not self.configDone:
            time.sleep(0.5)
        #self.my_setDriver('ST', 0)
        self.my_setDriver('GV30', 0)
        self.yoDoorSensor  = YoLinkDoorSensor(self.yoAccess, self.devInfo, self.updateStatus)   
        time.sleep(2)
        self.yoDoorSensor.initNode()
        time.sleep(1)
        tries = 1
        while not self.yoDoorSensor.check_system_online() and tries <= 5:
            logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        if self.yoDoorSensor.check_system_online():
            self.clear_offline_notice()
        else:
            logging.warning(f'Device {self.name} is offline at start')
            self._was_offline = True
            self.set_offline_notice()
            self.my_setDriver('GV30', 0)
            if not self.has_retained_driver('ST'):
                self.my_setDriver('ST', 0)
            self.my_setDriver('GV20', 2)
        self.refresh_retain_driver(force=True)
        self.start_done()

    def stop (self):
        logging.info('Stop - udiYoDoorSensor')
        self.persist_state(force=True)
        #self.my_setDriver('ST', 0)
        self.my_setDriver('GV30', 0)
        sensor = self._get_sensor('stop')
        if sensor is not None:
            sensor.shut_down()
        #if self.node:
        #    self.poly.delNode(self.node.address)

    def _restore_retained_attrs(self, state, params):
        if isinstance(params.get('cmd_state'), int):
            self.cmd_state = params['cmd_state']

    def _collect_retain_snapshot(self, cmd_state=None):
        val = cmd_state if isinstance(cmd_state, int) else self.cmd_state
        params_payload = {}
        if isinstance(val, int) and val != 99:
            params_payload['cmd_state'] = val
        return {}, params_payload, None

    def _get_sensor(self, caller):
        sensor = getattr(self, 'yoDoorSensor', None)
        if sensor is None:
            logging.warning('udiYoDoorSensor.%s called before device initialization', caller)
        return sensor

    def register_state_callback(self, callback):
        if not hasattr(self, '_state_callbacks'):
            self._state_callbacks = []
            self._state_callbacks_lock = threading.Lock()
        with self._state_callbacks_lock:
            if callback not in self._state_callbacks:
                self._state_callbacks.append(callback)

    def doorState(self):
        sensor = self._get_sensor('doorState')
        if sensor is None:
            return None
        state = sensor.get_data('state','state')

        if isinstance(state, str):
            state_lower = state.lower()
            if state_lower in ['closed', 'close', '0']:
                return 0
            elif state_lower in ['open', '1']:
                return 1
            return None
        elif isinstance(state, bool):
            return 1 if state else 0
        elif isinstance(state, (int, float)):
            if state == 0:
                return 0
            elif state == 1:
                return 1
            return None
        else:
            return None
    
    def checkOnline(self):
        # only gets the casched status (battery operated device)
        sensor = self._get_sensor('checkOnline')
        if sensor is None:
            return
        sensor.refreshDevice()
       
    def checkDataUpdate(self):
        sensor = self._get_sensor('checkDataUpdate')
        if sensor is None:
            return
        if sensor.data_updated():
            self.updateData()



    def updateData(self):
        sensor = self._get_sensor('updateData')
        if sensor is None:
            return
        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)
            message_info = sensor.get_message_type()
            message_type = message_info[0] if isinstance(message_info, (list, tuple)) and len(message_info) >= 1 else None
            unix_time = sensor.get_report_time('reportAt')
            self.my_setDriver('TIME', unix_time, 151)
            self.refresh_retain_driver(force=False)

            if sensor.check_system_online():
                doorstate = self.doorState()
                if doorstate == 1:
                    self.my_setDriver('GV0', 1, type=message_type)
                    self.my_setDriver('ST', 1, type=message_type)
                    if doorstate != self.last_state:
                        if int(self.cmd_state) in [0, 1]:
                            self.node.reportCmd('DON')
                        self.last_state = doorstate
                elif doorstate == 0:
                    self.my_setDriver('GV0', 0, type=message_type)
                    self.my_setDriver('ST', 0, type=message_type)
                    if doorstate != self.last_state:
                        if int(self.cmd_state) in [0, 2]:
                            self.node.reportCmd('DOF')
                        self.last_state = doorstate
                else:
                    self.my_setDriver('GV0', 99, type=message_type)
                    self.my_setDriver('ST', 99, type=message_type)
                    self.last_state = doorstate
                if hasattr(self, '_state_callbacks') and hasattr(self, '_state_callbacks_lock'):
                    with self._state_callbacks_lock:
                        callbacks = list(self._state_callbacks)
                    for cb in callbacks:
                        try:
                            cb(doorstate)
                        except Exception as e:
                            logging.error('Error in door state callback: {}'.format(e))
                self.my_setDriver('GV1', sensor.getBattery())
                self.my_setDriver('GV2', int(self.cmd_state))
                #self.my_setDriver('ST', 1)
                state_change = sensor.get_data('stateChangedAt', 'state')
                logging.debug('state_change : {}'.format(state_change))
                if isinstance(state_change, (int, float)):
                    self.my_setDriver('GV3', int(state_change / 1000) if state_change > 1e11 else int(state_change), type=message_type)
                elif isinstance(state_change, str) and state_change.strip().isdigit():
                    sc = float(state_change)
                    self.my_setDriver('GV3', int(sc / 1000) if sc > 1e11 else int(sc), type=message_type)


                self.my_setDriver('GV30', 1)
                self.clear_offline_notice()
                if sensor.suspended:
                    self.my_setDriver('GV20', 1)
                else:
                    self.my_setDriver('GV20', 0)
                self.persist_state()

            else:
                self._was_offline = True
                self.my_setDriver('GV30', 0) 
                self.my_setDriver('GV20', 2)



    def updateStatus(self, data):
        logging.debug('updateStatus - {}'.format(self.name))
        if self.yoDoorSensor is not None:
            with self._update_lock:
                self.yoDoorSensor.updateStatus(data)
            self.updateData()


    def set_cmd(self, command):
        ctrl = int(command.get('value'))   
        logging.info('udiYoDoorSensor  set_cmd - {}'.format(ctrl))
        self.cmd_state = ctrl
        self.my_setDriver('GV2', self.cmd_state)
        self.save_cmd_state(self.cmd_state)
        self.persist_state(cmd_state=self.cmd_state)

    def update(self, command = None):
        logging.info('{} - Update Status Executed'.format(self.name))
        self.refresh_retain_driver(force=True)
        sensor = self._get_sensor('update')
        if sensor is None:
            return
        sensor.refreshDevice()
       
    commands = {
                'SETCMD': set_cmd,
                'UPDATE': update,
                'SETRETAIN': set_retain_mode,
                }






