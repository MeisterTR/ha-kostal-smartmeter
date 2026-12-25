# Entwicklung

[← Zurück zur Übersicht](../README.md)

Gebraucht wird Python 3.14 unter Linux, macOS oder WSL.

```bash
python3.14 -m venv .venv
.venv/bin/pip install -r requirements_test.txt
.venv/bin/ruff check custom_components tests
.venv/bin/ruff format --check custom_components tests
.venv/bin/pytest --cov=custom_components/ksem --cov-branch
```

- **Kein Gerät nötig:** REST, Modbus und WebSocket werden in den Tests nachgebildet.
- **Snapshots:** Die Eigenschaften der Entitäten liegen in `tests/snapshots/`. Nach einer gewollten Änderung `pytest --snapshot-update` ausführen und den Unterschied durchsehen.
- **Prüfung auf GitHub:** Bei jedem Push laufen hassfest, die HACS-Prüfung, ruff und die Tests. Unter 95 % Abdeckung schlagen sie fehl.
- **Version:** Der Release-Workflow trägt den Tag in `manifest.json` ein und hängt `ksem.zip` an.

| Datei | Aufgabe |
|---|---|
| `api.py` | REST-Aufrufe und Anmeldung |
| `modbus_helper.py`, `modbus_map.py` | Modbus lesen, Liste der Register |
| `coordinator.py` | regelmäßiges Abfragen |
| `select.py` | Lademodus samt WebSocket, Phasen, Mindestladeleistung |
| `services.py` | Aktionen für den Ladeplan |

Das Icon ist in `assets/icon.svg` gezeichnet und nach `custom_components/ksem/brand/` exportiert.
