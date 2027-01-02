# Positionen {#positions}

Listen, Ziele und Handelsvorschläge zeigen den hinterlegten Kurznamen. Andernfalls kürzt die App gängige Firmen- und Fondsnamen. Bei ähnlichen Namen helfen Anteilsklassen, Konten oder Ticker bei der Unterscheidung. Der vollständige Name bleibt im Instrumenteneditor erhalten.

## Bankkonten {#cash-accounts}

Wählen Sie **Positionen → Position hinzufügen → Bankkonto**. Geben Sie einen eigenen Kontonamen ein, wählen Sie die Kontoart und die Kontowährung und erfassen Sie den **Anfangssaldo** mit seinem Stichtag. Bei Festgeld können Sie die Fälligkeit ergänzen. Ist dasselbe Guthaben bereits als Position erfasst, wählen Sie diese als Quelle des Anfangssaldos. So wird das Guthaben einmal berücksichtigt.

Eine vorhandene Kategorie mit dem Namen „Cash“ wird vorausgewählt, wenn sie eindeutig ist. Sie können auch eine andere Kategorie auswählen oder das Konto ohne Zuordnung speichern. Die vorgeschlagene neue Kategorie „Cash“ wird erst zusammen mit dem Konto angelegt.

Öffnen Sie das Konto in der Übersicht oder unter **Positionen**. Die Detailansicht zeigt den Kontostand in Kontowährung und den Verlauf der Buchungen. Unter **Transaktion erfassen** können Sie Einzahlungen, Auszahlungen, Umbuchungen, Zinsen, Gebühren und Steuern eintragen. Verwenden Sie für Überträge zwischen zwei erfassten Konten derselben Währung die Umbuchung.

Ein Beispiel mit erfundenen Beträgen: Bei einem Anfangssaldo von 1.000 €, einer Einzahlung von 200 € und einer Zinsgutschrift von 5 € beträgt der neue Kontostand 1.205 €. Der Gewinn aus diesen Vorgängen beträgt 5 €. Das Fälligkeitsdatum löst keine automatische Buchung aus.

Unter **Bankkonto bearbeiten** können Sie Name, Kontoart, Kategorie und den erfassten Anfangssaldo oder Stichtag korrigieren. Bei einem aus einer Position übernommenen Guthaben liefert diese Position den Anfangsbetrag.

Kontoguthaben zählt zum Netto Portfoliowert und zum Kapitalanteil seiner Kategorie. Unter **Rebalancing → Planung** können Sie zusätzliche Mittel als **Beitrag** eingeben. Wenn Sie ein erfasstes Konto als **Finanzierungsquelle** wählen, finanziert es die vorgeschlagenen Käufe aus seinem gebuchten Saldo. Unter **Auswirkungen ansehen** sehen Sie die simulierte Abbuchung.

## Einstandskosten des Restbestands {#buy-ins}

Geben Sie den durchschnittlichen Einstandspreis je Stück oder die gesamten Einstandskosten und die Erwerbswährung ein. Die App berechnet das jeweils andere Feld. Ändert sich die Stückzahl, legt das zuletzt bearbeitete Kostenfeld fest, welcher Betrag bestehen bleibt. Kaufgebühren gehören zu den Einstandskosten. Bei einem Teilverkauf beziehen sich die gesamten Einstandskosten auf den verbleibenden Bestand.

Lassen Sie unbekannte Kosten leer. Die Position zählt bei verfügbarem Kurs weiterhin zur Aufteilung. Für die Berechnung eines Gewinns in Portfoliowährung benötigt die App vergleichbare Anschaffungskosten.

## Mehrere Käufe erfassen {#purchases}

Erfassen Sie einzelne Käufe unter **Transaktionen → Kauf hinzufügen**. Für mehrere Käufe aus einer Tabelle wählen Sie **Positionen → Importieren → Transaktions-CSV → CSV-Vorlage herunterladen**. Füllen Sie die Vorlage aus und speichern Sie sie als CSV-Datei. Prüfen Sie beim Import die Stückzahl und die Einstandskosten, bevor Sie die Buchungen übernehmen.

Kennen Sie nur den Bestand, geben Sie die Stückzahl und wahlweise die durchschnittlichen oder gesamten Einstandskosten an. Unter **Gespeicherte Kaufserien** bleiben Einträge früherer Versionen sichtbar. Mehrere Serien können dieselben Stücke enthalten. Die App übernimmt sie nicht automatisch in den Transaktionsverlauf.

## Bestände aktualisieren {#balances}

