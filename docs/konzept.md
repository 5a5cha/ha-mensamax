# Konzept

Stand 26.12.2026. Vom Maintainer freigegeben, danach gegen die
[HA-Grundlagen](grundlagen-ha-integration.md) geprüft. Noch nichts am echten Portal getestet;
Aussagen dazu stammen aus dem Quelltext anderer Projekte.

## Ziel

Pro Kind und Wochentag anzeigen, ob ein Essen bestellt ist und welches. Nur lesen.

## Entscheidungen

| Thema | Entscheidung | Grund |
| --- | --- | --- |
| Domain | `mensamax_plan` | `mensamax` und `schulessen` sind von anderen eigenen Integrationen belegt |
| Lizenz | MIT | Üblich bei eigenen Integrationen, vom Katalog akzeptiert |
| Mehrere Kinder | Ein Config Entry je Zugang, eigene Sitzung mit eigenem Cookie-Speicher | Subentries können kein Reauth |
| Zugangsdaten | Passwort in `data` des Config Entry | HA-Standard |
| Abruf | Alle 2 Stunden, laufende und nächste Woche in einer Abfrage | Bestellungen ändern sich selten |
| Störung | Entitäten sofort nicht verfügbar, keine alten Daten | HA-Regel; „nichts bestellt“ darf nie eine Störung verdecken |

## Portalzugriff

1. Anmeldung mit `POST /graphql/auth/login` (Projekt, Einrichtung, Benutzername, Passwort).
   Ersatzweg, falls das Portal ihn nicht anbietet: das Formular `Login.aspx`.
2. Abfrage `meinSpeiseplan(von, bis)` unter `/graphql/`.

Reauth nur bei eindeutig abgelehnter Anmeldung. Wartungsseiten, unerwartete Antworten und
Zeitüberschreitungen gelten als Störung. Nach einer Ablehnung gibt es keine weiteren
Anmeldeversuche, damit kein Konto gesperrt wird.

Nach einer unbrauchbaren Antwort verwirft der Client seine Sitzung und meldet sich beim nächsten
Abruf neu an. Grund: Wie das Portal eine abgelaufene Sitzung meldet, ist unbekannt.

## Entitäten

Je Kind ein Gerät mit sieben Enum-Sensoren: Montag bis Freitag, heute, morgen. Ab Samstag zeigen die
Wochentage die neue Woche. „Heute“ und „morgen“ wechseln um Mitternacht ohne neuen Abruf.

| Zustand | Bedeutung |
| --- | --- |
| `ordered` | Mindestens ein Menü bestellt, auch wenn es inzwischen ausgeblendet ist |
| `not_ordered` | Sichtbares Angebot, keine Bestellung |
| `no_offer` | Tag geliefert, kein sichtbares Menü |
| `unknown` | Abruf klappt, aber der Tag fehlt oder ist unlesbar |
| `unavailable` | Abruf gescheitert |

Attribute: Datum, Gericht, Menüname. Anzeigen sollen `unknown` und `unavailable` beide als „nicht
abrufbar“ darstellen.

## Änderungen durch den Abgleich mit dem HA-Standard

- Tests mit dem offiziellen Paket `pytest-homeassistant` statt des Community-Pakets
- Übersetzungen ohne `strings.json`
- Zusätzlich ein Ablauf zur Neukonfiguration, damit ein Passwortwechsel ohne Fehlermeldung geht
- Keine Angabe einer Quality-Scale-Stufe, die Regeln bleiben Maßstab

## Reihenfolge

1. Codegerüst und Client mit Tests gegen einen nachgebauten Server
2. Config Flow, Coordinator, Sensoren, Diagnose
3. Review durch Codex und `agy`
4. Nach Freigabe: Prüfskript, nur lesend, mit einem echten Zugang
5. Test in Home Assistant, Anbindung des Dashboards
6. Veröffentlichung auf GitHub, erstes Release, später Katalog

## Offen

- **Portaladresse:** Nur die App ist bekannt, nicht der Server dahinter. Es gibt rund 20 Portale.
  Die Zugangsdaten gehen nur an das bestätigte Portal, nie probeweise an mehrere.
- Laufzeit des Tokens
- Antwort des Portals bei abgelaufener Sitzung. Liefert es dann einen Plan ohne Bestellungen, sähe
  das wie „nicht bestellt“ aus. Beim Test am echten Portal eine Abfrage ohne Anmeldung prüfen.
- Ob leere Tage „Ferien“ von „Plan noch nicht veröffentlicht“ unterscheiden lassen
- Nutzungsbedingungen des Portals vor der Veröffentlichung prüfen
