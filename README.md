<img src="custom_components/mensamax_plan/brand/icon.png" alt="" width="96">

# MensaMax für Home Assistant

Zeigt pro Kind und Wochentag, ob im Schulessen-Portal MensaMax ein Essen bestellt ist und welches.
Ein Kalender zeigt auch vergangene und künftige Bestellungen.
Die Integration liest nur. Sie bestellt und storniert nichts.

![Dashboard mit Wochenübersicht für zwei Kinder und Kalender](docs/bilder/dashboard.png)

*Alle Bilder zeigen erfundene Kinder und Essen.*

**Stand:** erste Version. Anmeldung, Plan und Kalender laufen an einem echten Portal.
Die Sensoren sind noch nicht an Schultagen geprüft.

Inoffizielles Projekt, nicht verbunden mit MensaMax oder ParentPay.

## Was du bekommst

Jedes Kind erscheint als eigenes Gerät mit sieben Sensoren und einem Kalender.

![Geräteseite mit sieben Sensoren und dem Kalender](docs/bilder/geraet.png)

**Sensoren:** Montag bis Freitag, Heute und Morgen. Ab Samstag zeigen die Wochentage die neue Woche.

| Anzeige | Zustand | Bedeutung |
| --- | --- | --- |
| Bestellt | `ordered` | Mindestens ein Essen ist bestellt |
| Nicht bestellt | `not_ordered` | Es gibt ein Angebot, aber keine Bestellung |
| Kein Angebot | `no_offer` | Kein Essen im Plan, zum Beispiel am Wochenende oder in den Ferien |
| Unbekannt | `unknown` | Das Portal sagt nichts Lesbares zu diesem Tag |
| Nicht verfügbar | `unavailable` | Der letzte Abruf ist gescheitert |

Das Attribut `date` nennt den Tag. Ist etwas bestellt, kommen `dish` (Gericht), `menu` (Menü),
`picked_up` (abgeholt) und `picked_up_at` (Ausgabezeit) dazu.

**Kalender „Essen“:** Jedes bestellte Essen ist ein ganztägiger Eintrag, auch in der Vergangenheit und
Zukunft. Tage ohne Eintrag können „nicht bestellt“, „kein Angebot“ oder „unbekannt“ bedeuten, das
unterscheiden nur die Sensoren.

![Monatsansicht des Kalenders mit den Essen beider Kinder](docs/bilder/kalender.png)

Ein Klick auf einen Eintrag zeigt Menü und Ausgabezeit:

<img src="docs/bilder/kalendereintrag.png" alt="Kalendereintrag mit Menü 2 und Abgeholt um 12:40" width="440">

## Voraussetzungen

- Home Assistant 2026.12 oder neuer
- Ein MensaMax-Zugang je Kind, mit dem du dich im Browser am Portal anmelden kannst

Es gibt mehrere MensaMax-Portale. Geprüft ist bisher eines.

Schule oder Caterer können eigene Nutzungsbedingungen haben. Prüfe dort, ob ein eigenes Programm mit
deinen Zugangsdaten erlaubt ist.

## Installation

### Über den Marketplace

[![Repo im Marketplace öffnen](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=5a5cha&repository=ha-mensamax&category=integration)

1. Öffne den Link als Administrator und füge das Repo hinzu. Der Marketplace braucht dafür eine
   Verbindung zu GitHub und führt dich bei Bedarf durch die Einrichtung.
2. Installiere **MensaMax** und starte Home Assistant neu.

Updates erscheinen danach unter **Einstellungen → Updates**.

### Von Hand

1. Kopiere den Ordner `custom_components/mensamax_plan` aus diesem Repo in den Ordner
   `custom_components` deiner Home-Assistant-Konfiguration. Lege ihn an, falls er fehlt.
2. Starte Home Assistant neu.

Zum Aktualisieren ersetzt du den Ordner und startest neu.

## Einrichtung

Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen** und wähle **MensaMax**.

<img src="docs/bilder/einrichtung.png" alt="Einrichtungsdialog mit fünf Feldern" width="440">

| Feld | Eingabe |
| --- | --- |
| Portaladresse | Hostname von der Anmeldeseite, ohne `https://` und ohne Pfad, zum Beispiel `portal.example.com` |
| Projekt | aus dem Zugangsschreiben oder von der Anmeldeseite |
| Einrichtung | aus dem Zugangsschreiben oder von der Anmeldeseite |
| Benutzername, Passwort | wie bei der Anmeldung im Portal |

Stimmt etwas nicht, nennt der Dialog den Grund. Das Passwort musst du dann neu eingeben, die anderen
Angaben bleiben stehen:

<img src="docs/bilder/fehlermeldung.png" alt="Fehlermeldung zu einer Portaladresse mit https" width="440">

Lege für jedes weitere Kind einen eigenen Eintrag an. Das Gerät heißt zuerst wie der Benutzername. Du
kannst es umbenennen, dann bietet Home Assistant an, auch die Entitäts-IDs anzupassen.

**Passwort geändert?** Wähle beim Eintrag im Menü **Neu konfigurieren**. Lehnt das Portal die Anmeldung ab,
fragt Home Assistant von selbst nach den neuen Daten.

## Beispiele

Die Entitäts-IDs sind Beispiele. Deine findest du auf der Geräteseite.

Wochenübersicht für mehrere Kinder wie im Bild oben. Trage in der ersten Zeile deine Kinder ein, links
den Namen und rechts den Anfang der Entitäts-ID. Ein Haken bedeutet „abgeholt“. Das
`regex_replace` entfernt Zeichen, die die Tabelle durcheinanderbringen könnten.

```yaml
type: markdown
title: Mittagessen diese Woche
content: |-
  {% set children = {'Mia': 'mia', 'Ben': 'ben'} %}
  | Tag | {{ children | join(' | ') }} |
  | :-- |{{ ' :-- |' * children | count }}
  {% for day in ['montag', 'dienstag', 'mittwoch', 'donnerstag', 'freitag'] -%}
  | **{{ day | capitalize }}** |
  {%- for child in children.values() -%}
  {%- set meal = 'sensor.' ~ child ~ '_' ~ day %}
  {%- if is_state(meal, 'ordered') %} {{ (state_attr(meal, 'dish') or state_attr(meal, 'menu') or 'Bestellt')
     | regex_replace('[][|<>`*_]', ' ') }}
  {{- ' ✅' if state_attr(meal, 'picked_up') }}
  {%- else %} *{{ state_translated(meal) }}*
  {%- endif %} |
  {%- endfor %}
  {% endfor %}
