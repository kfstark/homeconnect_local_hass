"""Tests for multi-cavity ovens (one child device per cavity)."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from custom_components.homeconnect_ws import coordinator
from custom_components.homeconnect_ws.cavity import (
    CavityData,
    async_abort_cavity_program,
    async_select_cavity_program,
    async_set_cavity_option,
    async_start_cavity_program,
    get_cavity_ids,
    get_cavity_name,
    get_cavity_program,
    get_program_defaults,
    is_cavity_in_standby,
    is_cavity_ready,
    is_multi_cavity,
    is_option_changeable,
    track_cavity_state,
)
from custom_components.homeconnect_ws.const import CONF_AES_IV, CONF_PSK, DOMAIN
from custom_components.homeconnect_ws.entity_descriptions import get_available_entities
from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN
from homeassistant.components.button import SERVICE_PRESS
from homeassistant.components.number import ATTR_VALUE, SERVICE_SET_VALUE
from homeassistant.components.number import DOMAIN as NUMBER_DOMAIN
from homeassistant.components.select import ATTR_OPTION, SERVICE_SELECT_OPTION
from homeassistant.components.select import DOMAIN as SELECT_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_DESCRIPTION,
    CONF_DEVICE_ID,
    CONF_HOST,
    CONF_NAME,
    STATE_UNAVAILABLE,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from homeconnect_websocket.entities import (
    Access,
    DeviceDescription,
    EntityDescription,
    Execution,
    OptionDescription,
)
from homeconnect_websocket.testutils import MockAppliance
from pytest_homeassistant_custom_component.common import MockConfigEntry

from . import setup_config_entry

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant
    from homeconnect_websocket.message import Message

CAVITIES = {"140": "Bottom", "230": "Top"}
CAVITY_ENUM = {"140": "Bottom", "230": "Top"}
DOOR_ENUM = {"0": "Open", "1": "Closed", "2": "Locked"}
OPERATION_STATE_ENUM = {"0": "Inactive", "1": "Ready", "2": "DelayedStart", "3": "Run"}

UID_SELECTOR = 0x1411
UID_SETPOINT = 0x140A
UID_DURATION = 0x0224
UID_FAST_PREHEAT = 0x1403
UID_MEATPROBE = 0x140E
UID_START_IN = 0x022E
UID_ABORT = 0x0200
UID_BAKE = 0x2001
UID_ROAST = 0x2002
UID_PARENT = "OvenDeviceID"


def _cavity_uid(cavity: str, offset: int) -> int:
    return int(cavity) * 0x100 + offset


def _cavity_status(cavity: str) -> list[EntityDescription]:
    prefix = f"Cooking.Oven.Status.Cavity.{cavity}"
    return [
        EntityDescription(
            uid=_cavity_uid(cavity, 1),
            name=f"{prefix}.CavitySelector",
            enumeration=CAVITY_ENUM,
            access=Access.READ_STATIC,
            available=True,
            initValue=cavity,
            protocolType="Integer",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 2),
            name=f"{prefix}.SelectedProgram",
            access=Access.READ,
            available=True,
            protocolType="Integer",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 3),
            name=f"{prefix}.ActiveProgram",
            access=Access.READ,
            available=True,
            protocolType="Integer",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 4),
            name=f"{prefix}.Startable",
            access=Access.READ,
            available=True,
            protocolType="Boolean",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 5),
            name=f"{prefix}.SetpointTemperatureFahrenheit",
            access=Access.READ,
            available=True,
            protocolType="Float",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 6),
            name=f"{prefix}.Duration",
            access=Access.READ,
            available=True,
            protocolType="Integer",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 7),
            name=f"{prefix}.FastPreHeat",
            access=Access.READ,
            available=True,
            protocolType="Boolean",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 8),
            name=f"{prefix}.CurrentTemperatureFahrenheit",
            access=Access.READ,
            available=True,
            protocolType="Float",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 9),
            name=f"{prefix}.DoorState",
            enumeration=DOOR_ENUM,
            access=Access.READ,
            available=True,
            protocolType="Integer",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 10),
            name=f"{prefix}.OperationState",
            enumeration=OPERATION_STATE_ENUM,
            access=Access.READ,
            available=True,
            protocolType="Integer",
        ),
        EntityDescription(
            uid=_cavity_uid(cavity, 11),
            name=f"{prefix}.Selectable",
            access=Access.READ,
            available=True,
            initValue="true",
            protocolType="Boolean",
        ),
    ]


def _description(cavities: dict[str, str]) -> DeviceDescription:

    def program_options(setpoint: str, duration: str) -> list[OptionDescription]:
        options = [
            OptionDescription(access=Access.READ_WRITE, available=True, refUID=uid)
            for uid in (UID_SELECTOR, UID_FAST_PREHEAT)
        ]
        options.append(
            OptionDescription(
                access=Access.READ_WRITE, available=True, refUID=UID_SETPOINT, default=setpoint
            )
        )
        options.append(
            OptionDescription(
                access=Access.READ_WRITE, available=True, refUID=UID_DURATION, default=duration
            )
        )
        options.append(
            OptionDescription(
                access=Access.READ_WRITE, available=True, refUID=UID_MEATPROBE, default="145"
            )
        )
        options.append(
            OptionDescription(
                access=Access.READ_WRITE, available=True, refUID=UID_START_IN, default="0"
            )
        )
        return options

    return DeviceDescription(
        status=[status for cavity in cavities for status in _cavity_status(cavity)],
        setting=[
            setting
            for cavity in cavities
            for setting in (
                EntityDescription(
                    uid=_cavity_uid(cavity, 20),
                    name=f"Cooking.Oven.Setting.Cavity.{cavity}.AlarmClock",
                    access=Access.READ_WRITE,
                    available=True,
                    protocolType="Integer",
                ),
                EntityDescription(
                    uid=_cavity_uid(cavity, 21),
                    name=f"Cooking.Oven.Setting.Light.Cavity.{cavity}.Power",
                    access=Access.READ_WRITE,
                    available=True,
                    protocolType="Boolean",
                ),
            )
        ],
        event=[
            EntityDescription(
                uid=_cavity_uid(cavity, 30),
                name=f"Cooking.Oven.Event.Cavity.{cavity}.ProgramFinished",
                enumeration={"0": "Off", "1": "Present", "2": "Confirmed"},
            )
            for cavity in cavities
        ],
        command=[
            EntityDescription(
                uid=UID_ABORT,
                name="BSH.Common.Command.AbortProgram",
                access=Access.WRITE_ONLY,
                available=True,
            )
        ],
        option=[
            EntityDescription(
                uid=UID_SELECTOR,
                name="Cooking.Oven.Option.CavitySelector",
                enumeration=CAVITY_ENUM,
                access=Access.READ_WRITE,
                available=True,
                protocolType="Integer",
            ),
            EntityDescription(
                uid=UID_SETPOINT,
                name="Cooking.Oven.Option.SetpointTemperatureFahrenheit",
                access=Access.READ_WRITE,
                available=True,
                min=85,
                max=550,
                protocolType="Float",
            ),
            EntityDescription(
                uid=UID_DURATION,
                name="BSH.Common.Option.Duration",
                access=Access.READ_WRITE,
                available=True,
                min=1,
                max=266400,
                protocolType="Integer",
            ),
            EntityDescription(
                uid=UID_START_IN,
                name="BSH.Common.Option.StartInRelative",
                access=Access.READ_WRITE,
                available=True,
                min=0,
                max=86340,
                protocolType="Integer",
            ),
            EntityDescription(
                uid=UID_MEATPROBE,
                name="Cooking.Oven.Option.MeatProbeTemperatureFahrenheit",
                access=Access.READ_WRITE,
                available=False,  # no probe plugged in
                min=85,
                max=210,
                protocolType="Float",
            ),
            EntityDescription(
                uid=UID_FAST_PREHEAT,
                name="Cooking.Oven.Option.FastPreHeat",
                access=Access.READ_WRITE,
                available=True,
                protocolType="Boolean",
            ),
        ],
        program=[
            EntityDescription(
                uid=UID_BAKE,
                name="Cooking.Oven.Program.HeatingMode.ConvectionBake",
                available=True,
                execution=Execution.SELECT_AND_START,
                options=program_options("325", "60"),
            ),
            EntityDescription(
                uid=UID_ROAST,
                name="Cooking.Oven.Program.HeatingMode.ConvectionRoast",
                available=True,
                execution=Execution.SELECT_AND_START,
                options=program_options("400", "90"),
            ),
        ],
        selectedProgram=EntityDescription(
            uid=0x0101, name="BSH.Common.Root.SelectedProgram", access=Access.READ_WRITE
        ),
        activeProgram=EntityDescription(
            uid=0x0100, name="BSH.Common.Root.ActiveProgram", access=Access.READ
        ),
        info={
            "brand": "Fake_Brand",
            "type": "Oven",
            "deviceID": UID_PARENT,
            "vib": "Fake_vib",
            "model": "Fake_vib",
            "mac": "00-00-00-00-00-02",
            "haVersion": "1.1",
            "hwVersion": "2.2",
            "swVersion": "3.3",
            "serialNumber": "Fake_serialNumber",
        },
    )


OVEN_DESCRIPTION = _description(CAVITIES)


@pytest.fixture
def oven(monkeypatch: pytest.MonkeyPatch) -> MockAppliance:
    """Double oven appliance, wired into the coordinator."""
    appliance = MockAppliance(deepcopy(OVEN_DESCRIPTION), "host", "app", "app_id", "psk", None)
    appliance.session.connected = True
    monkeypatch.setattr(coordinator, "HomeAppliance", Mock(return_value=appliance))
    monkeypatch.setattr(coordinator.HomeConnectCoordinator, "connected", True)
    return appliance


def _config_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_DESCRIPTION: OVEN_DESCRIPTION,
            CONF_HOST: "1.2.3.4",
            CONF_PSK: "PSK_KEY",
            CONF_AES_IV: "AES_IV",
            CONF_DEVICE_ID: UID_PARENT,
            CONF_NAME: "Fake_Brand Oven",
        },
        unique_id=UID_PARENT,
        version=1,
    )


def _sent(oven: MockAppliance) -> list[Message]:
    return [call.args[0] for call in oven.session.send_sync.await_args_list]


# --- Discovery and placement -------------------------------------------------


def test_cavity_discovery(oven: MockAppliance) -> None:
    """Cavities are found and named from the CavitySelector enum."""
    assert get_cavity_ids(oven) == ["140", "230"]
    assert get_cavity_name(oven, "230") == "Top"
    assert get_cavity_name(oven, "140") == "Bottom"
    assert get_cavity_name(oven, "999") == "Cavity 999"


def test_placement(oven: MockAppliance) -> None:
    """Per-cavity entities go to the cavity's child device; shared ones are disabled."""
    descriptions = {
        d.key: d for platform in get_available_entities(oven).values() for d in platform
    }

    for cavity, name in CAVITIES.items():
        expected = {
            # legacy keys, unique ids must not change
            f"number_oven_setting_{cavity}_alarm_clock",
            f"binary_sensor_oven_program_finished_cavity_{cavity}",
            f"sensor_oven_current_temperature_fahrenheit_{cavity}",
            f"sensor_operation_state_cavity_{cavity}",
            f"binary_sensor_door_state_cavity_{cavity}",
            f"sensor_door_state_cavity_{cavity}",
            f"light_oven_cavity_{cavity}",
            f"select_program_cavity_{cavity}",
            f"sensor_active_program_cavity_{cavity}",
            f"button_start_program_cavity_{cavity}",
            f"number_oven_setpoint_temperature_fahrenheit_cavity_{cavity}",
            f"number_duration_cavity_{cavity}",
            f"switch_oven_fast_pre_heat_cavity_{cavity}",
            f"binary_sensor_oven_remote_start_ready_cavity_{cavity}",
            f"button_abort_program_cavity_{cavity}",
        }
        for key in expected:
            assert key in descriptions, key
            assert descriptions[key].sub_device.id == f"cavity_{cavity}", key
            assert descriptions[key].sub_device.name == name, key
            assert descriptions[key].entity_registry_enabled_default, key

    # Names come from the child device, so no group suffix
    assert descriptions["number_oven_setting_230_alarm_clock"].translation_placeholders == {
        "group_name": ""
    }
    # Cavity-bound controls read the cavity status and write the shared option
    setpoint = descriptions["number_oven_setpoint_temperature_fahrenheit_cavity_230"]
    assert setpoint.entity == "Cooking.Oven.Status.Cavity.230.SetpointTemperatureFahrenheit"
    option = "Cooking.Oven.Option.SetpointTemperatureFahrenheit"
    assert setpoint.set_value_fn.args == ("230", option)
    assert setpoint.available_fn.args == ("230", option)
    assert option in setpoint.entities

    # Appliance-level entities stay on the parent; shared program slot is disabled there
    for key in (
        "select_program",
        "button_start_program",
        "button_abort_program",
        "number_duration",
    ):
        assert descriptions[key].sub_device is None, key
        assert not descriptions[key].entity_registry_enabled_default, key


