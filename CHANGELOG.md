# Änderungen

## 2.2.1

### Behoben

- Das Passwort wird beim Einrichten, bei der erneuten Anmeldung und beim Ändern der Zugangsdaten verdeckt eingegeben.
- Solange der KSEM die Solar-Plus-Werte noch nicht gemeldet hat, wird kein Lademodus mehr gesetzt. Bisher wurden dann 100 % und 30 % geschrieben und die eigenen Werte im KSEM überschrieben. Das gilt auch für `ksem.clear_timebased_charge`, der Wochenplan bleibt in dem Fall unverändert.

## 2.2.0

Die Nummer springt von 0.4.0 auf 2.2.0, damit sie über der aller Forks liegt.

Führt die sinnvollen Änderungen aus den Forks von @nbrass, @HenrikSte, @jhaake2308, @enra64, @nightrunner59, @majestro84 und @SAY-5 zusammen. Entitäts-IDs und Verlauf bleiben erhalten.

### Beim Update beachten

- **Zustände und Optionen sind jetzt Schlüssel.** Automationen, die sie vergleichen oder setzen, brauchen die neuen Werte. In der Oberfläche stehen weiter übersetzte Namen.
  - Lademodus: `Lock Mode` → `lock`, `Power Mode` → `power`, `Solar Pure Mode` → `solar_pure`, `Solar Plus Mode` → `solar_plus`
  - Phasenumschaltung: `3 Phasen` → `three_phases`, `1 Phase` → `one_phase`, `Automatisch` → `automatic`
  - Status: zum Beispiel `Ladend` → `charging`, `Verbunden` → `connected`, `Offline` → `no_vehicle`
- **Mindestladeleistung ist eine Auswahl** mit den vier Stufen des KSEM. Die alte Zahl-Entität wird entfernt.
- **Laden pausieren** ist nur noch an, wenn von Hand pausiert wurde. Andere Pausen zeigt der EVSE-Status.
- Mindestladeleistung und Min. PV-Leistung lassen sich nur im Modus Solar Plus ändern.
- Wallbox-Sensoren hängen am Wallbox-Gerät und werden nur angelegt, wenn der KSEM eine Wallbox kennt.
- Benötigt Home Assistant 2025.2 oder neuer.

### Neu

- Sensoren für Fahrzeug verbunden, Lädt, EVSE-Status, Fehlercode, Ladedauer und Ladestrom je Phase
- Aktionen `ksem.set_timebased_charge` und `ksem.clear_timebased_charge` für den Wochenplan im KSEM
- KSEM wird im Netz gefunden, neues Passwort und neue Adresse ohne Löschen der Integration
- Diagnose zum Herunterladen, ohne Passwort und Seriennummern
- Deutsche und englische Namen, eigenes Icon
- Automatische Tests, `hacs.json` (#40)

### Behoben

- Unplausible oder feststehende Werte, etwa bei der Batterie (#11, #31): Beim Lesen in Blöcken waren Register verschoben.
- Fehlermeldungen ohne Kostal-Wallbox (#12, #24, #34)
- Modbus-Fehler mit neueren pymodbus-Versionen (#23)
- Batterienutzung wirkte ab KSEM-Firmware 2.8.1 nicht mehr.
- Eine Änderung der Solar-Plus-Werte direkt nach dem Start konnte das Laden sperren.
- Ist der KSEM nicht erreichbar, werden die Werte nicht verfügbar statt stehen zu bleiben.
- Ladeleistung je Phase aus der REST-Schnittstelle war um den Faktor 1000 zu hoch.

### Weniger Last auf dem KSEM

- Benachbarte Register werden zusammen gelesen: rund 30 statt 90 Anfragen alle 10 s.
- Selten gebrauchte Entitäten sind bei neuen Installationen ausgeschaltet.

### Noch nicht an einem Gerät geprüft

- Der Ladeplan, das Pausieren und die Solar-Plus-Werte an einem KSEM der ersten Generation. Lesen, Lademodus, Batterienutzung und Phasenumschaltung sind an so einem Gerät (`hw0100`) geprüft, ohne Wallbox am KSEM.
- ENECTOR AC G2

Ältere Versionen: [Releases](https://github.com/MeisterTR/ha-kostal-smartmeter/releases)
