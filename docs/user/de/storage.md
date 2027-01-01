# Speicherung und Wiederherstellung {#storage}

## Portfolios verwalten {#portfolios}

Über die Portfolioauswahl in der Kopfzeile können Sie das Portfolio wechseln
oder mit **Neues Portfolio** ein leeres Portfolio anlegen. Wählen Sie einen
eindeutigen Namen. Jedes Portfolio hat einen eigenen Ordner. Der bisherige
Ordner bleibt an seinem Platz.

Speichern Sie Ihre Eingaben vor dem Wechsel oder einer Änderung der Portfolioliste. Alle Tabs derselben laufenden
App verwenden ein gemeinsames aktives Portfolio. Beim Wechsel gehen
ungespeicherte Eingaben verloren. Die App merkt sich die letzte Auswahl.

Wählen Sie unter **Portfolios verwalten** neben einem Portfolio **Aktionen** aus.

- **Umbenennen** ändert nur den angezeigten Namen.
- **Duplizieren** erstellt eine unabhängige Kopie mit den gespeicherten
  Beständen, Buchungen, Kategorien, Zielen, Fondsdaten und Einstellungen.
  Eine Finanzierungsstudie mit der lokalen Datei `futures-return-history.json`
  oder `funding-history.csv` liest die jeweilige Kopie. Ein selbst gewählter
  externer Pfad verweist weiterhin auf dieselbe Datei. Speichern Sie vor
  dem Verschieben eines älteren Portfolios die Studieneinstellungen erneut,
  damit die beiden lokalen Standardpfade mit dem Portfolio umziehen.
- **Archivieren** blendet das Portfolio aus und erhält alle Daten. Unter
  **Archivierte Portfolios** können Sie es mit **Aus Archiv holen** wieder einblenden.
- **Löschen** zeigt vor der Bestätigung den Namen und den Ordner an.
  **Stattdessen archivieren** erhält die Daten. **Endgültig löschen** entfernt
  die erkannten Portfoliodateien samt lokalen Dateisicherungen. Exportierte
  Sicherungen, importierte CSV-Dateien wie `funding-history.csv` und andere
  Dateien bleiben erhalten. Der Ordner kann bestehen
  bleiben. Starten Sie die App nach einer Unterbrechung neu, um den Vorgang
  abzuschließen. Bei fehlendem Ordner entfernt **Aus Liste entfernen** nur
  den Eintrag, ohne Dateien zu löschen.
- Deaktivieren Sie **Beispielportfolio in der Auswahl anzeigen**, um die Demo
  auszublenden. Die Tour bleibt über das App-Menü verfügbar.

Wenn kein aktives Portfolio mehr vorhanden ist, können Sie ein neues anlegen
oder eines aus dem Archiv holen. Sichern Sie jedes Portfolio einzeln.
Beim Wiederherstellen entsteht ein eigenes Portfolio, das Sie umbenennen können.

## Arbeitsbereich finden {#location}

Unter **App-Menü → Einstellungen** sehen Sie den aktiven Portfolio-Ordner. Die App speichert das Portfolio getrennt von den Programmdateien. Die Demo nutzt einen eigenen Ordner.

## Sicherung erstellen und wiederherstellen {#backup}

1. Wählen Sie das gewünschte Portfolio und öffnen Sie im **App-Menü** die Funktion **Sicherung erstellen**.
2. Nach der Prüfung laden Sie das Archiv mit der Endung `.portfolio-backup.zip` herunter. Es enthält die gespeicherten Portfolioangaben einschließlich Anschaffungskosten, Einordnungen und Kontoverlauf. Ungespeicherte Formulare werden nicht aufgenommen.
3. Zur Wiederherstellung wählen Sie **Sicherung wiederherstellen** und prüfen die Angaben zum Archiv. Geben Sie einen neuen Zielordner an, dessen übergeordneter Ordner bereits existiert.
4. Bestätigen Sie den Wechsel erst nach Prüfung des Ziels. Die App erstellt und prüft den neuen Arbeitsbereich. Der bisherige Ordner bleibt verfügbar.

## Datenschutz {#privacy}

