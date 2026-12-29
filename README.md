# udi-yolink (v1.8.93)
Support for YoLink devices in Universal Devices Polyglot (PG3 / PG3x) and IoX / eisy / Polisy.

Suggested installation is on PG3x from version 1.1.x going forward. PG3x is updated to Python 3.11+. It still runs under PG3, but PG3x is strongly recommended.

## Supported YoLink Devices

Enables YoLink ([shop.yosmart.com](https://shop.yosmart.com/)) devices to be monitored and controlled using the ISY / IoX.
The following device types are supported:

- **Switches & Outlets**: `Switch`, `Dimmer`, `Outlet`, `MultiOutlet`
- **Sensors**: `THSensor` (Temperature & Humidity), `DoorSensor`, `MotionSensor`, `LeakSensor`, `VibrationSensor`, `SoilThcSensor`, `COSmokeSensor`, `PowerFailureAlarm`, `WaterDepthSensor`
- **Water Management & Valves**: `WaterMeterController`, `WaterMeterMultiController`, `WaterMeterOnly`, `Sprinkler`, `SprinklerV2`, `Manipulator` (Valve Controller)
- **Security & Access**: `Lock`, `LockV2`, `GarageDoor`, `Finger`, `Siren`, `SmartRemoter`, `InfraredRemoter`
- **Hubs**: `Hub`, `BatteryHub`, `SpeakerHub`
- **Schedules**: Built-in schedule support for on/off devices, multi-outlets, IR remotes, sprinklers, and water meters.

## Communication & Polling

The node server connects directly to the YoLink Cloud via MQTT for real-time status and alerts.

- **Short Poll (default: 60 seconds)**: Sends a heartbeat to the ISY and verifies whether pending command replies have updated device state. The server uses asynchronous background workers to ensure fast, non-blocking command dispatching.
- **Long Poll (default: 3600 seconds / 1 hour)**: Verifies the online/offline status of all devices. Battery-operated devices report status via heartbeats; if set too frequently, it will increase device battery consumption. If set to more than 2 hours, the access token will expire (though automatic token refresh is handled).

## Code & Architecture

- Uses V2 of the YoLink OpenAPI with PAC/UAC (User Access Credentials) authentication.
- Implements modern **Phase 1 Dynamic JSON Profiles** (`updateJsonProfile`) for IoX 6.0.6+ and PG3x 3.4.5+, with automatic fallback to static profile uploads.
- Includes automatic active-node payload pruning to ensure MQTT profile payloads stay within network and broker limits (<60 KB).
- Coded in Python 3 with standard MIT license.

## Installation & Configuration

### How to Obtain Credentials from the YoLink App

To connect the node server to your YoLink account, you need your **UAID** and **SECRET_KEY** (User Access Credentials):

1. **Open the YoLink Mobile App** (iOS or Android).
2. **Verify Active Home**:
   - Check the active Home name displayed at the top of the app.
   - If you have multiple homes, tap the home name to switch to the home you want to control.
   - *Note*: YoLink credentials are scoped per home. If you have devices in multiple homes, create separate credentials for each home and install a dedicated node server instance for each home.
3. **Navigate to User Access Credentials**:
   - Tap the **Menu icon** (`☰` in the top-left corner) or tap the **Profile / Settings** icon.
   - Tap **Settings** -> **Account** (or tap your account avatar/email address).
   - Tap **Advanced Settings**.
   - Tap **User Access Credentials**.
   *(Alternative path in some app versions: Profile tab -> Advanced Settings -> User Access Credentials)*.
4. **Create / Retrieve Credentials**:
   - If no credentials exist yet, tap the **`+` (Plus)** button in the top-right corner to create one.
   - Enter a description name (such as `eisy`, `PG3`, or `ISY`).
   - Tap the created credential entry to view details.
5. **Copy the Values**:
   - **UAID** (User Access ID / Client ID)
   - **SecretKey** (Client Secret)
   - Use the **Copy** icon next to each field to copy them to your clipboard without trailing spaces.

### Configuring the Node Server in Polyglot (PG3 / PG3x)

In your browser, open the Polyglot (PG3/PG3x) dashboard:
1. Open the **YoLink** node server details and navigate to the **Configuration** tab (scroll down to *Custom Configuration Parameters*).
2. Configure the following parameters:

| Parameter | Required | Default | Description |
|-----------|----------|---------|-------------|
| **`UAID`** | **Yes** | — | User Access ID obtained from the YoLink app. |
| **`SECRET_KEY`** | **Yes** | — | Secret Key obtained from the YoLink app. |
| **`TEMP_UNIT`** | Optional | `C` | Temperature display unit: `F` for Fahrenheit (UOM 17) or `C` for Celsius (UOM 4). |
| **`WATER_UNIT`** | Optional | `G` | Water volume unit: `G` or `0` for Gallons (UOM 69), `C` or `1` for CCF (UOM 6), `M` or `2` for M³ (UOM 8), `L` or `3` for Liters (UOM 35). |
| **`CALLS_PER_MIN`** | Optional | `60` | Overall YoLink API rate limit (calls per minute across all devices). |
| **`DEV_CALLS_PER_MIN`** | Optional | `5` | Per-device YoLink API rate limit (calls per minute per device). |
| **`NBR_TTS`** | Optional | `0` | Number of SpeakerHub Text-to-Speech message slots to allocate (1–10). Saving this automatically generates the matching `TTS0`–`TTS<n-1>` input parameter fields. |
| **`GARAGE_TRAVEL_TIME`** | Optional | `15` | Garage door travel time in seconds (1–60) for open/close motion tracking. Can be set directly on the garage node in IoX via **Set Travel Time** (`SET_TIME`), or via configuration parameter `GARAGE_TRAVEL_TIME_<address>` / `GARAGE_TRAVEL_TIME`. |
| **`GARAGE_SENSOR`** | Optional | Auto | Paired DoorSensor address, deviceId, or name. Automatically discovered via YoLink kit pairing (`parentDeviceId`), name matching, or single sensor fallback. |
| **`WATCHDOG_TIMEOUT`** | Optional | Auto | Seconds without PG3x poll activity before the self-healing watchdog restarts the plugin (`0` = disabled). When omitted, defaults to `max(3 * shortPoll, 900)`. |

3. Click **Save Changes** and **Restart** the node server.
   - *Note*: On initial setup, allow 1–2 minutes for all devices to discover and synchronize completely.

## Dynamic Profiles

The node server uses modern **Dynamic JSON Profiles** to push editor and node definitions directly to IoX at runtime:
- **Unit Customization**: Driver names and UOMs dynamically adjust to your `TEMP_UNIT` and `WATER_UNIT` preferences automatically.
- **Payload Safety & Compact Serialization**: Dynamic profile payloads use compact serialization and prune definitions to active device types on large installations, ensuring payloads stay well below the 60KB MQTT threshold.
- **Fallback**: If dynamic profile updates exceed safe thresholds or are unavailable on older PG3/IoX versions, the node server automatically falls back to static profile installation (`updateProfile`).
- **Profile Schema Integrity**: XML and dynamic node definitions strictly adhere to Universal Devices IoX schemas (commands contain clean parameter definitions without illegal editor attributes), preventing "Internal Server Error" issues and ensuring on/off devices display cleanly formatted states (`Off`/`On`).

## Notes & Tips

- **Single Home per Instance**: Each node server instance connects to one YoLink home. If you have multiple homes, create credentials for each home and run separate node server slot instances.
- **Device Offline Notices & Recovery**: If a device reports offline or busy (`000201`), the node server sets driver states accordingly (`ST=0`, `GV20=2`, `GV30=0`) and posts a per-device notice on the Polyglot dashboard (`Device <name> is offline`), automatically clearing it as soon as the device reconnects and responds.
- **Automatic Retry Engine**: Requests encountering busy or rate-limited responses are automatically queued and retried with backoff, ensuring reliable command execution without manual intervention.
- **SpeakerHub Messages**: When using a SpeakerHub, set `NBR_TTS` to the desired number of messages (1–10) and save changes. The node server automatically generates the corresponding `TTS0`, `TTS1`, ... input lines in Custom Configuration Parameters for you to enter your message texts. Once your message texts are saved, restart the IoX / Admin Console (or re-login) to refresh the dropdown command labels.
- **Garage Door Controller & Finger**: Full smart state tracking is supported with paired YoLink door sensors (`Closed`, `Open`, `Opening`, `Closing`, `Half-Open`, `Half-Closed`, `Unknown`).
  - **Open (`DON`)**: Opens the door; ignored if already open or opening; executes a 3-pulse sequence if half-open.
  - **Close (`DOF`)**: Closes the door; ignored if already closed or closing; executes a 3-pulse sequence if half-closed.
  - **Toggle (`TOGGLE`)**: Always sends 1 toggle pulse unconditionally (supports stopping the door midway).
  - **Travel Time (`GV1` / `SET_TIME`)**: Configurable directly from the IoX Admin Console (1–60 seconds, UOM 57) via the **Set Travel Time** command or driver. Persisted locally across restarts in `<address>.json` and Polyglot `customData`, with fallback to custom parameter `GARAGE_TRAVEL_TIME_<address>` or `GARAGE_TRAVEL_TIME` (default: 15s).
  - External door openings/closings (e.g. wall switch or car remote) are detected in real time by the paired sensor, automatically updating door state and travel timers.
- **Countdown Delays**: Remaining delay countdowns shown in the ISY are calculated in real time by the node server.
- **Schedules**: YoLink on-device schedules are fully supported for switches, outlets, dimmers, manipulators, sprinklers, and water meters.
- **Sensor Command Settings & Program Automation**:
  - Sensor nodes (`DoorSensor`, `MotionSensor`, `LeakSensor`, `VibrationSensor`, `COSmokeSensor`, `SoilSensor`, `THSensor`, `PowerFailSensor`) provide a configurable **Command Setting** dropdown (`ON/OFF`, `On Only`, `Off Only`).
  - When set to `On Only`, an alert emits `DON`. When the sensor clears/returns to normal, the internal state resets without sending `DOF`, allowing consecutive alert events (e.g., repeated motion or repeated door openings) to reliably trigger ISY/IoX automation programs.
  - Selected command settings are persisted locally in `<address>.json` and preserved across node server restarts and profile reloads.
- **API Rate Limiting & Transient Limit Cooldown**:
  - The node server paces requests using sliding-window rate tracking according to `CALLS_PER_MIN` and `DEV_CALLS_PER_MIN`.
  - If YoLink Cloud limits are reached (error code `010301`: *Access denied due to limits reached*), the affected device enters an automatic 60-second cooldown with exponential backoff (`RETRY_STEP = 15s`). Commands are classified as `BUSY` rather than errors, preventing log spam and allowing the rate-limit window to reset cleanly.
  - The retry queue enforces `MAX_RETRY` limits to cleanly abandon commands for permanently offline devices without swamping API limits.
- **Relay vs Switch Compatibility**:
  - Relay modules (`YS5706`, `YS5716`) are automatically distinguished from smart wall switches (`YS5705`, `YS5708`, `YS5709`). Unsupported backlight LED attribute queries (`setDeviceAttributes`) are skipped on relays to prevent connection timeout errors.
- **Heartbeat & Event Deduplication**: State changes include ghost-trigger protection and alert event deduplication to ensure reliable automation trigger execution.
- **Restart Command & Watchdog**: The `YoLink Setup` controller node provides a **Restart Plugin** (`RESTART`) command callable from the Admin Console, `eisy-ui`, or IoX Programs. A built-in self-healing watchdog restarts the plugin (capped at 3 restarts/hour) if a poll hangs, a YoLink background worker thread dies, or PG3x polls stop arriving (configurable via `WATCHDOG_TIMEOUT`).
