<img src="custom_components/mensamax_plan/brand/icon.png" alt="" width="96">

# MensaMax Plan für Home Assistant

Zeigt pro Kind und Wochentag, ob im Schulessen-Portal MensaMax ein Essen bestellt ist und welches.
Ein Kalender zeigt auch vergangene und künftige Bestellungen.
Die Integration liest nur. Sie bestellt und storniert nichts.

**Stand:** in Entwicklung, noch nicht veröffentlicht. Portal-Client, Einrichtung und
Kalender sind an einem echten Portal geprüft, die Sensoren noch nicht an Schultagen.

Inoffizielles Projekt, nicht verbunden mit MensaMax oder ParentPay.

## Was du bekommst

Jedes Kind erscheint als eigenes Gerät mit sieben Sensoren und einem Kalender.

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
Zukunft. Tage ohne Eintrag können „nicht bestellt“ oder „kein Angebot“ bedeuten, das unterscheiden nur
die Sensoren.

## Voraussetzungen

- Home Assistant 2026.12 oder neuer
- Ein MensaMax-Zugang je Kind, mit dem du dich im Browser am Portal anmelden kannst

Es gibt mehrere MensaMax-Portale. Geprüft ist bisher eines.

## Installation

1. Kopiere den Ordner `custom_components/mensamax_plan` aus diesem Repo in den Ordner
   `custom_components` deiner Home-Assistant-Konfiguration. Lege ihn an, falls er fehlt.
2. Starte Home Assistant neu.

Zum Aktualisieren ersetzt du den Ordner und startest neu.

## Einrichtung

Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen** und wähle **MensaMax Plan**.

| Feld | Eingabe |
| --- | --- |
| Portaladresse | Hostname von der Anmeldeseite, ohne `https://` und ohne Pfad, zum Beispiel `portal.example.com` |
| Projekt | aus dem Zugangsschreiben oder von der Anmeldeseite |
| Einrichtung | aus dem Zugangsschreiben oder von der Anmeldeseite |
| Benutzername, Passwort | wie bei der Anmeldung im Portal |

Lege für jedes weitere Kind einen eigenen Eintrag an. Das Gerät heißt zuerst wie der Benutzername. Du
kannst es umbenennen, dann bietet Home Assistant an, auch die Entitäts-IDs anzupassen.

**Passwort geändert?** Wähle beim Eintrag im Menü **Neu konfigurieren**. Lehnt das Portal die Anmeldung ab,
fragt Home Assistant von selbst nach den neuen Daten.

## Beispiele

Die Entitäts-IDs sind Beispiele. Deine findest du auf der Geräteseite.

Markdown-Karte mit dem Essen von heute:

```yaml
type: markdown
content: >-
  {% set meal = 'sensor.kind_heute' %}
  {{ state_translated(meal) }}{% if is_state(meal, 'ordered') %}:
  {{ state_attr(meal, 'dish') or state_attr(meal, 'menu') or 'ohne Angabe' }}{% endif %}
```

Abends erinnern, wenn für morgen nichts bestellt ist:

```yaml
alias: Kein Essen für morgen bestellt
triggers:
  - trigger: time
    at: "18:00:00"
conditions:
  - condition: state
    entity_id: sensor.kind_morgen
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

- Die Integration fragt alle zwei Stunden die laufende und die nächste Woche ab. Eine Bestellung oder
  Abholung erscheint also mit Verzögerung.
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

## Entfernen

1. Lösche unter **Geräte & Dienste → MensaMax Plan** alle Einträge.
2. Lösche den Ordner `custom_components/mensamax_plan` und starte Home Assistant neu.

## Entwicklung

- [Konzept](docs/konzept.md)
- [Plan 1: Codegerüst und Portal-Client](docs/plan-01-geruest-client.md)
- [Plan 2: Einrichtung, Abruf und Sensoren](docs/plan-02-integration.md)
- [Grundlagen: Entwicklung von Home-Assistant-Integrationen](docs/grundlagen-ha-integration.md)
- [Regeln für KI-Assistenten](AGENTS.md)

## Lizenz

MIT, siehe [LICENSE](LICENSE).
