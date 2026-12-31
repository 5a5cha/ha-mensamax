# Konzept

Stand 31.12.2026. Vom Maintainer freigegeben, danach gegen die
[HA-Grundlagen](grundlagen-ha-integration.md) geprüft. Anmeldung, Plan, „abgeholt“ und
Bestellübersicht sind am echten Portal geprüft.

## Ziel

Pro Kind und Wochentag anzeigen, ob ein Essen bestellt ist und welches. Nur lesen.

## Entscheidungen

| Thema | Entscheidung | Grund |
| --- | --- | --- |
| Name | MensaMax | Kurz und so heißt auch das Portal; das README nennt das Projekt inoffiziell |
| Domain | `mensamax_plan` | `mensamax` und `schulessen` sind von anderen eigenen Integrationen belegt |
| Lizenz | MIT | Üblich bei eigenen Integrationen, vom Katalog akzeptiert |
| Mehrere Kinder | Ein Config Entry je Zugang, eigene Sitzung mit eigenem Cookie-Speicher | Subentries können kein Reauth |
| Zugangsdaten | Passwort in `data` des Config Entry | HA-Standard |
| Abruf | Alle 6 Stunden, nach einem Fehler nach 2 Stunden; laufende und nächste Woche in einer Abfrage | Bestellungen ändern sich selten |
| Störung | Entitäten sofort nicht verfügbar, keine alten Daten | HA-Regel; „nichts bestellt“ darf nie eine Störung verdecken |

## Portalzugriff

1. Anmeldung mit `POST /graphql/auth/login` (Projekt, Einrichtung, Benutzername, Passwort).
   Das Formular `Login.aspx` wird nicht unterstützt; eine Weiterleitung dorthin gilt als abgelaufene
   Sitzung.
   Der Lastverteiler des Portals beantwortet die erste Anfrage mit HTTP 307, einem Cookie und
   derselben Adresse. Der Client wiederholt sie dann genau einmal; anderen Weiterleitungen folgt er
   nicht. Das Cookie muss unverändert zurückgehen, deshalb nutzt jede Sitzung `create_cookie_jar()`
   (aiohttp setzt manche Werte sonst in Anführungszeichen).
2. Abfrage `meinSpeiseplan(von, bis)` unter `/graphql/`. Das ist der Speiseplan der App: alle Menüs
   eines Tages, bei jedem die eigene Bestellung (`anzahl`) und die Ausgabe (`anzahlAusgegeben`).

Die Bestellübersicht der App ist eine eigene Abfrage (`bestelluebersicht`, je Kalenderwoche). Beide
stimmten in zwei Schulwochen überein. Die Übersicht enthält zusätzlich die Ausgabezeit. Der Client fragt
sie nur für Wochen ab, in denen laut Speiseplan etwas abgeholt wurde. Scheitert das, fehlt nur die
Uhrzeit.

Die Konto-Kennung (`personId`) blieb über zwei Anmeldungen gleich.

Je Konto läuft immer nur eine Anfrage, damit keine späte Antwort die Cookies einer neuen Sitzung
ersetzt. Antworten über 5 MB verwirft der Client.

Reauth nur bei eindeutig abgelehnter Anmeldung. Wartungsseiten, unerwartete Antworten und
Zeitüberschreitungen gelten als Störung. Nach einer Ablehnung gibt es keine weiteren
Anmeldeversuche, damit kein Konto gesperrt wird. Als Ablehnung zählt jeder Status außer 0 in
einer gültigen Anmeldeantwort. Welche Nummern es gibt, ist nicht dokumentiert, und eine Sperre wiegt
schwerer als eine unnötige Nachfrage.

Nach einer unbrauchbaren Antwort verwirft der Client seine Sitzung und meldet sich beim nächsten
Abruf neu an. HTTP 500 mit GraphQL-Fehlern gilt als abgelehnte Sitzung, der Client meldet sich dann
sofort einmal neu an: So antwortet das Portal ohne Anmeldung. Ob es eine abgelaufene Sitzung genauso
meldet, ist noch unbekannt.

## Entitäten

