"""Types of what a config entry holds while it is loaded."""

from homeassistant.config_entries import ConfigEntry

from .coordinator import MvmCoordinator

type MvmConfigEntry = ConfigEntry[MvmCoordinator]