Unter **Positionen** können Sie über die weiteren Aktionen mehrere Bestände aktualisieren. Tragen Sie die Stückzahlen und gegebenenfalls Einstandskosten ein. In der Vorschau sehen Sie die Abweichungen vom gespeicherten Bestand. Das Speichern ersetzt die eingegebenen Bestände. Für einen Kauf mit eigener Buchung verwenden Sie die Transaktionserfassung. Bei einem verknüpften Konto führt die Bestandsverwaltung zum zuständigen Kontoauszug oder Verlauf.

Über **Bestände mit Stichtag prüfen** können Sie ältere Bestände übernehmen. Prüfen Sie für jedes Depot Stichtag, Stückzahl und Kosten. Wählen Sie nur bestätigte Zeilen und dann **Ausgewählte Anfangsbestände übernehmen**. Bei offenen Buchungen prüfen Sie zuerst den Verlauf unter **Transaktionen**. Bei fehlendem Stichtag können Sie das bestätigte Datum in der Tabelle ergänzen.

Für einen späteren Bestandsabgleich wählen Sie einen Stichtag nach der letzten Buchung. Nur geänderte Zeilen werden gespeichert. Der neue Gesamtbestand ersetzt die verbleibenden Lose. Die Rendite über diesen Wechsel bleibt offen. Für die Korrektur eines Fehlers bearbeiten Sie den ursprünglichen Eintrag unter **Transaktionen** und prüfen die Auswirkungen auf spätere Buchungen. Unter **Details** ändern Sie die Stammdaten.

## Kauf oder Verkauf buchen {#purchases-single}

Unter **Position hinzufügen** öffnet sich auch bei der Ersteinrichtung das Kaufformular. Geben Sie das ursprüngliche Handelsdatum an. Prüfen Sie beim ausgewählten Instrument Börse, Ticker und Handelswährung. Geben Sie Ausführungstag, Stückzahl, Preis und Gebühren ein. Mit dem Speichern entstehen die Position und ihre Kaufbuchung zusammen. Bei einem weiteren Kauf derselben Anlage wählen Sie die vorhandene Position im richtigen Depot. Legen Sie einen separaten Bestand an, wenn der Kauf zu einem anderen Konto oder Portfolio gehört.

In den Positionsdetails können Sie weitere Käufe und Verkäufe buchen. Bei einem Verkauf werden die tatsächlichen Gebühren und einbehaltenen Steuern getrennt erfasst und jeweils einmal vom Erlös abgezogen. Ein Verkauf über den verfügbaren Bestand hinaus ist nicht möglich. Prüfen Sie bei einem ähnlichen Vorgang, ob es wirklich eine zweite Transaktion war. Ist ein Verrechnungskonto verknüpft, sehen Sie vor dem Speichern den daraus folgenden Kontostand.

## Vorhandenen Bestand erfassen {#edit}

Über **Ohne Kaufhistorie erfassen** geben Sie den Gesamtbestand an einem Stichtag ein. Einstandskosten helfen bei der Gewinnberechnung. Beim Speichern entsteht unter **Transaktionen** ein Anfangsbestand zum Tagesende. Die Renditeberechnung beginnt mit dem Schlusswert am Stichtag, auch ohne späteren Kauf. Frühere Renditen bleiben ohne Belege unbekannt. Die Einbuchung löst keine Zahlung aus. Ein verknüpftes Konto berücksichtigt erst spätere Zahlungen. Mit **Kauf erfassen** kehren Sie zu Ihren Kaufangaben zurück. Die Suche findet neue und gespeicherte Anlagen, auch über Namen ohne Ticker. Bei einem Neukauf mit mehreren passenden Beständen wählen Sie das Zielkonto. Bei einem Bestand ohne Stichtag prüfen Sie zuerst, ob der Kauf bereits im Bestand enthalten ist.

Verwenden Sie für Zielgewichte und Rebalancing Kategorien. Das ältere Portfolio-Feld kann Bestände im selben Konto trennen. Ohne Kategoriebaum lässt sich das Exposure nach diesem Feld filtern.

Bei mehreren gespeicherten Anlagen mit demselben Ticker erfordert die automatische Zuordnung eine eindeutige ISIN und einen passenden Instrumenttyp über alle Konten hinweg. Ändert sich ein Treffer während der Auswahl, prüfen Sie Handelsplatz, Kennung und Kurswährung erneut. Wählen Sie vor dem Speichern eine neue Notierung oder behalten Sie den bisherigen Ticker. Eine Änderung der Kursquelle einer gespeicherten Anlage gilt für alle Konten mit dieser Anlage.

