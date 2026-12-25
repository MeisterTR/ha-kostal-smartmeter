# Beispiele

[← Zurück zur Übersicht](../README.md)

Die Entitäts-IDs sind Beispiele. Die richtigen stehen auf der Geräteseite.

## Nachricht, wenn das Auto eingesteckt wird

```yaml
alias: Auto eingesteckt
triggers:
  - trigger: state
    entity_id: binary_sensor.wallbox_fahrzeug_verbunden
    from: "off"
    to: "on"
actions:
  - action: notify.mobile_app_mein_handy
    data:
      title: Auto eingesteckt
      message: "Lademodus: {{ state_translated('select.wallbox_lademodus') }}"
```

## Tagsüber Sonne, nachts volle Leistung

```yaml
alias: Lademodus nach Uhrzeit
triggers:
  - trigger: time
    at: "07:00:00"
    id: solar_pure
  - trigger: time
    at: "20:00:00"
    id: power
actions:
  - action: select.select_option
    target:
      entity_id: select.wallbox_lademodus
    data:
      option: "{{ trigger.id }}"
```

## Ladeplan für günstige Stunden

Werktags von 22 bis 5 Uhr volle Leistung, am Wochenende von 10 bis 16 Uhr nur mit Sonne:

```yaml
action: ksem.set_timebased_charge
data:
  windows:
    - weekday: [mon, tue, wed, thu, fri]
      start: "22:00"
      end: "05:00"
      mode: power
    - weekday: [sat, sun]
      start: "10:00"
      end: "16:00"
      mode: solar_pure
```

Plan wieder löschen, danach steht die Wallbox auf Lock Mode:

```yaml
action: ksem.clear_timebased_charge
```
