# Installation und Start {#install}

## Paket installieren {#packaged}

Laden Sie das Paket für Ihr Betriebssystem aus der gewünschten Veröffentlichung herunter. Die Datei `SHA256SUMS` enthält die Prüfsummen. Installationsordner und Portfolio-Ordner sind getrennt.

- **Windows:** Das Setup installiert die App für den aktuellen Benutzer. Das App-Fenster verwendet Microsoft Edge WebView2. Alternativ können Sie die Browserverknüpfung verwenden.
- **Linux:** Das experimentelle Desktop-Paket ist für die angegebenen Ubuntu-Versionen vorgesehen. Für den Browsermodus können Sie das passende Archiv entpacken und `./portfolio-app` starten. Behalten Sie den gesamten entpackten Ordner bei.
- **macOS:** Das experimentelle Paket richtet sich an unterstützte Apple-Silicon-Systeme. Beachten Sie die Signatur- und Gatekeeper-Hinweise der jeweiligen Veröffentlichung.

## Starten und beenden {#launch-stop}

Öffnen Sie die installierte Verknüpfung. Unter Windows wechselt **F11** zwischen maximiertem Fenster und Vollbild. Mit **Beenden** schließen Sie die App. Im Browsermodus wählen Sie **App-Menü → Arbeitsbereich → App beenden**. Wenn Sie nur den Browser-Tab schließen, läuft der lokale Server weiter.

## Aktualisieren und entfernen {#update}

Erstellen Sie vor einem Versionswechsel eine [Sicherung](storage.md#backup). Beenden Sie die laufende App und verwenden Sie das für Ihre Plattform vorgesehene Paket. Prüfen Sie nach dem Neustart den aktiven Portfolio-Ordner und die Versionsangabe.

## Startoptionen {#commands}

Mit `--data-dir` können Sie einen eigenen Arbeitsbereich öffnen. Für zwei getrennte Portfolios verwenden Sie verschiedene Ordner und Ports. Der Server lauscht auf dem eigenen Rechner. Ohne vorgegebenen Port wird bei belegtem Standardport ein anderer freier Port gewählt.

Unter Linux starten und stoppen Sie das Browserpaket beispielsweise aus dem entpackten Programmordner:

```sh
./portfolio-app --data-dir /pfad/zum/portfolio --server.port=8502
./portfolio-app --data-dir /pfad/zum/portfolio --stop
```

Unter Windows verwenden Sie im Programmordner den Konsolenstarter `portfolio-app.exe`, beim installierten Ubuntu-Paket den Befehl `portfolio-breakdown-experimental`. Im macOS-Paket liegt der Konsolenstarter unter `Contents/MacOS/portfolio-cli`. Geben Sie beim Beenden denselben Datenordner wie beim Start an. Der Browsermodus lässt sich bei den Desktopstartern mit `--browser` wählen.

## Aus dem Quellcode starten {#source}

Installieren Sie die Projektumgebung im ausgecheckten Repository mit `uv sync`. Mit `uv run portfolio-app --version` prüfen Sie die Version und mit `uv run portfolio-app` starten Sie die Anwendung. Für eine vollständig lokale Demo verwenden Sie `uv run portfolio-app --offline-demo`. Die Befehlsoptionen, Dateinamen und technischen Kennungen gelten für alle Anzeigesprachen.