Nach der Auswahl erscheint dieselbe Übersicht wie bei einem Optionsbasiswert. Über **Details bearbeiten** ändern Sie den Namen, den Instrumenttyp oder das zugrunde liegende Exposure. Den Kurznamen für Listen und Diagramme können Sie beim Bearbeiten der Position festlegen. Bei einem weiteren Kauf für eine vorhandene Position bleiben Konto, Kategorie und Zielgewicht sichtbar und schreibgeschützt. Über **Manuelle Eingabe** können Sie selbst einen Namen und bei Bedarf einen Ticker eingeben. Wählen Sie unter **Bewertungsmethode** die **Manuelle Bewertung**, um Einheit, Stückpreis, Währung und Datum einzutragen. Mit **Automatisch** verwenden Sie wieder Marktkurse. Beim Wechsel der Börsennotierung werden manuelle Preise der bisherigen Notierung nicht übernommen.

Wenn Sie den heutigen Bestand kennen, die Käufe aber noch nicht rekonstruieren möchten, erfassen Sie eine bestehende Position mit Stückzahl und Stichtag. Prüfen Sie die Börsennotierung, auch wenn der Name des Suchergebnisses bereits passt. Sie können einen eigenen Anzeigenamen, das Depot und die Zuordnung zur Kategorie festlegen. Fehlt eine passende Kursquelle, bleiben die erfassten Bestandsdaten nutzbar.

Für Einstandskosten in einer anderen Währung benötigt die App das passende Kaufdatum, einen Umrechnungskurs oder den bereits umgerechneten Gesamtbetrag. Der Kurs ist in Einheiten der Berichtswährung je Einheit der Erwerbswährung angegeben. Liegen nur ein aktueller Kurs oder unvollständige Angaben vor, sehen Sie dies an der Kennzeichnung bzw. am fehlenden Ergebnis. Bei mehreren Kauftagen können Sie einzelne Käufe oder die Summe ihrer umgerechneten Kosten erfassen.

## Sachwerte {#physical-assets}

Erfassen Sie unter **Position hinzufügen** einen physischen Vermögenswert. Entscheiden Sie, ob der reine Metallwert oder ein individuell ermittelter Stückpreis den Wert am besten beschreibt.

### Edelmetalle zum Kassakurs {#physical-gold}

Für Gold, Silber, Platin und Palladium können Sie das Feingewicht in Feinunzen, Gramm oder Kilogramm angeben. Die Bewertung rechnet den USD-Kurs je Feinunze auf die gespeicherte Einheit und die Berichtswährung um. Bei bekannten Einstandskosten und Wechselkursen sehen Sie den nicht realisierten Gewinn oder Verlust. Für historische Renditen benötigen Sie zusätzlich die zeitlich passenden Bestände, Kurse pro gespeicherter Einheit und Wechselkurse.

### Eigener Stückpreis

Für ein Sammlerstück oder ein Gutachten wählen Sie einen manuellen Preis. Geben Sie Einheit, Anzahl, Preis je Einheit, Währung und Bewertungsdatum ein. Eine unbekannte Bewertung lässt sich offenlassen. Bei einem Einzelstück ist die Menge eins. Bei einer Sammlung bezieht sich der eingegebene Preis auf ein Stück. Die gespeicherte Einheit gilt auch für Käufe und Einstandskosten.

## Kalender

Die Kalenderansicht beginnt standardmäßig am Montag. Den Wochenbeginn können Sie in den Einstellungen des Portfolios ändern. Gespeicherte Datumswerte und das Regionalformat haben eigene Einstellungen.

## Frühere Transaktionen rekonstruieren {#transaction-history}

Wählen Sie unter **Transaktionen** die Aktion **Kauf hinzufügen** oder **Verkauf hinzufügen**. Über **Transaktion** können Sie die Art wechseln. Beim Wechsel zwischen Kauf und Verkauf bleiben Handelstag, Stückzahl, Preis, Währung und Gebühren erhalten. Die Steuer wird nur beim Verkauf berücksichtigt.

Bei einem Bestand ohne Stichtag, bei Geschäften bis einschließlich zum Bestandsstichtag oder bei offenen Buchungen ist **Speichern und abgleichen** voreingestellt. Damit öffnen Sie den Vergleich mit dem Portfolio. Erst **Verlauf übernehmen** ändert den Bestand. Jede Position steht in einer Zeile. Bei Änderungen sehen Sie den bisherigen und den neuen Wert sowie die Differenz, zum Beispiel **1.500 → 1.000 (−500)**. Unveränderte Werte erscheinen nur einmal. Bei unbekannten oder unvollständigen Kosten entfällt die Differenz. Die gelbe Warnung **Abweichende Stückzahl** direkt unter der Tabelle zeigt die bisherige und die neue Stückzahl. Bei mehreren Positionen zeigt sie, wie viele davon abweichen. Fehlt noch ein Kauf, tragen Sie ihn vor dem Übernehmen über **Kauf hinzufügen** nach.