def test_single_cavity_unchanged(monkeypatch: pytest.MonkeyPatch) -> None:
    """A single-cavity oven keeps the flat layout and gets no cavity controls."""
    appliance = MockAppliance(_description({"140": "Bottom"}), "host", "app", "id", "psk", None)
    descriptions = {
        d.key: d for platform in get_available_entities(appliance).values() for d in platform
    }

    assert all(d.sub_device is None for d in descriptions.values())
    assert descriptions["number_oven_setting_140_alarm_clock"].translation_placeholders == {
        "group_name": ""
    }
    assert "sensor_oven_current_temperature_fahrenheit_140" in descriptions
    assert not any("_cavity_" in key for key in descriptions)
    assert descriptions["select_program"].entity_registry_enabled_default


def test_cavities_without_selector_unchanged() -> None:
    """
    Cavities that can't be addressed keep the appliance-level layout.

    Without the CavitySelector option a program can't be sent to one cavity, so
    there are no child devices and the shared program controls stay enabled.
    """
    description = deepcopy(OVEN_DESCRIPTION)
    description["option"] = [
        option for option in description["option"] if option["uid"] != UID_SELECTOR
    ]
    for program in description["program"]:
        program["options"] = [
            option for option in program["options"] if option["refUID"] != UID_SELECTOR
        ]
    appliance = MockAppliance(description, "host", "app", "id", "psk", None)

    assert get_cavity_ids(appliance) == ["140", "230"]
    assert not is_multi_cavity(appliance)
    descriptions = {
        d.key: d for platform in get_available_entities(appliance).values() for d in platform
    }
    assert all(d.sub_device is None for d in descriptions.values())
    assert descriptions["number_oven_setting_230_alarm_clock"].translation_placeholders == {
        "group_name": " 230"
    }
    assert not any("_cavity_" in key for key in descriptions)
    assert descriptions["select_program"].entity_registry_enabled_default


