# Predictive Retic

A local Home Assistant custom integration for adaptive irrigation planning. Assign
existing valves, moisture probes and weather sources, and monitor a dedicated
sidebar dashboard. No templates, helpers, Lovelace YAML or external cloud
service are needed.

**Version 0.2.3 — prominent predicted watering runtimes.** The planning engine has
unit tests, but the integration has not yet been tested against a running Home
Assistant installation or real irrigation hardware.

## Installation

Home Assistant 2025.12 or newer is targeted.

1. Add this repository to HACS → Integrations → Custom repositories, category
   **Integration**.
2. Download Predictive Retic and restart Home Assistant.
3. Go to Settings → Devices & services → Add integration → Predictive Retic.
4. Open **Predictive Retic** in the sidebar (administrator accounts only).
5. Use Settings to configure the weather, areas, valves and schedule. The
   three-zone layout is an optional starting point; select your own entities.
6. Leave automatic watering unchecked at first.

Manual installation: copy `custom_components/predictive_retic` into
`/config/custom_components/`, restart HA, and follow steps 3–6.

## Dashboard

- **Overview:** prominent per-zone predicted runtime cards, seven-day weather outlook with condition icons, temperatures and rainfall, source availability, current averaged moisture, measured seven-day history, no-watering
  projection through the following allowed watering day, estimated drying rate,
  weather-match count, confidence label and suggested minutes per valve.
- **Settings:** assign up to five ordered weather sources, choose average or priority/failover, optional today rain forecast and hourly measured
  rain sensors, optional control interlock and master/pump switch, allowed days,
  start time, moisture areas, probe freshness, settling period, moisture targets,
  zone sequence, runtime limits and provisional gain.
- **Learning data:** import your original hourly `retic_learning.csv` into
  two chosen areas, see recorded valve runs, and export raw records as JSON.

### Multi-source weather

Existing single-weather configurations migrate automatically. Add weather
entities under **Settings → Weather sources** and arrange them in priority order. Select **Save weather sources** to save weather independently of unfinished valve/area edits. The list uses the Home Assistant backend entity catalogue; use **Enter ID** to manually enter a weather entity if necessary. A local status message confirms the save or displays its error.
In **Average** mode, each valid provider contributes equally to each available
temperature, humidity and wind value (with normalized units). In **Priority**
mode, the first valid value for each measurement is used; missing fields and
unavailable entities fall back to the next provider. For forecast intervals,
each source contributes its hourly forecast when available, with daily values
filling missing fields. Condition icons follow the majority vote in average mode
(primary breaks ties) or the first valid condition in priority mode.

The seven-day outlook shows local calendar days and high/low estimates where
provided. Hourly-only ranges may represent a partial day. A missing forecast
is shown as unknown, never as a sunny day or zero rainfall. Providers are
queried independently; unsupported forecast types do not fail other providers.
Forecast results older than two hours are not used.

For watering permission, **rain is intentionally not averaged**. The integration
uses the largest valid rainfall total across providers, considering complete
calendar-day or complete 24-hour forecasts from the scheduled start. The optional
today-rain sensor participates in the same conservative comparison. A partial
hourly forecast is not treated as a complete zero-rain forecast; separate
incomplete sources are not stitched together to authorize watering. If no
complete rainfall total or valid configured rain sensor is available, automatic
watering is blocked. Forecasts can still be inaccurate, so retain the existing
interlock and independent hardware safeguards.

### Learning and planning

The integration stores hourly observations independently of the Recorder database.
History is retained for up to 26,352 samples (approximately three years) along
with bounded valve event and run logs. Every available fresh probe in a moisture
area contributes equally. Missing/invalid/stale probes are excluded; a fresh
report can still be an unchanged value, so age is not proof of a new measurement.

Training uses independent approximately 24-hour windows, smoothing endpoints
with three-sample medians. Known irrigation, hourly rainfall, missing data,
probe-set changes, large changes (including possible sensor handling) and gaps
invalidate the affected interval. A 12-hour settling delay is the default.
Old imported rates are ignored and recomputed from the raw observations.
Old aggregate moisture only cannot identify which individual probe failed; rain
events between hourly samples may also be missed.

