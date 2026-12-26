# Plan 1: Codegerüst und Portal-Client

Stand 26.12.2026. Erster Schritt aus dem [Konzept](konzept.md). Ergebnis ist ein getesteter Client
ohne Home-Assistant-Anteil. Config Flow, Coordinator und Sensoren folgen in Plan 2.

**Kein Zugriff auf das echte Portal.** Alle Tests laufen gegen einen nachgebauten Server.

## 1. Codegerüst

Branch `feat/geruest-client` von `main`.

| Datei | Inhalt |
| --- | --- |
| `pyproject.toml` | Python ab 3.14.2; Testabhängigkeiten `pytest-homeassistant==2026.12.3`, `pytest-cov`, `ruff`, `mypy`; pytest-Einstellungen aus der [Marketplace-Doku](https://contributors.home-assistant.io/marketplace/guides/testing/); mypy strikt |
| `uv.lock` | feste Versionen |
| `hacs.json` | `name`, `country: ["DE"]`, `homeassistant: "2026.12.0"` |
| `custom_components/mensamax_plan/manifest.json` | nach [Grundlagen](grundlagen-ha-integration.md), Version `0.0.1`; `config_flow` erst in Plan 2, weil die Datei noch fehlt |
| `custom_components/mensamax_plan/__init__.py` | nur Docstring |
| `custom_components/mensamax_plan/const.py` | `DOMAIN` |
| `.github/workflows/validate.yaml` | Tests, Ruff, mypy, hassfest, `hacs/action`; Leserechte als Standard |
| `AGENTS.md` | Prüfbefehle in Schritt 3 des Ablaufs eintragen |

`brand/icon.png` fehlt noch. Es kommt vor der Veröffentlichung und darf kein Logo von MensaMax oder
Home Assistant sein.

## 2. Portal-Client

`custom_components/mensamax_plan/api.py`, ohne HA-Importe, mit übergebener `aiohttp`-Sitzung.

### Bekanntes Portalverhalten

Aus dem Quelltext anderer Projekte, nicht selbst geprüft:

- **Anmeldung:** `POST https://<host>/graphql/auth/login` mit JSON `projekt`, `einrichtung`,
  `benutzername`, `passwort`. Bei Erfolg `{"status": 0, "text": "<Token>"}`. Bei Ablehnung ein
  anderer `status` und eine Meldung in `text`. Welche Statuswerte es gibt, ist unbekannt.
- **Token:** Ein Projekt sendet es als `Authorization: Bearer`, ein anderes nutzt nur das Cookie der
  Sitzung.
- **Plan:** `POST https://<host>/graphql/` mit `query` und `variables`:

```graphql
query MealPlan($von: DateTime!, $bis: DateTime!) {
  meinSpeiseplan(von: $von, bis: $bis) {
    datum
    menues {
      id
      reihenfolge
      meinSpeiseplanShow
      menuegruppe { bezeichnung }
      hauptspeisen { bezeichnung }
      meineBestellung { anzahl }
    }
  }
}
```

- `meineBestellung` ist `null`, wenn nichts bestellt ist. `datum` enthält eine Zeitzone.
- Tage ohne Ausgabe haben entweder eine leere Menüliste oder nur Menüs mit
  `meinSpeiseplanShow: false`.
- **Konto-Kennung:** `query { meineDaten { personId } }`, für die eindeutige Kennung in Plan 2.

### Schnittstelle

- `MensaMaxClient(session, host, project, facility, username, password)`
- `async_login()`, `async_get_person_id()`, `async_get_plan(start, end) -> dict[date, DayPlan]`
- `DayPlan`: Datum, Status (`ordered`, `not_ordered`, `no_offer`), bestellte Menüs mit Gericht und
  Menüname. Unveränderliche Dataclasses, damit der Coordinator Änderungen vergleichen kann.
- Fehler: `MensaMaxConnectionError` (nicht erreichbar), `MensaMaxResponseError` (Antwort
  unbrauchbar), `MensaMaxAuthError` (Anmeldung abgelehnt)

### Regeln

- **Host:** nur ein Hostname, immer HTTPS mit Zertifikatsprüfung. Adressen mit Pfad, Port oder
  Benutzerangabe ablehnen. Bei der Anmeldung keinen Weiterleitungen folgen.
- **Anmeldung:** erst bei Bedarf. Lehnt das Portal eine Abfrage wegen der Sitzung ab, genau einmal
  neu anmelden und wiederholen.
- **`MensaMaxAuthError` nur bei eindeutiger Ablehnung:** gültiges JSON mit `status` ungleich 0.
  HTML, HTTP 5xx, kaputtes JSON oder fehlende Felder sind Antwortfehler.
- **Tagesstatus:** Bestellung zählt auch bei ausgeblendetem Menü. Fehlt ein Tag in der Antwort,
  fehlt er im Ergebnis. Er wird nicht als `no_offer` ausgegeben.
- **Fehlerhafte Tage:** Ein unlesbarer Tag fehlt im Ergebnis, die übrigen bleiben gültig. Fehlt
  `meinSpeiseplan` ganz oder ist es `null`, ist das ein Antwortfehler.
- **Geheimnisse:** Fehlertexte und Logs enthalten weder Zugangsdaten noch Token, Antworttexte oder
  Meldungen des Portals. `repr` des Clients zeigt keine Zugangsdaten.
- **Nur feste Abfragen** als Konstanten, keine öffentliche Methode für beliebiges GraphQL.

Der Formular-Login über `Login.aspx` wird nicht gebaut. Er kommt nur, falls der Test am echten Portal
zeigt, dass der einfache Weg nicht geht.

## 3. Tests

Nachgebauter Server mit `aiohttp`, Testdaten frei erfunden. Da der Client nur HTTPS zulässt, die
Verbindung im Test umleiten, statt im Code eine Ausnahme einzubauen.

- Anmeldung: Erfolg, Ablehnung, HTML statt JSON, HTTP 500, Zeitüberschreitung, Weiterleitung
- Sitzung abgelaufen: genau eine Neuanmeldung, danach Fehler statt Endlosschleife
- Alle drei Tageszustände, dazu: nur ausgeblendete Menüs, bestellt und ausgeblendet, zwei
  Bestellungen am selben Tag, Gericht ohne Namen
- Fehlender Tag, unlesbarer Tag, `null` statt Plan, GraphQL-Fehler
- Datum über Zeitumstellung und Jahreswechsel
- Zwei Clients mit getrennten Sitzungen beeinflussen sich nicht
- Zugangsdaten und Token erscheinen in keiner Ausnahme, keinem Log und keinem `repr`
- Kein `mutation` in `custom_components/`

## 4. Fertig, wenn

- Tests, Ruff, mypy und hassfest (lokal per Docker) grün sind. `hacs/action` läuft erst mit
  GitHub-Repo.
- `api.py` zu mindestens 95 % abgedeckt ist.
- Codex **und** `agy` geprüft haben, weil Login und Tageszustände betroffen sind, und die Befunde
  bearbeitet sind.
- Das Ergebnis dem Maintainer vorliegt. Commit und Merge erst nach seiner Freigabe.

## Danach

Plan 2 (Config Flow, Coordinator, Sensoren, Diagnose). Für den Test am echten Portal fehlen noch die
Portaladresse und eine ausdrückliche Freigabe.
