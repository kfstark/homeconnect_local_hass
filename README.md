# Home Connect Local

The **Home Connect Local** allows users to integrate their home appliances supporting the  [Home Connect](https://www.home-connect.com/global) standard for Bosch and Siemens using direct communication over the local network.

## Install the Integration

1. Go to the HACS -> Custom Repositories and add this repository as a Custom Repository [See HACS Documentation for help](https://hacs.xyz/docs/faq/custom_repositories/)

2. Click the button bellow and click 'Download' to install the Integration:

    [![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?repository=homeconnect_local_hass&owner=chris-mc1)

3. Restart Home Assistant.

## Prerequisites

To use this integration, you must first create a Home Connect account and connect your appliances.

## Setup

1. Use the [Home Connect Profile Downloader](https://github.com/bruestel/homeconnect-profile-downloader) to download your Appliance profiles, select "openHAB" as target. The downloaded ZIP-file contains each Appliance encryption Key and feature descriptions
2. Click the button below or use "Add Integration" in Home Assistant and select "Home Connect Local".

    [![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=homeconnect_ws)

3. Upload the downloaded Profile file.
4. Select the Appliance you want to setup.
5. When the initial connection to the Appliance fails, your asked to manually enter your Appliance IP-Address.
6. Repeat from Step 2 if you want to setup more than one Appliances.

### Configuration parameters

- Profile file: The Profile File you've downloaded with the [Home Connect Profile Downloader](https://github.com/bruestel/homeconnect-profile-downloader)
- Select Appliance: Select the Appliance you want to setup
- Host / IP-Address: Manually enter your Appliance Hostname or IP-Address

## Ovens with multiple cavities

On ovens with more than one cavity (for example double wall ovens), each cavity gets its own device, such as "Oven Top" and "Oven Bottom", linked to the oven device. Each cavity device has its own Selected Program select, Start and Abort buttons, temperatures, timers, light, events and sensors. Appliance-wide settings and connectivity stay on the oven device.

- **Remote start:** a cavity can only be controlled from Home Assistant while its dial on the oven is in the remote start position. The cavity's "Remote Start Ready" sensor shows when it is. The cavity's controls are unavailable until then.
- **Standby:** the oven is in standby unless a cavity's dial is in the remote start position. With the oven's Remote Control setting on Manual Remote Start, it goes back into standby about 15 minutes after the dial was turned there. With Permanent Remote Start it stays ready as long as the dial stays in that position. In standby the display stays on (dimmed), but the oven ignores remote commands, and Home Assistant can't wake it. The cavity controls are unavailable and Remote Start Ready is off. Turn the cavity's dial to the remote start position again to use it.
- **Running programs:** while a program runs, Setpoint Temperature and Duration can still be changed. Fast Preheat and Start in can't, so they are unavailable. During a delayed start or a pause no setting can be changed. Start is unavailable and a new Selected Program is refused until the program ends or is stopped with Abort.
- **Upgrading an existing setup:** the oven device's own program controls (Selected Program, Start, Duration, Setpoint Temperature and so on) act on whichever cavity the oven currently has selected, so they are created disabled. If the oven was set up before cavity support was added, those entities stay enabled. Disable them on the oven device and use the cavity devices instead.

## Remove integration

This integration follows standard integration removal, no extra steps are required.

## Reporting Issues and Bugs

### Bug report requirements

- A full debug log of at least reloading the config entry and any actions leading to an error
- The [Diagnostics](https://www.home-assistant.io/docs/configuration/troubleshooting/#download-diagnostics) of the Config Entry
- For reports relating to adding a new Appliance: the `*_DeviceDescription.xml` and `*_FeatureMapping.xml` files from the Profile File

### Enabling debug logging

Use one of these two methods enable debug logging:

- Through the UI:
    1. [Enable Debug logging](<https://www.home-assistant.io/docs/configuration/troubleshooting>) on the detail page of the integration
    2. Reload the config entry
    3. Perform the actions that lead to an error
    4. [Disable Debug logging](https://www.home-assistant.io/docs/configuration/troubleshooting/#disable-debug-logging-and-download-logs) on the detail page of the integration

- OR -

- Through configuration.yaml:
    1. Add the following to your [configuration.yaml](https://www.home-assistant.io/docs/configuration/) file:

        ```yaml
        logger:
        logs:
            custom_components.homeconnect_ws: debug # Home Connect Local Integration
            homeconnect_ws: debug
            homeconnect_websocket: debug # Homeconnect websocket Python package
        ```

    2. Restart Home Assistant
    3. Perform the actions that lead to an error
    4. Click the button below or navigate to "Settings" -> "Logs".

        [![Open your Home Assistant instance and show your Home Assistant logs.](https://my.home-assistant.io/badges/logs.svg)](https://my.home-assistant.io/redirect/logs/?)

    5. Download the log file using download button on the left
