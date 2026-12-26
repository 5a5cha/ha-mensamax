# Grundlagen: Home-Assistant-Integrationen entwickeln

Stand 26.12.2026, Home Assistant 2026.12.3. Quelle ist die offizielle Doku unter
<https://contributors.home-assistant.io>. Sie ist aktueller als viele ältere Anleitungen und
Beispielprojekte.

## Was sich zuletzt geändert hat

| Neu | Folge für uns |
| --- | --- |
| [HA Core nimmt seit 01.12.2026 keine neuen Integrationen mehr an](https://contributors.home-assistant.io/blog/2026/12/01/new-integrations-go-to-the-marketplace/) | Ziel ist der Marketplace, der seit 2026.11 in HA eingebaut ist |
| [Quality Scale vergibt für eigene Integrationen keine Stufen](https://contributors.home-assistant.io/marketplace/guides/integrations/) | Die Regeln sind unser Maßstab, eine Stufe geben wir nicht an |
| [Offizielles Testpaket `pytest-homeassistant`](https://contributors.home-assistant.io/marketplace/guides/testing/) | Ersetzt `pytest-homeassistant-custom-component`; Version 2026.12.3 passt genau zu HA 2026.12.3 |
| [Kein `strings.json` in eigenen Integrationen](https://contributors.home-assistant.io/core/integrations/translations/) | Nur `translations/en.json` (vollständig) und `de.json`, ohne `[%key:…%]`-Verweise |
| Probatio ersetzt voluptuous (seit 2026.9) | Formulare mit `probatio` bauen |
| [Setup-Funktionen geben `None` zurück](https://contributors.home-assistant.io/core/integrations/config-entries/) | Fehler über Ausnahmen melden, nicht über `False` |
| [Eigene Logos im Ordner `brand/`](https://contributors.home-assistant.io/marketplace/guides/integrations/) | Kein Eintrag im Brands-Repo nötig; keine HA-Logos verwenden |

## Aufbau des Repos

```text
custom_components/<domain>/
├── __init__.py        Einrichten und Entladen
├── manifest.json      Beschreibung der Integration
├── api.py             Portal-Client, ohne HA-Importe
├── config_flow.py     Einrichtung, Reauth, Neukonfiguration
├── coordinator.py     Abruf und Fehlerbehandlung
├── entity.py          gemeinsame Basisklasse
├── sensor.py
├── diagnostics.py
├── icons.json
├── brand/icon.png
└── translations/{en,de}.json
tests/
hacs.json
LICENSE
README.md
```

Ein Repo enthält genau eine Integration. Der Marketplace installiert nur den Ordner unter
`custom_components/`.

**`manifest.json`:** `domain`, `name`, `version`, `documentation`, `issue_tracker` und `codeowners`
sind für den Katalog Pflicht. Dazu bei uns `config_flow`, `integration_type: service`,
`iot_class: cloud_polling`, `connectivity: ["cloud"]` und `categories`.

**Domain:** nicht mehr änderbar. Der Marketplace verweigert zwei Repos mit derselben Domain.

**Bibliothek:** Core verlangt den Protokollteil als eigenes PyPI-Paket. Für eigene Integrationen ist
das keine Bedingung des Katalogs. Wir halten `api.py` frei von HA-Importen, damit man es später
auslagern kann.

## Zugangsdaten

Offizielle Vorgabe im [Sicherheitsleitfaden](https://contributors.home-assistant.io/security/guides/integrations/):

- Zugangsdaten gehören in `data` des Config Entry, nicht in `options`.
- Funktionieren sie nicht mehr, fragt der Reauth-Ablauf nach neuen.
- Diagnosen mit `async_redact_data` schwärzen, auch Namen und Kennungen.
- Keine Geheimnisse ins Log.
- Zertifikatsprüfung bleibt an.

HA verschlüsselt diese Daten nicht. Das ist bei allen Integrationen so: In HA 2026.12.3 nutzen 278
von 1022 Einrichtungsdialogen im Core ein Passwortfeld, darunter mit „Platinum“ bewertete
Cloud-Dienste wie Bring! und Ohme. Eine eigene Verschlüsselung ist nicht vorgesehen. Zum Thema gibt
es [ein offenes Core-Issue](https://github.com/home-assistant/core/issues/191977), das nur die
Dateirechte betrifft.

## Einrichtung (Config Flow)

- Einrichtung nur über die Oberfläche. Die Verbindung wird vor dem Speichern getestet.
- Eindeutige Kennung setzen, damit derselbe Zugang nicht doppelt angelegt wird.
- **Reauth:** startet HA, wenn die Anmeldung scheitert. **Neukonfiguration:** startet der Nutzer
  selbst, etwa nach einem Passwortwechsel. Beide prüfen, dass es dasselbe Konto ist.
- Subentries unterstützen [kein Reauth](https://contributors.home-assistant.io/core/integrations/subentries/).
  Getrennte Konten brauchen deshalb getrennte Config Entries.

## Daten abrufen

Ein [`DataUpdateCoordinator`](https://contributors.home-assistant.io/core/integrations/fetching-data/)
je Config Entry holt alles in einem Durchgang. Er liegt in `entry.runtime_data`.

| Lage | Ausnahme | Wirkung |
| --- | --- | --- |
| Portal nicht erreichbar | `UpdateFailedUnreachable` | Entitäten nicht verfügbar, eine Logzeile, nächster Versuch im normalen Takt |
| Antwort unbrauchbar | `UpdateFailed` | wie oben, aber als Fehler im Log |
| Zugangsdaten abgelehnt | `ConfigEntryAuthFailed` | Abruf stoppt, HA fragt nach neuen Daten |

HA verteilt normalerweise eine gemeinsame HTTP-Sitzung. Bei Anmeldung über Cookies ist eine eigene
Sitzung (`async_create_clientsession`) vorgesehen.

## Entitäten

- Stabile `unique_id`, `has_entity_name = True`, Zuordnung zu einem Gerät.
- Namen, Zustände, Fehler und Icons über Übersetzungsschlüssel, nicht im Code.
- Feste Zustandslisten als Sensor mit Geräteklasse `enum`.
- Attribute nur für Angaben, die den Zustand erklären.
- `unavailable`: Abruf gescheitert. `unknown`: Abruf klappt, dieser Wert fehlt. Alte Werte nicht
  weiter anzeigen ([Regel](https://contributors.home-assistant.io/core/quality-scale/entity-unavailable/)).
- `PARALLEL_UPDATES = 0` bei reinen Lese-Sensoren mit Coordinator.

## Tests

- `pytest-homeassistant` in derselben Version wie das Ziel-HA, Python ab 3.14.2.
- Über die HA-Schnittstellen testen (Config Entry einrichten, Zustände prüfen), nicht interne
  Funktionen von HA nachbauen.
- Config Flow vollständig abdecken, auch die Erholung nach Fehlern. Je Modul über 95 % Abdeckung.
- Diagnose per Snapshot testen, damit eine fehlende Schwärzung auffällt.

## Quality Scale: unsere Prüfliste

[54 Regeln](https://contributors.home-assistant.io/core/quality-scale/rules/). Für uns gelten:

- **Bronze:** appropriate-polling, brands (als `brand/`), common-modules, config-flow,
  config-flow-test-coverage, docs-high-level-description, docs-installation-instructions,
  docs-removal-instructions, entity-unique-id, has-entity-name, runtime-data,
  test-before-configure, test-before-setup, unique-config-entry
- **Silber:** config-entry-unloading, docs-installation-parameters, entity-unavailable,
  integration-owner, log-when-unavailable, parallel-updates, reauthentication-flow, test-coverage
- **Gold:** devices, diagnostics, docs-data-update, docs-examples, docs-known-limitations,
  docs-supported-devices (bei uns: Portale), docs-supported-functions, docs-troubleshooting,
  docs-use-cases, entity-device-class, entity-translations, exception-translations,
  icon-translations, reconfiguration-flow
- **Platin:** inject-websession, strict-typing

**Entfällt:** alle Regeln zu Aktionen, Auslösern und Bedingungen (haben wir nicht), discovery und
discovery-update-info (Cloud-Dienst), dynamic-devices und stale-devices (ein festes Gerät je
Eintrag), entity-event-setup (Coordinator), docs-configuration-parameters (keine Optionen),
dependency-transparency und async-dependency (keine Abhängigkeit). entity-category,
entity-disabled-by-default und repair-issues prüfen wir erst, wenn es einen Anlass gibt.

## Veröffentlichen

1. GitHub-Repo mit Beschreibung, Themen, aktivierten Issues, README und erkannter Lizenz.
2. Bei jedem Push `hassfest` und `hacs/action` laufen lassen, ohne übersprungene Prüfungen.
3. GitHub-Release veröffentlichen; Tag und `version` im Manifest sind gleich.
4. Ab dann per Link im Marketplace installierbar.
5. Für den Katalog ein Pull Request an `hacs/default`. Die
   [Doku](https://contributors.home-assistant.io/marketplace/guides/catalog/) nennt Monate Wartezeit.

Danach gegen die HA-Beta testen. Änderungen an Schnittstellen kündigt HA in der Regel zwölf Monate
vorher an.
