# Versionen und Aktualisierung {#releases}

## Mehrere Portfolios, Transaktionsverlauf und Futures-Planung in Version 0.5.0 {#version-050}

- Über die Kopfzeile können Sie **[Portfolios verwalten](storage.md#portfolios)**. Legen Sie ein leeres Portfolio an oder duplizieren Sie ein bestehendes, um eine andere Planung auszuprobieren. Unter **Aktionen** können Sie Portfolios umbenennen, archivieren oder löschen. Speichern Sie Änderungen vor dem Wechsel. Alle Tabs derselben laufenden App verwenden das aktive Portfolio.
- Unter **[Transaktionen](positions.md#transaction-history)** können Sie mit **Speichern und weitere erfassen** mehrere frühere Geschäfte eingeben und gemeinsam abgleichen. Geschäfte nach dem bestätigten Stichtag aktualisieren den Bestand in der Regel direkt. Ist ein Geschäft bereits im Bestand enthalten, erfassen Sie es als früheres Geschäft. Für Tabellen verwenden Sie **Importieren → Transaktions-CSV**. Gespeicherte Kaufserien bleiben verfügbar.
- **Mit dem Portfolio abgleichen** zeigt bei CSV-, PDF- und manuellen Eingaben die Stückzahl, die verbleibenden Anschaffungskosten und die Durchschnittskosten des gesamten Bestands. Achten Sie auf Hinweise zu Schätzwerten. Bei abweichender Stückzahl können Sie **Nur gekaufte Einheiten** aufklappen.
- Prüfen Sie unter **[Vorabpauschale](taxes.md)** die für das gewählte Jahr erkannte Ausschüttungspolitik und die Vorschau vor dem Speichern. Ändern Sie eine Angabe, bleiben die übrigen Werte automatisch ermittelt.
- **[Futures-Strategien](futures.md#strategy-collateral)** können gemeinsame Sicherheiten verwenden. [Planen Sie einen Beitrag](rebalance.md#plan-a-contribution-with-futures) für Käufe und Futures, vergleichen Sie Vorschläge nach Anzahl der Geschäfte oder benötigten Sicherheiten und passen Sie einzelne Zuführungen an. Freigegebene Produkte können dem nächsten Quartalsverfall folgen. Fest gewählte Termine bleiben erhalten.
- Das **[Marktexposure](exposure.md)** kann die Zusammensetzung unterstützter Index-Futures wie FMEU anhand eines ETFs aufschlüsseln, auch wenn Sie den ETF nicht besitzen. In den **[erweiterten Studien](futures.md)** vergleichen Sie Finanzierungsregeln an einem Beispiel oder für eine einzelne Fälligkeit aus Ihrem Bestand.

### Von Version 0.4.2 aktualisieren {#upgrade-050}

Speichern Sie offene Änderungen und [erstellen Sie eine Sicherung](storage.md#backup). Bei einer Windows-Setup-Installation wählen Sie **App-Menü → Info und Updates**. Für die portable Version, Ubuntu und macOS folgen Sie der [Anleitung für Ihre Plattform](install.md#update). Das bisherige Portfolio bleibt in seinem Ordner. Sichern Sie jedes neue Portfolio separat.

Beim Zusammenfassen von Futures-Anlagen zu einer Strategie erhält das Journal Version 8. Auch nach dem Trennen bleibt diese Version erhalten. Beim Speichern der Hebel- oder Futures-Einstellungen können Felder hinzukommen, die Version 0.4.2 nicht lesen kann. Für die Rückkehr zu Version 0.4.2 stellen Sie die vollständige Sicherung vor dem Update in einem separaten Ordner wieder her.

## Transaktionen vor dem Abgleich auswählen in Version 0.4.2 {#version-042}

- Das **App-Menü** zeigt die Befehle direkt an. Öffnen Sie es mit der Eingabetaste, wechseln Sie mit den Pfeiltasten zwischen den Befehlen und kehren Sie mit Escape zur Menüschaltfläche zurück.
- Wählen Sie nach der Zuordnung in einer [Transaktions-CSV](import.md#transactions) einzelne Buchungen aus oder nutzen Sie **Nach Position auswählen**. Verknüpfte Zeilen haben ein gemeinsames Kontrollkästchen. **Mit dem Portfolio abgleichen** öffnet ein separates Dialogfenster. Mit **Auswahl bearbeiten** kehren Sie zu Ihren markierten Buchungen zurück. Öffnen Sie den Abgleich erneut und wählen Sie zum Speichern **Import übernehmen**.
- Entfernen Sie das Häkchen einer ähnlichen Buchung, um sie bei diesem Import zu überspringen. Ist es derselbe Vorgang, wählen Sie vor der Übernahme **Als Duplikat merken**. Die Auswahl nach Position überspringt gemerkte Duplikate, bis Sie **Duplikatentscheidung zurücknehmen** wählen.
- Bei [Buchungen aus PDFs und manuellen Eingaben](positions.md#transaction-history) sehen Sie denselben Vorher-Nachher-Vergleich wie beim CSV-Import im bereits geöffneten Positionsfenster. Vergleichen Sie Stückzahl, Kaufkosten der noch gehaltenen Einheiten und durchschnittlichen Kaufpreis. Ein Hinweis unter der Tabelle nennt Positionen mit geschätzten Kaufpreisen und, sofern bekannt, die zugehörigen Daten.
- Wenn Sie eine Buchung einer anderen Position zuordnen, prüfen und bestätigen Sie die zu ersetzenden Bestände erneut.

### Von Version 0.4.1 aktualisieren {#upgrade-042}

Speichern Sie offene Änderungen und [sichern Sie Ihren Arbeitsbereich](storage.md#backup). Bei einer Windows-Setup-Installation von 0.4.1 wählen Sie **App-Menü → Hilfe → Nach Updates suchen**. In 0.4.2 finden Sie die Updatesuche unter **App-Menü → Info und Updates**. Für die portable Version, Ubuntu und macOS folgen Sie der [Anleitung für Ihre Plattform](install.md#update). Öffnen Sie nach der Aktualisierung Ihren bisherigen Arbeitsbereich.

## CSV-Import je Position prüfen in Version 0.4.1 {#version-041}

- Wählen Sie nach der Zuordnung der Anlagen in einer Transaktions-CSV **Mit dem Portfolio abgleichen**. Eine Tabelle zeigt für jede Position, wie sich Stückzahl, Kaufkosten der noch gehaltenen Einheiten und durchschnittlicher Kaufpreis ändern würden. Rewards zählen zur Stückzahl. Der Durchschnittspreis bezieht sich nur auf gekaufte Einheiten. [Transaktions-CSV prüfen](import.md#transactions).
- Zunächst sind alle betroffenen Positionen ausgewählt. Entfernen Sie das Häkchen einer Position oder öffnen Sie **Transaktionen auswählen**, um einzelne Buchungen zurückzustellen. Verknüpfte Buchungen bleiben zusammen. Die Vorschau zeigt die neuen Bestände, bevor Sie **Import übernehmen** wählen. Ihre Auswahl bleibt beim Wechsel zurück zur Zuordnung erhalten. Um zurückgestellte Buchungen später zu importieren, laden Sie die ursprüngliche Datei erneut hoch.
- Beim Prüfen früherer Transaktionen einer Position sehen Sie zuerst den Bestandsvergleich. Nach dem Erfassen eines Anfangsbestands kehren Sie mit derselben Transaktionsauswahl zum Vergleich zurück. Wenn Sie Bestände ersetzen, finden Sie **Neue Bestände speichern** direkt bei den geprüften Änderungen. [Frühere Transaktionen](positions.md#transaction-history) · [Bestände aktualisieren](positions.md#balances).
- In der Allokation steht **Gruppierung aufheben** direkt an der Tabelle. Beim Öffnen und Verlassen einer Kategorie bleiben die Kennzahlen an ihrem Platz. Regeln für gleitende Durchschnitte speichern Sie bei den letzten Einstellungen oberhalb des Diagramms.

### Von Version 0.4.0 aktualisieren {#upgrade-041}

Speichern Sie offene Änderungen und [sichern Sie Ihren Arbeitsbereich](storage.md#backup). Bei einer Windows-Setup-Installation wählen Sie **App-Menü → Hilfe → Nach Updates suchen**. Für die portable Version, Ubuntu und macOS folgen Sie der [Anleitung für Ihre Plattform](install.md#update). Öffnen Sie nach der Aktualisierung Ihren bisherigen Arbeitsbereich.

## Deutsche Oberfläche und regionale Formate in Version 0.4.0 {#version-040}

Wählen Sie im Willkommensfenster oder unter **App menu → Preferences → Language** die Option **Deutsch**. Beim ersten Start ist Englisch eingestellt. Unter [Erste Schritte](getting-started.md#sprache-und-regionale-formate) erfahren Sie, wie Sie das bisherige Zahlen- und Datumsformat beibehalten oder das deutsche Format wählen. Die App merkt sich beide Einstellungen und öffnet die Offline-Hilfe in der gewählten Sprache.

Sie können dasselbe Portfolio in beiden Sprachen öffnen. Beim Sprachwechsel bleiben Ihre Bestände, Buchungen und Kategorienamen sowie die Importregeln und Exportformate erhalten.

### Von Version 0.3.2 aktualisieren {#upgrade-040}

Speichern Sie offene Änderungen und [sichern Sie Ihren Arbeitsbereich](storage.md#backup). Bei einer Windows-Setup-Installation öffnen Sie **App menu → Help → Check for updates**. Für die portable Version, Ubuntu und macOS folgen Sie der [Anleitung für Ihre Plattform](install.md#update). Öffnen Sie nach der Aktualisierung Ihren bisherigen Arbeitsbereich.

## Beitragsplanung und Aktienbeiträge in Version 0.3.2 {#version-032}

- Unter **Rebalancing → Planung** können Sie einen Beitrag dem gesamten Portfolio oder einer Kategorie zuweisen. Die **Aufschlüsselung des Beitrags** zeigt, wie viel jede Kategorie erhält und welche Käufe sie vorschlägt. Einzelne Käufe können Sie bearbeiten oder überspringen, ein Kategoriebudget neu verteilen oder als Guthaben behalten. **Auswirkungen ansehen** zeigt Gewichte und Zielabweichungen, auch bei Finanzierung aus einem erfassten Bankkonto. Zur [Beitragsplanung](rebalance.md#plan-a-contribution-by-level).
- Unter **Exposure → Vermögenswerte** zeigen die **Details** einer Aktie deren geschätzten Beitrag zur Vermögensentwicklung aus direkten und über ETFs gehaltenen Anteilen. Quellen und Zeiträume lassen sich auch bei nur teilweise belegter Haltedauer nachvollziehen. Beim Umschalten zwischen **Beitrag** und **Quellen** bleibt der Tastaturfokus im Dialog. Mit Escape kehren Sie zur Aktienzeile zurück. Zum [Beitrag einer Aktie](exposure.md#estimate-a-stocks-contribution-to-wealth).
- Unter **Positionen → Import → Wertpapierabrechnungen (PDF)** können Sie eine importbereite Abrechnung wählen und deren Transaktion prüfen, bevor Sie den Stapel speichern. Zur [Prüfung der Abrechnungen](positions.md#transaction-history).
- Wechseln Sie in den Positionsdetails von **Verlauf** zu **Transaktionen**, bleibt die Transaktionsliste auch bei einer gleichzeitigen Kursaktualisierung geöffnet. Neu geladene Kurse erscheinen im Diagramm des offenen Dialogs.
- Im Kontoauszug eines Bankkontos öffnet die Eingabetaste die Details einer korrigierten Einzahlung auch während einer Hintergrundaktualisierung.
- Bestätigen Sie während einer Hintergrundaktualisierung eine Überwachungsmeldung, verstummt sie für den laufenden Vorfall. Die Regel bleibt aktiv.

### Von Version 0.3.1 aktualisieren {#upgrade-032}

Speichern Sie offene Änderungen und [sichern Sie den Arbeitsbereich](storage.md#backup). Bei einer Windows-Setup-Installation wählen Sie **App-Menü → Hilfe → Nach Updates suchen**, anschließend **Update herunterladen** und **Beenden und aktualisieren**. Für andere Installationen folgen Sie den [Aktualisierungsschritten für Ihre Plattform](install.md#update). Öffnen Sie anschließend denselben Arbeitsbereich und prüfen Sie die gespeicherten Ziele unter **Rebalancing → Ziele**.

## Version 0.3.1 {#version-031}

- Unter **Positionen** sehen Sie bei der Auswahl einer Börsennotierung den Handelsplatz und die Handelswährung. Bei der Korrektur einer Transaktion bleiben Eingaben nach einem Prüfungsfehler erhalten.
- Die **Übersicht** öffnet die Aufteilung. Diagramme für Aufteilung und Wertentwicklung lassen sich im Vollbild öffnen. Die Investitionsplanung einer Kategorie zeigt die Auswirkungen einer zusätzlichen Einzahlung oder eines Betrags von einem erfassten Bankkonto.
- Unter **Exposure** können Sie die Ansicht auf Unternehmen begrenzen und anschließend direkte Aktienbestände zusammen mit Unternehmensanteilen über Fonds untersuchen.
- In der Zielplanung sehen Sie, welche Vorgaben dem Plan zugrunde liegen. Wenn eine fehlende Aufteilung die Berechnung verhindert, können Sie die betreffende Aufteilung öffnen. In der Steueransicht lassen sich die Eingaben je Fonds und Konto prüfen.

## Aktualisieren {#upgrade-031}

Speichern Sie offene Entwürfe und erstellen Sie eine [Sicherung](storage.md#backup). Bei einer über das Windows-Setup installierten Version können Sie im App-Menü unter Hilfe nach Updates suchen. Nach dem Herunterladen und Prüfen startet **Beenden und aktualisieren** das Setup. Bei portablen Installationen, unter Ubuntu oder macOS verwenden Sie das Paket für Ihre Plattform. Öffnen Sie denselben Arbeitsbereich wieder und prüfen Sie Version, Positionen und Zielvorgaben.

## Frühere Versionen

Version 0.3.0 erweiterte die historische Portfolioansicht, die Demo und die geführte Einführung. Flexible Kategorien können Positionen unter einem gemeinsamen Ziel mit getrennten Kauf- und Verkaufsprioritäten führen. Die Erfassung unterstützt Bankkonten, physische Anlagen und beim Verkauf gezahlte Steuern. Version 0.2.1 ergänzte die Schätzung der [Vorabpauschale](taxes.md). Die mit der jeweiligen Version ausgelieferte Dokumentation beschreibt deren Bedienung.
