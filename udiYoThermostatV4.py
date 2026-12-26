#!/usr/bin/env python3
"""
Polyglot v3 node server for YoLink Thermostat

Supports Thermostat.getState, setState, setECO, setProperties, setCorrection
MIT License
"""

import importlib

try:
    udi_interface = importlib.import_module('udi_interface')
except ImportError:
    from udi_interface_fallback import udi_interface

logging = udi_interface.LOGGER
Custom = udi_interface.Custom

import time
import threading
from yolinkThermostatV2 import YoLinkThermostat


class udiYoThermostat(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, start_done, configDoneHandler, node_queue,
        wait_for_node_done, checkNameSync, apply_profile_driver_names,
        set_offline_notice, clear_offline_notice, wait_for_device_online,
        runCmd, init_retain_tracking, has_retained_driver,
        refresh_retain_driver, load_and_restore_retained_state, persist_state,
        set_retain_mode, apply_retained_state, handle_retained_recovery,
    )

    id = 'YOTHERMOSTAT'

    drivers = [
        {'driver': 'ST', 'value': 0, 'uom': 4, 'name': 'Temperature'},           # Current temperature (UoM 4=Celsius, 17=Fahrenheit)
        {'driver': 'CLIHCS', 'value': 99, 'uom': 66, 'name': 'Running State'},     # Running state (UoM 66: 0=Idle, 1=Heating, 2=Cooling)
        {'driver': 'CLIHUM', 'value': 0, 'uom': 51, 'name': 'Humidity'},      # Current humidity (UoM 51=percent)
        {'driver': 'CLISPH', 'value': 0, 'uom': 4, 'name': 'Heat Setpoint'},       # Heat setpoint (UoM 4=Celsius, 17=Fahrenheit)
        {'driver': 'CLISPC', 'value': 0, 'uom': 4, 'name': 'Cool Setpoint'},       # Cool setpoint (UoM 4=Celsius, 17=Fahrenheit)
        {'driver': 'CLIMD', 'value': 99, 'uom': 67, 'name': 'Mode'},      # Thermostat mode (UoM 67: 0=Off, 1=Heat, 2=Cool, 3=Auto)
        {'driver': 'CLIFS', 'value': 99, 'uom': 68, 'name': 'Fan Setting'},      # Fan setting (UoM 68: 0=Auto, 1=On)
        {'driver': 'CLISMD', 'value': 99, 'uom': 25, 'name': 'Schedule Mode'},     # Schedule mode (UoM 25: 0=run, 1=hold)
        {'driver': 'GV0', 'value': 99, 'uom': 4, 'name': 'Sensor 1 Temp'},         # Sensor 1 temp (optional, UoM 4=C)
        {'driver': 'GV1', 'value': 99, 'uom': 4, 'name': 'Sensor 2 Temp'},         # Sensor 2 temp (optional, UoM 4=C)
        {'driver': 'GV2', 'value': 99, 'uom': 25, 'name': 'Aux Heat Running'},        # Aux heat running (UoM 25: 0=no, 1=yes)
        {'driver': 'GV3', 'value': 99, 'uom': 25, 'name': 'Stage 2 Running'},        # Second stage running (UoM 25: 0=no, 1=yes)
        {'driver': 'CLIEMD', 'value': 99, 'uom': 25, 'name': 'ECO Mode'},     # ECO mode (UoM 25: 0=off, 1=on)
        {'driver': 'GV18', 'value': 99, 'uom': 4, 'name': 'ECO Low Temp'},        # ECO low temp offset (Celsius)
        {'driver': 'GV19', 'value': 99, 'uom': 4, 'name': 'ECO High Temp'},        # ECO high temp offset (Celsius)        
        {'driver': 'GV5', 'value': 99, 'uom': 25, 'name': 'Demand Response Running'},        # DR running (UoM 25: 0=no, 1=yes)
        {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},

        {'driver': 'GV20', 'value': 99, 'uom': 25, 'name': 'Connection State'},       # Suspended state (UoM 25: 0=not suspended, 1=suspended, 2=error)
        {'driver': 'GV30', 'value': 99, 'uom': 25, 'name': 'Online State'},       # Online status (UoM 25: 0=offline, 1=online)
        {'driver': 'TIME', 'value': 0, 'uom': 151, 'name': 'Last Update'},  # Last update time (UoM 151=Unix Timestamp)
    ]

    def __init__(self, polyglot, primary, address, name, yoAccess, deviceInfo):
        super().__init__(polyglot, primary, address, name)
        logging.debug(f'udiYoThermostat INIT - {deviceInfo["name"]}')
        
        self.poly = polyglot
        self.address = address
        self.name = name
        self.yoAccess = yoAccess
        self.devInfo = deviceInfo
        self.yoThermostat = None
        self.node_ready = False
        self.configDone = False
        self.system_ready = False
        self._update_lock = threading.Lock()
        self.temp_unit = self.yoAccess.get_temp_unit()
        self.properties_node = None
        self.n_queue = []
        self.main_node_ready = False
        self.sub_nodes_ready = False
        self._retained_mode = None
        self._retained_fan = None
        self._retained_sche = None
        self._retained_low_temp_c = None
        self._retained_high_temp_c = None
        self._retained_eco_mode = None
        self._retained_eco_low_c = None
        self._retained_eco_high_c = None
        self.init_retain_tracking()
        
        is_fahrenheit = (self.temp_unit == 1) or (isinstance(self.temp_unit, str) and (self.temp_unit.strip().upper().startswith('F') or self.temp_unit.strip() == '1'))
        self.id = 'YOTHERMOSTATF' if is_fahrenheit else 'YOTHERMOSTAT'

        # Subscribe to events
        polyglot.subscribe(polyglot.START, self.start, self.address)
        polyglot.subscribe(polyglot.STOP, self.stop)
        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.poly.subscribe(self.poly.CONFIGDONE, self.configDoneHandler)

        # Add node and wait
        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status=None, rename=True)
        self.wait_for_node_done()
        self.main_node_ready = True
        self.node = self.poly.getNode(address)
        self.load_and_restore_retained_state()
        self.adr_list = [address]
        # Thermostat has one fixed child node created during startup.

        while not self.sub_nodes_ready:
            time.sleep(0.5)
        self.node_ready = True
        


    def start(self):
        """Initialize and start the thermostat device"""
        logging.info('Start udiYoThermostat')
        while not self.main_node_ready or not self.configDone:
            time.sleep(0.5)
        self.my_setDriver('GV30', 0)
        self.yoThermostat = YoLinkThermostat(self.yoAccess, self.devInfo, self.updateStatus)
        time.sleep(2)
        self.yoThermostat.initDevice()
        time.sleep(1)
        tries = 1
        while not self.yoThermostat.check_system_online() and tries <= 5:
            logging.info(f'Waiting for thermostat to come online... ({tries}/5)')
            time.sleep(min(10, 2 * tries))
            tries += 1
        if self.yoThermostat.check_system_online():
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

        # Create child node that owns thermostat properties and related controls.
        prop_address = self.poly.getValidAddress(f'{self.address[4:14]}_TPR'[:14])
        self.properties_node = udiYoThermostatProperties(
            self.poly,
            self.address,
            prop_address,
            f'{self.name} Properties',
            self,
        )
        self.adr_list.append(prop_address)
        self.sub_nodes_ready = True
        if self.yoThermostat.check_system_online() and self.properties_node is not None:
            self.properties_node.apply_retained_state(reason='startup')

        logging.info('Thermostat online and ready')
        self.start_done()

    def stop(self):
        """Stop the thermostat device"""
        logging.info('Stop udiYoThermostat')
        self.persist_state(force=True)
        if self.properties_node is not None and hasattr(self.properties_node, 'persist_state'):
            self.properties_node.persist_state(force=True)
        self.my_setDriver('GV30', 0)
        thermostat = self._get_thermostat('stop')
        if thermostat is not None:
            thermostat.shut_down()

    def _restore_retained_attrs(self, state, params):
        if isinstance(state.get('mode'), str):
            self._retained_mode = state['mode']
        if isinstance(state.get('fan'), str):
            self._retained_fan = state['fan']
        if isinstance(state.get('sche'), str):
            self._retained_sche = state['sche']
        if isinstance(state.get('low_temp_c'), (int, float)):
            self._retained_low_temp_c = float(state['low_temp_c'])
        if isinstance(state.get('high_temp_c'), (int, float)):
            self._retained_high_temp_c = float(state['high_temp_c'])
        if isinstance(params.get('eco_mode'), str):
            self._retained_eco_mode = params['eco_mode']
        if isinstance(params.get('eco_low_c'), (int, float)):
            self._retained_eco_low_c = float(params['eco_low_c'])
        if isinstance(params.get('eco_high_c'), (int, float)):
            self._retained_eco_high_c = float(params['eco_high_c'])

    def _collect_retain_snapshot(self, **overrides):
        state_payload = {}
        params_payload = {}
        for k, attr in (
            ('mode', '_retained_mode'),
            ('fan', '_retained_fan'),
            ('sche', '_retained_sche'),
            ('low_temp_c', '_retained_low_temp_c'),
            ('high_temp_c', '_retained_high_temp_c'),
        ):
            val = overrides.get(k, getattr(self, attr, None))
            if val is not None:
                state_payload[k] = val
        for k, attr in (
            ('eco_mode', '_retained_eco_mode'),
            ('eco_low_c', '_retained_eco_low_c'),
            ('eco_high_c', '_retained_eco_high_c'),
        ):
            val = overrides.get(k, getattr(self, attr, None))
            if val is not None:
                params_payload[k] = val
        return state_payload, params_payload, None

    def _reconcile_retained_state(self, mode, state, params, reason):
        thermostat = self._get_thermostat('_reconcile_retained_state')
        if thermostat is None or not thermostat.check_system_online():
            return []
        reconciled = []
        if mode in ('params', 'all'):
            t_eco_mode = params.get('eco_mode')
            t_eco_low = params.get('eco_low_c')
            t_eco_high = params.get('eco_high_c')
            live_eco_mode = thermostat.get_data('mode', 'eco')
            live_eco_low = thermostat.get_data('lowTemp', 'eco')
            live_eco_high = thermostat.get_data('highTemp', 'eco')
            eco_changed = False
            if isinstance(t_eco_mode, str) and (not isinstance(live_eco_mode, str) or live_eco_mode.lower() != t_eco_mode.lower()):
                eco_changed = True
            if isinstance(t_eco_low, (int, float)) and (not isinstance(live_eco_low, (int, float)) or abs(live_eco_low - t_eco_low) > 0.1):
                eco_changed = True
            if isinstance(t_eco_high, (int, float)) and (not isinstance(live_eco_high, (int, float)) or abs(live_eco_high - t_eco_high) > 0.1):
                eco_changed = True
            if eco_changed and (t_eco_mode is not None or t_eco_low is not None or t_eco_high is not None):
                thermostat.setECO(mode=t_eco_mode, lowTemp=t_eco_low, highTemp=t_eco_high)
                reconciled.append('eco')
        if mode in ('state', 'all'):
            t_mode = state.get('mode')
            if isinstance(t_mode, str):
                live_mode = thermostat.get_data('mode', 'state')
                if not isinstance(live_mode, str) or live_mode.lower() != t_mode.lower():
                    thermostat.setMode(t_mode)
                    reconciled.append(f'mode={t_mode}')
            t_fan = state.get('fan')
            if isinstance(t_fan, str):
                live_fan = thermostat.get_data('fan', 'state')
                if not isinstance(live_fan, str) or live_fan.lower() != t_fan.lower():
                    thermostat.setFan(t_fan)
                    reconciled.append(f'fan={t_fan}')
            t_sche = state.get('sche')
            if isinstance(t_sche, str):
                live_sche = thermostat.get_data('sche', 'state')
                if not isinstance(live_sche, str) or live_sche.lower() != t_sche.lower():
                    thermostat.setScheduleMode(t_sche)
                    reconciled.append(f'sche={t_sche}')
            t_low = state.get('low_temp_c')
            if isinstance(t_low, (int, float)):
                live_low = thermostat.get_data('lowTemp', 'state')
                if not isinstance(live_low, (int, float)) or abs(live_low - t_low) > 0.1:
                    thermostat.setLowTemp(t_low)
                    reconciled.append(f'lowTemp={t_low}')
            t_high = state.get('high_temp_c')
            if isinstance(t_high, (int, float)):
                live_high = thermostat.get_data('highTemp', 'state')
                if not isinstance(live_high, (int, float)) or abs(live_high - t_high) > 0.1:
                    thermostat.setHighTemp(t_high)
                    reconciled.append(f'highTemp={t_high}')
        if reason in ('reconnect', 'power_restore') and self.properties_node is not None:
            self.properties_node.apply_retained_state(reason=reason)
        return reconciled

    def _get_thermostat(self, caller):
        thermostat = getattr(self, 'yoThermostat', None)
        if thermostat is None:
            logging.warning('udiYoThermostat.%s called before device initialization', caller)
        return thermostat

    def updateStatus(self, data):
        """Handle MQTT status updates from the device"""
        logging.debug('udiYoThermostat - updateStatus')
        thermostat = self._get_thermostat('updateStatus')
        if thermostat is not None:
            with self._update_lock:
                thermostat.updateStatus(data)
            self.updateData()

    def updateData(self):
        """Parse device state and update drivers"""
        logging.info('udiYoThermostat - updateData')
        thermostat = self._get_thermostat('updateData')
        if thermostat is None:
            return
        if self.node is not None:
            while not self.node_ready or not self.system_ready or not self.configDone:
                time.sleep(0.5)            
            message_info = thermostat.get_message_type()
            message_type = message_info[0] if isinstance(message_info, (list, tuple)) and len(message_info) >= 1 else None
            message_action = message_info[1] if isinstance(message_info, (list, tuple)) and len(message_info) >= 2 else None
            # Update timestamp
            unix_time = thermostat.get_report_time('time')
            self.my_setDriver('TIME', unix_time, 151)
            self.refresh_retain_driver(force=False)
            
            if thermostat.check_system_online():
                skip_persist = self.handle_retained_recovery(thermostat, message_type, message_action)
                self.my_setDriver('GV30', 1)
                
                # Current readings from state
                currentTemp = thermostat.get_data('temperature', 'state')
                humidity = thermostat.get_data('humidity', 'state')
                
                # Setpoints
                lowTemp = thermostat.get_data('lowTemp', 'state')
                highTemp = thermostat.get_data('highTemp', 'state')
                
                # Operating mode
                mode = thermostat.get_data('mode', 'state')
                fan = thermostat.get_data('fan', 'state')
                sche = thermostat.get_data('sche', 'state')
                running = thermostat.get_data('running', 'state')

                # Sensors (optional)
                sensor1 = thermostat.get_data('temperature', 'sensor1')
                sensor2 = thermostat.get_data('temperature', 'sensor2')

                # Optional states in 'other'
                auxHeat = thermostat.get_data('auxiliaryHeat',  'other')
                stage2 = thermostat.get_data('secondStage', 'other')
                drRunning = thermostat.get_data('drRunning', 'other')

                # Eco mode
                eco_mode = thermostat.get_data('mode','eco')
                eco_highTemp = thermostat.get_data('highTemp','eco')
                eco_lowTemp = thermostat.get_data('lowTemp','eco')

                # Current temperature
                if isinstance(currentTemp, (int, float)):
                    if self.temp_unit == 1:  # Fahrenheit
                        self.my_setDriver('ST', round(currentTemp * 9/5 + 32, 1), 17, type=message_type)
                    else:
                        self.my_setDriver('ST', round(currentTemp, 1), 4, type=message_type)

                # Humidity
                if isinstance(humidity, (int, float)):
                    self.my_setDriver('CLIHUM', round(humidity, 1), 51, type=message_type)

                # Heat setpoint (low temp = heat setpoint)
                if isinstance(lowTemp, (int, float)):
                    if self.temp_unit == 1:
                        self.my_setDriver('CLISPH', round(lowTemp * 9/5 + 32, 1), 17, type=message_type)
                    else:
                        self.my_setDriver('CLISPH', round(lowTemp, 1), 4, type=message_type)

                # Cool setpoint (high temp = cool setpoint)
                if isinstance(highTemp, (int, float)):
                    if self.temp_unit == 1:
                        self.my_setDriver('CLISPC', round(highTemp * 9/5 + 32, 1), 17, type=message_type)
                    else:
                        self.my_setDriver('CLISPC', round(highTemp, 1), 4, type=message_type)

                # Mode: UoM 67: 0=Off, 1=Heat, 2=Cool, 3=Auto
                if mode:
                    mode_map = {'off': 0, 'heat': 1, 'cool': 2, 'auto': 3}
                    self.my_setDriver('CLIMD', mode_map.get(mode.lower(), 99), 67, type=message_type)

                # Fan setting: UoM 68: 0=Auto, 1=On
                if fan:
                    fan_map = {'auto': 0, 'on': 1}
                    self.my_setDriver('CLIFS', fan_map.get(fan.lower(), 99), 68, type=message_type)

                # Schedule mode: 0=run, 1=hold
                if sche:
                    sche_map = {'run': 0, 'hold': 1}
                    self.my_setDriver('CLISMD', sche_map.get(sche.lower(), 99), 25, type=message_type)

                # Running state: UoM 66: 0=Idle, 1=Heating, 2=Cooling
                if running:
                    running_map = {'idle': 0, 'heat': 1, 'cool': 2}
                    self.my_setDriver('CLIHCS', running_map.get(running.lower(), 99), 66, type=message_type)

                # Optional sensors
                if isinstance(sensor1, (int, float)):
                    if sensor1<=-100 or sensor1>=200:  # Invalid reading, set to error value
                        self.my_setDriver('GV0', 99, 25, type=message_type)
                    else:
                        if self.temp_unit == 1:
                            self.my_setDriver('GV0', round(sensor1 * 9/5 + 32, 1), 17, type=message_type)
                        else:
                            self.my_setDriver('GV0', round(sensor1, 1), 4, type=message_type)

                if isinstance(sensor2, (int, float)):
                    if sensor2<=-100 or sensor2>=200:  # Invalid reading, set to error value
                        self.my_setDriver('GV1', 99, 25, type=message_type)
                    else:
                        if self.temp_unit == 1:
                            self.my_setDriver('GV1', round(sensor2 * 9/5 + 32, 1), 17, type=message_type)
                        else:
                            self.my_setDriver('GV1', round(sensor2, 1), 4, type=message_type)

                # Optional other states (UoM 25 = index)
                if auxHeat is not None:
                    self.my_setDriver('GV2', 1 if auxHeat else 0, 25, type=message_type)
                if stage2 is not None:
                    self.my_setDriver('GV3', 1 if stage2 else 0, 25, type=message_type)

                # ECO mode (UoM 25 = index)
                logging.debug(f'Parsing ECO data: mode={eco_mode}, low={eco_lowTemp}, high={eco_highTemp}')
                if eco_mode and isinstance(eco_mode, str):
                    self.my_setDriver('CLIEMD', 1 if eco_mode.lower() == 'on' else 0, 25, type=message_type)

                if eco_lowTemp is not None and isinstance(eco_lowTemp, (int, float)):
                    if self.temp_unit == 1:
                        self.my_setDriver('GV18', round(eco_lowTemp * 9/5, 1), 17, type=message_type)
                    else:
                        self.my_setDriver('GV18', round(eco_lowTemp, 1), 4, type=message_type)

                if eco_highTemp is not None and isinstance(eco_highTemp, (int, float)):
                    if self.temp_unit == 1:
                        self.my_setDriver('GV19', round(eco_highTemp * 9/5, 1), 17, type=message_type)
                    else:
                        self.my_setDriver('GV19', round(eco_highTemp, 1), 4, type=message_type)

                # DR running state (UoM 25: 0=no, 1=yes)
                if drRunning is not None:
                    self.my_setDriver('GV5', 1 if drRunning else 0, 25, type=message_type)

                # Properties can arrive either as data.properties (getState)
                # or as flat keys under data for setProperties events/responses.
                properties = thermostat.get_data('properties')
                if not isinstance(properties, dict):
                    properties = thermostat.get_data('properties', 'state')

                if not isinstance(properties, dict):
                    property_keys = [
                        'minRuntime',
                        'coolLimit',
                        'heatLimit',
                        'mute',
                        'menuLock',
                        'auxStandby',
                        'auxMaxSpan',
                        'auxThreshold',
                        'stage2Standby',
                        'stage2MaxSpan',
                        'stage2Threshold',
                        'master',
                    ]
                    flat_properties = {}
                    for prop_key in property_keys:
                        prop_val = thermostat.get_data(prop_key)
                        if prop_val is not None:
                            flat_properties[prop_key] = prop_val
                    if flat_properties:
                        properties = flat_properties

                logging.debug(f'Parsing properties data ({message_action}): {properties}')
                if properties and isinstance(properties, dict) and self.properties_node is not None:
                    self.properties_node.updateProperties(properties, message_type)

                # Suspended state check
                if thermostat.suspended:
                    self.my_setDriver('GV20', 1)
                else:
                    self.my_setDriver('GV20', 0)
                if not skip_persist:
                    if isinstance(mode, str):
                        self._retained_mode = mode.lower()
                    if isinstance(fan, str):
                        self._retained_fan = fan.lower()
                    if isinstance(sche, str):
                        self._retained_sche = sche.lower()
                    if isinstance(lowTemp, (int, float)):
                        self._retained_low_temp_c = round(float(lowTemp), 1)
                    if isinstance(highTemp, (int, float)):
                        self._retained_high_temp_c = round(float(highTemp), 1)
                    if isinstance(eco_mode, str):
                        self._retained_eco_mode = eco_mode.lower()
                    if isinstance(eco_lowTemp, (int, float)):
                        self._retained_eco_low_c = round(float(eco_lowTemp), 1)
                    if isinstance(eco_highTemp, (int, float)):
                        self._retained_eco_high_c = round(float(eco_highTemp), 1)
                    self.persist_state()
            else:
                self._was_offline = True
                self.my_setDriver('GV30', 0)
                self.my_setDriver('GV20', 2)

    def update(self, command=None):
        """Refresh device state"""
        logging.info('udiYoThermostat update')
        self.refresh_retain_driver(force=True)
        thermostat = self._get_thermostat('update')
        if thermostat is not None:
            thermostat.refreshDevice()

    def checkDataUpdate(self):
        """Process pending MQTT updates during short poll."""
        thermostat = self._get_thermostat('checkDataUpdate')
        if thermostat is None:
            return
        has_data_updated = getattr(thermostat, 'data_updated', None)
        if callable(has_data_updated) and has_data_updated():
            self.updateData()

    def setLowTemp(self, command):
        """Set low temperature setpoint"""
        try:
            temp = float(command.get('value'))
            # Convert from Fahrenheit to Celsius if needed (API expects Celsius)
            if self.temp_unit == 1:
                temp_celsius = round((temp - 32) * 5/9, 1)
                logging.info(f'udiYoThermostat setLowTemp - {temp}°F ({temp_celsius}°C)')
                thermostat = self._get_thermostat('setLowTemp')
                if thermostat is not None:
                    thermostat.setLowTemp(temp_celsius)
                    self._retained_low_temp_c = temp_celsius
                    self.persist_state(low_temp_c=temp_celsius)
            else:
                logging.info(f'udiYoThermostat setLowTemp - {temp}°C')
                thermostat = self._get_thermostat('setLowTemp')
                if thermostat is not None:
                    thermostat.setLowTemp(temp)
                    self._retained_low_temp_c = temp
                    self.persist_state(low_temp_c=temp)
        except (ValueError, TypeError) as e:
            logging.error(f'setLowTemp invalid value: {e}')

    def setHighTemp(self, command):
        """Set high temperature setpoint"""
        try:
            temp = float(command.get('value'))
            # Convert from Fahrenheit to Celsius if needed (API expects Celsius)
            if self.temp_unit == 1:
                temp_celsius = round((temp - 32) * 5/9, 1)
                logging.info(f'udiYoThermostat setHighTemp - {temp}°F ({temp_celsius}°C)')
                thermostat = self._get_thermostat('setHighTemp')
                if thermostat is not None:
                    thermostat.setHighTemp(temp_celsius)
                    self._retained_high_temp_c = temp_celsius
                    self.persist_state(high_temp_c=temp_celsius)
            else:
                logging.info(f'udiYoThermostat setHighTemp - {temp}°C')
                thermostat = self._get_thermostat('setHighTemp')
                if thermostat is not None:
                    thermostat.setHighTemp(temp)
                    self._retained_high_temp_c = temp
                    self.persist_state(high_temp_c=temp)
        except (ValueError, TypeError) as e:
            logging.error(f'setHighTemp invalid value: {e}')

    def setMode(self, command):
        """Set operating mode (UoM 67: 0=Off, 1=Heat, 2=Cool, 3=Auto)"""
        try:
            mode_val = int(command.get('value'))
            mode_map = {0: 'off', 1: 'heat', 2: 'cool', 3: 'auto'}
            mode = mode_map.get(mode_val, 'off')
            logging.info(f'udiYoThermostat setMode - {mode}')
            thermostat = self._get_thermostat('setMode')
            if thermostat is not None:
                thermostat.setMode(mode)
                self._retained_mode = mode
                self.persist_state(mode=mode)
        except (ValueError, TypeError) as e:
            logging.error(f'setMode invalid value: {e}')

    def setFan(self, command):
        """Set fan mode (UoM 68: 0=Auto, 1=On)"""
        try:
            fan_val = int(command.get('value'))
            fan_map = {0: 'auto', 1: 'on'}
            fan = fan_map.get(fan_val, 'auto')
            logging.info(f'udiYoThermostat setFan - {fan}')
            thermostat = self._get_thermostat('setFan')
            if thermostat is not None:
                thermostat.setFan(fan)
                self._retained_fan = fan
                self.persist_state(fan=fan)
        except (ValueError, TypeError) as e:
            logging.error(f'setFan invalid value: {e}')

    def setScheduleMode(self, command):
        """Set schedule mode (run/hold)"""
        try:
            sche_val = int(command.get('value'))
            sche_map = {0: 'run', 1: 'hold'}
            sche = sche_map.get(sche_val, 'run')
            logging.info(f'udiYoThermostat setScheduleMode - {sche}')
            thermostat = self._get_thermostat('setScheduleMode')
            if thermostat is not None:
                thermostat.setScheduleMode(sche)
                self._retained_sche = sche
                self.persist_state(sche=sche)
        except (ValueError, TypeError) as e:
            logging.error(f'setScheduleMode invalid value: {e}')

    def setEco(self, command):
        """Set ECO mode and optional low/high ECO offsets."""
        try:
            query = command.get('query') or {}

            # Parse ECO mode from query first (3-parameter nodedef), fallback to value.
            eco_raw = None
            for key in query:
                if key.lower().startswith('ecomode'):
                    eco_raw = query.get(key)
                    break
            if eco_raw is None:
                eco_raw = command.get('value')

            eco_mode = None
            if eco_raw is not None:
                eco_str = str(eco_raw).strip().lower()
                if eco_str in ['on', 'off']:
                    eco_mode = eco_str
                else:
                    eco_mode = 'on' if int(float(eco_raw)) == 1 else 'off'

            # Parse optional low/high ECO adjustments from query payload.
            eco_low = None
            eco_high = None
            for key, raw in query.items():
                key_l = key.lower()
                if key_l.startswith('ecolow'):
                    eco_low = float(raw)
                elif key_l.startswith('ecohigh'):
                    eco_high = float(raw)

            # API expects Celsius values; these are relative offsets, not absolute temps.
            if self.temp_unit == 1:
                if eco_low is not None:
                    eco_low = round(eco_low * 5 / 9, 1)
                if eco_high is not None:
                    eco_high = round(eco_high * 5 / 9, 1)

            logging.info(f'udiYoThermostat setEco - mode={eco_mode}, low={eco_low}, high={eco_high}')
            thermostat = self._get_thermostat('setEco')
            if thermostat is not None:
                thermostat.setECO(mode=eco_mode, lowTemp=eco_low, highTemp=eco_high)
                if eco_mode is not None:
                    self._retained_eco_mode = eco_mode
                if eco_low is not None:
                    self._retained_eco_low_c = eco_low
                if eco_high is not None:
                    self._retained_eco_high_c = eco_high
                self.persist_state()
        except (ValueError, TypeError) as e:
            logging.error(f'setEco invalid value: {e} | command={command}')

    commands = {
        'UPDATE': update,
        'SETHEATTEMP': setLowTemp,
        'SETCOOLTEMP': setHighTemp,
        'SETMODE': setMode,
        'SETFAN': setFan,
        'SETSCHE': setScheduleMode,
        'SETECO': setEco,
        'SETRETAIN': set_retain_mode,
    }


