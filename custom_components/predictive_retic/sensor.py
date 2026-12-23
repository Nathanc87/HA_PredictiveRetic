"""Read-only runtime sensors for external Home Assistant automations."""
from __future__ import annotations

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.event import async_track_time_interval
from datetime import timedelta

from . import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    ctl = entry.runtime_data
    async_add_entities([ReticRuntimeSensor(ctl, entry, z["id"]) for z in ctl.config["zones"]])


class ReticRuntimeSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = "min"
    _attr_icon = "mdi:timer-outline"
    _attr_should_poll = False

    def __init__(self, controller, entry, zone_id):
        self.controller = controller
        self.zone_id = zone_id
        self._attr_unique_id = f"{entry.entry_id}_zone_runtime_{zone_id}"
        self._attr_name = next((z["name"] for z in controller.config["zones"] if z["id"] == zone_id), zone_id) + " Recommended Runtime"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name="Predictive Retic")
        self._unsub = None

    @property
    def native_value(self):
        plan = self.controller.snapshot().get("plan", {})
        zone = next((z for z in plan.get("zones", []) if z["id"] == self.zone_id), None)
        return zone.get("eligible_minutes") if zone else None

    @property
    def extra_state_attributes(self):
        plan = self.controller.snapshot().get("plan", {})
        zone = next((z for z in plan.get("zones", []) if z["id"] == self.zone_id), None)
        if not zone:
            return {}
        return {
            "zone_id": self.zone_id,
            "area_id": zone.get("area"),
            "valve": zone.get("valve"),
            "eligibility": zone.get("eligibility"),
            "reason": zone.get("reason"),
            "estimated_minutes": zone.get("estimated_minutes"),
            "fixed_minutes": zone.get("fixed_runtime"),
            "selected_minutes": zone.get("selected_minutes"),
            "next_watering": plan.get("next"),
            "forecast_rain_mm": plan.get("rain"),
            "mode": plan.get("mode"),
            "runtime_limit_exceeded": plan.get("runtime_limit_exceeded"),
        }

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        async def update(_now):
            self.async_write_ha_state()
        self._unsub = async_track_time_interval(self.hass, update, timedelta(minutes=1))

    async def async_will_remove_from_hass(self):
        if self._unsub:
            self._unsub()
        await super().async_will_remove_from_hass()
