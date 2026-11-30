"""
Helpers for ovens with more than one cavity.

A multi-cavity oven has one shared program slot (BSH.Common.Root.SelectedProgram /
ActiveProgram) plus per-cavity read-only status entities that mirror it
(Cooking.Oven.Status.Cavity.<id>.SelectedProgram, .SetpointTemperature, ...).
Writes go through the shared slot with Cooking.Oven.Option.CavitySelector set to
the cavity; reads come from the cavity's own status entities.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from homeassistant.exceptions import ServiceValidationError
from homeconnect_websocket.entities import Access, Execution, Program

from .const import DOMAIN
from .helpers import entity_is_available

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from homeconnect_websocket import DeviceDescription, HomeAppliance
    from homeconnect_websocket.entities import Entity as HcEntity

    from . import HCData

CAVITY_SELECTOR_OPTION = "Cooking.Oven.Option.CavitySelector"
ABORT_PROGRAM_COMMAND = "BSH.Common.Command.AbortProgram"

# Options that cannot be changed once a program runs. Re-posting a running program
# with fast preheat is rejected with 532 InvalidUIDValue (found live: the same
# re-post succeeds for programs without it); start delays only apply before start.
NOT_CHANGEABLE_WHILE_RUNNING = frozenset(
    {
        "Cooking.Oven.Option.FastPreHeat",
        "BSH.Common.Option.StartInRelative",
        "BSH.Common.Option.FinishInRelative",
    }
)

_CAVITY_PATTERN = re.compile(
    r"^Cooking\.Oven\.(?:Status|Event|Setting|Setting\.Light)\.Cavity\.(\d+)\."
)

# Shared program option -> name of the per-cavity status that mirrors it.
CAVITY_MIRRORED_OPTIONS: dict[str, str] = {
    "Cooking.Oven.Option.SetpointTemperature": "SetpointTemperature",
    "Cooking.Oven.Option.SetpointTemperatureFahrenheit": "SetpointTemperatureFahrenheit",
    "Cooking.Oven.Option.MeatProbeTemperature": "MeatProbeTemperature",
    "Cooking.Oven.Option.MeatProbeTemperatureFahrenheit": "MeatProbeTemperatureFahrenheit",
    "BSH.Common.Option.Duration": "Duration",
    "BSH.Common.Option.StartInRelative": "StartInRelative",
    "Cooking.Oven.Option.FastPreHeat": "FastPreHeat",
    "Cooking.Oven.Option.Level": "Level",
    "Cooking.Oven.Option.PyrolysisLevel": "PyrolysisLevel",
}


def cavity_status(cavity: str, name: str) -> str:
    """Name of a per-cavity status entity."""
    return f"Cooking.Oven.Status.Cavity.{cavity}.{name}"


def get_cavity_ids(appliance: HomeAppliance) -> list[str]:
    """Get the cavity ids of an oven, sorted numerically."""
    return sorted(
        {match.group(1) for name in appliance.entities if (match := _CAVITY_PATTERN.match(name))},
        key=int,
    )


def is_multi_cavity(appliance: HomeAppliance) -> bool:
    """
    Check whether an oven gets one child device per cavity.

    Needs more than one cavity and the shared CavitySelector option, without which
    a program or option can't be addressed to a cavity. Other ovens keep the
    appliance-level program controls.
    """
    return CAVITY_SELECTOR_OPTION in appliance.entities and len(get_cavity_ids(appliance)) > 1


def get_cavity_name(appliance: HomeAppliance, cavity: str) -> str:
    """Get a cavity's display name ("Top", "Bottom", ...) from the CavitySelector enum."""
    for name in (CAVITY_SELECTOR_OPTION, cavity_status(cavity, "CavitySelector")):
        entity = appliance.entities.get(name)
        if entity is not None and entity.enum and (label := entity.enum.get(int(cavity))):
            return label
    return f"Cavity {int(cavity)}"


