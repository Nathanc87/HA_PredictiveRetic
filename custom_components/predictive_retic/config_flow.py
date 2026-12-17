"""UI setup. Detailed area and valve assignment is in the sidebar."""
import voluptuous as vol
from homeassistant import config_entries

DOMAIN = "predictive_retic"


class PredictiveReticConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title=user_input["name"], data=user_input)
        return self.async_show_form(step_id="user", data_schema=vol.Schema({
            vol.Required("name", default="Predictive Retic"): str,
        }))