# --- Cavity program and option handling --------------------------------------


async def _select_in_status(oven: MockAppliance, cavity: str, program: int) -> None:
    prefix = f"Cooking.Oven.Status.Cavity.{cavity}"
    await oven.entities[f"{prefix}.SelectedProgram"].update({"value": program})
    await oven.entities[f"{prefix}.SetpointTemperatureFahrenheit"].update({"value": 350})
    await oven.entities[f"{prefix}.Duration"].update({"value": 3600})
    await oven.entities[f"{prefix}.FastPreHeat"].update({"value": True})


async def _run_in_status(oven: MockAppliance, cavity: str, program: int, state: int = 3) -> None:
    """Report a program as active in the cavity (OperationState 3 = Run, 2 = DelayedStart)."""
    prefix = f"Cooking.Oven.Status.Cavity.{cavity}"
    await oven.entities[f"{prefix}.ActiveProgram"].update({"value": program})
    await oven.entities[f"{prefix}.OperationState"].update({"value": state})


def test_program_defaults(oven: MockAppliance) -> None:
    """Per-program defaults are read from the description and typed like the option."""
    defaults = get_program_defaults(oven, OVEN_DESCRIPTION)
    common = {UID_MEATPROBE: 145.0, UID_START_IN: 0}
    assert defaults[UID_BAKE] == {UID_SETPOINT: 325.0, UID_DURATION: 60, **common}
    assert defaults[UID_ROAST] == {UID_SETPOINT: 400.0, UID_DURATION: 90, **common}