class udiYoThermostatProperties(udi_interface.Node):
    from udiYolinkLib import (
        my_setDriver, node_queue, wait_for_node_done, checkNameSync,
        apply_profile_driver_names, set_offline_notice, clear_offline_notice,
        wait_for_device_online, runCmd, init_retain_tracking,
        has_retained_driver, refresh_retain_driver,
        load_and_restore_retained_state, persist_state, set_retain_mode,
        apply_retained_state,
    )

    id = 'YOTHERMPROP'

    drivers = [
        {'driver': 'GV6', 'value': 99, 'uom': 44, 'name': 'Min Runtime'},        # minRuntime (minutes)
        {'driver': 'GV7', 'value': 99, 'uom': 4, 'name': 'Cool Limit'},         # coolLimit (Celsius)
        {'driver': 'GV8', 'value': 99, 'uom': 4, 'name': 'Heat Limit'},         # heatLimit (Celsius)
        {'driver': 'GV9', 'value': 99, 'uom': 25, 'name': 'Mute'},        # mute (0=no, 1=yes)
        {'driver': 'GV10', 'value': 99, 'uom': 25, 'name': 'Menu Lock'},       # menuLock (0=no, 1=yes)
        {'driver': 'GV11', 'value': 99, 'uom': 44, 'name': 'Aux Standby'},       # auxStandby (minutes)
        {'driver': 'GV12', 'value': 99, 'uom': 20, 'name': 'Aux Max Span'},       # auxMaxSpan (hours)
        {'driver': 'GV13', 'value': 99, 'uom': 4, 'name': 'Aux Threshold'},        # auxThreshold (Celsius)
        {'driver': 'GV14', 'value': 99, 'uom': 44, 'name': 'Stage2 Standby'},       # stage2Standby (minutes)
        {'driver': 'GV15', 'value': 99, 'uom': 20, 'name': 'Stage2 Max Span'},       # stage2MaxSpan (hours)
        {'driver': 'GV16', 'value': 99, 'uom': 4, 'name': 'Stage2 Threshold'},        # stage2Threshold (Celsius)
        {'driver': 'GV17', 'value': 99, 'uom': 25, 'name': 'Master Source'},       # master temp source (0=local, 1=sensor1, 2=sensor2)
        {'driver': 'GV29', 'value': 1, 'uom': 25, 'name': 'Retain State'},
    ]

    def __init__(self, polyglot, primary, address, name, thermostat_node):
        super().__init__(polyglot, primary, address, name)
        self.poly = polyglot
        self.parent_node = thermostat_node
        self.temp_unit = thermostat_node.temp_unit
        is_fahrenheit = (self.temp_unit == 1) or (isinstance(self.temp_unit, str) and (self.temp_unit.strip().upper().startswith('F') or self.temp_unit.strip() == '1'))
        self.id = 'YOTHERMPROPF' if is_fahrenheit else 'YOTHERMPROP'
        self.node_ready = False
        self.n_queue = []
        self._retained_props = {}
        self.init_retain_tracking()

        self.poly.subscribe(self.poly.ADDNODEDONE, self.node_queue)
        self.apply_profile_driver_names(self.id)
        self.poly.addNode(self, conn_status=None, rename=True)
        self.wait_for_node_done()
        self.node = self.poly.getNode(address)
        self.load_and_restore_retained_state()
        self.node_ready = True

    def _restore_retained_attrs(self, state, params):
        for k in ('minRuntime', 'coolLimit', 'heatLimit', 'mute', 'menuLock', 'master'):
            if k in params:
                self._retained_props[k] = params[k]

    def _collect_retain_snapshot(self, **overrides):
        params_payload = dict(self._retained_props)
        params_payload.update({k: v for k, v in overrides.items() if v is not None})
        return {}, params_payload, None

    def _reconcile_retained_state(self, mode, state, params, reason):
        if mode not in ('params', 'all'):
            return []
        yo = self._yo()
        if yo is None or not yo.check_system_online():
            return []
        live_props = yo.get_data('properties')
        if not isinstance(live_props, dict):
            live_props = yo.get_data('properties', 'state')
        if not isinstance(live_props, dict):
            live_props = {}
        diffs = {}
        for k in ('minRuntime', 'coolLimit', 'heatLimit', 'mute', 'menuLock', 'master'):
            if k not in params:
                continue
            target = params[k]
            live = live_props.get(k)
            if k in ('coolLimit', 'heatLimit'):
                if isinstance(target, (int, float)) and (not isinstance(live, (int, float)) or abs(live - target) > 0.1):
                    diffs[k] = target
            elif k in ('mute', 'menuLock'):
                if isinstance(target, bool) and (not isinstance(live, bool) or live != target):
                    diffs[k] = target
            elif live != target:
                diffs[k] = target
        if diffs:
            yo.setProperties(**diffs)
            return [f'{k}={v}' for k, v in diffs.items()]
        return []

    def _yo(self):
        yo = self.parent_node.yoThermostat if self.parent_node else None
        if yo is None:
            logging.warning('udiYoThermostatProperties called before thermostat initialization')
        return yo

    def updateProperties(self, properties, message_type=None):
        if not isinstance(properties, dict):
            return

        minRuntime = properties.get('minRuntime')
        if isinstance(minRuntime, (int, float)):
            self.my_setDriver('GV6', int(minRuntime), 44, type=message_type)

        coolLimit = properties.get('coolLimit')
        if isinstance(coolLimit, (int, float)):
            if self.temp_unit == 1:
                self.my_setDriver('GV7', round(coolLimit * 9/5 + 32, 1), 17, type=message_type)
            else:
                self.my_setDriver('GV7', round(coolLimit, 1), 4, type=message_type)

        heatLimit = properties.get('heatLimit')
        if isinstance(heatLimit, (int, float)):
            if self.temp_unit == 1:
                self.my_setDriver('GV8', round(heatLimit * 9/5 + 32, 1), 17, type=message_type)
            else:
                self.my_setDriver('GV8', round(heatLimit, 1), 4, type=message_type)

        mute = properties.get('mute')
        if mute is not None:
            self.my_setDriver('GV9', 1 if mute else 0, 25, type=message_type)

        menuLock = properties.get('menuLock')
        if menuLock is not None:
            self.my_setDriver('GV10', 1 if menuLock else 0, 25, type=message_type)

        auxStandby = properties.get('auxStandby')
        if isinstance(auxStandby, (int, float)):
            self.my_setDriver('GV11', int(auxStandby), 44, type=message_type)

        auxMaxSpan = properties.get('auxMaxSpan')
        if isinstance(auxMaxSpan, (int, float)):
            self.my_setDriver('GV12', int(auxMaxSpan), 20, type=message_type)

        auxThreshold = properties.get('auxThreshold')
        if isinstance(auxThreshold, (int, float)):
            if self.temp_unit == 1:
                self.my_setDriver('GV13', round(auxThreshold * 9/5 + 32, 1), 17, type=message_type)
            else:
                self.my_setDriver('GV13', round(auxThreshold, 1), 4, type=message_type)

        stage2Standby = properties.get('stage2Standby')
        if isinstance(stage2Standby, (int, float)):
            self.my_setDriver('GV14', int(stage2Standby), 44, type=message_type)

        stage2MaxSpan = properties.get('stage2MaxSpan')
        if isinstance(stage2MaxSpan, (int, float)):
            self.my_setDriver('GV15', int(stage2MaxSpan), 20, type=message_type)

        stage2Threshold = properties.get('stage2Threshold')
        if isinstance(stage2Threshold, (int, float)):
            if self.temp_unit == 1:
                self.my_setDriver('GV16', round(stage2Threshold * 9/5 + 32, 1), 17, type=message_type)
            else:
                self.my_setDriver('GV16', round(stage2Threshold, 1), 4, type=message_type)

        master = properties.get('master')
        if master:
            master_map = {'local': 0, 'sensor1': 1, 'sensor2': 2}
            self.my_setDriver('GV17', master_map.get(str(master).lower(), 99), 25, type=message_type)

        if not getattr(self, '_restoring_state', False):
            for k in ('minRuntime', 'coolLimit', 'heatLimit', 'mute', 'menuLock', 'master'):
                val = properties.get(k)
                if val is not None:
                    if k in ('mute', 'menuLock'):
                        self._retained_props[k] = bool(val)
                    elif k == 'minRuntime' and isinstance(val, (int, float)):
                        self._retained_props[k] = int(val)
                    elif k in ('coolLimit', 'heatLimit') and isinstance(val, (int, float)):
                        self._retained_props[k] = round(float(val), 1)
                    elif k == 'master' and isinstance(val, str):
                        self._retained_props[k] = val.lower()
            self.refresh_retain_driver(force=False)
            self.persist_state()

    def update(self, command=None):
        self.refresh_retain_driver(force=True)
        yo = self._yo()
        if yo:
            yo.refreshDevice()

    def checkDataUpdate(self):
        """Child node data is updated by the parent thermostat node."""
        return

    def setMinRuntime(self, command):
        try:
            minutes = int(command.get('value'))
            yo = self._yo()
            if yo:
                yo.setProperties(minRuntime=minutes)
                self._retained_props['minRuntime'] = minutes
                self.persist_state(minRuntime=minutes)
        except (ValueError, TypeError) as e:
            logging.error(f'setMinRuntime invalid value: {e}')

    def setCoolLimit(self, command):
        try:
            temp = float(command.get('value'))
            yo = self._yo()
            if yo:
                if self.temp_unit == 1:
                    temp = round((temp - 32) * 5/9, 1)
                yo.setProperties(coolLimit=temp)
                self._retained_props['coolLimit'] = temp
                self.persist_state(coolLimit=temp)
        except (ValueError, TypeError) as e:
            logging.error(f'setCoolLimit invalid value: {e}')

    def setHeatLimit(self, command):
        try:
            temp = float(command.get('value'))
            yo = self._yo()
            if yo:
                if self.temp_unit == 1:
                    temp = round((temp - 32) * 5/9, 1)
                yo.setProperties(heatLimit=temp)
                self._retained_props['heatLimit'] = temp
                self.persist_state(heatLimit=temp)
        except (ValueError, TypeError) as e:
            logging.error(f'setHeatLimit invalid value: {e}')

    def setMute(self, command):
        try:
            mute_val = int(command.get('value'))
            yo = self._yo()
            if yo:
                yo.setProperties(mute=(mute_val == 1))
                self._retained_props['mute'] = (mute_val == 1)
                self.persist_state(mute=(mute_val == 1))
        except (ValueError, TypeError) as e:
            logging.error(f'setMute invalid value: {e}')

    def setMenuLock(self, command):
        try:
            lock_val = int(command.get('value'))
            yo = self._yo()
            if yo:
                yo.setProperties(menuLock=(lock_val == 1))
                self._retained_props['menuLock'] = (lock_val == 1)
                self.persist_state(menuLock=(lock_val == 1))
        except (ValueError, TypeError) as e:
            logging.error(f'setMenuLock invalid value: {e}')

    def setMaster(self, command):
        try:
            master_val = int(command.get('value'))
            master_map = {0: 'local', 1: 'sensor1', 2: 'sensor2'}
            yo = self._yo()
            if yo:
                master_str = master_map.get(master_val, 'local')
                yo.setProperties(master=master_str)
                self._retained_props['master'] = master_str
                self.persist_state(master=master_str)
        except (ValueError, TypeError) as e:
            logging.error(f'setMaster invalid value: {e}')

    commands = {
        'UPDATE': update,
        'SETMINRUNTIME': setMinRuntime,
        'SETCOOLLIMIT': setCoolLimit,
        'SETHEATLIMIT': setHeatLimit,
        'SETMUTE': setMute,
        'SETMENULOCK': setMenuLock,
        'SETMASTER': setMaster,
        'SETRETAIN': set_retain_mode,
    }