Für mehrere Geschäfte wählen Sie **Speichern und weitere erfassen**. Die nächste Eingabe übernimmt die Transaktionsart und die Währung. Als Datum ist der heutige Tag voreingestellt. Prüfen Sie das Handelsdatum und geben Sie Stückzahl, Preis und anfallende Gebühren neu ein. Sie können zwischen Kauf und Verkauf wechseln. Wählen Sie beim letzten Geschäft **Speichern und abgleichen**. Über **Transaktionen abgleichen (N)** prüfen Sie nur die gespeicherten Geschäfte, ohne die aktuelle Eingabe zu speichern.

Die Vergleichstabelle zeigt die Stückzahl, die verbleibenden Anschaffungskosten und den Durchschnitt je Einheit für den gesamten Bestand einschließlich Rewards. Schätzwerte sind gekennzeichnet. Bei abweichender Stückzahl können Sie die belegten Käufe unter **Nur gekaufte Einheiten** separat prüfen.

Unter der Vergleichstabelle zeigt **Transaktionen** die berücksichtigten Buchungen in zeitlicher Reihenfolge. Für jede Position sehen Sie den Anfangsbestand, die Nettoänderung und den Endbestand. Zwei Käufe von 1.000 und 500 Stück ab einem Bestand von null ergeben +1.500 Stück. Stehen bereits 1.500 Stück im Portfolio, bleibt die Stückzahl bei der Übernahme unverändert. Nach einem späteren Bestandsabgleich zählt die Nettoänderung ab dessen Stichtag. Anfangsbestände und Bestandsabgleiche zählen nicht als Geschäfte. Ein Tausch zählt einmal und erscheint bei beiden Positionen. Beginnt der Verlauf bei null, weil ein gespeicherter Anfangsbestand ausgeschlossen ist, bleibt eine Warnung sichtbar.

Wenn Sie einen bereits übernommenen Kauf oder Verkauf bearbeiten, zeigt **Bestand nach dem Speichern** die bisherige und die neue Stückzahl sowie die gesamten und durchschnittlichen Einstandskosten. Prüfen Sie auch die Änderungen am verknüpften Verrechnungskonto. Beim Speichern werden die Änderungen sofort wirksam.

Für Geschäfte nach dem Bestandsstichtag sind **Kauf speichern** und **Verkauf speichern** auch ohne frühere Buchungen voreingestellt, sofern keine Buchungen offen sind. Sie aktualisieren den Bestand direkt. Das gilt auch für neue Geschäfte nach der Übernahme des Verlaufs. Mit **Als früheres Geschäft nachtragen**, **Als neuen Kauf erfassen** oder **Als neuen Verkauf erfassen** wechseln Sie die Vorschau. Ihre Eingaben bleiben erhalten. Während des Abgleichs und bei Geschäften bis einschließlich zum Bestandsstichtag ändert sich der Bestand erst mit **Verlauf übernehmen**.

Ohne Stichtag ist unklar, ob das Geschäft bereits im Bestand enthalten ist. Wählen Sie für einen neuen Kauf oder Verkauf **Anfangsbestand festlegen** und geben Sie einen Tag vor dem Handelstag an, an dem Sie die angezeigte Stückzahl hielten. **Anfangsbestand speichern** übernimmt den Bestand zum Tagesende in den Verlauf. Stückzahl und Anschaffungskosten bleiben unverändert. Prüfen Sie anschließend Ihren Entwurf und wählen Sie **Kauf speichern** oder **Verkauf speichern**. Der Stichtag bleibt auch dann gespeichert, wenn Sie das Geschäft abbrechen. Steht der Abgleich eines Anfangsbestands noch aus, können Sie unter **Speichern und abgleichen** beide Buchungen gemeinsam prüfen.

Fehlen die früheren Belege, können Sie unter **Sonstige Transaktion → Einbuchung (Anfangsbestand)** den bekannten Bestand zum Stichtag und die vorhandenen Einstandskosten erfassen. Im Abgleich finden Sie diese Funktion unter **Auswahl bearbeiten → Anfangsbestand einbuchen**. Für einen tatsächlichen Zugang von außen wählen Sie **Einlieferung**.

