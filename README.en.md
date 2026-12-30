<p align="center">
  <img src="docs/banner.png" width="100%" alt="MeisterTR">
</p>

<p align="center">
  <img src="custom_components/ksem/brand/icon@2x.png" width="150" alt="Icon: meter dial with a lightning bolt as needle">
</p>

<h1 align="center">Kostal Smartmeter for Home Assistant</h1>

<p align="center">
  <b>KOSTAL Smart Energy Meter and ENECTOR wallbox, locally in Home Assistant.</b><br>
  Read grid, PV, battery and home consumption, control the wallbox. No cloud.
</p>

<p align="center">
  <a href="https://www.paypal.com/paypalme/MeisterTR"><img src="https://img.shields.io/badge/%E2%98%95_Buy_me_a_coffee-PayPal-FFB02E?style=for-the-badge" alt="Buy me a coffee via PayPal"></a>
</p>

<p align="center"><a href="README.md">Deutsch</a> · <b>English</b></p>

This page is the short version. The detailed pages in [docs](docs) are in German.

## What it does

| | |
|---|---|
| **Meter** | import and export as power and energy, also per phase, ready for the energy dashboard |
| **Home** | PV power, battery, state of charge, home consumption split into PV, battery and grid |
| **Wallbox** | charging power, current per phase, charged energy, duration, status, error code |
| **Vehicle** | plugged in and charging as binary sensors |
| **Control** | charge mode, pause, phase switching, battery usage, Solar Plus values |
| **Schedule** | set and clear the KSEM's weekly charging schedule with an action |

The wallbox is read and controlled **through the KSEM**. Wallboxes of other makers are not supported; the meter works without a wallbox.

Tested on a KSEM G2 (firmware 2.8.1, in the fork of [@nbrass](https://github.com/nbrass)) with an ENECTOR AC 3.7/11. On a first generation KSEM (`hw0100`) reading, charge mode, phase switching and battery usage are tested, without a wallbox connected to the KSEM. The ENECTOR AC G2 is untested.

## Setup

1. **Prepare the KSEM:** in its web interface under *Modbus settings → Modbus TCP* turn the slave on and leave encryption (TLS) **off**.
2. **Install:** search for **Kostal Smartmeter** in the Home Assistant Marketplace (before 2026.11: HACS), download it and restart Home Assistant. Or open it directly:

   [![Open the repository in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MeisterTR&repository=ha-kostal-smartmeter&category=Integration)
3. **Add it:** under *Settings → Devices & services* pick the discovered KSEM, or *Add integration → Kostal Smartmeter*. You need the password of the KSEM web interface.

Requires Home Assistant 2025.2 or newer.

## Updating from 0.4.0

> [!IMPORTANT]
> Entity IDs and history are kept, but automations that compare **wallbox states** need the new values:
> - **Charge mode:** `lock`, `power`, `solar_pure`, `solar_plus` instead of `Lock Mode` and so on
> - **Phase switching:** `three_phases`, `one_phase`, `automatic`
> - **Wallbox status:** for example `Ladend` → `charging`, `Offline` → `no_vehicle`
> - **Min charging power** is a select with four steps instead of a number.

## Charging schedule

`ksem.set_timebased_charge` replaces the weekly schedule in the KSEM, `ksem.clear_timebased_charge` deletes it and selects **Lock Mode**. Only full hours are possible; a window may cross midnight. The schedule has not been tried on a real KSEM yet, so check it in the KSEM web interface after setting it.

```yaml
action: ksem.set_timebased_charge
data:
  windows:
    - weekday: [mon, tue, wed, thu, fri]
      start: "22:00"
      end: "05:00"
      mode: power
```

## Good to know

> [!WARNING]
> **Unofficial integration, not made by KOSTAL. Use at your own risk.** KOSTAL warns that some vehicles do not support phase switching while charging and may be damaged. Ask the vehicle maker before using `automatic`.

- All Modbus values unavailable: the Modbus TCP slave is off or TLS is on.
- The Solar Plus values can only be changed while Solar Plus Mode is active.
- Only the first wallbox of the KSEM gets entities.
- Modbus with TLS (port 802) is not supported.
- Reporting a problem: *Device page → ⋮ → Download diagnostics* and attach the file to an [issue](https://github.com/MeisterTR/ha-kostal-smartmeter/issues). Password and serial numbers are removed.

Thanks to the authors of the forks that went into 2.2.0, listed in the [German README](README.md#mitgemacht-haben).

## Buy me a coffee

The integration is free and will stay free. If it helps you, I'd be happy about a coffee:

[![Buy me a coffee via PayPal](https://img.shields.io/badge/%E2%98%95_Buy_me_a_coffee-PayPal-FFB02E?style=for-the-badge)](https://www.paypal.com/paypalme/MeisterTR)

## License

MIT, see [LICENSE](LICENSE). KOSTAL and ENECTOR are trademarks of the KOSTAL group; the icon is not a KOSTAL logo.
