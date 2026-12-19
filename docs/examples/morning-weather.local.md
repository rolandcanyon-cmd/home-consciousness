# Morning report: local settings for this house

Copy to `.claude/local/morning-weather.md` and edit. This file is git-ignored. Settings for the shared sections are described in `.claude/skills/morning-weather/SKILL.md`.

house: My House
recipient: +15551234567          # who gets the report
time_zone: America/Los_Angeles
units: F                         # F or C

## Sections, in report order

1. tempest
   - station_url: https://tempestwx.com/station/<id>/   (or: FunkyGibbon search "tempest", field station_url)
   - label: Roof
2. ambient
   - label_outdoor: Back porch (sheltered)
3. purpleair
4. low-batteries
   - source: ambient
5. local: pool   (see below)
6. inbox

## Local sections

### pool
Describe exactly how this house reads its pool, and when the reading can be trusted. For example:
- Read: `node .claude/scripts/ambient-weather.mjs --json` → `poolTempF`; skip when `poolSensorOffline` is true.
- Line: `🏊 Pool: <t>°`. If offline: `🏊 Pool sensor offline`. Never use another sensor's reading.
- If the pool controller (Shelly, Hayward…) has a pipe probe, it can be the fallback, but only while the pump is running. Give the exact pump-status check, how long it must have run, and the probe read.

### (any other one-house device)
Its read command, the line to print, when to flag it, and what to say when it's unavailable.