async def _stale_shared_slot(oven: MockAppliance) -> None:
    """Shared options left over from the other cavity, invalid for most programs."""
    await oven.entities["Cooking.Oven.Option.SetpointTemperatureFahrenheit"].update({"value": 525})
    await oven.entities["BSH.Common.Option.Duration"].update({"value": 0})
    await oven.entities["Cooking.Oven.Option.CavitySelector"].update({"value": 140})


async def test_select_new_program_uses_defaults(oven: MockAppliance) -> None:
    """
    Selecting a different program sends that program's defaults.

    Found live: the leftover shared values (325 F, duration 0) were rejected with
    532 InvalidUIDValue when selecting Keep Warm (150-225 F).
    """
    await _select_in_status(oven, "230", UID_BAKE)
    await _stale_shared_slot(oven)

    await async_select_cavity_program(
        oven,
        "230",
        oven.programs["Cooking.Oven.Program.HeatingMode.ConvectionRoast"],
        CavityData(get_program_defaults(oven, OVEN_DESCRIPTION)),
    )

    message = _sent(oven)[-1]
    assert message.resource == "/ro/selectedProgram"
    assert message.data["program"] == UID_ROAST
    options = {option["uid"]: option["value"] for option in message.data["options"]}
    assert options[UID_SELECTOR] == 230
    assert options[UID_SETPOINT] == 400.0
    assert options[UID_DURATION] == 90


async def test_full_option_set_without_unavailable_options(oven: MockAppliance) -> None:
    """
    The complete option set is sent, minus unavailable options.

    Found live: the oven rejects a partial set (532 InvalidUIDValue) and any
    unavailable option, e.g. the meat probe with no probe plugged in (519 NoAccess).
    """
    cavity_data = CavityData(get_program_defaults(oven, OVEN_DESCRIPTION))
    # Options without a program default use the value the oven reported for them
    await oven.entities["Cooking.Oven.Option.FastPreHeat"].update({"value": False})

    await async_select_cavity_program(
        oven, "230", oven.programs["Cooking.Oven.Program.HeatingMode.ConvectionBake"], cavity_data
    )

    options = {option["uid"]: option["value"] for option in _sent(oven)[-1].data["options"]}
    assert set(options) == {
        UID_SELECTOR,
        UID_SETPOINT,
        UID_DURATION,
        UID_FAST_PREHEAT,
        UID_START_IN,
    }
    assert options[UID_FAST_PREHEAT] is False

    # Once a probe is plugged in the option becomes available and is sent
    await oven.entities["Cooking.Oven.Option.MeatProbeTemperatureFahrenheit"].update(
        {"available": True}
    )
    await oven.entities["Cooking.Oven.Status.Cavity.230.SelectedProgram"].update(
        {"value": UID_BAKE}
    )
    await async_start_cavity_program(oven, "230", cavity_data)
    options = {option["uid"]: option["value"] for option in _sent(oven)[-1].data["options"]}
    assert options[UID_MEATPROBE] == 145.0