def is_cavity_in_standby(appliance: HomeAppliance, cavity: str) -> bool:
    """
    Check whether a cavity is in standby.

    Found live: the oven reports PowerState Standby and OperationState Inactive
    unless a cavity's dial is in the remote start position, and with Manual Remote
    Start again about 15 minutes after that (Permanent Remote Start stays ready
    while the dial stays there). Its display stays on (dimmed) and touching the panel only
    wakes it for a moment. It can't be woken remotely (PowerState is read-only) and
    accepts but ignores selections and option changes in standby, also with
    Permanent Remote Start.
    """
    entity = appliance.entities.get(cavity_status(cavity, "OperationState"))
    return entity is not None and entity.value == "Inactive"


def get_cavity_program(
    appliance: HomeAppliance,
    cavity: str,
    kind: Literal["SelectedProgram", "ActiveProgram"],
) -> Program | None:
    """Get the program selected in or running in a cavity."""
    if kind == "SelectedProgram" and is_cavity_in_standby(appliance, cavity):
        # Found live: standby clears the selection without telling open connections
        return None
    entity = appliance.entities.get(cavity_status(cavity, kind))
    if entity is None or not entity.value:
        return None
    program = appliance.entities_uid.get(entity.value)
    return program if isinstance(program, Program) else None