Bei einem PDF-Import von Consorsbank-Kauf- und Verkaufsabrechnungen wählen Sie die konkrete Position und das Depot. Die Vorschau zeigt zunächst alle Abrechnungen, zuerst Probleme und prüfbedürftige Belege, innerhalb jeder Gruppe die neuesten zuerst. Wählen Sie eine Zeile, um Wertpapierkennung, Handelstag, Stückzahl, Handelswert, Gebühren, Steuern und Abrechnungssumme vor dem Speichern zu prüfen. Deaktivieren Sie **Importbereite Abrechnungen anzeigen**, um die bereits abgeglichenen Zeilen auszublenden. Die Auswahl für den Import und die Gesamtzahlen für den Stapel bleiben dabei erhalten. Ungültige und identische Belege lassen sich nicht erneut übernehmen. Ähnliche Vorgänge sind zunächst abgewählt und müssen einzeln als eigener Handel bestätigt werden. Bei fehlender Vergleichskennung ist eine ausdrückliche Prüfung erforderlich. Eine abweichende bekannte Kennung kann nicht übergangen werden. Die App verarbeitet die PDF-Dateien lokal. Nach dem Speichern der Belege zeigt der Abgleich alle betroffenen Positionen in einer Vorher-Nachher-Tabelle. Über **Auswahl bearbeiten** können Sie einzelne Buchungen ein- oder ausschließen. Die Übernahme speichert die geprüften Bestände und die Änderungen am verknüpften Verrechnungskonto gemeinsam.

Automatisch übernommene Bestände bleiben in der Transaktionsliste und bei der Auswahl ausgeblendet. Eine selbst erfasste **Einbuchung (Anfangsbestand)** erscheint in der Liste. Solange gespeicherte Transaktionen auf die Übernahme warten, steht **Mit dem Portfolio abgleichen** über der Liste.

Für einen späteren Bestandsabgleich bei aktivem Verlauf wählen Sie **Position bearbeiten → Bestand ersetzen**. Geben Sie Stichtag, Gesamtmenge und Anschaffungskosten ein. Mit **Ersatzbestand prüfen** sehen Sie den neuen Bestand. Erst **Ersatzbestand übernehmen** beginnt einen neuen Zeitraum. Frühere Transaktionen bleiben gespeichert.

Wählen Sie bei einer einzelnen Transaktion **Bearbeiten**, um die Quelle, eine vorhandene CSV-Referenz und weitere Angaben zu sehen oder die Buchung zu korrigieren. Bei Verkäufen ermittelt die App die Kosten der abgegangenen Stücke nach FIFO. Umbuchungen zwischen Depots können den bisherigen Einstand erhalten. Ein Anfangsbestand ohne bekannte Kosten lässt daher die betreffenden monetären Gewinne offen. Zahlungsdatum, Ausführungstag und die Reihenfolge mehrerer Vorgänge am selben Tag sind unterschiedliche Angaben.

## Futures-Strategien {#futures-strategies}

Wählen Sie bei einem neuen Future **Kapital teilen mit** für eine vorhandene Strategie desselben Kontos und derselben Währung. **Separate Strategie** führt Kapital und Rendite unabhängig. Der Pfeil zeigt einzelne Produkte. Öffnen Sie die Strategie für Verlauf, Kennzahlen, Transaktionen und Details.

## Börsengehandelte Optionen {#options}

Öffnen Sie **Positionen → Position hinzufügen → Option**. Sie können einen Kontrakt oder mehrere Beine auf denselben Basiswert in einer Prämienwährung erfassen. Ein Geldkonto ist optional.

Unter **Positionen → Weitere Aktionen → Optionsstrategien** verwalten Sie bestehende Strategien, prüfen die Wertentwicklung oder simulieren eine Strategie. **Option hinzufügen** öffnet dort denselben Eingabedialog.

### Geschäft erfassen

