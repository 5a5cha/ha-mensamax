# Plan 2: Einrichtung, Abruf und Sensoren

Stand 26.12.2026. Baut auf [Plan 1](plan-01-geruest-client.md) auf. Ergebnis ist eine Integration,
die sich in Home Assistant einrichten lässt und je Kind sieben Sensoren zeigt. Grundlage sind das
[Konzept](konzept.md) und die [HA-Grundlagen](grundlagen-ha-integration.md), nachgelesen für HA
2026.12.3.

Zwei Teile, je ein eigener Branch. Teil B hängt nicht von Teil A ab. Ergebnisse aus Teil A können
aber den Client ändern, deshalb ist A zuerst sinnvoll.

## Teil A: Prüfung am echten Portal

**Bauen darf man das Skript sofort. Ausgeführt wird es erst nach ausdrücklicher Freigabe des
Maintainers und nur gegen die bestätigte Portaladresse.**

Branch `feat/portal-pruefung`, Datei `scripts/check_portal.py`. Nur lesend, nutzt `api.py`.

- Fragt alle Angaben im Terminal des Maintainers ab, das Passwort verdeckt. Keine Übergabe als
  Argument oder Umgebungsvariable, nichts wird gespeichert.
- Gibt nur Aufbau und Ergebnis aus: HTTP-Status, Feldnamen, Datentypen, Format von `datum`, Anzahl
  der Tage je Status. Nie Namen, Kennungen, Gerichte, Token, Cookies oder Antworttexte.
- Höchstens eine Anmeldung je Start, plus die einmalige Wiederholung für den Lastverteiler (siehe
  [Konzept](konzept.md)). Bei Ablehnung endet das Skript.

| Frage | Folge, falls anders als angenommen |
| --- | --- |
| Antwortet das Portal unter genau diesem Hostnamen, ohne Weiterleitung? | Richtigen Hostnamen verwenden; der Client folgt keiner Weiterleitung |
| Funktioniert `/graphql/auth/login`? | Formular-Login planen |
| Was liefert die Planabfrage ohne Anmeldung? | Käme ein Plan ohne Bestellungen, müsste der Client das vor dem Tagesstatus erkennen |
| Welche Felder und Datentypen kommen, welche Zeitzone hat `datum`? | Auswertung und Testdaten anpassen |
| Liefert eine Abfrage von 0:00 bis 23:59:59 Uhr genau diesen einen Tag? | Zeitraum anpassen |
| Zeigen Speiseplan und Bestellübersicht dieselben Bestellungen und Ausgaben? | Fehlende Daten aus der Bestellübersicht ergänzen |
| Ist `personId` gesetzt und über zwei Anmeldungen stabil? | Andere eindeutige Kennung wählen |

Für die letzte Frage wird das Skript zweimal gestartet. Der erste Start zeigt einen Vergleichswert
(Hash der Kennung mit Zufallsanteil), den der Maintainer beim zweiten eingibt. Im Bericht steht nur,
ob er übereinstimmt. Vergleichswert und Ziel einer Weiterleitung erscheinen getrennt vom Bericht und
sind nicht zum Weitergeben gedacht.

Der erste Tag ist wählbar, weil in den Ferien keine Bestellungen zu sehen wären. Start im
Projektordner: `uv run python -m scripts.check_portal`

## Teil B: Integration

Branch `feat/integration`.

| Datei | Inhalt |
| --- | --- |
| `manifest.json` | `config_flow: true` |
| `const.py` | Schlüssel für Projekt und Einrichtung |
| `__init__.py` | Einrichten und Entladen, beide ohne Rückgabewert |
| `config_flow.py` | Einrichtung, Reauth, Neukonfiguration |
| `coordinator.py` | Abruf und Fehlerzuordnung |
| `entity.py` | Basisklasse mit Gerät |
| `sensor.py` | sieben Sensoren |
| `diagnostics.py` | geschwärzte Diagnose |
| `icons.json`, `translations/en.json`, `translations/de.json` | Icons je Zustand, alle Texte |

### Einrichtungsdialog

- **Felder:** Portaladresse, Projekt, Einrichtung, Benutzername, Passwort. Jedes mit
  `data_description`, die sagt, wo man den Wert findet.
