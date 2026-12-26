#!/usr/bin/env python3
"""
Polyglot TEST v3 node server 


MIT License
"""
import importlib
from os import truncate
import threading
try:
    udi_interface = importlib.import_module('udi_interface')
except ImportError:
    from udi_interface_fallback import udi_interface

logging = udi_interface.LOGGER
Custom = udi_interface.Custom
#import sys
import time

from yolinkTHsensorV2 import YoLinkTHSensor



class udiYoTHsensor(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, save_cmd_state,
        retrieve_cmd_state, node_queue, wait_for_node_done, checkNameSync,
        apply_profile_driver_names, set_offline_notice, clear_offline_notice,
        wait_for_device_online, runCmd, init_retain_tracking,
        has_retained_driver, refresh_retain_driver,
        load_and_restore_retained_state, persist_state, set_retain_mode,
        apply_retained_state,
    )

    id = 'YOTHSENS'

    _RETAIN_DRIVER_MAP = {
        'GV9': {'section': 'params', 'key': 'cmd_state', 'uom': 25, 'transform': lambda v: int(v)},
    }

    drivers = [

            {'driver': 'CLITEMP', 'value': 0, 'uom': 4, 'name': 'Sensor Temperature (legacy)'},
            {'driver': 'GV1', 'value': 2, 'uom': 25, 'name': 'Low Temp Alarm'}, 
            {'driver': 'GV2', 'value': 2, 'uom': 25, 'name': 'High Temp Alarm'},           
            {'driver': 'CLIHUM', 'value': 0, 'uom': 51, 'name': 'Current Rel Humidity (%)'},
            {'driver': 'GV4', 'value': 2, 'uom': 25, 'name': 'Low Humidity Alarm'},
            {'driver': 'GV5', 'value': 2, 'uom': 25, 'name': 'High Humidity Alarm'},
            {'driver': 'BATLVL', 'value': 99, 'uom': 25, 'name': 'Battery Level'},
            {'driver': 'GV7', 'value': 2, 'uom': 25, 'name': 'Battery Alarm'},
            {'driver': 'GV8', 'value': 2, 'uom': 25, 'name': 'Alarm triggered'},
            {'driver': 'GV9', 'value': 99, 'uom': 25, 'name': 'Command Setting'},
            {'driver': 'GV10', 'value': 0, 'uom': 4, 'name': 'Low Temp Alarm Limit'},
            {'driver': 'GV11', 'value': 0, 'uom': 4, 'name': 'High Temp Alarm Limit'},
            {'driver': 'GV12', 'value': 0, 'uom': 51, 'name': 'Low Humidity Alarm Limit'},
            {'driver': 'GV13', 'value': 0, 'uom': 51, 'name': 'High Humidity Alarm Limit'},
            {'driver': 'GV14', 'value': 0, 'uom': 4, 'name': 'Low Temp 24H'},
            {'driver': 'GV15', 'value': 0, 'uom': 4, 'name': 'High Temp 24H'},
            {'driver': 'GV16', 'value': 0, 'uom': 51, 'name': 'Low Humidity  24H'},
            {'driver': 'GV17', 'value': 0, 'uom': 51, 'name': 'High Humidity 24H'},
            {'driver': 'ST', 'value': 0, 'uom': 4, 'name': 'Sensor Temperature'},
            {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
            {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},            
            {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},            
             {'driver': 'TIME', 'value' :0, 'uom': 151, 'name': 'Last device update'},    
            ]


    def  __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__( polyglot, primary, address, name)   
        #super(YoLinkSW, self).__init__( csName, csid, csseckey, devInfo,  self.updateStatus, )
        #  
        logging.debug('udiYoTHsensor INIT- {}'.format(deviceInfo['name']))
        self.n_queue = []  
        self.yoAccess = yoAccess
        self.devInfo =  deviceInfo
        self.yoTHsensor  = None
        self.node_ready = False
        self.configDone = False
        self.system_ready = False
        self._update_lock = threading.Lock()
        self.poly = polyglot
        self.temp_unit = self.yoAccess.get_temp_unit()   


        self.cmd_state = self.retrieve_cmd_state()
        self.init_retain_tracking()
        is_fahrenheit = (self.temp_unit == 1) or (isinstance(self.temp_unit, str) and (self.temp_unit.strip().upper().startswith('F') or self.temp_unit.strip() == '1'))
        model = str(self.devInfo['modelName'][:6])
        if model in ['YS8017', 'YS8014', 'YS8004', 'YS8008']:
            self.meas_support = ['temp']
            self.id = 'YOTSENSF' if is_fahrenheit else 'YOTSENS'
        else:
            self.meas_support = ['temp', 'hum']
            self.id = 'YOTHSENSF' if is_fahrenheit else 'YOTHSENS'

        self.alarm_state = False
        self.sensordata_24_hours = {}
        #self.address = address
        #self.poly = polyglot

        #self.Parameters = Custom(polyglot, 'customparams')
        # subscribe to the events we want
        #polyglot.subscribe(polyglot.CUSTOMPARAMS, self.parameterHandler)
        #polyglot.subscribe(polyglot.POLL, self.poll)
        self.poly.subscribe(polyglot.START, self.start, self.address)
        self.poly.subscribe(polyglot.STOP, self.stop)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.poly.subscribe(self.poly.CONFIGDONE, self.configDoneHandler)
                     
        # start processing events and create add our controller node
        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status = None, rename = True)
        self.wait_for_node_done()

        self.node = self.poly.getNode(address)
        self.load_and_restore_retained_state()
        self.adr_list = []
        self.adr_list.append(address)
        self.node_ready = True

  


    def start(self):
        logging.info('Start udiYoTHsensor')
        while not self.node_ready or  not self.configDone:
            time.sleep(0.5)

        self.my_setDriver('GV30', 0)
        self.yoTHsensor  = YoLinkTHSensor(self.yoAccess, self.devInfo, self.updateStatus)
        time.sleep(1)

        self.yoTHsensor.initNode()
        time.sleep(1)
        tries = 1
        while not self.yoTHsensor.check_system_online() and tries <= 5:
            logging.info(f'Waiting for TH sensor to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        if self.yoTHsensor.check_system_online():
            self.clear_offline_notice()
            self.temp_unit = self.yoAccess.get_temp_unit()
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
        #self.my_setDriver('GV30', 1)

    def initNode(self):
        sensor = self._get_sensor('initNode')
        if sensor is None:
            return
        sensor.refreshSensor()

    
    def stop (self):
        logging.info('Stop udiYoTHsensor')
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

    def _collect_retain_snapshot(self, cmd_state=None):
        val = cmd_state if isinstance(cmd_state, int) else self.cmd_state
        params_payload = {}
        if isinstance(val, int) and val != 99:
            params_payload['cmd_state'] = val
        return {}, params_payload, None

    def _get_sensor(self, caller):
        sensor = getattr(self, 'yoTHsensor', None)
        if sensor is None:
            logging.warning('udiYoTHsensor.%s called before device initialization', caller)
        return sensor

    def checkOnline(self):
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


    def get_alarms_state (self):
        alarm_on = False
        sensor = self._get_sensor('get_alarms_state')
        if sensor is None:
            return False
        alarms = sensor.getAlarms()
        logging.debug(f'Alarms: {alarms}')
        if alarms:
            for a_type in alarms:
                if alarms[a_type]:
                    alarm_on = True
        return(alarm_on)


    def updateData(self):
        #alarms = self.yoTHsensor.getAlarms()
        #limits = self.yoTHsensor.getLimits()
        sensor = self._get_sensor('updateData')
        if sensor is None:
            return
        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)
            logging.info('yoTHsensor -  updateData')
            alarm_det = False 
            message_info = sensor.get_message_type()
            message_type = message_info[0] if isinstance(message_info, (list, tuple)) and len(message_info) >= 1 else None
            unix_time = sensor.get_report_time('reportAt')
            self.my_setDriver('TIME', unix_time, 151)
            self.refresh_retain_driver(force=False)
            if sensor.check_system_online():
                tempC = sensor.get_data('temperature', 'state')
                tempLimMin = sensor.get_data('min', 'tempLimit')
                tempLimMax = sensor.get_data('max', 'tempLimit')    
                lowTempAlarm = sensor.get_data('lowTemp', 'alarm')
                highTempAlarm = sensor.get_data('highTemp', 'alarm')     
                alarm_det = alarm_det or lowTempAlarm or highTempAlarm        
                hum = None
                humLimMin = None
                humLimMax = None
                lowHumAlarm = False
                highHumAlarm = False
                if 'hum' in self.meas_support:
                    hum = sensor.get_data('humidity', 'state')
                    humLimMin = sensor.get_data('min', 'humidityLimit')
                    humLimMax = sensor.get_data('max', 'humidityLimit') 
                    lowHumAlarm = sensor.get_data('lowHumidity', 'alarm')
                    highHumAlarm = sensor.get_data('highHumidity', 'alarm')  
                    alarm_det = alarm_det or lowHumAlarm or highHumAlarm
                tempMeasMin, tempMeasMax, humMeasMin, humMeasMax = sensor.update_data_24_hours(unix_time, tempC, hum)
                bat_lvl = sensor.get_data('battery', 'state')
                bat_alarm = sensor.get_data('batteryLow', 'alarms')
                #tempMeas = self.yoTHsensor.get_data('temperature', 'statistics')
                #if isinstance(tempMeas, dict):
                #    tempMeasMin = tempMeas.get('min', None)
                ##    tempMeasMax = tempMeas.get('max', None)
                #else:

                #    tempMeasMin = None
                #    tempMeasMax = None
                
                if isinstance(tempC, (int, float)):
                    if self.temp_unit == 0:
                        self.my_setDriver('CLITEMP', round(tempC,1),  4, type=message_type)
                        self.my_setDriver('ST', round(tempC,1),  4)
                        #if 'tempLimit' in limits:
                        self.my_setDriver('GV10', tempLimMin,  4, type=message_type)
                        self.my_setDriver('GV11', tempLimMax,  4, type=message_type)
                        self.my_setDriver('GV14', tempMeasMin,  4, type=message_type)
                        self.my_setDriver('GV15', tempMeasMax,  4, type=message_type)                        

                    elif self.temp_unit == 1:
                        self.my_setDriver('CLITEMP', round(tempC*9/5+32,1),  17, type=message_type)
                        self.my_setDriver('ST', round(tempC*9/5+32,1),  17, type=message_type)
                        if isinstance(tempLimMin, (int, float)):
                            self.my_setDriver('GV10', round(tempLimMin*9/5+32,1),  17, type=message_type)
                        if isinstance(tempLimMax, (int, float)):
                            self.my_setDriver('GV11', round(tempLimMax*9/5+32,1),  17, type=message_type) 
                        if isinstance(tempMeasMin, (int, float)):   
                            self.my_setDriver('GV14', round(tempMeasMin*9/5+32,1),  17, type=message_type)
                        if isinstance(tempMeasMax, (int, float)):   
                            self.my_setDriver('GV15', round(tempMeasMax*9/5+32,1),  17, type=message_type)      
            
                self.my_setDriver('GV1', sensor.bool2Nbr(lowTempAlarm), type=message_type)
                self.my_setDriver('GV2', sensor.bool2Nbr(highTempAlarm), type=message_type)

                if 'hum' in self.meas_support:
                    if isinstance(hum,(int,float)):
                        self.my_setDriver('CLIHUM', hum, 51, type=message_type )
        
                        self.my_setDriver('GV12', humLimMin, 51, type=message_type)
                        self.my_setDriver('GV13', humLimMax, 51, type=message_type)
                        self.my_setDriver('GV16', humMeasMin, 51, type=message_type)
                        self.my_setDriver('GV17', humMeasMax, 51, type=message_type)
                    self.my_setDriver('GV4', sensor.bool2Nbr(lowHumAlarm), type=message_type)
                    self.my_setDriver('GV5', sensor.bool2Nbr(highHumAlarm), type=message_type)
                    if alarm_det or lowHumAlarm or highHumAlarm:
                        alarm_det = True


                self.my_setDriver('BATLVL', bat_lvl, 25, type=message_type)
                self.my_setDriver('GV7', sensor.bool2Nbr(bat_alarm))
                alarm_det = alarm_det or bat_alarm

                if alarm_det != self.alarm_state:
                    if alarm_det:
                        if int(self.cmd_state) in [0, 1]:
                            self.node.reportCmd('DON')
                    else:
                        if int(self.cmd_state) in [0, 2]:
                            self.node.reportCmd('DOF')
                    self.alarm_state = alarm_det

                self.my_setDriver('GV8', sensor.bool2Nbr(self.alarm_state))
                self.my_setDriver('GV9', int(self.cmd_state))

                self.my_setDriver('GV30', 1)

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
        logging.debug('udiYoTHsensor - updateStatus')
        if self.yoTHsensor is not None:
            with self._update_lock:
                self.yoTHsensor.updateStatus(data)
            self.updateData()

    def set_cmd(self, command):
        ctrl = int(command.get('value'))   
        logging.info('udiYoTHsensor  set_cmd - {}'.format(ctrl))
        self.cmd_state = ctrl
        self.my_setDriver('GV9', self.cmd_state)
        self.save_cmd_state(self.cmd_state)
        self.persist_state(cmd_state=self.cmd_state)

    def update(self, command = None):
        logging.info('THsensor Update')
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






