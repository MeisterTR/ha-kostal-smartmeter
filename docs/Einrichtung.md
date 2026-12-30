# Einrichten

[← Zurück zur Übersicht](../README.md)

## KSEM vorbereiten

In der Weboberfläche des KSEM unter *Modbus-Einstellungen → Modbus TCP*:

- Slave **ein**
- Verschlüsselung (TLS) **aus**, sonst antwortet der KSEM nur noch auf Port 802

Die Integration nutzt Port 502 und Geräte-ID 1.

## Installieren

**Über den Marketplace oder HACS** (empfohlen, Updates kommen von selbst):

1. Ab Home Assistant 2026.11 den *Marketplace* öffnen, davor *HACS*.
2. Nach **Kostal Smartmeter** suchen, herunterladen und Home Assistant neu starten.

Wird sie dort nicht gefunden: *⋮ → Benutzerdefinierte Repositories* öffnen und `https://github.com/MeisterTR/ha-kostal-smartmeter` mit dem Typ *Integration* hinzufügen.

**Von Hand:** `ksem.zip` aus dem [neuesten Release](https://github.com/MeisterTR/ha-kostal-smartmeter/releases) laden, den Ordner `ksem` nach `config/custom_components/` kopieren, neu starten.

## Hinzufügen

Ein KSEM im selben Netz meldet sich per Zeroconf und erscheint unter *Einstellungen → Geräte & Dienste* als gefunden. Dann fehlt nur das Passwort. Sonst: *Integration hinzufügen → Kostal Smartmeter*.

| Feld | Inhalt |
|---|---|
| Host | IP-Adresse oder Hostname, zum Beispiel `192.168.1.60` |
| Passwort | Passwort der KSEM-Weboberfläche (Benutzer `admin`) |

## Später ändern

- **Neue IP-Adresse:** Einem gefundenen KSEM folgt Home Assistant selbst. Sonst *⋮ → Neu konfigurieren*.
- **Neues Passwort:** Home Assistant fragt danach, sobald der KSEM das alte ablehnt.
- **Alte Wallbox:** Führt der KSEM sie nicht mehr, lässt sie sich auf ihrer Geräteseite löschen.

## Entfernen

*Einstellungen → Geräte & Dienste → Kostal Smartmeter → ⋮ → Löschen*. Danach die Integration im Marketplace oder in HACS entfernen (oder `custom_components/ksem` löschen) und neu starten.