def _in_range(option: HcEntity, value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return True
    if getattr(option, "min", None) is not None and value < option.min:
        return False
    return not (getattr(option, "max", None) is not None and value > option.max)


# Program uid -> option uid -> the program's default value for that option.
type ProgramDefaults = Mapping[int, Mapping[int, Any]]


@dataclass
class CavityData:
    """Per-appliance state for programs in oven cavities, kept on the config entry."""

    program_defaults: ProgramDefaults = field(default_factory=dict)
    # cavity -> (program uid, complete option set the oven last accepted for it while
    # not running). Before a cavity runs its statuses are unavailable and the shared
    # option entities show whichever cavity the selector points at, so edits made
    # before start are only known from what was sent.
    pending: dict[str, tuple[int, dict[int, Any]]] = field(default_factory=dict)
    # Serializes writes: one cavity's write must not land between the selector write
    # and the abort of another cavity's Stop.
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def track_cavity_state(appliance: HomeAppliance, cavity_data: CavityData) -> Callable[[], None]:
    """
    Clear a cavity's pending edits when a program starts in it or it enters standby.

    Covers programs started on the oven panel, so edits made in Home Assistant
    before that run are not sent with a later start, and standby, which clears the
    oven's selection. Returns the unsubscribe function.
    """
    registered = []
    for cavity in get_cavity_ids(appliance):
        for name, clears in (("ActiveProgram", bool), ("OperationState", "Inactive".__eq__)):
            entity = appliance.entities.get(cavity_status(cavity, name))
            if entity is None:
                continue

            async def changed(
                entity: HcEntity, cavity: str = cavity, clears: Callable = clears
            ) -> None:
                if clears(entity.value):
                    cavity_data.pending.pop(cavity, None)

            entity.register_callback(changed)
            registered.append((entity, changed))

    def unsubscribe() -> None:
        for entity, callback in registered:
            entity.unregister_callback(callback)

    return unsubscribe


def get_program_defaults(
    appliance: HomeAppliance, description: DeviceDescription
) -> dict[int, dict[int, Any]]:
    """
    Get each program's default option values from the device description.

    Option ranges differ per program (Proof is fixed at 100 F, Keep Warm allows
    150-225 F) and the library only keeps the global range, so a program's own
    defaults are the only values known to be valid when selecting it.
    """
    defaults: dict[int, dict[int, Any]] = {}
    for program in description.get("program", []):
        values = {}
        for option in program.get("options", []):
            entity = appliance.entities_uid.get(option.get("refUID"))
            if (
                "default" not in option
                or entity is None
                or option.get("access", Access.READ_WRITE) != Access.READ_WRITE
            ):
                continue
            try:
                # Same conversion the library applies to the option's own values
                values[entity.uid] = entity._type(option["default"])  # noqa: SLF001
            except (TypeError, ValueError):
                continue
        if values:
            defaults[program["uid"]] = values
    return defaults


def _mirrored_values(appliance: HomeAppliance, cavity: str) -> dict[int, Any]:
    """Option uid -> value the cavity reports for it (only while the status is available)."""
    values = {}
    for option_name, status_name in CAVITY_MIRRORED_OPTIONS.items():
        option = appliance.entities.get(option_name)
        status = appliance.entities.get(cavity_status(cavity, status_name))
        if option is None or status is None or getattr(status, "available", True) is False:
            continue
        if (value := status.value_raw) is not None and _in_range(option, value):
            values[option.uid] = value
    return values


def _pending_values(cavity_data: CavityData, cavity: str, program: Program) -> dict[int, Any]:
    entry = cavity_data.pending.get(cavity)
    return dict(entry[1]) if entry is not None and entry[0] == program.uid else {}


def _cavity_options(
    appliance: HomeAppliance,
    cavity: str,
    program: Program,
    cavity_data: CavityData,
    *,
    use_cavity_values: bool,
) -> dict[int, Any]:
    """
    Build the complete option set for selecting or starting a program in a cavity.

    The oven requires the full option set (532 InvalidUIDValue otherwise) and refuses
    options that are currently unavailable, such as the meat probe temperature with
    no probe plugged in (519 NoAccess). The library's own fill-in includes those, so
    the set is built here and sent with override_options.

    Value per option, first match wins. With use_cavity_values:
    - while the cavity runs: the value the cavity reports
    - otherwise: the value last accepted for this program in this cavity, then the
      value the cavity reports (from its previous run)
    Then the program's default (valid for the program, unlike leftovers in the
    shared slot), then the shared option value.
    """
    selector = appliance.entities[CAVITY_SELECTOR_OPTION]
    defaults = cavity_data.program_defaults.get(program.uid, {})
    known: dict[int, Any] = {}
    if use_cavity_values:
        mirrored = _mirrored_values(appliance, cavity)
        if get_cavity_program(appliance, cavity, "ActiveProgram") is not None:
            known = mirrored
        else:
            known = {**mirrored, **_pending_values(cavity_data, cavity, program)}

    options: dict[int, Any] = {}
    for option in program._options:  # noqa: SLF001
        if (
            option.uid == selector.uid
            or option.access != Access.READ_WRITE
            or getattr(option, "available", True) is False
        ):
            continue
        if option.uid in known:
            value = known[option.uid]
        elif option.uid in defaults:
            value = defaults[option.uid]
        else:
            value = option.value_shadow
        if value is not None:
            options[option.uid] = value
    options[selector.uid] = int(cavity)
    return options


def _is_cavity_program(appliance: HomeAppliance, cavity: str, program: Program) -> bool:
    return program in (
        get_cavity_program(appliance, cavity, "SelectedProgram"),
        get_cavity_program(appliance, cavity, "ActiveProgram"),
    )


def is_option_changeable(appliance: HomeAppliance, cavity: str, option_name: str) -> bool:
    """
    Check whether a cavity-bound option can be changed in the cavity's current state.

    A change to an active program re-posts it, so it is only allowed while the program
    is actually running: re-posting during a delayed start, a pause or as the program
    ends could start or restart it.
    """
    if get_cavity_program(appliance, cavity, "ActiveProgram") is None:
        return True
    state = appliance.entities.get(cavity_status(cavity, "OperationState"))
    if state is not None and state.value != "Run":
        return False
    return option_name not in NOT_CHANGEABLE_WHILE_RUNNING


def is_cavity_ready(appliance: HomeAppliance, cavity: str, status_name: str) -> bool:
    """
    Check a cavity's Selectable or Startable status.

    These are only true while the cavity's dial on the oven is in the remote
    start position; appliances without the status are always ready. A cavity in
    standby is never ready: the oven keeps reporting the status as true but ignores
    commands.
    """
    if is_cavity_in_standby(appliance, cavity):
        return False
    entity = appliance.entities.get(cavity_status(cavity, status_name))
    return entity is None or bool(entity.value)


def _ensure_not_standby(appliance: HomeAppliance, cavity: str) -> None:
    if is_cavity_in_standby(appliance, cavity):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="cavity_standby",
            translation_placeholders={"cavity": get_cavity_name(appliance, cavity)},
        )


