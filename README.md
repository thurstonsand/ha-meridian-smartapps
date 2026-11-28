# Meridian SmartApps for Home Assistant

Home Assistant custom integration for utilities running Meridian Cooperative (formerly SEDC) SmartApps mobile portals, starting with True Natural Gas / Coweta-Fayette EMC (`billing.utility.org`).

## What it does

- Authenticates directly against Meridian's mobile SOAP service (`SmartApps2.0/Service.asmx`) without needing the web portal's CAPTCHA.
- Lists each service account on the login and lets you pick which service location to track.
- Polls `ViewBills`, fetches and caches the monthly statement PDFs (`GetPdfInByteFormat`) for every newly posted bill, and parses the structured gas bill breakdown:
  - Meter reads (`begin_read`, `end_read`), CCF used, therm factor, therms used, and price per therm
  - Gas charges, AGL base charge, customer service charge, one-time/other fees, sales tax, and total bill charges
  - Service dates (`service_from` through `service_to`), DDDC factor, rate plan, and expiration date
- Writes **external long-term statistics** directly to Home Assistant's recorder for the **Energy dashboard** (`Gas consumption`):
  - `meridian_smartapps:<account>_usage` (`CCF`, `unit_class="volume"`)
  - `meridian_smartapps:<account>_cost` (`USD`)
  Each posted bill's CCF usage and total charges are distributed evenly across its service days so monthly and daily Energy dashboard charts reflect actual service dates and sum to the exact billed totals.
- Exposes sensors on the service device:
  - **Latest bill usage** (`CCF`, with read/therm/service-period attributes)
  - **Latest bill cost** (`USD`, with full line-item breakdown and rate attributes)
  - **Current balance** (`USD`)
  - **Latest meter reading** (`CCF`, `total_increasing`)
  - **Last poll** and **Latest bill date** (diagnostic)

## Future: fine-grained local meter sensor

The bill reconciliation logic lives in `reconcile.py`, separated from the SOAP client (`meridian/`) and the recorder writer (`writer.py`). Once a local meter reader (e.g. RTL-SDR `rtl_433` / `rtlamr2mqtt` or an ESPHome magnetometer) is added, hourly meter readings can replace the uniform daily allocation while keeping the exact monthly bill true-up intact.

## Development

```sh
mise run check
mise run test
```
