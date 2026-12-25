# Entitäten

[← Zurück zur Übersicht](../README.md)

- [Smartmeter](#smartmeter)
- [Wallbox: Werte](#wallbox-werte)
- [Wallbox: Bedienen](#wallbox-bedienen)
- [Solar Plus](#solar-plus)
- [Batterienutzung](#batterienutzung)
- [Ladeplan](#ladeplan)
- [Grenzen](#grenzen)

Es gibt ein Gerät **Smartmeter** und, wenn der KSEM eine Wallbox kennt, ein zweites Gerät mit ihrem Namen aus dem KSEM. Modbus-Werte kommen alle 10 s, REST-Werte alle 30 s, Lademodus und Solar-Plus-Werte schickt der KSEM sofort.

Zustände und Optionen sind in Automationen **Schlüssel** wie `charging` oder `solar_pure`. In der Oberfläche stehen sie übersetzt.

## Smartmeter

| Entität | Hinweis |
|---|---|
| Wirkleistung Bezug, Einspeisung | Momentanwerte am Netzanschluss |
| Wirkenergie Bezug, Einspeisung | Zählerstände, passend für das Energie-Dashboard |
| Netzleistung gesamt | Saldo am Netzanschluss |
| Hausverbrauch, davon aus PV, Batterie, Netz | vom KSEM berechnet |
| Summe PV-Leistung, Batterie Laden/Entladen, Wechselrichter AC | Summen aller Wechselrichter am KSEM |
| Ladezustand System | Ladestand der Batterie |
| Summe Wallbox-Ladeleistung, davon aus PV, Batterie, Netz | vom KSEM berechnet |

Bei neuen Installationen **ausgeschaltet** angelegt und auf der Geräteseite einschaltbar: Werte je Phase, Blind- und Scheinleistung samt Energie, Leistungsfaktor, Netzfrequenz, CPU und Speicher des KSEM.

## Wallbox: Werte

| Entität | Hinweis |
|---|---|
| Fahrzeug verbunden | an, solange ein Fahrzeug steckt. Unbekannt, wenn der KSEM die Wallbox nicht erreicht |
| Lädt | an, solange geladen wird |
| Status | `no_vehicle`, `connected`, `paused`, `probing`, `charging`, `communication_error`, `service_mode`, `unknown` |
| EVSE-Status | genauer als *Status*, zum Beispiel `paused_control`, `paused_manual`, `paused_lock_mode`, `finished_charging_enabled` |
| Ladeleistung, Ladestrom je Phase | per Modbus |
| Geladene Energie, Ladedauer | des aktuellen Ladevorgangs |
| Verfügbare Ladeleistung | Einzelheiten zur Abregelung als Attribute |
| Fehlercode | `0` heißt kein Fehler, sonst siehe [Fehlersuche](Fehlersuche.md#fehlercodes-der-wallbox) |

Die *Ladeleistung L1/L2/L3* aus der REST-Schnittstelle ist ausgeschaltet angelegt. Sie blieb im Test beim Laden im Power Mode auf 0 W, der Ladestrom je Phase ist verlässlicher.

## Wallbox: Bedienen

| Entität | Werte |
|---|---|
| Lademodus | `lock`, `power`, `solar_pure`, `solar_plus` |
| Laden pausieren | an, solange **du** pausiert hast. Eine Pause durch die Regelung zeigt der *EVSE-Status* |
| Phasenumschaltung | `three_phases`, `one_phase`, `automatic`. Das Laden setzt dafür etwa 3 Minuten aus |
| Batterienutzung bei PV | siehe [Batterienutzung](#batterienutzung) |
| Mindestladeleistung | `minimum`, `percent_50`, `percent_75`, `maximum` |
| Min. PV-Leistung | 0 bis 100 % in Zehnerschritten |

> [!WARNING]
> Laut KOSTAL vertragen manche Fahrzeuge eine Phasenumschaltung während des Ladens nicht und können Schaden nehmen. Vor `automatic` beim Fahrzeughersteller nachfragen.

Wer den Lademodus wählt, beendet damit den Time Mode und die Tarifsteuerung des KSEM, genau wie in dessen Weboberfläche.

## Solar Plus

*Mindestladeleistung* und *Min. PV-Leistung* gelten nur im Modus Solar Plus und lassen sich nur dort ändern. Sonst kommt eine Fehlermeldung, weil der KSEM die Werte in anderen Modi verwirft. Angezeigt werden sie in jedem Lademodus, solange der KSEM die Wallbox erreicht.

## Batterienutzung

Der Schalter legt fest, ob die Wallbox die Hausbatterie mitbenutzen darf.

- In der Regel wirkt er nur im Modus **Solar Pure**.
- In allen Modi wirkt er laut KOSTAL mit einem PLENTICORE G3 ab Firmware 03.06. Im Geräte-Manager des KSEM muss der Wechselrichter dann als G3 angelegt und *Wechselrichter begrenzen* eingeschaltet sein.
- Steht die Batterie in der Prioritätenliste des KSEM vor der Wallbox, ist die Einstellung gesperrt. Einschalten ergibt dann eine Fehlermeldung.

## Ladeplan

Zwei Aktionen schreiben den Wochenplan für das **zeitbasierte Laden** direkt in den KSEM. Er arbeitet ihn auch ab, wenn Home Assistant nicht läuft.

| Aktion | Wirkung |
|---|---|
| `ksem.set_timebased_charge` | ersetzt den ganzen Plan und schaltet ihn ein |
| `ksem.clear_timebased_charge` | löscht den Plan und setzt den Lademodus auf **Lock Mode** |

Jedes Fenster in `windows` hat:

| Feld | Inhalt |
|---|---|
| `start`, `end` | volle Stunden wie `"22:00"`. Über Mitternacht ist erlaubt, gleiche Zeiten bedeuten 24 Stunden |
| `weekday` | Liste aus `mon` bis `sun`, ohne Angabe jeden Tag |
| `mode` | `power` (Standard), `solar_pure` oder `solar_plus` |

Überschneiden sich Fenster, gilt das spätere in der Liste. Ein Beispiel steht unter [Beispiele](Beispiele.md#ladeplan-für-günstige-stunden).

> [!NOTE]
> Der Ladeplan ist nur mit nachgebildeten Antworten getestet, noch nicht an einem echten KSEM. Nach dem ersten Setzen den Plan in der KSEM-Weboberfläche prüfen.

## Grenzen

- Nur die **erste** Wallbox des KSEM bekommt Entitäten.
- Ihre Modbus-Werte liegen ab Register 49152. Nach einem Tausch oder mit zweiter Wallbox kann dort eine andere stehen, siehe [Fehlersuche](Fehlersuche.md).
- Modbus mit TLS (Port 802) wird nicht unterstützt.
- *Time Mode* lässt sich nicht als Lademodus wählen. Läuft er, zeigt die Auswahl den Modus des aktuellen Zeitfensters.
- Die Ladeplan-Aktionen brauchen genau einen eingerichteten KSEM.
- Nach einem Neustart ist der Lademodus unbekannt, bis der KSEM ihn schickt.
