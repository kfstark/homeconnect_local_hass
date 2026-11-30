"""Descriptions for the cavities of multi-cavity ovens, one child device per cavity."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.number import NumberDeviceClass, NumberMode
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.switch import SwitchDeviceClass
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature, UnitOfTime
from homeconnect_websocket.entities import Access

from custom_components.homeconnect_ws.cavity import (
    ABORT_PROGRAM_COMMAND,
    cavity_abort,
    cavity_abort_available,
    cavity_active_program,
    cavity_option_available,
    cavity_remote_start_ready,
    cavity_select_program,
    cavity_selected_program,
    cavity_set_option,
    cavity_start,
    cavity_start_available,
    cavity_status,
    cavity_watched_entities,
    get_cavity_ids,
    get_cavity_name,
    is_multi_cavity,
)

from .common import get_program_mapping
from .descriptions_definitions import (
    EntityDescriptions,
    HCBinarySensorEntityDescription,
    HCButtonEntityDescription,
    HCLightEntityDescription,
    HCNumberEntityDescription,
    HCSelectEntityDescription,
    HCSensorEntityDescription,
    HCSwitchEntityDescription,
    SubDevice,
)

if TYPE_CHECKING:
    from homeconnect_websocket import HomeAppliance


def cavity_sub_device(appliance: HomeAppliance, cavity: str) -> SubDevice:
    """Child device for one oven cavity."""
    return SubDevice(id=f"cavity_{cavity}", name=get_cavity_name(appliance, cavity))


def cavity_placement(
    appliance: HomeAppliance, cavity: str, group_name: str
) -> tuple[str, SubDevice | None]:
    """
    Get the group_name placeholder and child device for a cavity.

    On multi-cavity ovens each cavity is its own child device, so the name needs no
    group suffix. Single-cavity ovens keep the flat layout.
    """
    if is_multi_cavity(appliance):
        return "", cavity_sub_device(appliance, cavity)
    return group_name, None


# (entity name suffix, key suffix, unit) for Celsius and Fahrenheit variants
_TEMPERATURE_UNITS = (
    ("", "", UnitOfTemperature.CELSIUS),
    ("Fahrenheit", "_fahrenheit", UnitOfTemperature.FAHRENHEIT),
)


_EVENT_ON = {"Present", "Confirmed"}
_EVENT_OFF = {"Off"}

# Per-cavity event -> (key slug, translation key, device class)
_CAVITY_EVENTS: dict[str, tuple[str, str, BinarySensorDeviceClass | None]] = {
    "ProgramFinished": ("program_finished", "binary_sensor_program_finished", None),
    "ProgramAborted": (
        "program_aborted",
        "binary_sensor_program_aborted",
        BinarySensorDeviceClass.PROBLEM,
    ),
    "RegularPreheatFinished": ("preheat_finished", "binary_sensor_oven_preheat_finished", None),
    "FastPreheatFinished": (
        "fast_preheat_finished",
        "binary_sensor_oven_fast_preheat_finished",
        None,
    ),
    "CavityHeatup": ("heating_up", "binary_sensor_oven_heating_up", BinarySensorDeviceClass.HEAT),
    "CavityTemperatureTooHigh": (
        "temperature_too_high",
        "binary_sensor_oven_temperature_too_high",
        BinarySensorDeviceClass.PROBLEM,
    ),
    "OperatingTimeLimitReached": (
        "operating_time_limit",
        "binary_sensor_oven_operating_time_limit",
        BinarySensorDeviceClass.PROBLEM,
    ),
    "OvenLockWhileCoolingDown": (
        "locked_while_cooling",
        "binary_sensor_oven_locked_while_cooling",
        None,
    ),
}


def _cavity_status_descriptions(
    appliance: HomeAppliance, cavity: str, sub_device: SubDevice
) -> EntityDescriptions:
    """Read-only sensors and binary sensors of one cavity."""
    descriptions = EntityDescriptions(sensor=[], binary_sensor=[])

    def status(name: str) -> str | None:
        entity = cavity_status(cavity, name)
        return entity if entity in appliance.entities else None

    for name_suffix, key_suffix, unit in _TEMPERATURE_UNITS:
        if entity := status(f"CurrentMeatprobeTemperature{name_suffix}"):
            descriptions["sensor"].append(
                HCSensorEntityDescription(
                    key=f"sensor_oven_current_meatprobe_temperature{key_suffix}_cavity_{cavity}",
                    translation_key="sensor_oven_current_meatprobe_temperature",
                    entity=entity,
                    device_class=SensorDeviceClass.TEMPERATURE,
                    native_unit_of_measurement=unit,
                    sub_device=sub_device,
                )
            )

    if entity := status("OperationState"):
        descriptions["sensor"].append(
            HCSensorEntityDescription(
                key=f"sensor_operation_state_cavity_{cavity}",
                translation_key="sensor_operation_state",
                entity=entity,
                device_class=SensorDeviceClass.ENUM,
                has_state_translation=True,
                sub_device=sub_device,
            )
        )
    if entity := status("State"):
        descriptions["sensor"].append(
            HCSensorEntityDescription(
                key=f"sensor_oven_cavity_state_cavity_{cavity}",
                translation_key="sensor_oven_cavity_state",
                entity=entity,
                device_class=SensorDeviceClass.ENUM,
                has_state_translation=True,
                entity_category=EntityCategory.DIAGNOSTIC,
                sub_device=sub_device,
            )
        )
    for name, slug in (
        ("RemainingProgramTime", "remaining_program_time"),
        ("ElapsedProgramTime", "elapsed_program_time"),
    ):
        if entity := status(name):
            descriptions["sensor"].append(
                HCSensorEntityDescription(
                    key=f"sensor_{slug}_cavity_{cavity}",
                    translation_key=f"sensor_{slug}",
                    entity=entity,
                    device_class=SensorDeviceClass.DURATION,
                    native_unit_of_measurement=UnitOfTime.SECONDS,
                    suggested_unit_of_measurement=UnitOfTime.MINUTES,
                    sub_device=sub_device,
                )
            )
    for name, slug in (
        ("ProgramProgress", "program_progress"),
        ("HeatupProgress", "heatup_progress"),
    ):
        if entity := status(name):
            descriptions["sensor"].append(
                HCSensorEntityDescription(
                    key=f"sensor_{slug}_cavity_{cavity}",
                    translation_key=f"sensor_{slug}",
                    entity=entity,
                    native_unit_of_measurement=PERCENTAGE,
                    sub_device=sub_device,
                )
            )

    if entity := status("DoorState"):
        descriptions["binary_sensor"].append(
            HCBinarySensorEntityDescription(
                key=f"binary_sensor_door_state_cavity_{cavity}",
                translation_key="binary_sensor_door_state",
                entity=entity,
                device_class=BinarySensorDeviceClass.DOOR,
                value_on={"Open", "Ajar"},
                value_off={"Closed", "Locked"},
                sub_device=sub_device,
            )
        )
        if len(appliance.entities[entity].enum or {}) > 2:
            descriptions["sensor"].append(
                HCSensorEntityDescription(
                    key=f"sensor_door_state_cavity_{cavity}",
                    translation_key="sensor_door_state",
                    entity=entity,
                    device_class=SensorDeviceClass.ENUM,
                    has_state_translation=True,
                    sub_device=sub_device,
                )
            )
    if entity := status("Selectable"):
        descriptions["binary_sensor"].append(
            HCBinarySensorEntityDescription(
                key=f"binary_sensor_oven_remote_start_ready_cavity_{cavity}",
                translation_key="binary_sensor_oven_remote_start_ready",
                entity=entity,
                entities=cavity_watched_entities(appliance, cavity, exclude=entity),
                # The oven keeps reporting Selectable in standby
                value_fn=partial(cavity_remote_start_ready, cavity),
                sub_device=sub_device,
            )
        )
    if entity := status("MeatprobePlugged"):
        descriptions["binary_sensor"].append(
            HCBinarySensorEntityDescription(
                key=f"binary_sensor_oven_meatprobe_plugged_cavity_{cavity}",
                translation_key="binary_sensor_oven_meatprobe_plugged",
                entity=entity,
                device_class=BinarySensorDeviceClass.PLUG,
                sub_device=sub_device,
            )
        )

    descriptions["binary_sensor"].extend(_cavity_event_descriptions(appliance, cavity, sub_device))
    return descriptions


def _cavity_event_descriptions(
    appliance: HomeAppliance, cavity: str, sub_device: SubDevice
) -> list[HCBinarySensorEntityDescription]:
    """Event binary sensors of one cavity."""
    descriptions = []
    for event, (slug, translation_key, device_class) in _CAVITY_EVENTS.items():
        entity = f"Cooking.Oven.Event.Cavity.{cavity}.{event}"
        if entity in appliance.entities:
            descriptions.append(
                HCBinarySensorEntityDescription(
                    key=f"binary_sensor_oven_{slug}_cavity_{cavity}",
                    translation_key=translation_key,
                    entity=entity,
                    device_class=device_class,
                    value_on=_EVENT_ON,
                    value_off=_EVENT_OFF,
                    sub_device=sub_device,
                )
            )

    return descriptions


# Cavity-bound controls read a per-cavity status; writability is checked on the option
_CAVITY_CONTROL_ACCESS = (Access.READ, Access.READ_WRITE)


def _cavity_control_descriptions(
    appliance: HomeAppliance, cavity: str, sub_device: SubDevice
) -> EntityDescriptions:
    """Program and option controls of one cavity, writing through the shared program slot."""
    descriptions = EntityDescriptions(
        program=[], active_program=[], start_button=[], button=[], number=[], switch=[], select=[]
    )
    programs = get_program_mapping(appliance)

    def status(name: str) -> str | None:
        entity = cavity_status(cavity, name)
        return entity if entity in appliance.entities else None

    def bound(status_name: str, option: str, *, number: bool = False) -> dict | None:
        """Return the common arguments of a cavity-bound control, None if unsupported."""
        if (entity := status(status_name)) is None or option not in appliance.entities:
            return None
        kwargs = {
            "entity": entity,
            # Also follow the option, whose availability changes (e.g. meat probe plugged in)
            "entities": [*cavity_watched_entities(appliance, cavity, exclude=entity), option],
            "sub_device": sub_device,
            "available_access": _CAVITY_CONTROL_ACCESS,
            "available_fn": partial(cavity_option_available, cavity, option),
            "set_value_fn": partial(cavity_set_option, cavity, option),
        }
        if number:
            # The cavity status has no range; the number falls back to the option's
            for field_name, attribute in (("native_min_value", "min"), ("native_max_value", "max")):
                if (value := getattr(appliance.entities[option], attribute, None)) is not None:
                    kwargs[field_name] = value
        return kwargs

    if programs and (entity := status("ActiveProgram")):
        descriptions["active_program"].append(
            HCSensorEntityDescription(
                key=f"sensor_active_program_cavity_{cavity}",
                translation_key="sensor_active_program",
                entity=entity,
                entities=cavity_watched_entities(appliance, cavity, exclude=entity),
                device_class=SensorDeviceClass.ENUM,
                mapping=programs,
                value_fn=partial(cavity_active_program, cavity),
                sub_device=sub_device,
            )
        )

    if programs and (entity := status("SelectedProgram")):
        descriptions["program"].append(
            HCSelectEntityDescription(
                key=f"select_program_cavity_{cavity}",
                translation_key="select_program",
                entity=entity,
                entities=cavity_watched_entities(appliance, cavity, exclude=entity),
                mapping=programs,
                value_fn=partial(cavity_selected_program, cavity),
                set_value_fn=partial(cavity_select_program, cavity),
                sub_device=sub_device,
                available_access=(Access.READ,),
            )
        )
        if ABORT_PROGRAM_COMMAND in appliance.entities:
            descriptions["button"].append(
                HCButtonEntityDescription(
                    key=f"button_abort_program_cavity_{cavity}",
                    translation_key="button_abort_program",
                    entity=ABORT_PROGRAM_COMMAND,
                    entities=cavity_watched_entities(appliance, cavity),
                    available_fn=partial(cavity_abort_available, cavity),
                    press_fn=partial(cavity_abort, cavity),
                    sub_device=sub_device,
                )
            )
        descriptions["start_button"].append(
            HCButtonEntityDescription(
                key=f"button_start_program_cavity_{cavity}",
                translation_key="button_start_program",
                entity=entity,
                entities=cavity_watched_entities(appliance, cavity, exclude=entity),
                available_fn=partial(cavity_start_available, cavity),
                press_fn=partial(cavity_start, cavity),
                sub_device=sub_device,
                available_access=(Access.READ,),
            )
        )

    for name_suffix, key_suffix, unit in _TEMPERATURE_UNITS:
        if kwargs := bound(
            f"SetpointTemperature{name_suffix}",
            f"Cooking.Oven.Option.SetpointTemperature{name_suffix}",
            number=True,
        ):
            descriptions["number"].append(
                HCNumberEntityDescription(
                    key=f"number_oven_setpoint_temperature{key_suffix}_cavity_{cavity}",
                    translation_key="number_oven_setpoint_temperature",
                    device_class=NumberDeviceClass.TEMPERATURE,
                    native_unit_of_measurement=unit,
                    mode=NumberMode.AUTO,
                    **kwargs,
                )
            )
        if kwargs := bound(
            f"MeatProbeTemperature{name_suffix}",
            f"Cooking.Oven.Option.MeatProbeTemperature{name_suffix}",
            number=True,
        ):
            descriptions["number"].append(
                HCNumberEntityDescription(
                    key=f"number_oven_meatprobe_temperature{key_suffix}_cavity_{cavity}",
                    translation_key="number_oven_meatprobe_temperature",
                    device_class=NumberDeviceClass.TEMPERATURE,
                    native_unit_of_measurement=unit,
                    mode=NumberMode.AUTO,
                    **kwargs,
                )
            )

    if kwargs := bound("Duration", "BSH.Common.Option.Duration", number=True):
        descriptions["number"].append(
            HCNumberEntityDescription(
                key=f"number_duration_cavity_{cavity}",
                translation_key="number_duration",
                device_class=NumberDeviceClass.DURATION,
                native_unit_of_measurement=UnitOfTime.SECONDS,
                mode=NumberMode.BOX,
                **kwargs,
            )
        )
    if kwargs := bound("StartInRelative", "BSH.Common.Option.StartInRelative", number=True):
        descriptions["number"].append(
            HCNumberEntityDescription(
                key=f"number_start_in_cavity_{cavity}",
                translation_key="number_start_in",
                device_class=NumberDeviceClass.DURATION,
                native_unit_of_measurement=UnitOfTime.SECONDS,
                mode=NumberMode.BOX,
                entity_registry_enabled_default=False,
                **kwargs,
            )
        )
    if kwargs := bound("FastPreHeat", "Cooking.Oven.Option.FastPreHeat"):
        descriptions["switch"].append(
            HCSwitchEntityDescription(
                key=f"switch_oven_fast_pre_heat_cavity_{cavity}",
                translation_key="switch_oven_fast_pre_heat",
                device_class=SwitchDeviceClass.SWITCH,
                **kwargs,
            )
        )
    for name, slug, translation_key in (
        ("Level", "oven_level", "select_oven_level"),
        ("PyrolysisLevel", "pyrolysis_level", "select_pyrolysis_level"),
    ):
        option = f"Cooking.Oven.Option.{name}"
        # The select offers the status's values and writes them to the option
        if (kwargs := bound(name, option)) and (
            appliance.entities[kwargs["entity"]].enum == appliance.entities[option].enum
        ):
            descriptions["select"].append(
                HCSelectEntityDescription(
                    key=f"select_{slug}_cavity_{cavity}",
                    translation_key=translation_key,
                    has_state_translation=True,
                    entity_registry_enabled_default=False,
                    **kwargs,
                )
            )

    return descriptions


def generate_oven_cavities(appliance: HomeAppliance) -> EntityDescriptions:
    """Get the per-cavity child device entities of multi-cavity ovens."""
    descriptions = EntityDescriptions(light=[])
    if not is_multi_cavity(appliance):
        return descriptions

    for cavity in get_cavity_ids(appliance):
        sub_device = cavity_sub_device(appliance, cavity)
        for cavity_descriptions in (
            _cavity_status_descriptions(appliance, cavity, sub_device),
            _cavity_control_descriptions(appliance, cavity, sub_device),
        ):
            for platform, platform_descriptions in cavity_descriptions.items():
                descriptions.setdefault(platform, []).extend(platform_descriptions)

        light = f"Cooking.Oven.Setting.Light.Cavity.{cavity}.Power"
        if light in appliance.entities:
            descriptions["light"].append(
                HCLightEntityDescription(
                    key=f"light_oven_cavity_{cavity}",
                    translation_key="light_cooking_lighting",
                    entity=light,
                    sub_device=sub_device,
                )
            )

    return descriptions