1. Wählen Sie **Option** und suchen Sie den Basiswert nach Name oder Ticker, auch wenn Sie ihn nicht besitzen. Die normale Anlagesuche schließt Optionskontrakte aus. Bei Prämien in USD ist **Börsengehandelte US-Kontrakte** auch im EUR-Portfolio vorausgewählt. Beine und Stückzahlen können Sie bereits während der Suche festlegen. Passende Bestände erscheinen beim Tippen. Wählen Sie Börsennotierung und Verfallstag, um die verfügbaren Basispreise zu sehen. Sie können nach Verfallsjahr filtern. DTE zählt die verbleibenden Kalendertage in New York. **0DTE** erscheint bei einem Verfall am heutigen Tag. Für frühere oder nicht verfügbare Kontrakte wählen Sie **Manuelle Eingabe**. Bei anderen Prämienwährungen geben Sie die Bedingungen manuell ein.
2. Geben Sie Kauf oder Verkauf, Kontraktzahl, Call oder Put und Basispreis ein. Wählen Sie **Bein hinzufügen** für jeden weiteren Kontrakt. Wählen Sie unter **Fälligkeit** einen gemeinsamen Verfallstag oder aktivieren Sie **Unterschiedliche Laufzeiten** für **Fälligkeit 1**, **Fälligkeit 2** und weitere Termine. Wählen Sie unter **Vorlagen** die Strategie und Richtung und prüfen Sie die Beine. Bei vertikalen Spreads wählen Sie **Bull** oder **Bear**. Bei Kalender- und Diagonalspreads geben Sie den früheren Verfallstag zuerst ein. **Beine ersetzen** ersetzt die bisherigen Beine des Entwurfs und behält Basiswert und ersten Verfallstag bei. Alle Beine bleiben bearbeitbar. Prüfen Sie Basispreise, Stückzahlen, Verfallstage und Multiplikator und wählen Sie **Weiter zu den Handelsdetails**.
3. Geben Sie die tatsächliche Prämie je Einheit ein. Bei mehreren Beinen wählen Sie **Je Bein** oder **Nettoprämie**. Bei einer gemeinsamen Abrechnung wählen Sie Belastung oder Gutschrift und geben die Gesamtprämie vor Kosten ein. Ergebnisse einzelner Beine können offenbleiben. **Gebühren** und **Steuern** sind mit null vorbelegt. Geben Sie die Gesamtkosten in der Prämienwährung ein. Die App verteilt sie nach der absoluten Kontraktzahl auf den Cent genau. Die **Nettozahlung** berücksichtigt beide Kostenarten.
4. Wählen Sie den Handelstag. Lassen Sie **Bankkonto** auf **Nicht erfasst**, wenn Sie kein Guthaben führen möchten. Andernfalls wählen Sie ein Depot oder legen ein neues an. Erfassen Sie bei Bedarf den tatsächlichen Saldo vor dem ersten Geschäft in dieser Währung. Sie können den Namen ändern und eine **Kategorie** auswählen.
5. Wählen Sie **Transaktion prüfen**. Prüfen Sie die Nettozahlung und die Kontrakte, bei verknüpftem Konto auch den Saldo vor und nach der Buchung. Über **Geschäft bearbeiten** können Sie die Angaben vor dem Speichern korrigieren.

Ohne Geldkonto gilt eine Belastung als Zufluss zur Position. Erlöse verlassen das Portfolio. Gebühren und Steuern zählen zur Nettozahlung. Die App rechnet jede Zahlung zum jeweiligen Tageskurs und offene Positionen zum Bewertungskurs um. Fehlen historische Wechselkurse, bleiben betroffene Ergebnisse offen. Bei verknüpftem Konto ändern die Zahlungen dessen Saldo. Unter **Kapital** können Sie dann vorhandenes Guthaben zuordnen.

Ein gekaufter Call zu 35 und ein verkaufter Call zu 15 kosten bei Multiplikator 100 zusammen 2.000. Das Schließen zu 55 und 23 bringt 3.200 ein. Auch ohne historische Kurse ergibt sich ein Gewinn von 1.200 vor Kosten.

### Strategie verwalten

Nutzen Sie **Anpassen** für weitere Käufe, Teilverkäufe oder Richtungswechsel. **Rollen** erfasst Schließen und Eröffnen gemeinsam. Schließen Sie gegenläufige Bestände derselben Serie im selben verknüpften Depot zuerst. Strategien ohne Geldkonto sind voneinander unabhängig. Innerhalb des gewählten Beins gilt FIFO. **Korrigieren** erhält den ursprünglichen Beleg. **Bedingungen ersetzen** überträgt die Kosten jedes Loses auf angepasste Standardkontrakte mit ganzzahligen Mengen. Prüfen Sie deren Kurse manuell.

Bestätigen Sie unter **Abwickeln** wertlosen Verfall, Barausgleich, Ausübung oder Zuteilung. Ohne Bestätigung bleibt die Bewertung nach Verfall offen. Wählen Sie für die Lieferung den passenden Aktienbestand, auch bei anfänglich null Stück. Verknüpfen Sie gegebenenfalls ein bereits erfasstes Geschäft zum Basispreis. Die Differenz zwischen Übertragungspreis und Basispreis entfällt auf die Option, die Aktien werden zum Übertragungspreis bewertet. Der gemeinsame Zahlungsbetrag entspricht vor Kosten der Abrechnung zum Basispreis. Für gebuchte Lieferungen können Sie den Übertragungspreis nachreichen. Bei fehlendem Aktienbestand ist eine tatsächlich gleichzeitige Deckung erforderlich. Komplexe Lieferbedingungen, Leerverkäufe von Aktien, Steuern und Margin erfordern eine gesonderte Prüfung.

