# Shark IQ (PKCE) Fork for Home Assistant

A community fork of [Shark IQ (PKCE)](https://github.com/sytone/sharkiq-pkce-hass) for Shark IQ, Shark AI, Shark Matrix, and other Shark robot vacuums that use the SharkClean cloud.

This fork keeps the original MIT license and credits. It adds support for newer Shark robots, many more entities, room cleaning, maps, cleaning reports, events, and diagnostics. It also makes sign-in easier: it tries the normal account sign-in first and only uses the browser PKCE step when Shark asks for a captcha or verification.

The integration domain remains `sharkiq_pkce`. Existing config entries, entity IDs, and dashboards continue to work after an update.

---

## What is different from the original repo

The original [sytone/sharkiq-pkce-hass](https://github.com/sytone/sharkiq-pkce-hass) repo focused on a basic vacuum entity and the PKCE workaround for the `requires_verification` Auth0 error. This fork builds on that base and adds:

- **Simpler sign-in:** normal email and password sign-in is tried once first. The browser PKCE step is only a fallback when Shark demands verification or rate-limits the account.
- **Two Shark cloud backends:** older robots use Ayla. Newer robots use Skegox. The integration checks both and shows all robots on one account.
- **Full robot entities:** vacuum, battery, sensors, binary sensors, switches, selects, numbers, buttons, events, and floor plan image.
- **Room and map support:** reads Shark map files, rooms, named zones, no-go zones, and floor-plan lines. Supports room cleaning on both old and new robot formats.
- **Readable cleaning reports:** shows start time, end time, report time, duration, cleaned area in m² and sq ft, and readable report history. Raw report fields are kept.
- **More controls:** fan speed, water flow for mop models, volume, low-light mission, clean-until-battery-low, evacuate-and-resume, recharge-and-resume, and action buttons.
- **Better diagnostics:** safe device-data service with optional raw map/report files for troubleshooting.
- **Cleaner setup text:** shorter setup steps and corrected Home Assistant translations.

### Kept from the original repo

- The `sharkiq_pkce` integration domain.
- The PKCE browser login workaround for Shark Auth0 captcha and verification errors.
- Refresh-token storage so Home Assistant restarts skip the browser step.
- The original MIT license and copyright notice.
- Upstream credit to Home Assistant Core and [sharkiqlibs/sharkiq](https://github.com/sharkiqlibs/sharkiq).

---

## Install with HACS

1. Open **HACS**.
2. Open the menu (three dots, top right) and select **Custom repositories**.
3. Add this repository URL:

   ```
   https://github.com/codeboy2012/sharkiq-pkce-hass
   ```

4. Select **Integration** as the category and click **Add**.
5. Find **Shark IQ (PKCE) Fork** in HACS and install it.
6. Restart Home Assistant.
7. Open **Settings → Devices & services → Add Integration**.
8. Search for **Shark IQ (PKCE) Fork** and add it.

> If you already use `sytone/sharkiq-pkce-hass`, remove that custom repository entry from HACS before adding this fork. Both repos use the same integration domain, `sharkiq_pkce`, so only install one of them.

> Do not enable Home Assistant's built-in `sharkiq` integration and this integration for the same Shark account at the same time. If the built-in integration is failing on the captcha, disable or remove it first.

## Manual install

Copy the `custom_components/sharkiq_pkce/` folder into your Home Assistant `<config>/custom_components/` folder. Restart Home Assistant. Then add the integration from **Settings → Devices & services → Add Integration**.

---

## First-time sign-in

1. Enter your SharkClean email, password, and region.
2. Click **Submit**.
3. The integration tries normal sign-in once.
   - **If Shark accepts it:** setup finishes. No browser step is needed.
   - **If your password is wrong:** you stay on the form and see an authentication error. Fix the password and try again.
   - **If Shark asks for a captcha or verification:** the integration opens the browser PKCE step.

### Browser PKCE step

Use this step only when Shark asks for verification.

1. Open the sign-in link shown in Home Assistant in a **private or incognito browser window**.
2. Sign in with your SharkClean account and complete any captcha.
3. After sign-in, the browser tries to open a link that starts with `com.sharkninja.shark://...` and fails to load.
4. Copy that full `com.sharkninja.shark://...` link from the address bar. It contains `?code=...`.
   - If the address bar is empty, open Developer Tools (`F12`), go to the **Network** tab, turn on **Preserve log**, and sign in again. Find the last `authorize/resume` request with status **302**. Copy its **Location** response header. It starts with `com.sharkninja.shark://...`.
5. Paste the link, the `Location` header, or just the `code` value into Home Assistant and click **Submit**.

The integration exchanges the code for an Auth0 refresh token. Later Home Assistant restarts and reloads use the saved token and do not need the browser step again.

> If you recently reset your password, sign in once in the real SharkClean mobile app first. This clears Auth0's forced password-change flag before you use the browser step.

---

## What you get

Entities are added only when the robot reports the needed data.

### Vacuum entity

- State: cleaning, paused, returning, docked, idle, or error.
- Start, pause, stop, return to dock, and locate.
- Fan speed: Eco, Normal, Max.
- Battery level.
- Room cleaning service and room segments.
- Extra attributes: rooms, rooms by floor, charging, recharging-to-resume, low-light mission, recharge-and-resume, error code and message, and online state.

### Controls

| Type | Examples |
| --- | --- |
| Select | Fan speed; Water flow for mop models |
| Number | Volume slider when the robot reports volume |
| Switch | Recharge and resume (Extended clean); Low light mission; Clean until battery low; Evacuate and resume |
| Button | Start cleaning; Pause; Stop; Return to dock; Find robot; Explore; Mop; Vacuum and mop |

Switches and selects follow your command right away and then update from the robot's reported state. Some settings are not writable on every model. If a setting never changes on your robot, the integration hides that switch or sensor.

### Sensors

- Battery.
- Operating mode.
- Error code and error message.
- Wi-Fi signal and Wi-Fi status.
- Firmware version, navigation firmware, model, and serial number.
- Warning and robot status.
- Clean ratio and cleaning run count.
- Total run time and run time this cycle.
- Cleaning parameters.
- Water level for mop models.
- Cleaning event.
- Last clean report.

### Binary sensors

- Charging.
- Docked.
- Clean complete.
- Mission complete.
- Evacuating.
- Low light mission.
- Mop pad attached and water tank status for mop models.
- Online.

### Floor plan image

When the robot provides map data, the integration creates a **Floor plan** image entity. It can include room outlines, no-go zones, and floor-plan edges and doors. Map support depends on what Shark stores for your model.

### Readable cleaning report

The **Last clean report** sensor shows the **start time** of the last run as its state. It includes these attributes:

| Attribute | Meaning |
| --- | --- |
| `started_at` | Clean start time |
| `ended_at` | Estimated end time (start time plus duration) |
| `reported_at` | Time Shark created the report file |
| `duration` | Readable duration, such as `38 min` |
| `duration_minutes` | Duration in minutes |
| `area_covered` | Readable area, such as `14.27 m² (154 sq ft)` |
| `area_covered_m2` | Area in square metres |
| `area_covered_sq_ft` | Area in square feet |
| `filename` | Report file name |
| `size` | Report file size |
| `fields` | Raw report fields |
| `history` | Up to five recent readable reports |

Report field decoding found so far:

- Field 1: start time in epoch seconds.
- Field 2: duration in minutes.
- Field 8: cleaned area in 0.01 m² units.
- Field 5 matches the robot's cumulative run time in seconds, but it stays in `fields`.
- Field 6 is still left as a raw value because its meaning is not confirmed for all models.

If your model uses different units, compare the readable values with the SharkClean app and use `fields` for the raw data.

---

## Services

### `sharkiq_pkce.clean_room`

Clean one or more rooms by name. Room names must match the SharkClean app.

```yaml
action: sharkiq_pkce.clean_room
target:
  entity_id: vacuum.kitchen_robot
data:
  rooms:
    - Kitchen
    - Hall
```

### `sharkiq_pkce.get_device_data`

Return safe diagnostic data for one or all Shark robots. You can also include selected property files as base64 data. This service is useful for bug reports and for checking map or report files.

```yaml
action: sharkiq_pkce.get_device_data
data:
  entity_id: vacuum.kitchen_robot
  include_files: true
  file_names:
    - cleanreportfile1
```

The response includes device properties, rooms, map details, cleaning reports, property file names, and the selected files.

---

## Troubleshooting

- **Sign-in says invalid authentication:** confirm your SharkClean email and password. Do not keep retrying a wrong password. Shark Auth0 can lock an account after repeated failures.
- **Browser step says no code:** paste the full `com.sharkninja.shark://...?code=...` link. A link that only contains `?state=...&error=...` is not enough.
- **"Please return to the SharkClean App to change the password":** change your password in the SharkClean app, sign in there once, then use a fresh private browser window for the PKCE step.
- **`429 too_many_attempts`:** Shark has temporarily locked sign-in attempts. Open the unblock link in your email, then wait before trying again. Use the browser PKCE step after the block is removed.
- **No Shark IQ devices were found:** check that your account has a robot and that you selected the correct region. Reload the integration and check the log for Ayla and Skegox messages.
- **A robot is missing or duplicated:** the integration prefers Skegox when the same robot appears on both backends. Reload the integration after adding a robot in the SharkClean app.
- **A switch or sensor is missing:** many entities are optional. They only appear when the robot reports the matching property. Reload the integration after a firmware update.
- **Cleaning report area looks wrong:** the area unit is based on observed report files. Raw `fields` are always present so you can check the source values.

---

## Development and tests

Run these commands from the repository root:

```bash
python3 -m compileall -q custom_components tests
python3 -m unittest discover -s tests -q
```

The integration has no extra Python package requirements.

---

## Credits and license

- Fork maintained by [codeboy2012](https://github.com/codeboy2012).
- Original integration and PKCE workaround by [sytone](https://github.com/sytone): [sytone/sharkiq-pkce-hass](https://github.com/sytone/sharkiq-pkce-hass).
- Base integration from Home Assistant Core `homeassistant.components.sharkiq`.
- Bundled library based on [sharkiqlibs/sharkiq](https://github.com/sharkiqlibs/sharkiq).
- PKCE pattern inspired by [TheOneOgre/sharkiq](https://github.com/TheOneOgre/sharkiq).

The original MIT copyright and license are kept. See [LICENSE](LICENSE).

This project is not affiliated with or endorsed by SharkNinja.
