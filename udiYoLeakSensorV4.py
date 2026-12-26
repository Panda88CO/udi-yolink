#!/usr/bin/env python3
"""
Polyglot  v3 node server 


MIT License
"""
import importlib
from os import truncate
import threading

from yolinkLeakSensorV3 import YoLinkLeakSensor
try:
    udi_interface = importlib.import_module('udi_interface')
except ImportError:
    from udi_interface_fallback import udi_interface

logging = udi_interface.LOGGER
Custom = udi_interface.Custom
import time




class udiYoLeakSensor(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, save_cmd_state,
        retrieve_cmd_state, state2ISY, node_queue, wait_for_node_done,
        checkNameSync, apply_profile_driver_names, set_offline_notice,
        clear_offline_notice, wait_for_device_online, runCmd,
        init_retain_tracking, has_retained_driver, refresh_retain_driver,
        load_and_restore_retained_state, persist_state, set_retain_mode,
        apply_retained_state, handle_retained_recovery,
    )

    id = 'YOLEAKSENS'

    _RETAIN_DRIVER_MAP = {
        'GV2': {'section': 'params', 'key': 'cmd_state', 'uom': 25, 'transform': lambda v: int(v)},
        'GV4': {'section': 'params', 'key': 'beep', 'uom': 25, 'transform': lambda v: int(v) == 1},
    }

    drivers = [
            {'driver': 'ST', 'value': 0, 'uom': 25, 'name': 'Water State'}, #basic leak
            {'driver': 'GV0', 'value': 99, 'uom': 25, 'name': 'Water State (Legacy)'}, # legacy basic leak 
            {'driver': 'BATLVL', 'value': 99, 'uom': 25, 'name': 'Battery Level'}, #batlvl  GV1 - remember to notify
            {'driver': 'GV2', 'value': 0, 'uom': 25, 'name': 'Command Setting'}, #Command state
            {'driver': 'CLITEMP', 'value': 99, 'uom': 4, 'name': 'Sensor Temperature'}, # dev temp
            {'driver': 'GV3', 'value': 0, 'uom': 151, 'name': 'Last State Change'}, #latest change 

            {'driver': 'GV4', 'value': 0, 'uom': 25, 'name': 'Sensor Sound'}, #Beeping
            {'driver': 'GV5', 'value': 0, 'uom': 25, 'name': 'Operating Mode'}, #Operation Mode
            {'driver': 'GV6', 'value': 0, 'uom': 25, 'name': 'Sensitivity'}, #Sensitivity


            {'driver': 'GV7', 'value': 0, 'uom': 25, 'name': 'Sensor Move Alert'}, #Sensor Move 
            {'driver': 'GV8', 'value': 0, 'uom': 25, 'name': 'Sensor Freeze Alert'}, #Sensor Freeze Alert
            {'driver': 'GV9', 'value': 0, 'uom': 25, 'name': 'Sensor Error'}, #Sensor Detecto Error
            {'driver': 'GV10', 'value': 0, 'uom': 25, 'name': 'Reminder'}, #Reminder Alert            

            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},   
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},

             {'driver': 'TIME', 'value': 0, 'uom': 151, 'name': 'Last device update'},

            ]


    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        #super(YoLinkSW, self).__init__( csName, csid, csseckey, devInfo,  self.updateStatus, )
        #  
        logging.debug('udiYoLeakSensor  INIT - {}'.format(deviceInfo['name']))
        self.name = name
        self.yoAccess = yoAccess
        self.devInfo =  deviceInfo

        self._update_lock = threading.Lock()
        self.temp_unit = self.yoAccess.get_temp_unit()
        if (self.temp_unit == 1) or (isinstance(self.temp_unit, str) and (self.temp_unit.strip().upper().startswith('F') or self.temp_unit.strip() == '1')):
            self.id = 'YOLEAKSENSF'
        
        self.yoLeakSensor  = None
        self.node_ready = False
        self.configDone = False
        self.system_ready=False
        self.last_state = 99
        self.cmd_state = self.retrieve_cmd_state()
        self._retained_beep = None
        self.init_retain_tracking()
        self.n_queue = []   
        #polyglot.subscribe(polyglot.CUSTOMPARAMS, self.parameterHandler)
        #polyglot.subscribe(polyglot.POLL, self.poll)
        polyglot.subscribe(polyglot.START, self.start, self.address)
        polyglot.subscribe(polyglot.STOP, self.stop)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.poly.subscribe(self.poly.CONFIGDONE, self.configDoneHandler)
             
        # start processing events and create add our controller node
        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status = None, rename = True)
        self.wait_for_node_done()
        self.node = self.poly.getNode(address)
        self.load_and_restore_retained_state()
        self.temp_unit = self.yoAccess.get_temp_unit()
        self.adr_list = []
        self.adr_list.append(address)
        self.node_ready = True



    def start(self):
        logging.info('start - YoLinkLeakSensor')
        while not self.node_ready or not self.configDone:
            time.sleep(0.5)
        self.my_setDriver('GV30', 0)
        self.yoLeakSensor  = YoLinkLeakSensor(self.yoAccess, self.devInfo, self.updateStatus)
        time.sleep(2)
        self.yoLeakSensor.initNode()
        time.sleep(1)
        tries = 1
        while not self.yoLeakSensor.check_system_online() and tries <= 5:
            logging.info(f'Waiting for device {self.name} to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        if self.yoLeakSensor.check_system_online():
            self.clear_offline_notice()
            self.apply_retained_state(reason='startup')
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

        #time.sleep(3)
    
    '''
    def initNode(self):
        self.yoLeakSensor.refreshSensor()
    '''
    
    def stop (self):
        logging.info('Stop udiYoLeakSensor ')
        self.persist_state(force=True)
        self.my_setDriver('GV30', 0)
        sensor = self._get_sensor('stop')
        if sensor is not None:
            sensor.shut_down()
        #if self.node:
        #    self.poly.delNode(self.node.address)  

    def _restore_retained_attrs(self, state, params):
        if isinstance(params.get('cmd_state'), int):
            self.cmd_state = params['cmd_state']
        if isinstance(params.get('beep'), bool):
            self._retained_beep = params['beep']

    def _collect_retain_snapshot(self, cmd_state=None, beep=None):
        params_payload = {}
        cs = cmd_state if isinstance(cmd_state, int) else self.cmd_state
        if isinstance(cs, int) and cs != 99:
            params_payload['cmd_state'] = cs
        bp = beep if isinstance(beep, bool) else self._retained_beep
        if isinstance(bp, bool):
            params_payload['beep'] = bp
        return {}, params_payload, None

    def _reconcile_retained_state(self, mode, state, params, reason):
        if mode not in ('params', 'all'):
            return []
        sensor = self._get_sensor('_reconcile_retained_state')
        if sensor is None or not sensor.check_system_online():
            return []
        target_beep = params.get('beep')
        if isinstance(target_beep, bool):
            live_beep = sensor.get_data('beep')
            if isinstance(live_beep, bool) and live_beep != target_beep:
                sensor.setAttributes({'beep': target_beep})
                return [f'beep={target_beep}']
        return []

    def _get_sensor(self, caller):
        sensor = getattr(self, 'yoLeakSensor', None)
        if sensor is None:
            logging.warning('udiYoLeakSensor.%s called before device initialization', caller)
        return sensor

    def checkOnline(self):
        #we only get casched values - but MQTT remains alive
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
            message_action = message_info[1] if isinstance(message_info, (list, tuple)) and len(message_info) >= 2 else None
            unix_time = sensor.get_report_time('reportAt')
            self.my_setDriver('TIME', unix_time, 151)
            self.refresh_retain_driver(force=False)

            if sensor.check_system_online():
                skip_persist = self.handle_retained_recovery(sensor, message_type, message_action)
                waterState = sensor.get_data('state', 'state')

                if waterState in ['alert', 'wet']:
                    state_val = 1
                    self.my_setDriver('GV0', 1, type=message_type)
                    self.my_setDriver('ST', 1, type=message_type)
                    if self.last_state != 1:
                        if int(self.cmd_state) in [0, 1]:
                            self.node.reportCmd('DON')
                        self.last_state = 1
                elif waterState in ['normal', 'dry']:
                    state_val = 0
                    self.my_setDriver('GV0', 0, type=message_type)
                    self.my_setDriver('ST', 0, type=message_type)
                    if self.last_state != 0:
                        if self.last_state != 99 and int(self.cmd_state) in [0, 2]:
                            self.node.reportCmd('DOF')
                        self.last_state = 0
                else:
                    self.my_setDriver('GV0', 99, type=message_type)
                    self.my_setDriver('ST', 99, type=message_type)
                    self.last_state = 99

                batlvl = sensor.get_data('battery', 'state')
                if isinstance(batlvl, (int, float)):
                    self.my_setDriver('BATLVL', batlvl, type=message_type)
                else:
                    self.my_setDriver('BATLVL', 99, type=message_type)

                self.my_setDriver('GV2', int(self.cmd_state), type=message_type)
                #self.my_setDriver('ST', 1)

                state_change = sensor.get_data('stateChangedAt', 'state')
                logging.debug('state_change : {}'.format(state_change))
                if isinstance(state_change, (int, float)):
                    self.my_setDriver('GV3', int(state_change / 1000) if state_change > 1e11 else int(state_change), type=message_type)
                elif isinstance(state_change, str) and state_change.strip().isdigit():
                    sc_val = float(state_change)
                    self.my_setDriver('GV3', int(sc_val / 1000) if sc_val > 1e11 else int(sc_val), type=message_type)

                devTemp =  sensor.get_data('devTemperature', 'state')
                if isinstance(devTemp, (int, float)):
                    if self.temp_unit == 0:
                        self.my_setDriver('CLITEMP', round(devTemp,0), 4, type=message_type)
                    elif self.temp_unit == 1:
                        self.my_setDriver('CLITEMP', round(devTemp*9/5+32,0), 17, type=message_type)
                beeping = sensor.get_data('beep')    
                if isinstance(beeping, bool) and not skip_persist:
                    self._retained_beep = beeping
                self.my_setDriver('GV4', self.state2ISY(beeping), type=message_type)
                opmode= sensor.get_data('sensorMode', 'state')
                if opmode in ['WaterLeak', None]:   
                    self.my_setDriver('GV5', 0, type=message_type)
                elif opmode == 'WaterPeak':
                    self.my_setDriver('GV5', 1, type=message_type)
                sensitivity = sensor.get_data('sensitivity', 'state')
                if sensitivity in ['Low', 'low', None]:
                    self.my_setDriver('GV6', 0, type=message_type)
                else:
                    self.my_setDriver('GV6', 1, type=message_type)
                sensorMove = sensor.get_data('stayError', 'alarmState')
                self.my_setDriver('GV7', self.state2ISY(sensorMove), type=message_type)
                sensorFreeze = sensor.get_data('freezeError', 'alarmState')
                self.my_setDriver('GV8', self.state2ISY(sensorFreeze), type=message_type)
                sensorDetectError = sensor.get_data('detectorError', 'alarmState')  
                self.my_setDriver('GV9', self.state2ISY(sensorDetectError), type=message_type)
                reminderAlert = sensor.get_data('reminder', 'alarmState')
                self.my_setDriver('GV10', self.state2ISY(reminderAlert), type=message_type)

                self.my_setDriver('GV30', 1, type=message_type)
                if sensor.suspended:
                    self.my_setDriver('GV20', 1)
                else:
                    self.my_setDriver('GV20', 0)             
                if not skip_persist:
                    self.persist_state()
            else:
                self._was_offline = True
                self.my_setDriver('GV30', 0)
                self.my_setDriver('GV20', 2)       

    def updateStatus(self, data):
        logging.debug('updateStatus - yoLeakSensor')
        if self.yoLeakSensor is not None:
            with self._update_lock:
                self.yoLeakSensor.updateStatus(data)
            self.updateData()

    def set_beep_alert(self, command):
        beeping = int(command.get('value')) == 1   
        logging.info('Leak Sensor  set_beep_alert - {}'.format(beeping))        
        params = {
            'beep': beeping
        }   
        sensor = self._get_sensor('set_beep_alert')
        if sensor is None:
            return
        sensor.setAttributes(params)
        self._retained_beep = beeping
        self.persist_state(beep=beeping)



    def set_cmd(self, command):
        ctrl = int(command.get('value'))   
        logging.info('Leak Sensor  set_cmd - {}'.format(ctrl))
        self.cmd_state = ctrl
        self.my_setDriver('GV2', self.cmd_state)
        self.save_cmd_state(self.cmd_state)
        self.persist_state(cmd_state=self.cmd_state)

    def update(self, command = None):
        logging.info('Leak Sensor Update Status Executed')
        self.refresh_retain_driver(force=True)
        sensor = self._get_sensor('update')
        if sensor is None:
            return
        sensor.refreshDevice()
       
    commands = {
                'SETCMD': set_cmd,    
                'SETBEEP': set_beep_alert,    
                'UPDATE': update,
                'SETRETAIN': set_retain_mode,
                }