Unter **Positionen** und in der **Übersicht** erscheint ein Spread einmal. Mit dem Pfeil neben dem Spread blenden Sie die Kontrakte ein oder aus. Ein Klick auf die Strategie oder ein Bein öffnet das Positionsfenster direkt in der aktuellen Ansicht.

**Diagramme** öffnet sich mit **Bestand**. Für Bestand, Prämie und Basiswert gilt dieselbe Zeitraumauswahl. **Auszahlung** zeigt Kurse bei Verfall auf der horizontalen Achse.

- **Bestand** vergleicht den täglichen Wert der gehaltenen Kontrakte mit dem investierten Kapital in Portfoliowährung. Vor dem markierten Einstieg zeigt die gestrichelte Linie den hypothetischen Wert der Kontrakte des ersten Geschäfts mit den damaligen Schlusskursen und Wechselkursen. Diese Werte enthalten keine Gebühren und fließen nicht in die Rendite ein. Spätere Änderungen und Rollen wirken erst ab dem jeweiligen Geschäft. Zahlungen inklusive Kosten abzüglich Erlösen ergeben das investierte Kapital. Es kann negativ sein. Der Gewinn beim Überfahren der Kurve berücksichtigt auch frühere Geschäfte und Rollen.
- **Prämie** enthält auch Kurse vor dem Kauf. Wählen Sie einen einzelnen börsennotierten Kontrakt oder **Strategie**. Bei gleicher Kontraktgröße sehen Sie die Prämie je Einheit im aktuellen Verhältnis der offenen Beine. Dafür müssen alle Beine am selben Tag einen Schlusskurs haben. Diese Kurse können zu unterschiedlichen Uhrzeiten entstanden sein.
- **Basiswert** zeigt den Kurs in der Handelswährung und die Basispreise der offenen Kontrakte. Die Markierungen am unteren Rand zeigen die Geschäfte. Bei unterschiedlichen Laufzeiten steht der Verfall in der Legende.
- **Auszahlung** zeigt den Gewinn bei Verfall, die Gewinnschwellen sowie den maximalen Gewinn und Verlust bei gleichem Basiswert und Verfallsdatum.

**Kennzahlen** zeigt Delta als effektive Aktienanzahl, Theta pro Tag und Vega je Prozentpunkt impliziter Volatilität. Jede Zeile zeigt die fünf Greeks eines offenen Beins mit Vorzeichen. Die Einheiten erscheinen beim Überfahren der Spaltenüberschriften. Geldbeträge stehen in Kontraktwährung. Eine Summe setzt denselben Basiswert und einen Wert für jedes Bein voraus. Wählen Sie einen Kontrakt für Kursdetails, Hebel und Volatilität.

**Transaktionen** fasst die Beine jeder Ausführung zusammen. Der Nettobetrag enthält Gebühren und Steuern. Bei einer Nettoprämie bleiben die Einzelpreise unbekannt, bis Sie sie ergänzen. Über **Bearbeiten** prüfen Sie eine Korrektur der gesamten Ausführung.

**Details** zeigt die Kontrakte und Kosten. Unter **Renditen nach Zeitraum** können Sie Zeitraum und Währung wählen, den Gewinn je Kontrakt einsehen und die täglichen Schlusskurse auf Lücken prüfen. Die zeitgewichtete Rendite (TWR) und die annualisierte geldgewichtete Rendite (XIRR) beziehen sich nur auf die gesamte Strategie. Bei gesonderter Finanzierung sehen Sie auch das zugewiesene Kapital und das finanzierte Eigenkapital. Über **Position bearbeiten** verwalten Sie die Strategie oder erfassen Kurse. Negative Stückzahlen kennzeichnen Short-Positionen. Die Menge zählt Einheiten im aktuellen Kontraktverhältnis. Bei einem verbleibenden Bein sehen Sie die tatsächliche Kontraktzahl.

Der Strategiegewinn umfasst den aktuellen Wert und alle Zahlungen einschließlich Kosten. Die Prozentangabe bezieht sich auf die Anfangsbelastung in Portfoliowährung. Bei einer Gutschrift oder weiteren Eröffnungen kann sie entfallen. Die Gewinne der einzelnen Beine beziehen sich auf die offenen Lose. Nach Teilverkäufen können sie vom Gesamtergebnis abweichen. Bei einer Nettoprämie kann der Gesamtgewinn auch ohne Einzelpreise bekannt sein.

