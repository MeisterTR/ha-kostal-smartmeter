<p align="center">
  <img src="docs/banner.png" width="100%" alt="MeisterTR: Keine Probleme, sondern Lösungen.">
</p>

<p align="center">
  <img src="custom_components/ksem/brand/icon@2x.png" width="150" alt="Icon: Zählerskala mit Blitz als Zeiger">
</p>

<h1 align="center">Kostal Smartmeter für Home Assistant</h1>

<p align="center">
  <b>KOSTAL Smart Energy Meter und ENECTOR-Wallbox lokal in Home Assistant.</b><br>
  Netzbezug, PV, Batterie und Hausverbrauch ablesen, die Wallbox steuern. Ohne Cloud.
</p>

<p align="center">
  <a href="https://github.com/MeisterTR/ha-kostal-smartmeter/releases"><img src="https://img.shields.io/github/v/release/MeisterTR/ha-kostal-smartmeter?label=Version" alt="Neueste Version"></a>
  <a href="https://github.com/MeisterTR/ha-kostal-smartmeter/actions/workflows/validate.yml"><img src="https://img.shields.io/github/actions/workflow/status/MeisterTR/ha-kostal-smartmeter/validate.yml?branch=main&label=Tests" alt="Tests"></a>
  <img src="https://img.shields.io/badge/Home_Assistant-ab_2025.2-41BDF5" alt="Home Assistant ab 2025.2">
  <img src="https://img.shields.io/badge/HACS-Default-41BDF5" alt="HACS: Default Repository">
  <a href="LICENSE"><img src="https://img.shields.io/badge/Lizenz-MIT-blue" alt="Lizenz: MIT"></a>
</p>

<p align="center">
  <a href="https://www.paypal.com/paypalme/MeisterTR"><img src="https://img.shields.io/badge/%E2%98%95_Buy_me_a_coffee-PayPal-FFB02E?style=for-the-badge" alt="Buy me a coffee über PayPal"></a>
</p>

<p align="center"><b>Deutsch</b> · <a href="README.en.md">English</a></p>

## Inhalt

**Auf dieser Seite**