async def test_edits_before_start_accumulate(oven: MockAppliance) -> None:
    """
    Edits made before start are kept and used by Start.

    Found live on Bottom: with the shared selector on the other cavity, the
    duration edit was lost on the setpoint edit and Start sent the program
    defaults (400 F, 60 s) instead of the edited 150 F / 300 s.
    """
    cavity_data = CavityData(get_program_defaults(oven, OVEN_DESCRIPTION))
    prefix = "Cooking.Oven.Status.Cavity.230"
    await oven.entities[f"{prefix}.SelectedProgram"].update({"value": UID_BAKE})
    for name in ("SetpointTemperatureFahrenheit", "Duration", "FastPreHeat"):
        await oven.entities[f"{prefix}.{name}"].update({"available": False})
    # The shared slot shows the other cavity
    await oven.entities["Cooking.Oven.Option.CavitySelector"].update({"value": 140})
    await oven.entities["BSH.Common.Option.Duration"].update({"value": 0})

    await async_set_cavity_option(oven, "230", "BSH.Common.Option.Duration", 300, cavity_data)
    await async_set_cavity_option(
        oven, "230", "Cooking.Oven.Option.SetpointTemperatureFahrenheit", 150, cavity_data
    )
    options = {option["uid"]: option["value"] for option in _sent(oven)[-1].data["options"]}
    assert options[UID_SETPOINT] == 150
    assert options[UID_DURATION] == 300

    await async_start_cavity_program(oven, "230", cavity_data)
    message = _sent(oven)[-1]
    assert message.resource == "/ro/activeProgram"
    options = {option["uid"]: option["value"] for option in message.data["options"]}
    assert options[UID_SETPOINT] == 150
    assert options[UID_DURATION] == 300
    assert options[UID_SELECTOR] == 230


async def test_edits_after_previous_run(oven: MockAppliance) -> None:
    """After a run the cavity still reports its old values; new edits win over them."""
    cavity_data = CavityData(get_program_defaults(oven, OVEN_DESCRIPTION))
    await _select_in_status(oven, "230", UID_BAKE)  # reports 350 F / 3600 s from a past run

    await async_set_cavity_option(
        oven, "230", "Cooking.Oven.Option.SetpointTemperatureFahrenheit", 200, cavity_data
    )
    await async_set_cavity_option(oven, "230", "BSH.Common.Option.Duration", 600, cavity_data)

    options = {option["uid"]: option["value"] for option in _sent(oven)[-1].data["options"]}
    assert options[UID_SETPOINT] == 200
    assert options[UID_DURATION] == 600


async def test_fast_preheat_locked_while_running(oven: MockAppliance) -> None:
    """Fast preheat cannot be changed or re-sent while the cavity runs."""
    await _select_in_status(oven, "230", UID_BAKE)
    await _run_in_status(oven, "230", UID_BAKE)
    assert not is_option_changeable(oven, "230", "Cooking.Oven.Option.FastPreHeat")
    assert is_option_changeable(oven, "230", "Cooking.Oven.Option.SetpointTemperatureFahrenheit")

    with pytest.raises(ServiceValidationError):
        await async_set_cavity_option(
            oven, "230", "Cooking.Oven.Option.FastPreHeat", value=False, cavity_data=CavityData()
        )
    oven.session.send_sync.assert_not_awaited()

    await async_set_cavity_option(
        oven, "230", "Cooking.Oven.Option.SetpointTemperatureFahrenheit", 375, CavityData()
    )
    options = {option["uid"]: option["value"] for option in _sent(oven)[-1].data["options"]}
    assert UID_FAST_PREHEAT not in options
    assert options[UID_SETPOINT] == 375


async def test_reselect_same_program_uses_cavity_values(oven: MockAppliance) -> None:
    """Re-selecting the cavity's program keeps the cavity's own values."""
    await _select_in_status(oven, "230", UID_BAKE)
    await _stale_shared_slot(oven)

    await async_select_cavity_program(
        oven,
        "230",
        oven.programs["Cooking.Oven.Program.HeatingMode.ConvectionBake"],
        CavityData(get_program_defaults(oven, OVEN_DESCRIPTION)),
    )

    options = {option["uid"]: option["value"] for option in _sent(oven)[-1].data["options"]}
    assert options[UID_SELECTOR] == 230
    assert options[UID_SETPOINT] == 350
    assert options[UID_DURATION] == 3600
    assert options[UID_FAST_PREHEAT] is True


async def test_select_requires_remote_start(oven: MockAppliance) -> None:
    """A cavity whose dial is not in the remote position cannot be selected."""
    await oven.entities["Cooking.Oven.Status.Cavity.230.Selectable"].update({"value": False})

    with pytest.raises(ServiceValidationError) as exc_info:
        await async_select_cavity_program(
            oven,
            "230",
            oven.programs["Cooking.Oven.Program.HeatingMode.ConvectionBake"],
            CavityData(),
        )

    assert exc_info.value.translation_key == "cavity_remote_start_disabled"
    assert exc_info.value.translation_placeholders == {"cavity": "Top"}
    oven.session.send_sync.assert_not_awaited()


