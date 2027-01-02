# Bestände und Transaktionen importieren {#import}

Unter **Positionen → Importieren** können Sie Transaktionen aus einer CSV-Datei einlesen, unterstützte Consorsbank-Kauf- und Verkaufsabrechnungen als PDF prüfen oder ein leeres Portfolio mit einer Bestandsübersicht befüllen.

## Bestandsübersicht prüfen {#review}

1. Laden Sie die CSV-, TXT-, TSV- oder Excel-Datei hoch. Prüfen Sie Tabellenblatt, Kopfzeile, Zeichensatz und Trennzeichen in der Vorschau.
2. Wählen Sie das Zahlenformat der **Quelldatei**. Die Sprache der Oberfläche und das regionale Anzeigeformat bestimmen die Interpretation der Datei nicht.
3. Ordnen Sie die Spalten für Namen und Stückzahl zu. Schließen Sie Überschriften und Summenzeilen aus. Prüfen Sie, ob Mengen in Stück und Kurse je Stück angegeben sind.
4. Ergänzen Sie bekannte Kennungen, Anschaffungskosten, Währungen und Kursdaten. Anschaffungskosten können als Durchschnitt je Stück oder als Gesamtkosten des verbleibenden Bestands erfasst werden. Fehlende Angaben bleiben leer.
5. Geben Sie je Datei den bestätigten Stichtag des Bestands an. Ohne Stichtag bleibt der Bestand ohne persönlichen Renditeverlauf. Das Kursdatum gilt ausschließlich für die Bewertung.
6. Prüfen Sie die Positionen und speichern Sie die Auswahl. Ziele und Klassifikationen können Sie anschließend festlegen.

## Transaktionen prüfen {#transactions}

Ordnen Sie jede Anlage einer vorhandenen oder neuen Position zu. Prüfen Sie die rekonstruierten Bestände, Gebühren, Währungen und erkannten Duplikate. Bei PDF-Abrechnungen beziehen sich offene Fragen auf die einzelne Abrechnung. Erst mit der Übernahme werden die geprüften Angaben gespeichert.

Bei Geschäften bis einschließlich zum Stichtag prüfen Sie, ob diese bereits im Anfangsbestand enthalten sind. Schließen Sie die betreffenden Geschäfte aus oder bestätigen Sie die Ersetzung des Anfangsbestands. Bestätigen Sie einen Start bei null nur, wenn der erste Erwerb erfasst ist. Bei einer unvollständigen Historie benötigen Sie einen belegten früheren Anfangsbestand.

### Spalten der Transaktions-CSV

Wählen Sie unter **Positionen → Importieren → Transaktions-CSV** die Aktion **CSV-Vorlage herunterladen**. Füllen Sie die Vorlage in Ihrer Tabellenkalkulation aus und exportieren Sie die Tabelle als UTF-8-CSV mit Kommas als Trennzeichen. Excel-Dateien können Sie direkt nur für Bestandsübersichten hochladen.

Die Spaltennamen und Werte für die Transaktionsart gelten in jeder Oberflächensprache. Die Vorlage enthält sieben Spalten.

| Spalte | Bedeutung |
| --- | --- |
| `reference` | Eindeutige Referenz der Transaktion, auch über mehrere Dateien hinweg. Behalten Sie die Referenz bei einer Korrektur bei. |
| `date` | Transaktionsdatum im Format `YYYY-MM-DD`. |
| `type` | `buy` (Kauf), `sell` (Verkauf), `income` (Ertrag), `fee` (Gebühr), `exchange` (Tausch), `transfer_in` (Zugang), `transfer_out` (Abgang) oder `opening` (Anfangsbestand). |
| `asset` | Anlage, die Sie beim Import einer Position zuordnen. |
| `quantity` | Bei einem Geldertrag oder einer in Geld bezahlten Gebühr tragen Sie null ein, sonst die Stückzahl als positiven Wert. |
| `amount` | Je nach Vorgang der Handelswert ohne Gebühren, der Ertrag, der Wert beim Übertrag oder die Anschaffungskosten des Anfangsbestands. Ein leeres Feld bedeutet, dass der Betrag unbekannt ist. |
| `currency` | Währung des Betrags. |

Optional sind `fee`, `fee_currency`, `fee_asset`, `received_asset`, `received_quantity`, `acquisition_cost`, `acquisition_currency`, `order`, `estimated` und `note`. Geben Sie beim Tausch auch die erhaltene Anlage und Stückzahl an. Bei einem Zugang bezeichnet `amount` den Wert zum Zeitpunkt des Übertrags und `acquisition_cost` die übernommenen Anschaffungskosten. Ein Anfangsbestand zählt weder als Kauf noch als Einzahlung.

Ohne die Spalte `fee` setzt der Import keine zusätzlichen Gebühren an. Ist die Spalte vorhanden, bedeutet ein leeres Feld „unbekannt“. Tragen Sie für eine bekannte Gebühr von null ausdrücklich `0` ein. Mit `estimated=yes` kennzeichnen Sie geschätzte Beträge. Für Transaktionen am selben Tag gilt zunächst die Reihenfolge der Zeilen. Mit `order` können Sie die tatsächliche Ausführungsreihenfolge angeben.

