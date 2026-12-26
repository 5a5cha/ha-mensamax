# Regeln für KI-Assistenten (Claude Code, Codex, Antigravity)

Home-Assistant-Integration, die Essensbestellungen aus MensaMax anzeigt. Diese Datei gilt für alle
drei Assistenten; [CLAUDE.md](CLAUDE.md) bindet sie ein.

Vor der Arbeit lesen: [Konzept](docs/konzept.md) und
[Grundlagen](docs/grundlagen-ha-integration.md).

## Öffentliches Repo

Alles hier wird veröffentlicht, auch die Git-Historie. Deshalb gehören nie ins Repo, auch nicht in
Commit-Nachrichten, Tests oder Beispiele:

- Zugangsdaten, Tokens, Cookies
- Namen von Kindern oder Schulen, Projekt- und Einrichtungskürzel, echte Portalantworten
- private Pfade, Hostnamen und Angaben zum Zuhause des Maintainers

Testdaten sind frei erfunden. Commits nutzen die GitHub-Noreply-Adresse (lokal im Repo eingestellt).

## Feste Regeln

- **Nur lesen:** Keine Bestellung, keine Stornierung, keine GraphQL-`mutation`.
- **HA-Standard:** Maßgeblich ist <https://contributors.home-assistant.io>. Bei Zweifeln dort
  nachlesen, nicht aus dem Gedächtnis entscheiden. Abweichungen im Konzept begründen.
- **Echtes Portal:** Nur nach ausdrücklicher Freigabe des Maintainers. Zugangsdaten gibt er selbst
  verdeckt ein; nie im Chat erfragen, ausgeben oder protokollieren.
- **Nur auf ausdrücklichen Auftrag:** Commit, Push, GitHub-Repo, Release und jede Änderung an einem
  produktiven Home Assistant.
- **Lizenz MIT:** Keinen Code aus AGPL- oder GPL-Projekten übernehmen. Übernommener MIT-Code
  braucht den ursprünglichen Copyright-Hinweis.
- **Sprache:** Antworten, Doku und Commits auf Deutsch (`feat:`, `fix:`, `docs:`, `test:`,
  `chore:`). Code, Docstrings und Bezeichner auf Englisch. Oberfläche auf Deutsch und Englisch.

## Rollen

| Assistent | Aufgabe |
| --- | --- |
| Claude Code (`cc`) | Leitung und Umsetzung: Code, Tests, Doku |
| Codex | Unabhängiges Review jeder Codeänderung, nur lesend |
| Antigravity (`agy`) | Abgleich mit HA-Doku und Konzept, Praxistest in Home Assistant und Dashboard |

- **Autor und Prüfer sind verschieden.** Setzt ausnahmsweise Codex oder `agy` etwas um, prüft einer
  der beiden anderen.
- **Eine Prüfung genügt im Normalfall.** Beide prüfen bei Login und Zugangsdaten, bei der
  Unterscheidung der Tageszustände und vor jedem Release. Reine Textkorrekturen brauchen keine.
- **Nur einer schreibt** je Branch. Arbeiten mehrere gleichzeitig, bekommt jeder einen eigenen
  Worktree.
- **Befunde** nennen Datei, Zeile und ein konkretes Fehlerbeispiel. Der Autor behebt sie oder
  begründet, warum nicht. Bei Uneinigkeit entscheidet der Maintainer.
- **Keine Ketten:** Ein von einem anderen Assistenten gestarteter Agent startet keine weiteren.

Aufrufe im Projektordner, jeweils nur lesend:

```bash
codex exec --sandbox read-only --ephemeral "Prüfe den Diff gegen main nach AGENTS.md. Nur Befunde, nichts ändern."
agy --mode plan --print "Prüfe den Diff gegen main gegen docs/grundlagen-ha-integration.md. Nichts ändern."
claude -p --permission-mode plan --strict-mcp-config "Prüfe den Diff gegen main nach AGENTS.md. Nichts ändern."
```

## Ablauf einer Änderung

1. Branch von `main`: `feat/<thema>` oder `fix/<thema>`.
2. Umsetzen, mit Tests.
3. Prüfungen laufen lassen (einmalig vorher `uv sync`):

   ```bash
   uv run ruff check . && uv run ruff format --check .
   uv run mypy
   uv run pytest --cov
   docker run --rm -v "$PWD":/github/workspace:ro ghcr.io/home-assistant/hassfest
   ```

4. Review nach der Rollentabelle.
5. Ergebnis dem Maintainer vorlegen. Commit und Merge nach seiner Freigabe.