```

Abends erinnern, wenn für morgen nichts bestellt ist:

```yaml
alias: Kein Essen für morgen bestellt
triggers:
  - trigger: time
    at: "18:00:00"
conditions:
  - condition: state
    entity_id: sensor.mia_morgen
    state: not_ordered
actions:
  - action: persistent_notification.create
    data:
      title: Mittagessen
      message: Für morgen ist kein Essen bestellt.
```

Prüfe in eigenen Vorlagen immer auf `not_ordered` und nicht auf „alles außer `ordered`“. Sonst sieht
eine Störung aus wie eine fehlende Bestellung.

## Aktualisierung und Grenzen

- Die Integration fragt alle sechs Stunden die laufende und die nächste Woche ab. Eine Bestellung oder
  Abholung erscheint also mit Verzögerung. Nach einem Fehler im Betrieb versucht sie es nach zwei
  Stunden wieder.
- Andere Zeiträume lädt der Kalender erst beim Öffnen, höchstens 366 Tage auf einmal. Er speichert sie
  nicht. Wie weit er zurückreicht, bestimmt das Portal.
- Der Zustand des Kalenders kennt nur Essen dieser und der nächsten Woche.
- Preise, Guthaben und Allergene werden nicht angezeigt.

## Datenschutz

Zugangsdaten gehen nur an das eingetragene Portal, immer verschlüsselt. Home Assistant speichert sie wie
bei anderen Integrationen unverschlüsselt in seiner Konfiguration und damit auch in Backups.

## Probleme lösen

| Meldung | Was hilft |
| --- | --- |
| Portal nicht erreichbar | Portaladresse prüfen, sonst später erneut versuchen |
| Anmeldung abgelehnt | Alle vier Angaben mit der Anmeldeseite im Browser vergleichen. Nicht mehrfach raten, das Portal könnte das Konto sperren |
| Unerwartete Antwort | Oft Wartung. Bleibt es dabei, stimmt die Adresse nicht oder das Portal arbeitet anders |

Für eine Fehlermeldung lade beim Eintrag im Menü die **Diagnose** herunter. Zugangsdaten und Gerichte sind
nicht enthalten, Portaladresse und Bestelltage schon.

Gib Protokolle von Home Assistant nicht ungeprüft weiter: Bei Fehlern nennt Home Assistant darin den Namen
des Eintrags, anfangs also den Benutzernamen. Du kannst den Eintrag umbenennen.

## Entfernen

1. Lösche unter **Geräte & Dienste → MensaMax** alle Einträge.
2. Lösche den Ordner `custom_components/mensamax_plan` und starte Home Assistant neu.

## Entwicklung

- [Konzept](docs/konzept.md)
- [Plan 1: Codegerüst und Portal-Client](docs/plan-01-geruest-client.md)
- [Plan 2: Einrichtung, Abruf und Sensoren](docs/plan-02-integration.md)
- [Grundlagen: Entwicklung von Home-Assistant-Integrationen](docs/grundlagen-ha-integration.md)
- [Regeln für KI-Assistenten](AGENTS.md)

## Lizenz

MIT, siehe [LICENSE](LICENSE).
