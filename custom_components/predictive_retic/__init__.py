"""Predictive Retic: local learning, planning and admin dashboard."""
from pathlib import Path
import logging

import voluptuous as vol
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import HomeAssistant

from .controller import ReticController

DOMAIN = "predictive_retic"
PLATFORMS = [Platform.SWITCH, Platform.SENSOR]
_LOG = logging.getLogger(__name__)

async def async_setup(hass: HomeAssistant, config):
    data = hass.data.setdefault(DOMAIN, {})
    if not data.get("registered"):
        await hass.http.async_register_static_paths([
            StaticPathConfig("/predictive_retic_assets", str(Path(__file__).parent / "www"), False)
        ])
        for handler in (ws_get, ws_configure, ws_configure_weather, ws_mode, ws_refresh, ws_import, ws_stop, ws_export):
            websocket_api.async_register_command(hass, handler)
        data["registered"] = True
    return True

async def async_setup_entry(hass, entry):
    data = hass.data.setdefault(DOMAIN, {})
    if not data.get("registered"):
        await async_setup(hass, {})
    ctl = ReticController(hass, entry)
    data["controller"] = ctl
    entry.runtime_data = ctl
    await ctl.start()
    try:
        await panel_custom.async_register_panel(
            hass, webcomponent_name="predictive-retic-panel",
            frontend_url_path=DOMAIN, sidebar_title="Predictive Retic",
            sidebar_icon="mdi:sprinkler-variant", module_url="/predictive_retic_assets/panel.js?v=0.5.6",
            require_admin=True, config={}
        )
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except Exception:
        await ctl.close()
        frontend.async_remove_panel(hass, DOMAIN)
        data.pop("controller", None)
        raise

    async def shutdown(event):
        await ctl.close()
    ctl.unsubs.append(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, shutdown))
    return True

async def async_unload_entry(hass, entry):
    data = hass.data[DOMAIN]
    ctl = data.get("controller")
    if ctl and not await ctl.close():
        return False
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    data.pop("controller", None)
    frontend.async_remove_panel(hass, DOMAIN)
    return True

def _controller(hass, connection, msg):
    if not connection.user.is_admin:
        connection.send_error(msg["id"], "unauthorized", "Administrator access required")
        return None
    ctl = hass.data.get(DOMAIN, {}).get("controller")
    if not ctl or ctl.closed:
        connection.send_error(msg["id"], "not_loaded", "Predictive Retic is not loaded")
        return None
    return ctl

@websocket_api.websocket_command({vol.Required("type"): "predictive_retic/get"})
@websocket_api.async_response
async def ws_get(hass, connection, msg):
    if ctl := _controller(hass,connection,msg):
        connection.send_result(msg["id"], ctl.snapshot())

@websocket_api.websocket_command({vol.Required("type"): "predictive_retic/configure", vol.Required("config"): dict})
@websocket_api.async_response
async def ws_configure(hass, connection, msg):
    if ctl := _controller(hass,connection,msg):
        try:
            connection.send_result(msg["id"], await ctl.configure(msg["config"]))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            connection.send_error(msg["id"], "invalid_config", str(exc))

@websocket_api.websocket_command({
    vol.Required("type"): "predictive_retic/configure_weather",
    vol.Required("sources"): [str],
    vol.Required("mode"): vol.In(("average", "priority")),
})
@websocket_api.async_response
async def ws_configure_weather(hass, connection, msg):
    if ctl := _controller(hass, connection, msg):
        try:
            connection.send_result(msg["id"], await ctl.configure_weather(msg["sources"], msg["mode"]))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            connection.send_error(msg["id"], "invalid_config", str(exc))

@websocket_api.websocket_command({
    vol.Required("type"): "predictive_retic/mode",
    vol.Required("key"): vol.In(("enabled", "predictive", "evening_enabled")),
    vol.Required("enabled"): bool,
})
@websocket_api.async_response
async def ws_mode(hass, connection, msg):
    if ctl := _controller(hass, connection, msg):
        try:
            await ctl.set_mode(msg["key"], msg["enabled"])
            connection.send_result(msg["id"], ctl.snapshot())
        except ValueError as exc:
            connection.send_error(msg["id"], "invalid_mode", str(exc))

@websocket_api.websocket_command({vol.Required("type"): "predictive_retic/refresh"})
@websocket_api.async_response
async def ws_refresh(hass, connection, msg):
    if ctl := _controller(hass,connection,msg):
        await ctl.refresh()
        connection.send_result(msg["id"], ctl.snapshot())

@websocket_api.websocket_command({vol.Required("type"): "predictive_retic/import", vol.Required("csv"): vol.All(str, vol.Length(max=4000000)), vol.Required("front"): str, vol.Required("back"): str})
@websocket_api.async_response
async def ws_import(hass, connection, msg):
    if ctl := _controller(hass,connection,msg):
        try:
            connection.send_result(msg["id"], await ctl.import_csv(msg["csv"],msg["front"],msg["back"]))
        except ValueError as exc:
            connection.send_error(msg["id"],"invalid_csv",str(exc))

@websocket_api.websocket_command({vol.Required("type"): "predictive_retic/stop"})
@websocket_api.async_response
async def ws_stop(hass, connection, msg):
    if ctl := _controller(hass,connection,msg):
        connection.send_result(msg["id"],await ctl.stop())

@websocket_api.websocket_command({vol.Required("type"): "predictive_retic/export", vol.Optional("days",default=90): vol.All(int,vol.Range(min=1,max=1098))})
@websocket_api.async_response
async def ws_export(hass, connection, msg):
    if ctl := _controller(hass,connection,msg):
        cutoff=ctl.live()["t"]-msg["days"]*86400
        # Export bounded time ranges, including source/quality information.
        connection.send_result(msg["id"],{"samples":[r for r in ctl.data["samples"] if r["t"]>=cutoff], "runs":[r for r in ctl.data["runs"] if r["t"]>=cutoff], "events":[r for r in ctl.data["events"] if r["t"]>=cutoff]})
