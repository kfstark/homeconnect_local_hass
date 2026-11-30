"""Description for all supported Entities."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from custom_components.homeconnect_ws.cavity import is_multi_cavity
from custom_components.homeconnect_ws.helpers import merge_dicts

from .common import COMMON_ENTITY_DESCRIPTIONS
from .consumer_products import CONSUMER_PRODUCTS_ENTITY_DESCRIPTIONS
from .cooking import COOKING_ENTITY_DESCRIPTIONS
from .descriptions_definitions import (
    EntityDescriptions,
    HCBinarySensorEntityDescription,
    HCButtonEntityDescription,
    HCEntityDescription,
    HCFanEntityDescription,
    HCLightEntityDescription,
    HCNumberEntityDescription,
    HCSelectEntityDescription,
    HCSensorEntityDescription,
    HCSwitchEntityDescription,
    _EntityDescriptionsDefinitionsType,
    _EntityDescriptionsType,
)
from .dishcare import DISHCARE_ENTITY_DESCRIPTIONS
from .laundry_care import LAUNDRY_ENTITY_DESCRIPTIONS
from .refrigeration import REFRIGERATION_ENTITY_DESCRIPTIONS

if TYPE_CHECKING:
    from homeconnect_websocket import HomeAppliance


ALL_ENTITY_DESCRIPTIONS: _EntityDescriptionsDefinitionsType | None = None


def get_all_entity_description() -> _EntityDescriptionsDefinitionsType:
    global ALL_ENTITY_DESCRIPTIONS  # noqa: PLW0603
    if ALL_ENTITY_DESCRIPTIONS is None:
        ALL_ENTITY_DESCRIPTIONS = merge_dicts(
            COMMON_ENTITY_DESCRIPTIONS,
            CONSUMER_PRODUCTS_ENTITY_DESCRIPTIONS,
            COOKING_ENTITY_DESCRIPTIONS,
            DISHCARE_ENTITY_DESCRIPTIONS,
            LAUNDRY_ENTITY_DESCRIPTIONS,
            REFRIGERATION_ENTITY_DESCRIPTIONS,
        )
    return ALL_ENTITY_DESCRIPTIONS


def get_available_entities(appliance: HomeAppliance) -> EntityDescriptions:
    """Get all available Entity descriptions."""
    available_entities: _EntityDescriptionsType = {
        "button": [],
        "active_program": [],
        "binary_sensor": [],
        "event_sensor": [],
        "number": [],
        "program": [],
        "select": [],
        "sensor": [],
        "start_button": [],
        "switch": [],
        "wifi": [],
        "light": [],
        "fan": [],
    }
    appliance_entities = set(appliance.entities)
    for description_type, descriptions in get_all_entity_description().items():
        # dynamic descriptions
        if description_type == "dynamic":
            for descriptions_fn in descriptions:
                dynamic_descriptions: _EntityDescriptionsType = descriptions_fn(appliance)
                for key, value in dynamic_descriptions.items():
                    available_entities[key].extend(value)
            continue
        for description in descriptions:
            if callable(description):
                if dynamic_description := description(appliance):
                    available_entities[description_type].append(dynamic_description)
            else:
                all_subscribed_entities = set()
                if description.entity:
                    all_subscribed_entities.add(description.entity)
                if description.entities:
                    all_subscribed_entities.update(description.entities)
                if appliance_entities.issuperset(all_subscribed_entities):
                    available_entities[description_type].append(description)

    if is_multi_cavity(appliance):
        _disable_shared_program_slot(available_entities)
    return available_entities


# Appliance-level entities that a multi-cavity oven's cavity child devices replace.
# They act on or report the shared program slot (or aggregate all cavities), so on
# multi-cavity ovens they are created disabled; existing registry entries are kept.
SHARED_PROGRAM_SLOT_KEYS = frozenset(
    {
        "select_program",
        "sensor_active_program",
        "button_start_program",
        "button_pause_program",
        "button_resume_program",
        "button_abort_program",
        "number_duration",
        "number_start_in",
        "sensor_start_in",
        "sensor_remaining_program_time",
        "sensor_elapsed_program_time",
        "sensor_program_progress",
        "sensor_heatup_progress",
        "number_oven_setpoint_temperature",
        "switch_oven_fast_pre_heat",
        "select_oven_level",
        "select_pyrolysis_level",
        "binary_sensor_door_state",
        "sensor_door_state",
    }
)


def _disable_shared_program_slot(available_entities: _EntityDescriptionsType) -> None:
    for description_type, descriptions in available_entities.items():
        available_entities[description_type] = [
            replace(description, entity_registry_enabled_default=False)
            if description.key in SHARED_PROGRAM_SLOT_KEYS and description.sub_device is None
            else description
            for description in descriptions
        ]


__all__ = [
    "EntityDescriptions",
    "HCBinarySensorEntityDescription",
    "HCButtonEntityDescription",
    "HCEntityDescription",
    "HCFanEntityDescription",
    "HCLightEntityDescription",
    "HCNumberEntityDescription",
    "HCSelectEntityDescription",
    "HCSensorEntityDescription",
    "HCSwitchEntityDescription",
    "_EntityDescriptionsType",
    "get_available_entities",
]