Sicherungen können ein jährliches Verzeichnis der Ertragsverwendung
enthalten, das die App aus ETF-Klassifizierungscodes von
[ESMA FIRDS](https://registers.esma.europa.eu/publication/legalNoticePage)
ableitet. Es kann auch Instrumente außerhalb des Portfolios umfassen.
Bewahren Sie das Verzeichnis mit den privaten Sicherungsdateien auf und
prüfen Sie vor der Weitergabe abgeleiteter Daten die Registerbedingungen.

Behandeln Sie Portfolio-Ordner, Exporte und Sicherungen als vertraulich. Für Kursabfragen oder Fondsaktualisierungen kann die App die konfigurierte Datenquelle kontaktieren. Die Sprachauswahl und Zahlenformate liegen bei den lokalen Anwendungseinstellungen. Eine Sprachumschaltung braucht keine Übermittlung von Portfoliodaten.

## Lokale Dateien und ältere Arbeitsbereiche {#migration}

Den Standardordner finden Sie unter Windows in `%LOCALAPPDATA%\portfolio-breakdown\portfolio`, unter macOS in `~/Library/Application Support/portfolio-breakdown/portfolio` und unter Linux in `$XDG_DATA_HOME/portfolio-breakdown/portfolio` bzw. `~/.local/share/portfolio-breakdown/portfolio`. Maßgeblich ist der im App-Menü angezeigte aktive Ordner. Ein Start mit `--data-dir` kann einen anderen Speicherort auswählen.

Für einen Umzug beenden Sie die laufende App und sichern den gesamten bisherigen Arbeitsbereich. Prüfen Sie beim ersten Öffnen des Zielordners Positionen, Währung und Ziele. Ein älterer Arbeitsbereich ohne Währungsdatei verwendet EUR. Allein durch das Öffnen oder durch einen Sprachwechsel wird keine Umrechnung vorgenommen.

### Verlauf, Futures und Konten {#futures-and-account-records-development}

Die Datei `holdings.csv` enthält Stammdaten und ursprüngliche Bestandsangaben. Bei aktivem Verlauf liefert das Journal Stückzahl und Kosten. Je nach genutzter Funktion gehören weitere Dateien zum selben Arbeitsbereich. Das Kontojournal enthält unter anderem Kontrakte, Buchungen, Korrekturen und die Zuordnung von Guthaben. Historische Marktbeobachtungen und die gesondert archivierten Abrechnungskurse gehören ebenfalls zur Sicherung. Ein gerollter oder geschlossener Kontrakt kann weiterhin für die vergangene Wertentwicklung erforderlich sein.

Bestätigt ein Abruf unveränderte Kurse oder Wechselkurse, speichert die App
den Zeitpunkt der Anfrage in `.cache/history-market-confirmations.json`.
Diese Datei gilt nur für den passenden Stand von `history-observations.json`.
So überschreibt eine verspätete Antwort keinen inzwischen bestätigten Kurs.
Die nächste Bearbeitung übernimmt die Zeitpunkte in den Verlauf. Beim Löschen
des Caches gehen Bestätigungen seit der letzten Bearbeitung verloren.
Ältere Versionen können die Kursdaten lesen, beim Speichern aber die
zusätzlichen Zeitangaben verwerfen. Bewahren Sie den Arbeitsbereich zusammen auf.

Die Positionsübersicht in `holdings.csv` enthält den aktuellen Bestand. Je nach genutzter Funktion gehören weitere Dateien zum selben Arbeitsbereich. Das Kontojournal enthält unter anderem Kontrakte, Buchungen, Korrekturen und die Zuordnung von Guthaben. Historische Marktbeobachtungen und die gesondert archivierten Abrechnungskurse gehören ebenfalls zur Sicherung. Ein gerollter oder geschlossener Kontrakt kann weiterhin für die vergangene Wertentwicklung erforderlich sein.

### Kompatibilität historischer Buchungen {#transaction-history-compatibility}

Das Öffnen eines älteren Portfolios übernimmt keine Bestände automatisch. Sichern Sie vor der Übernahme den gesamten Arbeitsbereich. Bestätigte Anfangsbestände verwenden mindestens Journalversion 5 und behalten höhere Versionen bei. Die Versionen 1 bis 9 bleiben lesbar. Bei einem unterbrochenen Speichervorgang stellt die App beim nächsten Zugriff den vorherigen Stand wieder her. Prüfen Sie nach einer externen Änderung beide Dateien und stellen Sie die vollständige Sicherung separat wieder her.

Das Zusammenfassen von Futures-Anlagen zu einer Strategie erfordert mindestens Journalversion 8. Die Trennung einer Strategie erhält den Verlauf und die Journalversion. Ziele für Sicherheiten und Finanzierungsregeln stehen separat in `futures-policy.json`.

Futures-Strategien mit einer einzigen Anlage sowie Optionseinträge erfordern Journalversion 9. Jede Ausführung enthält die Strategie und die einzelnen Teilgeschäfte. Das Journal berechnet daraus eine einzige Nettobuchung für das Konto. Bei einer Korrektur bleibt der ursprüngliche Eintrag erhalten.

Bei einem überführten Guthaben verweist das Konto auf den ursprünglichen Bestand. Spätere Änderungen erfassen Sie beim zuständigen Konto. Ursprüngliche Währungen und Beträge bleiben erhalten. Eine Korrektur oder Stornierung kann die Auswertung verändern und zugleich den ursprünglichen Vorgang als Nachweis bewahren. Kopieren Sie für eine Wiederherstellung daher den vollständigen Arbeitsbereich zusammen mit den Verlaufsdateien.

Bei einer Sicherung über die Kommandozeile verwendet der Starter `--backup-to` für das Sicherungsziel und `--restore-from` für die Quelle einer Wiederherstellung. Prüfen Sie vor der Wiederherstellung den mit `--data-dir` gewählten Zielpfad.