Eine reine Optionskategorie berücksichtigt die Geschäfte als Zahlungsströme, auch bei verknüpftem Depot. Das Gesamtportfolio zählt Guthaben und Optionswerte jeweils einmal. Geschlossene Strategien bleiben im Vergleich der Wertentwicklung enthalten. Für den Verlauf braucht die App datierte Bewertungen. Für den aktuellen Gewinn kann bereits der letzte Kurs ausreichen.

### Kurse, Rendite und Exposure

- **Kurse und Greeks** erfasst datierte Bewertungen, Kassakurs und Sensitivitäten je Long-Einheit. Das Put-Delta ist negativ. Am selben Tag hat der manuelle Kurs Vorrang. Gelistete Kontrakte aktualisieren sich im Hintergrund. Der letzte Handel darf höchstens vier Kalendertage zurückliegen. Für einen Mittelkurs sind ein eigener Zeitstempel innerhalb von 15 Minuten und positive, ungekreuzte Kurse mit einer Spanne von höchstens 20 % des Mittelkurses erforderlich. Bei einem am Wochenende oder an einem Börsenfeiertag erfassten US-Kontrakt kann der Kurs des letzten Handelstags bis zum nächsten Handelstag gelten. Für automatische Schätzungen darf der Aktienkurs höchstens 30 Minuten vom Optionshandel abweichen. Bei einem späteren Kurs mit größerem Abstand verwendet die App den letzten abgeschlossenen Minutenkurs vor dem Optionshandel. Mit der daraus abgeleiteten impliziten Volatilität schätzt sie das Delta zum späteren Aktienkurs desselben Tages. Fehlen passende Daten, kann die Prämie trotzdem in die Kapitalaufteilung einfließen. Das Exposure bleibt dann unbekannt.
- Verfügbare Schlusskurse werden für die Haltedauer nachgeladen. Ergänzen Sie Lücken unter **Tagesschluss** oder per CSV mit `contract,date,close,currency`. Geben Sie die angezeigte Kontraktkennung, das ISO-Datum, den positiven Schlusskurs je Einheit und die Währung ein. Prüfen Sie die Vorschau. Die aktuelle Bewertung kann als vorläufiger Endwert für heute dienen. Historische Schlusskurse bleiben davon unberührt.
- **Wertentwicklung** zeigt Zeiträume und die gesamte Historie einschließlich geschlossener Positionen. Lücken kennzeichnen fehlende Belege. Guthaben, offene Zahlungen und Optionswerte gehen mit ihrem Vorzeichen einmal ins Portfolio ein. Für den Ergebnisbeitrag zählt der Wechselkurs am jeweiligen Ausführungs- oder Bewertungstag. Unter **Kapital** ordnen Sie vorhandenes Guthaben ab spätestens dem ersten Handelstag für Strategiewert, zeitgewichtete Rendite und annualisierten XIRR zu. Eine vereinnahmte Prämie bildet keine Renditebasis. Die Rendite auf die Anfangsbelastung umfasst Kosten und entfällt bei weiteren Eröffnungen.
- Das Marktexposure ergibt sich aus Kontraktzahl mit Vorzeichen × Einheiten je Kontrakt × Delta je Long-Einheit × Kassakurs, umgerechnet in die Portfoliowährung. Zwei gekaufte Calls mit Delta 0,80 und je 100 Einheiten entsprechen 160 effektiven Aktien. Bei einem Kurs von 200 beträgt das Exposure 32.000, bei einer Prämie von 60 der Optionswert 12.000. Die ETF-Aufschlüsselung gilt für den Basiswert. Auch bei einem Nettoexposure von null kann das Bruttoexposure erheblich sein.

### Szenario untersuchen

**Simulieren** vergleicht eine Vorlage oder Kopie offener Beine mit Aktien und einem Call am Geld. Ändern Sie Datum, Kurs und Volatilität. Der hypothetische Kauf wird aus Guthaben bezahlt. Andere Positionen bleiben konstant. Der Portfoliovergleich setzt vollständige Exposure-Daten in der Szenariowährung voraus. Es erfolgt keine Buchung. Das Auszahlungsprofil bei Verfall erfordert einen gemeinsamen Basiswert und Verfallstag. Vorher verwendet die App Black–Scholes–Merton oder ein Binomialmodell mit vorzeitiger Ausübung und 365 Tagen pro Jahr. Automatische USD-Schätzungen verwenden interpolierte [US-Staatsanleiherenditen](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve) als Näherung für stetige Zinsen und schreiben die Ausschüttungsrendite des letzten Jahres fort. Prüfen Sie diese Annahmen besonders bei langen Laufzeiten.