Weather matching uses temperature, humidity, wind and starting moisture.
Nearby historical examples are weighted by similarity and recency, with robust
outlier rejection. Up to 12 matches are used; if there are too few, a recent
median or configurable fallback is shown. Similar seasonal conditions can use
last year's retained samples. Forecast-aligned rolling weather averages drive
six-hour projection steps, using current conditions where future data is absent.
This is an empirical model, not a calibrated soil water balance; no speculative
rainfall-to-moisture conversion is applied.

The projected loss before the following allowed watering window sets a target.
Estimated moisture deficit divided by the configured gain (percentage points per
minute), bounded by the zone's minimum/maximum minutes, gives a proposed runtime.
No deficit means zero minutes. The overview shows the estimated moisture-driven runtime separately from the rain/learning-eligible preview, so a blocked watering window does not hide the prediction. A missing moisture reading is shown as unknown rather than zero. All existing control checks remain in the scheduler; the preview is not a command to open valves. All zones assigned to an area use its model; each
zone controls its own valve with its own gain and limits. Initial gains and
moisture targets are **not calibrated**. The gain is currently manually
configured, not self-learned: shared probes cannot identify each valve's
individual response. The drying model does adapt as new observations arrive.

Open **Learning data**, select the front/backyard moisture areas, choose the CSV file or paste its full contents, then select **Import and retrain**. The import shows progress and reports added, duplicate, invalid and out-of-retention rows. No weather-provider refresh is required to retrain after import. If a browser or app cannot open the file picker, use the paste box.

The old CSV import accepts its original header, including timestamp, temperature,
humidity, wind_speed, front_moisture, backyard_moisture, front_watering and
backyard_watering, or headerless rows in the original ten-column order. Missing weather columns are permitted. Local timestamps without a timezone are interpreted in Home Assistant’s configured timezone. Unknown watering flags do not qualify as confirmed off. Old drying-rate columns are ignored. Legacy zero moisture and
all-zero weather are treated as ambiguous missing data. Duplicate UTC hour
buckets are skipped. Keep your original CSV as a backup.

## Automatic watering and safeguards

Automatic control is optional and **disabled by default**. A zone needs at least
three accepted training intervals before the integration will actuate it.
Test monitoring first; use the integration's suggested runtime alongside your
existing irrigation system until it is credible. Do not run two schedulers.

- Set eligible watering days and a specific start time (default Wed/Sat, 06:30).
  Ensure these settings meet your local watering restrictions and seasonal bans.
- The rain check fails closed when unknown or at/above the chosen threshold.
- Before irrigating, the integration requires all mapped valves and any master
  to report off and checks the optional control permission entity is on.
- Valves run sequentially in list order. An optional master starts after the
  zone valve and stops before the zone valve; confirm this sequence suits the
  plumbing and hardware. Leave master blank if it is not required.
- During a run, the interlock and all mapped switch feedback are checked
  periodically. Individual runtime is capped at 30 minutes, combined scheduled
  runtime at 120 minutes. OFF is verified and retried. Shutdown failure blocks
  future scheduled runs. Interrupted owned switches are tracked persistently and
  stopped on integration startup.
- The dashboard Stop button only stops integration-owned valves, not unrelated
  manual or external automation runs.
- No catch-up runs after restart. Existing HA hardware off-on-startup safeguards
  can remain active. Use independent relay auto-off/watchdog limits; software
  cannot promise shutdown after a network outage, process crash or hardware fault.

Before enabling: verify physical valve and master wiring, test independent relay
timeouts and a hardware off path, disable the old scheduled automation, and
confirm the control permission includes any required seasonal lockout. If you
remove a probe for maintenance, return it to its normal position; the training
filters reject many abrupt changes but cannot identify all bad data.

## Development

```bash
python -m unittest discover -s tests -v
python -m compileall -q custom_components
node --check custom_components/predictive_retic/www/panel.js
node tests/test_panel_weather.mjs
node tests/test_panel_runtime.mjs
```

Open issues for installation errors, calibration feedback and requested
improvements. The current release intentionally exposes a dashboard rather than
creating dozens of additional Home Assistant entities.