Je Kind ein Gerät mit sieben Enum-Sensoren und einem Kalender. Die Sensoren: Montag bis Freitag, heute, morgen. Ab Samstag zeigen die
Wochentage die neue Woche. „Heute“ und „morgen“ wechseln um Mitternacht ohne neuen Abruf.

| Zustand | Bedeutung |
| --- | --- |
| `ordered` | Mindestens ein Menü bestellt, auch wenn es inzwischen ausgeblendet ist |
| `not_ordered` | Sichtbares Angebot, keine Bestellung |
| `no_offer` | Tag geliefert, kein sichtbares Menü (Wochenende: leere Liste, Ferien: `null`) |
| `unknown` | Abruf klappt, aber der Tag fehlt oder ist unlesbar |
| `unavailable` | Abruf gescheitert |

Attribute: Datum, Gericht, Menüname, abgeholt, Ausgabezeit. Anzeigen sollen `unknown` und `unavailable` beide als „nicht
abrufbar“ darstellen.

### Kalender

Jedes bestellte Essen ist ein ganztägiger Eintrag mit dem Gericht als Titel, darunter Menüname und
Abholung. Tage ohne Bestellung haben keinen Eintrag, auch wenn das Portal sie auslässt oder sie
unlesbar sind. Verlässlich unterscheiden das nur die Sensoren.

- Die laufende und die nächste Woche kommen aus dem regelmäßigen Abruf.
- Andere Zeiträume fragt der Kalender beim Anzeigen ab, in Stücken von höchstens 14 Tagen (länger ist
  am echten Portal nicht erprobt) und höchstens 366 Tage auf einmal. Gespeichert wird davon nichts.
- Scheitert eine Abfrage, meldet der Kalender einen Fehler statt eines leeren Zeitraums.
- Nach mehreren Fehlern hintereinander pausiert er 1, 5 und dann jeweils 15 Minuten, weil jede Abfrage
  eine Anmeldung auslösen kann. Der regelmäßige Abruf wartet nie und beendet die Pause, wenn er klappt.

## Änderungen durch den Abgleich mit dem HA-Standard

- Tests mit dem offiziellen Paket `pytest-homeassistant` statt des Community-Pakets
- Übersetzungen ohne `strings.json`
- Zusätzlich ein Ablauf zur Neukonfiguration, damit ein Passwortwechsel ohne Fehlermeldung geht
- Keine Angabe einer Quality-Scale-Stufe, die Regeln bleiben Maßstab

## Reihenfolge

1. Codegerüst und Client mit Tests gegen einen nachgebauten Server
2. Config Flow, Coordinator, Sensoren, Diagnose, danach der Kalender
3. Review durch Codex und `agy`
4. Nach Freigabe: Prüfskript, nur lesend, mit einem echten Zugang
5. Test in Home Assistant, Anbindung des Dashboards
6. Veröffentlichung auf GitHub, erstes Release, später Katalog

## Offen

- **Andere Portale:** Es gibt rund 20, geprüft ist nur eines. Zugangsdaten gehen nur an das
  eingetragene Portal, nie probeweise an mehrere.
- Laufzeit des Tokens
- Antwort des Portals bei abgelaufener Sitzung. Ohne Anmeldung liefert es einen Fehler und keinen
  Plan, der wie „nicht bestellt“ aussähe.
- Ob sich „Ferien“ von „Plan noch nicht veröffentlicht“ unterscheiden lässt
- Ob das Portal auch Bestellungen aus früheren Schuljahren liefert. Geprüft ist der Kalender bis zum
  Beginn des laufenden Schuljahres und mit künftigen Bestellungen.
- **Nutzungsbedingungen** (geprüft am 31.12.2026, öffentlich zugängliche Seiten): Der Hersteller
  veröffentlicht keine allgemeinen Bedingungen. Die Anmeldeseite nennt nur Datenschutz und Impressum,
  dort steht nichts zu eigenen Programmen oder automatischen Abrufen, weder erlaubt noch verboten.
  Einzelne Einrichtungen haben eigene AGB, die beim Anlegen des Kontos bestätigt werden. Nutzer müssen
  ihre selbst prüfen. Eine Auskunft des Herstellers steht aus.