Wählen Sie unter **Position** das Ziel für jede Anlage. Prüfen Sie bei
gleichen Namen das Konto und das Börsenkürzel. Kurze Listen zeigen alle
Möglichkeiten direkt, längere Listen lassen sich in der Zeile durchsuchen.
Bei **Neue Position** tragen Sie den Namen daneben ein. Entfällt eine
ausgewählte Position während der Prüfung, wählen Sie das Ziel erneut.

Die gewählte Börsennotierung und ihre Wertpapierdaten bleiben der jeweiligen
Position im Import zugeordnet. Fehlen die Daten, wählen Sie die Notierung erneut aus
oder wählen Sie **Keine Börsennotierung**, sofern verfügbar.

### Doppelte Zeilen und Korrekturen

Identische Zeilen mit derselben Referenz erscheinen in der Prüfung als Wiederholungen und werden nur einmal übernommen. Vergeben Sie für getrennte Ausführungen jeweils eigene Referenzen, auch bei gleichem Datum, Kurs und gleicher Stückzahl. Enthält eine Datei für dieselbe Referenz unterschiedliche Angaben oder sowohl Zeilen mit als auch ohne Ausführungsreihenfolge, müssen Sie die angezeigten Zeilen vor dem Import korrigieren.

Beim erneuten Hochladen bleiben bereits übernommene Transaktionen und spätere manuelle Änderungen erhalten. Weicht eine neue Quellzeile von der früheren Fassung ab, entscheiden Sie für jede Korrektur, ob der gespeicherte Stand gelten oder die Änderung geprüft werden soll. Speichern Sie die Entscheidungen, auch wenn Sie alle bisherigen Werte behalten. Ähnliche Transaktionen aus verschiedenen Quellen können Sie beim Abgleich einzeln prüfen.

Ist kein Anfangsbestand erfasst, geht die Vorschau vor der ersten Bewegung von null aus. Wenn Sie die Anlage zu diesem Zeitpunkt bereits hielten, tragen Sie den Anfangsbestand in der CSV oder in der Historie der Position ein. Prüfen Sie die rekonstruierten Stückzahlen und Anschaffungskosten vor der Übernahme. Die Vorschau zeigt beim direkten Import und beim späteren Abgleich unter **Transaktionen** dieselben Werte. Die verbleibenden Anschaffungskosten und der Durchschnitt je Einheit beziehen sich auf den gesamten Bestand einschließlich Rewards. Bei geschätzten Kosten nennt ein Hinweis unter der Tabelle die betroffene Position und, sofern bekannt, das Datum.

Weicht die Zahl der gekauften Einheiten vom Gesamtbestand ab, zeigt **Nur gekaufte Einheiten** die belegten Käufe mit anteiligen Kaufgebühren. Im Tausch erworbene Einheiten zählen zu den Käufen. Bei ungeklärter Herkunft beziehen sich Teilwerte nur auf belegte Käufe. Verkäufe und in Einheiten bezahlte Gebühren verbrauchen zuerst die ältesten Einheiten. Sie können die Quelldaten auch separat als Beleg speichern.

Nach dem Hochladen wählen Sie die einzelnen Buchungen aus. Zusammengehörige CSV-Zeilen haben ein gemeinsames Kontrollkästchen. Mit **Nach Position auswählen** ändern Sie dieselbe Auswahl für eine ganze Position. Die Prüfung öffnet sich in einem Dialog und zeigt die Bestände vor und nach dem Import. Mit **Auswahl bearbeiten**, mit der Escape-Taste oder durch Schließen des Dialogs kehren Sie zu Ihren markierten Buchungen zurück. Die Auswahl für eine ganze Position überspringt gemerkte Duplikate. Wenn Sie die Duplikatentscheidung aufheben, können Sie diese Buchungen wieder auswählen. Abgewählte Buchungen können Sie beim nächsten Hochladen übernehmen. Bei einer abgewählten Buchung mit Duplikatverdacht können Sie mit **Als Duplikat merken** die Entscheidung auch für spätere Importe speichern. Schätzungen stehen direkt am Betrag. **CSV-Zeile** zeigt die genauen Quelldaten.

## Kursquelle verknüpfen {#live-listings}

Bei mehreren gespeicherten Instrumenten wählen Sie vor der Suche eines
aus. Vergleichen Sie bei gleichen Namen die Kennungen. ISIN und vorhandene
Instrumentenarten müssen für alle Konten übereinstimmen. Korrigieren Sie
die Instrumentenart bei Bedarf unter **Position bearbeiten**.

Widersprechen aktuelle Angaben einem Kursvorschlag im Transaktionsimport,
wählen Sie die passende Notierung erneut aus. Bei einer neuen Position
können Sie die Kursquelle auch leer lassen. Ein vorübergehender Ausfall
der Suche löscht Ihre Auswahl nicht.

Öffnen Sie unter **Positionen → Weitere Aktionen** die Verknüpfung mit einer Kursquelle. Vergleichen Sie ISIN, Börsenplatz und Kurswährung. Ein vorhandener manueller Kurs kann erhalten bleiben. Der Wechsel zur laufenden Kursversorgung muss ausdrücklich ausgewählt werden.
