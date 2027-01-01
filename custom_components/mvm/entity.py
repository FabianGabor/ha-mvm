"""Bases of the entities and their devices."""

from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import MvmCoordinator

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from aiomvm import Meter, Register
    from homeassistant.helpers.entity import Entity
    from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

    from .data import MvmConfigEntry


def account_id(coordinator: MvmCoordinator) -> str:
    """Return the stable ID of the account."""
    entry = coordinator.config_entry
    assert entry is not None  # noqa: S101 - every coordinator has its entry
    return entry.unique_id or entry.entry_id


def add_when_found(
    entry: MvmConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    find: Callable[[MvmCoordinator], Iterable[Entity]],
) -> None:
    """Add the entities of the data, including what appears later."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = []
        for entity in find(coordinator):
            if entity.unique_id is not None and entity.unique_id not in known:
                known.add(entity.unique_id)
                new.append(entity)
        if new:
            async_add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))


class MvmEntity(CoordinatorEntity[MvmCoordinator]):
    """An entity of the account."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: MvmCoordinator, key: str) -> None:
        """Belong to the account's device."""
        super().__init__(coordinator)
        account = account_id(coordinator)
        self._attr_unique_id = f"{account}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, account)},
            entry_type=DeviceEntryType.SERVICE,
            manufacturer=MANUFACTURER,
            translation_key="account",
        )


class MvmPlaceEntity(MvmEntity):
    """An entity of one consumption place."""

    def __init__(
        self, coordinator: MvmCoordinator, place_id: str, key: str, suffix: str = ""
    ) -> None:
        """Belong to the place's device."""
        super().__init__(coordinator, key)
        self.place_id = place_id
        account = account_id(coordinator)
        self._attr_unique_id = f"{account}_{place_id}_{suffix}{key}"
        place = coordinator.data.places[place_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{account}_{place_id}")},
            manufacturer=MANUFACTURER,
            name=place.name or place.address or f"MVM {place_id}",
            model=place.utility,
        )
        if coordinator.account_device_id is not None:
            self._attr_device_info["via_device_id"] = coordinator.account_device_id

    @property
    def available(self) -> bool:
        """Return whether the account still lists the place."""
        return super().available and self.place_id in self.coordinator.data.places

    @property
    def meters(self) -> tuple[Meter, ...]:
        """Return the meters of the place."""
        return self.coordinator.data.meters_of(self.place_id)


class MvmRegisterEntity(MvmPlaceEntity):
    """An entity of one register of a meter."""

    def __init__(
        self,
        coordinator: MvmCoordinator,
        place_id: str,
        register: Register,
        key: str,
    ) -> None:
        """Name the entity after the register."""
        super().__init__(coordinator, place_id, key, f"{register.key}_")
        self.register_key = register.key
        self._attr_translation_placeholders = {
            # MVM does not name or number every counter.
            "register": register.register_name
            or register.register_id
            or register.register_type
            or "-",
            "serial": register.meter_serial,
        }

    @property
    def register(self) -> Register | None:
        """Return the current data of the register."""
        return next(
            (
                register
                for meter in self.meters
                for register in meter.registers
                if register.key == self.register_key
            ),
            None,
        )

    @property
    def available(self) -> bool:
        """Return whether the register is still listed."""
        return super().available and self.register is not None