- [Was es kann](#was-es-kann)
- [Passt es zu meinem Gerät?](#passt-es-zu-meinem-gerät)
- [In drei Schritten einrichten](#in-drei-schritten-einrichten)
- [Update von 0.4.0](#update-von-040)
- [Sicherheit](#sicherheit)
- [So hängt alles zusammen](#so-hängt-alles-zusammen)
- [Mitgemacht haben](#mitgemacht-haben)
- [Kaffee ausgeben](#kaffee-ausgeben)
- [Lizenz](#lizenz)

**Ausführliche Anleitungen**

| Seite | Darum geht es |
|---|---|
| [Einrichten](docs/Einrichtung.md) | Installation, KSEM vorbereiten, Passwort oder IP ändern, entfernen |
| [Entitäten](docs/Entitaeten.md) | alle Sensoren und Bedienelemente, ihre Zustände und Grenzen |
| [Beispiele](docs/Beispiele.md) | fertige Automationen und der Ladeplan |
| [Fehlersuche](docs/Fehlersuche.md) | häufige Probleme und Fehlercodes der Wallbox |
| [Entwicklung](docs/Entwicklung.md) | Tests ausführen, Aufbau des Codes |
| [KSEM-API](api.md) | die inoffizielle Schnittstelle des KSEM |
| [Änderungen](CHANGELOG.md) | was sich in welcher Version geändert hat |

## Was es kann

| | |
|---|---|
| **Zähler** | Bezug und Einspeisung als Leistung und Energie, auch je Phase, passend für das Energie-Dashboard |
| **Haus** | PV-Leistung, Batterie, Ladestand, Hausverbrauch aufgeteilt nach PV, Batterie und Netz |
| **Wallbox** | Ladeleistung, Strom je Phase, geladene Energie, Ladedauer, Status, Fehlercode |
| **Fahrzeug** | eingesteckt und lädt, als eigene Sensoren für Automationen |
| **Steuern** | Lademodus, Pause, Phasenumschaltung, Batterienutzung, Solar-Plus-Werte |
| **Ladeplan** | Wochenplan im KSEM per Aktion setzen und löschen, zum Beispiel für günstige Stunden |
| **Ohne Wallbox** | der Zähler läuft auch allein, ohne Fehler im Protokoll |

Ein KSEM im selben Netz wird meist von selbst gefunden. Alle Einzelheiten stehen unter [Entitäten](docs/Entitaeten.md).

## Passt es zu meinem Gerät?

| Gerät | Stand |
|---|---|
| KOSTAL Smart Energy Meter **G2** | mit Firmware 2.8.1 im Fork von [@nbrass](https://github.com/nbrass) getestet |
| KOSTAL Smart Energy Meter, **erste Generation** (`hw0100`) | Lesen, Lademodus, Phasenumschaltung und Batterienutzung mit 2.2.0 an einem Gerät geprüft, ohne Wallbox am KSEM |
| KOSTAL **ENECTOR AC 3.7/11** (G1) | getestet, per RS485 am KSEM. Die Lademodi brauchen den Aktivierungscode *KOSTAL Wallbox ENECTOR G1* |
| KOSTAL **ENECTOR AC G2** | nicht getestet, per LAN am KSEM |
| Wallboxen anderer Hersteller | werden nicht unterstützt |

Die Wallbox wird immer **über den KSEM** gelesen und gesteuert, nie direkt.

## In drei Schritten einrichten

1. **KSEM vorbereiten:** in seiner Weboberfläche unter *Modbus-Einstellungen → Modbus TCP* den Slave einschalten, die Verschlüsselung (TLS) **aus** lassen.
2. **Integration installieren:** im Marketplace von Home Assistant (vor 2026.11: HACS) nach **Kostal Smartmeter** suchen, herunterladen und Home Assistant neu starten. Oder direkt öffnen:

   [![Repository in Home Assistant öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MeisterTR&repository=ha-kostal-smartmeter&category=Integration)
3. **Einrichten:** *Einstellungen → Geräte & Dienste*, den gefundenen KSEM wählen oder *Integration hinzufügen → Kostal Smartmeter*. Gebraucht wird das Passwort der KSEM-Weboberfläche.

Mit mehr Details: [Einrichten](docs/Einrichtung.md).

## Update von 0.4.0

> [!IMPORTANT]
> Entitäts-IDs und Verlauf bleiben erhalten. Automationen, die **Zustände der Wallbox** vergleichen, müssen aber angepasst werden:
> - **Lademodus:** `Lock Mode` → `lock`, `Power Mode` → `power`, `Solar Pure Mode` → `solar_pure`, `Solar Plus Mode` → `solar_plus`
> - **Phasenumschaltung:** `3 Phasen` → `three_phases`, `1 Phase` → `one_phase`, `Automatisch` → `automatic`
> - **Wallbox-Status:** zum Beispiel `Ladend` → `charging`, `Verbunden` → `connected`, `Offline` → `no_vehicle`
> - **Min. Ladeleistung** ist jetzt eine Auswahl mit vier Stufen statt einer Zahl.
>
> In der Oberfläche stehen weiter übersetzte Namen. Alle Änderungen: [CHANGELOG](CHANGELOG.md).

## Sicherheit

> [!WARNING]
> **Inoffizielle Integration, nicht von KOSTAL. Nutzung auf eigene Gefahr, ohne Gewähr.**
> - **Phasenumschaltung:** Laut KOSTAL vertragen manche Fahrzeuge das Umschalten während des Ladens nicht und können Schaden nehmen. Vor *Automatisch* beim Fahrzeughersteller nachfragen.
> - Der KSEM spricht nur unverschlüsseltes HTTP und Modbus. Er gehört ins Heimnetz, nicht ins Internet.
> - Die Integration ersetzt keinen Überlastschutz. Die Grenzwerte gehören in den KSEM.

## So hängt alles zusammen

```mermaid
flowchart LR
    NETZ["Netzanschluss"] --- KSEM["KOSTAL Smart Energy Meter"]
    WR["Wechselrichter, Batterie"] --- KSEM
    KSEM <--> WB["ENECTOR-Wallbox"]
    KSEM -->|"Modbus TCP, alle 10 s"| HA["Home Assistant"]
    KSEM <-->|"REST, alle 30 s"| HA
    KSEM -->|"WebSocket, Lademodus sofort"| HA
```

## Mitgemacht haben

Version 2.2.0 führt die Arbeit aus mehreren Forks zusammen. Danke an:

- [@nbrass](https://github.com/nbrass): große Überarbeitung mit Tests, Übersetzungen und Anpassung an Firmware 2.8.1
- [@HenrikSte](https://github.com/HenrikSte): EVSE-Status, Ströme je Phase, Ladedauer
- [@jhaake2308](https://github.com/jhaake2308): Schnittstelle für das zeitbasierte Laden
- [@enra64](https://github.com/enra64): Phasenumschaltung, die wirklich umschaltet
- [@majestro84](https://github.com/majestro84): Ladepause und korrektes Lesen der Modbus-Blöcke
- [@nightrunner59](https://github.com/nightrunner59) und [@SAY-5](https://github.com/SAY-5): Korrekturen für neue Home-Assistant-Versionen und fehlende Werte

## Kaffee ausgeben

Die Integration ist kostenlos und bleibt es. Wenn sie dir hilft, freue ich mich über einen Kaffee:

[![Buy me a coffee über PayPal](https://img.shields.io/badge/%E2%98%95_Buy_me_a_coffee-PayPal-FFB02E?style=for-the-badge)](https://www.paypal.com/paypalme/MeisterTR)

## Lizenz

MIT, siehe [LICENSE](LICENSE). KOSTAL und ENECTOR sind Marken der KOSTAL-Gruppe, das Icon ist kein KOSTAL-Logo.