async def test_start_program(oven: MockAppliance) -> None:
    """Starting uses the program selected in the cavity."""
    with pytest.raises(ServiceValidationError):
        await async_start_cavity_program(oven, "230", CavityData())

    await _select_in_status(oven, "230", UID_BAKE)
    assert get_cavity_program(oven, "230", "SelectedProgram").uid == UID_BAKE
    assert get_cavity_program(oven, "140", "SelectedProgram") is None

    await async_start_cavity_program(oven, "230", CavityData())

    message = _sent(oven)[-1]
    assert message.resource == "/ro/activeProgram"
    assert message.data["program"] == UID_BAKE
    options = {option["uid"]: option["value"] for option in message.data["options"]}
    assert options[UID_SELECTOR] == 230
    assert options[UID_SETPOINT] == 350


async def test_set_option_selected(oven: MockAppliance) -> None:
    """With only a selected program, an option is set by re-selecting with the new value."""
    await _select_in_status(oven, "230", UID_BAKE)

    await async_set_cavity_option(
        oven, "230", "Cooking.Oven.Option.SetpointTemperatureFahrenheit", 400, CavityData()
    )

    message = _sent(oven)[-1]
    assert message.resource == "/ro/selectedProgram"
    options = {option["uid"]: option["value"] for option in message.data["options"]}
    assert options[UID_SELECTOR] == 230
    assert options[UID_SETPOINT] == 400
    assert options[UID_DURATION] == 3600


async def test_set_option_running(oven: MockAppliance) -> None:
    """
    While running, the active program is re-posted with the new value.

    Found live: writing the option directly fails with 532 InvalidUIDValue.
    """
    await _select_in_status(oven, "230", UID_BAKE)
    await _run_in_status(oven, "230", UID_BAKE)
    await oven.entities["Cooking.Oven.Option.CavitySelector"].update({"value": 140})

    await async_set_cavity_option(
        oven, "230", "Cooking.Oven.Option.SetpointTemperatureFahrenheit", 400, CavityData()
    )

    message = _sent(oven)[-1]
    assert message.resource == "/ro/activeProgram"
    assert message.data["program"] == UID_BAKE
    options = {option["uid"]: option["value"] for option in message.data["options"]}
    assert options[UID_SELECTOR] == 230
    assert options[UID_SETPOINT] == 400
    assert options[UID_DURATION] == 3600  # the cavity's running values are kept
    # Found live: start-delay options are rejected for a running program
    assert UID_START_IN not in options
    assert len(_sent(oven)) == 1


async def test_abort_cavity(oven: MockAppliance) -> None:
    """
    Stopping a cavity points the selector at it, then aborts.

    Found live: AbortProgram acts on the cavity the selector points at and fails
    with 400 BadRequest when it points at another cavity.
    """
    await oven.entities["Cooking.Oven.Option.CavitySelector"].update({"value": 140})

    await async_abort_cavity_program(oven, "230", CavityData())

    assert [(m.data["uid"], m.data["value"]) for m in _sent(oven)] == [
        (UID_SELECTOR, 230),
        (UID_ABORT, True),
    ]


# --- Home Assistant integration ----------------------------------------------


async def test_start_and_select_refused_while_active(oven: MockAppliance) -> None:
    """
    A cavity with an active program can't be started or have a program selected.

    Found live: Selectable and Startable stay true while the cavity runs, so the
    Start button would otherwise re-post the running program.
    """
    await _select_in_status(oven, "230", UID_BAKE)
    await _run_in_status(oven, "230", UID_BAKE)

    with pytest.raises(ServiceValidationError) as exc_info:
        await async_start_cavity_program(oven, "230", CavityData())
    assert exc_info.value.translation_key == "cavity_running"
    assert exc_info.value.translation_placeholders == {"cavity": "Top"}
    with pytest.raises(ServiceValidationError):
        await async_select_cavity_program(
            oven,
            "230",
            oven.programs["Cooking.Oven.Program.HeatingMode.ConvectionRoast"],
            CavityData(),
        )
    oven.session.send_sync.assert_not_awaited()


async def test_options_locked_unless_running(oven: MockAppliance) -> None:
    """
    An active program that isn't running (e.g. a delayed start) can't be changed.

    The change re-posts the active program, which could start it immediately.
    """
    await _select_in_status(oven, "230", UID_BAKE)
    await _run_in_status(oven, "230", UID_BAKE, state=2)
    setpoint = "Cooking.Oven.Option.SetpointTemperatureFahrenheit"
    assert not is_option_changeable(oven, "230", setpoint)

    with pytest.raises(ServiceValidationError) as exc_info:
        await async_set_cavity_option(oven, "230", setpoint, 375, CavityData())
    assert exc_info.value.translation_key == "cavity_option_locked_running"
    oven.session.send_sync.assert_not_awaited()

    await _run_in_status(oven, "230", UID_BAKE)
    assert is_option_changeable(oven, "230", setpoint)


