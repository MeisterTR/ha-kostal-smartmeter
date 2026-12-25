# Fehlersuche

[← Zurück zur Übersicht](../README.md)

| Was du siehst | Woran es liegt |
|---|---|
| Alle Zählerwerte sind nicht verfügbar, CPU-Last und Lademodus gehen | Modbus TCP ist aus oder die Verschlüsselung (TLS) an, siehe [KSEM vorbereiten](Einrichtung.md#ksem-vorbereiten) |
| „Ungültige Anmeldung“ beim Einrichten | Gebraucht wird das Passwort der KSEM-Weboberfläche (Benutzer `admin`) |
| Kein Wallbox-Gerät | Der KSEM kennt keine Wallbox. Sie muss zuerst in seiner Weboberfläche eingerichtet sein |
| Status `communication_error`, *Fahrzeug verbunden* ist unbekannt | Der KSEM erreicht die Wallbox nicht. Strom und RS485- oder LAN-Leitung prüfen |
| Wallbox-Werte fehlen oder gehören zu einer anderen Wallbox | In *Modbus-Einstellungen → Modbus-Mapping → Dynamisch* muss die Wallbox bei 49152 beginnen |
| Status `no_vehicle`, der KSEM schreibt „Offline“ | Kein Fehler, es steckt nur kein Fahrzeug |
| Lademodus unbekannt | Normal direkt nach einem Neustart, bis der KSEM ihn schickt |
| Mindestladeleistung lässt sich nicht ändern | Geht nur im Modus Solar Plus |
| Lock Mode geht nicht mehr weg | Laut KOSTAL die Wallbox über ihren Leitungsschutzschalter neu starten |
| Rote LED der Wallbox blinkt | Ausstecken, 20 s warten, wieder einstecken. Eine überhitzte Wallbox abkühlen lassen |

## Fehlercodes der Wallbox

Der Sensor *Fehlercode* zeigt die Ereignis-ID. Die Bedeutungen stammen aus dem ENECTOR-Handbuch, am Gerät wurde bisher nur `0` gesehen.

| Code | Was tun |
|---|---|
| 0 | kein Fehler |
| 2005, 2009 | Fahrzeug ist nicht kompatibel |
| 2010, 2011, 2050–2052, 2414, 2415, 2426 | Laden neu starten. Bei 2011 den Mindestladestrom im KSEM erhöhen (6 bis 16 A) |
| 2100, 2101 | Kabel neu einstecken oder ein anderes probieren |
| 2300–2305 | Netzanschluss von einer Elektrofachkraft prüfen lassen |
| 450, 2001 | Installation von einer Elektrofachkraft prüfen lassen |
| 2323 | Konfiguration prüfen (DIP-Schalter) |
| 13, 21–23, 25, 2416, 2417, 2421, 2422 | KOSTAL-Service anrufen |
| 2, 14–19, 32, 1300, 2008, 33072, 33296 | nichts tun. Bleibt er, KOSTAL-Service anrufen |

## Problem melden

1. Auf der Geräteseite *⋮ → Diagnose herunterladen*. Passwort, Adresse, Seriennummern, MAC und Wallbox-IDs sind darin entfernt.
2. Ein [Issue](https://github.com/MeisterTR/ha-kostal-smartmeter/issues) öffnen, Datei anhängen und Gerät samt Firmware nennen.