def _ensure_not_active(appliance: HomeAppliance, cavity: str) -> None:
    if get_cavity_program(appliance, cavity, "ActiveProgram") is not None:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="cavity_running",
            translation_placeholders={"cavity": get_cavity_name(appliance, cavity)},
        )


def _ensure_selectable(appliance: HomeAppliance, cavity: str) -> None:
    if not is_cavity_ready(appliance, cavity, "Selectable"):
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="cavity_remote_start_disabled",
            translation_placeholders={"cavity": get_cavity_name(appliance, cavity)},
        )


async def async_select_cavity_program(
    appliance: HomeAppliance,
    cavity: str,
    program: Program,
    cavity_data: CavityData,
) -> None:
    """Select a program in a cavity, with the program's defaults unless it is already there."""
    async with cavity_data.lock:
        _ensure_not_standby(appliance, cavity)
        _ensure_not_active(appliance, cavity)
        _ensure_selectable(appliance, cavity)
        options = _cavity_options(
            appliance,
            cavity,
            program,
            cavity_data,
            use_cavity_values=_is_cavity_program(appliance, cavity, program),
        )
        if program.execution == Execution.START_ONLY:
            await program.start(options=options, override_options=True)
            cavity_data.pending.pop(cavity, None)
        else:
            await program.select(options=options, override_options=True)
            cavity_data.pending[cavity] = (program.uid, options)


async def async_start_cavity_program(
    appliance: HomeAppliance, cavity: str, cavity_data: CavityData
) -> None:
    """Start the program selected in a cavity, with the cavity's values."""
    async with cavity_data.lock:
        _ensure_not_standby(appliance, cavity)
        _ensure_not_active(appliance, cavity)
        program = get_cavity_program(appliance, cavity, "SelectedProgram")
        if program is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_program_selected"
            )
        options = _cavity_options(appliance, cavity, program, cavity_data, use_cavity_values=True)
        await program.start(options=options, override_options=True)
        cavity_data.pending.pop(cavity, None)


async def async_set_cavity_option(
    appliance: HomeAppliance,
    cavity: str,
    option_name: str,
    value: Any,
    cavity_data: CavityData,
) -> None:
    """
    Set a program option for one cavity.

    The program is re-posted with the cavity's complete option set and the new
    value: re-selected while the cavity only has a selected program, re-posted as
    the active program while it runs. Writing the option entity directly is
    rejected by the oven (532 InvalidUIDValue) for a running program.
    """
    option = appliance.entities[option_name]
    if option.enum:
        value = option._rev_enumeration[value]  # noqa: SLF001

    async with cavity_data.lock:
        _ensure_not_standby(appliance, cavity)
        active = get_cavity_program(appliance, cavity, "ActiveProgram")
        program = active or get_cavity_program(appliance, cavity, "SelectedProgram")
        if program is None:
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="no_program_selected"
            )
        if active is None:
            _ensure_selectable(appliance, cavity)

        options = _cavity_options(appliance, cavity, program, cavity_data, use_cavity_values=True)
        options[option.uid] = value
        if active is not None:
            if not is_option_changeable(appliance, cavity, option_name):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="cavity_option_locked_running"
                )
            for name in NOT_CHANGEABLE_WHILE_RUNNING:
                if (entity := appliance.entities.get(name)) is not None:
                    options.pop(entity.uid, None)
            await program.start(options=options, override_options=True)
        else:
            await program.select(options=options, override_options=True)
            cavity_data.pending[cavity] = (program.uid, options)