async def test_cavity_writes_are_serialized(oven: MockAppliance) -> None:
    """A write for one cavity can't land between the selector write and abort of a Stop."""
    send = oven.session.send_sync.side_effect
    response = oven.session.send_sync.return_value

    async def slow_send(message: Message) -> object:
        await asyncio.sleep(0)  # let other tasks run, like a real network round trip
        return await send(message) if send else response

    oven.session.send_sync.side_effect = slow_send
    await _select_in_status(oven, "140", UID_BAKE)
    await _run_in_status(oven, "230", UID_BAKE)
    cavity_data = CavityData()

    await asyncio.gather(
        async_abort_cavity_program(oven, "230", cavity_data),
        async_set_cavity_option(oven, "140", "BSH.Common.Option.Duration", 300, cavity_data),
    )

    sent = _sent(oven)
    abort = next(i for i, m in enumerate(sent) if m.data and m.data.get("uid") == UID_ABORT)
    assert sent[abort - 1].data == {"uid": UID_SELECTOR, "value": 230}


async def test_pending_cleared_when_run_starts(oven: MockAppliance) -> None:
    """Edits waiting for Start are dropped once a run starts, also from the oven panel."""
    cavity_data = CavityData()
    unsubscribe = track_cavity_state(oven, cavity_data)
    await _select_in_status(oven, "230", UID_BAKE)

    await async_set_cavity_option(
        oven, "230", "Cooking.Oven.Option.SetpointTemperatureFahrenheit", 200, cavity_data
    )
    assert "230" in cavity_data.pending

    await _run_in_status(oven, "230", UID_BAKE)  # started on the panel
    await asyncio.sleep(0)  # the library runs entity callbacks as tasks
    assert "230" not in cavity_data.pending

    unsubscribe()
    cavity_data.pending["230"] = (UID_BAKE, {})
    await _run_in_status(oven, "230", 0)
    await _run_in_status(oven, "230", UID_BAKE)
    await asyncio.sleep(0)
    assert "230" in cavity_data.pending


async def test_standby_cavity_refuses_commands(oven: MockAppliance) -> None:
    """
    A cavity in standby is not ready, has no selection and refuses commands.

    Found live: in standby the oven keeps reporting Selectable/Startable and an open
    connection keeps the old selection, but selections are accepted and ignored.
    """
    await _select_in_status(oven, "230", UID_BAKE)
    await oven.entities["Cooking.Oven.Status.Cavity.230.Startable"].update({"value": True})
    await oven.entities["Cooking.Oven.Status.Cavity.230.OperationState"].update({"value": 0})

    assert is_cavity_in_standby(oven, "230")
    assert not is_cavity_in_standby(oven, "140")
    assert not is_cavity_ready(oven, "230", "Selectable")
    assert get_cavity_program(oven, "230", "SelectedProgram") is None

    bake = oven.programs["Cooking.Oven.Program.HeatingMode.ConvectionBake"]
    for call in (
        async_select_cavity_program(oven, "230", bake, CavityData()),
        async_start_cavity_program(oven, "230", CavityData()),
        async_set_cavity_option(oven, "230", "BSH.Common.Option.Duration", 300, CavityData()),
    ):
        with pytest.raises(ServiceValidationError) as exc_info:
            await call
        assert exc_info.value.translation_key == "cavity_standby"
        assert exc_info.value.translation_placeholders == {"cavity": "Top"}
    oven.session.send_sync.assert_not_awaited()

    # Out of standby: the oven reports the cavity's selection
    await oven.entities["Cooking.Oven.Status.Cavity.230.OperationState"].update({"value": 1})
    assert is_cavity_ready(oven, "230", "Selectable")
    assert get_cavity_program(oven, "230", "SelectedProgram").uid == UID_BAKE


async def test_pending_cleared_in_standby(oven: MockAppliance) -> None:
    """Standby clears the oven's selection, so edits waiting for Start are dropped too."""
    cavity_data = CavityData()
    unsubscribe = track_cavity_state(oven, cavity_data)
    await _select_in_status(oven, "230", UID_BAKE)
    await async_set_cavity_option(oven, "230", "BSH.Common.Option.Duration", 300, cavity_data)
    assert "230" in cavity_data.pending

    await oven.entities["Cooking.Oven.Status.Cavity.230.OperationState"].update({"value": 1})
    await asyncio.sleep(0)
    assert "230" in cavity_data.pending  # Ready keeps them

    await oven.entities["Cooking.Oven.Status.Cavity.230.OperationState"].update({"value": 0})
    await asyncio.sleep(0)
    assert "230" not in cavity_data.pending
    unsubscribe()