- **Kein Namensfeld:** [HA rät davon ab](https://contributors.home-assistant.io/core/quality-scale/config-flow/).
  Eintrag und Gerät heißen zunächst wie der Benutzername. Umbenennen geht in der Oberfläche.
- **Prüfung vor dem Speichern:** Anmeldung und `async_get_person_id()`.
- **Eindeutige Kennung:** `<Projekt klein>_<personId>`. Es ist nicht bekannt, ob `personId` über
  mehrere Projekte eindeutig ist. Der Hostname gehört nicht hinein, weil er sich ändern darf.
- **Sitzung:** eigene Sitzung mit `async_create_clientsession(auto_cleanup=False,
  cookie_jar=create_cookie_jar())`, danach `detach()`. Sonst sammeln sich bei jedem Versuch Sitzungen an.

| Fehler des Clients | Meldung im Dialog |
| --- | --- |
| `ValueError` beim Hostnamen | `invalid_host`, am Feld Portaladresse |
| `MensaMaxAuthError` | `invalid_auth`; der Text nennt auch Projekt und Einrichtung als mögliche Ursache |
| `MensaMaxConnectionError` | `cannot_connect` |
| `MensaMaxResponseError` | `invalid_response` |

- **Reauth:** fragt Benutzername und Passwort. **Neukonfiguration:** fragt alle Felder. Beide füllen
  alles außer dem Passwort vor und brechen bei einem anderen Konto mit `unique_id_mismatch` ab.

### Abruf

- Eigene Sitzung je Eintrag, in `async_setup_entry` erzeugt. HA räumt sie beim Entladen auf.
- Alle 2 Stunden ein Abruf von Montag der laufenden bis Sonntag der nächsten Woche.
  `always_update=False`.
- Zuordnung: `MensaMaxConnectionError` → `UpdateFailedUnreachable`, `MensaMaxResponseError` →
  `UpdateFailed`, `MensaMaxAuthError` → `ConfigEntryAuthFailed`. Alle mit Übersetzungsschlüssel und
  ohne Text des Portals.
- Um Mitternacht schreibt ein Zeitgeber (`async_track_time_change`) die Zustände neu, ohne Abruf. Er
  wird beim Entladen entfernt.
- „Heute“ richtet sich nach der Zeitzone von Home Assistant.

### Sensoren

- Schlüssel: `monday` bis `friday`, `today`, `tomorrow`. `unique_id` ist
  `<Kennung des Eintrags>_<Schlüssel>`.
- Geräteklasse `enum` mit `ordered`, `not_ordered`, `no_offer`. `PARALLEL_UPDATES = 0`.
- Ein Gerät je Eintrag mit `DeviceEntryType.SERVICE`.
- Wochentage zeigen Montag bis Freitag die laufende Woche, ab Samstag die nächste.
- Fehlt der Tag in den Daten, ist der Zustand `unknown`. Scheitert der Abruf, ist er `unavailable`.
- Attribute: `date` immer; `dish`, `menu`, `picked_up` und `picked_up_at` nur bei `ordered`. Mehrere
  Bestellungen werden mit ` / ` verbunden, ein fehlender Name bleibt leer (`null`).
- `picked_up` ist wahr, wenn mindestens ein bestelltes Essen ausgegeben wurde, und leer, wenn das
  Portal dazu nichts sagt. `picked_up_at` ist die früheste Ausgabezeit. Sie kommt aus der
  Bestellübersicht; scheitert nur diese Abfrage, bleibt sie leer.

### Diagnose

- Enthält Hostname, je Tag Status und Anzahl der Bestellungen, abgeholt ja/nein, Erfolg des letzten Abrufs und die Art
  des letzten Fehlers.
- Geschwärzt: Projekt, Einrichtung, Benutzername, Passwort, Titel und eindeutige Kennung. Gerichte
  werden weggelassen.

## Tests

Über die HA-Schnittstellen, mit dem nachgebauten Server aus Plan 1 oder einem ersetzten Client.

- **Dialog:** Erfolg; jeder Fehler mit anschließender Erholung; doppeltes Konto; gleiche `personId`
  in zwei Projekten; Reauth und Neukonfiguration jeweils mit Erfolg, Fehler und falschem Konto; keine
  offenen Sitzungen danach
- **Einrichten und Entladen:** Erfolg, Portal nicht erreichbar, unbrauchbare Antwort, abgelehnte
  Anmeldung startet Reauth, Zeitgeber nach dem Entladen entfernt
- **Zustände:** alle fünf aus dem Konzept, Attribute, zwei Bestellungen, fehlender Name
- **Zeit:** Mitternacht ohne Abruf, Freitag auf Samstag, Sonntag auf Montag, Zeitumstellung,
  Jahreswechsel
- **Störung:** Entitäten werden nicht verfügbar und erholen sich; nur eine Logzeile je Störung; nach
  abgelehnter Anmeldung kein weiterer Versuch
- **Zwei Kinder:** getrennte Einträge, Störung bei einem lässt das andere unberührt
- **Diagnose:** Snapshot; zusätzlich enthält die Ausgabe keinen der Testwerte für Zugangsdaten
- **Übersetzungen:** `de.json` hat dieselben Schlüssel wie `en.json`

## Fertig, wenn

- Tests, Ruff, mypy und hassfest grün sind und jedes Modul zu mindestens 95 % abgedeckt ist,
  `config_flow.py` zu 100 %.
- Bronze, Silber und Platin sowie die Gold-Regeln aus den Grundlagen geprüft sind. Ausgenommen sind
  die Doku-Regeln und das Icon; beides kommt vor der Veröffentlichung.
- Codex **und** `agy` geprüft haben (Zugangsdaten und Tageszustände) und die Befunde bearbeitet sind.
- Das Ergebnis dem Maintainer vorliegt. Commit und Merge erst nach seiner Freigabe.

## Nicht enthalten

Installation im produktiven Home Assistant, Dashboard, Icon, Nutzerdoku im README, GitHub-Repo und
Release.
