"""Native, persistent Home Assistant switches for scheduled retic control."""
from homeassistant.components.switch import SwitchEntity
from homeassistant.exceptions import HomeAssistantError

DOMAIN = "predictive_retic"

async def async_setup_entry(hass, entry, async_add_entities):
    controller = entry.runtime_data
    async_add_entities([
        ReticModeSwitch(controller, "enabled", "Predictive Retic Control", "mdi:sprinkler-variant", "control"),
        ReticModeSwitch(controller, "predictive", "Predictive Retic Predictive Mode", "mdi:chart-line", "predictive_mode"),
        ReticModeSwitch(controller, "evening_enabled", "Predictive Retic Evening Top-Up", "mdi:weather-night", "evening_topup"),
    ])


class ReticModeSwitch(SwitchEntity):
    """A software mode flag. It is never a physical valve."""

    _attr_should_poll = False
    _attr_has_entity_name = False

    def __init__(self, controller, key, name, icon, suffix):
        self.controller, self.key = controller, key
        self._attr_name = name
        self._attr_icon = icon
        self._attr_unique_id = f"{controller.entry.entry_id}_{suffix}"

    @property
    def is_on(self):
        return self.controller.config[self.key]

    @property
    def available(self):
        return not self.controller.closed

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(self.controller.subscribe_mode(self.key, self))

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)

    async def _set(self, state):
        try:
            await self.controller.set_mode(self.key, state)
        except ValueError as exc:
            raise HomeAssistantError(str(exc)) from exc
        finally:
            self.async_write_ha_state()