async def test_devices(hass: HomeAssistant, oven: MockAppliance) -> None:
    """The oven is a parent device with one child device per cavity."""
    entry = _config_entry()
    assert await setup_config_entry(hass, entry)

    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    parent = device_registry.async_get_device(identifiers={(DOMAIN, UID_PARENT)})
    assert parent is not None

    for cavity, name in CAVITIES.items():
        child = device_registry.async_get_device(
            identifiers={(DOMAIN, f"{UID_PARENT}-cavity_{cavity}")}
        )
        assert child is not None
        assert child.via_device_id == parent.id
        assert child.name == f"{parent.name} {name}"

        entity_id = entity_registry.async_get_entity_id(
            "number", DOMAIN, f"{UID_PARENT}-number_oven_setting_{cavity}_alarm_clock"
        )
        assert entity_registry.async_get(entity_id).device_id == child.id

    abort = entity_registry.async_get_entity_id(
        "button", DOMAIN, f"{UID_PARENT}-button_abort_program"
    )
    assert entity_registry.async_get(abort).device_id == parent.id


async def test_cavity_entities(hass: HomeAssistant, oven: MockAppliance) -> None:
    """Cavity program select, setpoint and start button act on their own cavity."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    assert await setup_config_entry(hass, _config_entry())
    entity_registry = er.async_get(hass)

    def entity_id(platform: str, key: str) -> str:
        return entity_registry.async_get_entity_id(platform, DOMAIN, f"{UID_PARENT}-{key}")

    program = entity_id("select", "select_program_cavity_230")
    setpoint = entity_id("number", "number_oven_setpoint_temperature_fahrenheit_cavity_230")
    start = entity_id("button", "button_start_program_cavity_230")

    # Nothing selected in the cavity yet
    assert hass.states.get(setpoint).state == STATE_UNAVAILABLE
    assert hass.states.get(start).state == STATE_UNAVAILABLE

    await hass.services.async_call(
        SELECT_DOMAIN,
        SERVICE_SELECT_OPTION,
        {
            ATTR_ENTITY_ID: program,
            ATTR_OPTION: "cooking_oven_program_heatingmode_convectionbake",
        },
        blocking=True,
    )
    message = _sent(oven)[-1]
    assert message.resource == "/ro/selectedProgram"
    assert message.data["program"] == UID_BAKE
    assert {"uid": UID_SELECTOR, "value": 230} in message.data["options"]
    assert {"uid": UID_SETPOINT, "value": 325.0} in message.data["options"]

    # The oven reports the selection in the cavity's status
    await _select_in_status(oven, "230", UID_BAKE)
    await oven.entities["Cooking.Oven.Status.Cavity.230.Startable"].update({"value": True})
    await hass.async_block_till_done()

    assert hass.states.get(program).state == "cooking_oven_program_heatingmode_convectionbake"
    assert float(hass.states.get(setpoint).state) == 350
    # Range of the shared option (the cavity status has none)
    assert hass.states.get(setpoint).attributes["min"] == 85
    assert hass.states.get(setpoint).attributes["max"] == 550
    assert hass.states.get(start).state != STATE_UNAVAILABLE

    await hass.services.async_call(
        NUMBER_DOMAIN,
        SERVICE_SET_VALUE,
        {ATTR_ENTITY_ID: setpoint, ATTR_VALUE: 375},
        blocking=True,
    )
    options = {o["uid"]: o["value"] for o in _sent(oven)[-1].data["options"]}
    assert options[UID_SETPOINT] == 375
    assert options[UID_SELECTOR] == 230

    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: start}, blocking=True
    )
    message = _sent(oven)[-1]
    assert message.resource == "/ro/activeProgram"
    assert {"uid": UID_SELECTOR, "value": 230} in message.data["options"]

    # Running: Start is unavailable (Startable stays true), the setpoint can change
    await _run_in_status(oven, "230", UID_BAKE)
    await hass.async_block_till_done()
    assert hass.states.get(start).state == STATE_UNAVAILABLE
    assert hass.states.get(setpoint).state != STATE_UNAVAILABLE

    # The other cavity is untouched
    bottom_program = entity_id("select", "select_program_cavity_140")
    assert hass.states.get(bottom_program).state == "unknown"

    # Standby: no selection, Remote Start Ready off, controls unavailable
    ready = entity_id("binary_sensor", "binary_sensor_oven_remote_start_ready_cavity_230")
    await _run_in_status(oven, "230", 0, state=1)
    await hass.async_block_till_done()
    assert hass.states.get(ready).state == "on"
    await oven.entities["Cooking.Oven.Status.Cavity.230.OperationState"].update({"value": 0})
    await hass.async_block_till_done()
    assert hass.states.get(ready).state == "off"
    assert hass.states.get(program).state == "unknown"
    assert hass.states.get(start).state == STATE_UNAVAILABLE
    assert hass.states.get(setpoint).state == STATE_UNAVAILABLE
