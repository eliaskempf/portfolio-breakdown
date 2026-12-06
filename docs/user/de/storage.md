# Speicherung und Wiederherstellung {#storage}

## Arbeitsbereich finden {#location}

Unter **App-Menü → Arbeitsbereich** sehen Sie den aktiven Portfolio-Ordner. Die App speichert das Portfolio getrennt von den Programmdateien. Die Demo nutzt einen eigenen Ordner.

## Sicherung erstellen und wiederherstellen {#backup}

1. Wählen Sie **Mein Portfolio** und öffnen Sie unter **Arbeitsbereich** die Funktion **Sicherung erstellen**.
2. Nach der Prüfung laden Sie das Archiv mit der Endung `.portfolio-backup.zip` herunter. Es enthält die gespeicherten Portfolioangaben einschließlich Anschaffungskosten, Einordnungen und Kontoverlauf. Ungespeicherte Formulare werden nicht aufgenommen.
3. Zur Wiederherstellung wählen Sie **Sicherung wiederherstellen** und prüfen die Angaben zum Archiv. Geben Sie einen neuen Zielordner an, dessen übergeordneter Ordner bereits existiert.
4. Bestätigen Sie den Wechsel erst nach Prüfung des Ziels. Die App erstellt und prüft den neuen Arbeitsbereich. Der bisherige Ordner bleibt verfügbar.

## Datenschutz {#privacy}

Behandeln Sie Portfolio-Ordner, Exporte und Sicherungen als vertraulich. Für Kursabfragen oder Fondsaktualisierungen kann die App die konfigurierte Datenquelle kontaktieren. Die Sprachauswahl und Zahlenformate liegen bei den lokalen Anwendungseinstellungen. Eine Sprachumschaltung braucht keine Übermittlung von Portfoliodaten.

## Lokale Dateien und ältere Arbeitsbereiche {#migration}

Den Standardordner finden Sie unter Windows in `%LOCALAPPDATA%\portfolio-breakdown\portfolio`, unter macOS in `~/Library/Application Support/portfolio-breakdown/portfolio` und unter Linux in `$XDG_DATA_HOME/portfolio-breakdown/portfolio` bzw. `~/.local/share/portfolio-breakdown/portfolio`. Maßgeblich ist der im App-Menü angezeigte aktive Ordner. Ein Start mit `--data-dir` kann einen anderen Speicherort auswählen.

Für einen Umzug beenden Sie die laufende App und sichern den gesamten bisherigen Arbeitsbereich. Prüfen Sie beim ersten Öffnen des Zielordners Positionen, Währung und Ziele. Ein älterer Arbeitsbereich ohne Währungsdatei verwendet EUR. Allein durch das Öffnen oder durch einen Sprachwechsel wird keine Umrechnung vorgenommen.

### Verlauf, Futures und Konten {#futures-and-account-records-development}

Die Positionsübersicht in `holdings.csv` enthält den aktuellen Bestand. Je nach genutzter Funktion gehören weitere Dateien zum selben Arbeitsbereich. Das Kontojournal enthält unter anderem Kontrakte, Buchungen, Korrekturen und die Zuordnung von Guthaben. Historische Marktbeobachtungen und die gesondert archivierten Abrechnungskurse gehören ebenfalls zur Sicherung. Ein gerollter oder geschlossener Kontrakt kann weiterhin für die vergangene Wertentwicklung erforderlich sein.

### Kompatibilität historischer Buchungen {#transaction-history-compatibility}

Bei einem überführten Guthaben verweist das Konto auf den ursprünglichen Bestand. Spätere Änderungen erfassen Sie beim zuständigen Konto. Ursprüngliche Währungen und Beträge bleiben erhalten. Eine Korrektur oder Stornierung kann die Auswertung verändern und zugleich den ursprünglichen Vorgang als Nachweis bewahren. Kopieren Sie für eine Wiederherstellung daher den vollständigen Arbeitsbereich zusammen mit den Verlaufsdateien.

Bei einer Sicherung über die Kommandozeile verwendet der Starter `--backup-to` für das Sicherungsziel und `--restore-from` für die Quelle einer Wiederherstellung. Prüfen Sie vor der Wiederherstellung den mit `--data-dir` gewählten Zielpfad.