async def async_abort_cavity_program(
    appliance: HomeAppliance, cavity: str, cavity_data: CavityData
) -> None:
    """
    Stop the program running in a cavity.

    AbortProgram acts on the cavity the shared CavitySelector points at (found
    live: with the selector on the other cavity it fails with 400 BadRequest), so
    the selector is pointed at the cavity first.
    """
    async with cavity_data.lock:
        await appliance.entities[CAVITY_SELECTOR_OPTION].set_value_raw(int(cavity))
        await appliance.entities[ABORT_PROGRAM_COMMAND].set_value(True)


# Hooks for the cavity entity descriptions (available_fn, value_fn, set_value_fn,
# press_fn), bound to a cavity with functools.partial. The platforms only call the
# hooks, so all cavity behaviour stays in this module.

_WATCHED_STATUSES = ("SelectedProgram", "ActiveProgram", "Startable", "OperationState")


def cavity_watched_entities(
    appliance: HomeAppliance, cavity: str, exclude: str | None = None
) -> list[str]:
    """Statuses a cavity entity follows: what is selected or running, Startable, standby."""
    names = (cavity_status(cavity, name) for name in _WATCHED_STATUSES)
    return [name for name in names if name in appliance.entities and name != exclude]


def cavity_option_available(cavity: str, option_name: str, runtime_data: HCData) -> bool:
    """Check that a cavity option is writable, has a program to apply to and can change now."""
    appliance = runtime_data.appliance
    return (
        entity_is_available(appliance.entities[option_name], (Access.READ_WRITE, Access.WRITE_ONLY))
        and (
            get_cavity_program(appliance, cavity, "ActiveProgram") is not None
            or get_cavity_program(appliance, cavity, "SelectedProgram") is not None
        )
        and is_option_changeable(appliance, cavity, option_name)
    )


async def cavity_set_option(
    cavity: str, option_name: str, runtime_data: HCData, value: Any
) -> None:
    """Set a cavity option (number, switch and select hook)."""
    await async_set_cavity_option(
        runtime_data.appliance, cavity, option_name, value, runtime_data.cavity_data
    )


def cavity_selected_program(cavity: str, runtime_data: HCData) -> Program | None:
    """Get the program selected in a cavity (program select hook)."""
    return get_cavity_program(runtime_data.appliance, cavity, "SelectedProgram")


def cavity_active_program(cavity: str, runtime_data: HCData) -> Program | None:
    """Get the program running in a cavity (active program sensor hook)."""
    return get_cavity_program(runtime_data.appliance, cavity, "ActiveProgram")


async def cavity_select_program(cavity: str, runtime_data: HCData, program: Program) -> None:
    """Select a program in a cavity (program select hook)."""
    await async_select_cavity_program(
        runtime_data.appliance, cavity, program, runtime_data.cavity_data
    )


def cavity_start_available(cavity: str, runtime_data: HCData) -> bool:
    """Check that a cavity can start its selected program (Start button hook)."""
    appliance = runtime_data.appliance
    return (
        is_cavity_ready(appliance, cavity, "Startable")
        and get_cavity_program(appliance, cavity, "SelectedProgram") is not None
        # Found live: Startable stays true while the cavity runs
        and get_cavity_program(appliance, cavity, "ActiveProgram") is None
    )


async def cavity_start(cavity: str, runtime_data: HCData) -> None:
    """Start the program selected in a cavity (Start button hook)."""
    await async_start_cavity_program(runtime_data.appliance, cavity, runtime_data.cavity_data)


def cavity_abort_available(cavity: str, runtime_data: HCData) -> bool:
    """Check that a cavity has a program to stop (Abort button hook)."""
    return get_cavity_program(runtime_data.appliance, cavity, "ActiveProgram") is not None


async def cavity_abort(cavity: str, runtime_data: HCData) -> None:
    """Stop the program running in a cavity (Abort button hook)."""
    await async_abort_cavity_program(runtime_data.appliance, cavity, runtime_data.cavity_data)


def cavity_remote_start_ready(cavity: str, runtime_data: HCData) -> bool:
    """Check that a cavity accepts remote commands (Remote Start Ready hook)."""
    return is_cavity_ready(runtime_data.appliance, cavity, "Selectable")
