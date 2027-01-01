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

## Kauf oder Verkauf buchen {#purchases-single}

Für den Kauf eines Wertpapiers wählen Sie unter **Position hinzufügen** den Neukauf. Prüfen Sie beim ausgewählten Instrument Börse, Ticker und Handelswährung. Geben Sie Ausführungstag, Stückzahl, Preis und Gebühren ein. Mit dem Speichern entstehen die Position und ihre Kaufbuchung zusammen. Bei einem weiteren Kauf derselben Anlage wählen Sie die vorhandene Position im richtigen Depot. Legen Sie einen separaten Bestand an, wenn der Kauf zu einem anderen Konto oder Portfolio gehört.

In den Positionsdetails können Sie weitere Käufe und Verkäufe buchen. Bei einem Verkauf werden die tatsächlichen Gebühren und einbehaltenen Steuern getrennt erfasst und jeweils einmal vom Erlös abgezogen. Ein Verkauf über den verfügbaren Bestand hinaus ist nicht möglich. Prüfen Sie bei einem ähnlichen Vorgang, ob es wirklich eine zweite Transaktion war. Ist ein Verrechnungskonto verknüpft, sehen Sie vor dem Speichern den daraus folgenden Kontostand.

## Vorhandenen Bestand erfassen {#edit}

Verwenden mehrere gespeicherte Instrumente denselben Ticker, prüft die App
die ISIN und die Instrumentenart für alle zugehörigen Konten. Bei unklarer
Zuordnung wählen Sie unter **Bestehendes Instrument** den passenden Eintrag
oder suchen Sie einen anderen Börsenplatz. Das Suchfeld über einer langen
Liste gespeicherter Instrumente filtert nur lokal. Die Auswahl und die
eingegebene Stückzahl bleiben erhalten.

Bei mehreren passenden Konten werden Ihre Angaben zu Konto, Portfolio und
Kategorie berücksichtigt. Bleiben mehrere Ziele möglich, wählen Sie das
passende Konto für den Kauf. Ein neu eingegebenes Konto bleibt im Entwurf.

Ändert sich ein Suchtreffer, prüfen Sie Börsenplatz, Währung und Kennung
erneut. Zum Speichern wählen Sie einen Treffer oder behalten den bisherigen
Ticker bei. Ein manueller Kurs gilt für die gewählte Notierung. Prüfen Sie
nach einem Wechsel die Einheit, den Preis, die Währung und das Kursdatum.

Wählen Sie unter **Kursquelle verknüpfen** bei gleichen Namen das gespeicherte
Instrument anhand von Ticker oder ISIN. Die Suche über einer langen Liste
filtert lokal und behält die Auswahl bei. Prüfen Sie Börsenplatz und
Kurswährung. Das Ersetzen eines manuellen Kurses bestätigen Sie separat.
Die Notierung gilt für alle Konten mit diesem Instrument.

Bei widersprüchlichen Kennungen, Instrumentenarten oder Kurseinheiten
blendet die App den Treffer aus oder fordert Sie zu einer erneuten Prüfung
auf. Gespeicherte Kurse bleiben erhalten. Ist der Dienst nicht erreichbar,
können Sie weiterhin im lokalen Katalog suchen.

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

Ohne Stichtag ist unklar, ob das Geschäft bereits im Bestand enthalten ist. Wählen Sie für einen neuen Kauf oder Verkauf **Anfangsbestand festlegen** und geben Sie einen Tag vor dem Handelstag an, an dem Sie die angezeigte Stückzahl hielten. **Anfangsbestand speichern** speichert nur den Stichtag. Stückzahl und Anschaffungskosten bleiben unverändert. Prüfen Sie anschließend Ihren Entwurf und wählen Sie **Kauf speichern** oder **Verkauf speichern**. Der Stichtag bleibt auch dann gespeichert, wenn Sie das Geschäft abbrechen. Steht der Abgleich eines Anfangsbestands noch aus, können Sie unter **Speichern und abgleichen** beide Buchungen gemeinsam prüfen.

Fehlen die früheren Belege, können Sie unter **Sonstige Transaktion → Einbuchung (Anfangsbestand)** den bekannten Bestand zum Stichtag und die vorhandenen Einstandskosten erfassen. Im Abgleich finden Sie diese Funktion unter **Auswahl bearbeiten → Anfangsbestand einbuchen**. Für einen tatsächlichen Zugang von außen wählen Sie **Einlieferung**.

Bei einem PDF-Import von Consorsbank-Kauf- und Verkaufsabrechnungen wählen Sie die konkrete Position und das Depot. Die Vorschau zeigt zunächst alle Abrechnungen, zuerst Probleme und prüfbedürftige Belege, innerhalb jeder Gruppe die neuesten zuerst. Wählen Sie eine Zeile, um Wertpapierkennung, Handelstag, Stückzahl, Handelswert, Gebühren, Steuern und Abrechnungssumme vor dem Speichern zu prüfen. Deaktivieren Sie **Importbereite Abrechnungen anzeigen**, um die bereits abgeglichenen Zeilen auszublenden. Die Auswahl für den Import und die Gesamtzahlen für den Stapel bleiben dabei erhalten. Ungültige und identische Belege lassen sich nicht erneut übernehmen. Ähnliche Vorgänge sind zunächst abgewählt und müssen einzeln als eigener Handel bestätigt werden. Bei fehlender Vergleichskennung ist eine ausdrückliche Prüfung erforderlich. Eine abweichende bekannte Kennung kann nicht übergangen werden. Die App verarbeitet die PDF-Dateien lokal. Nach dem Speichern der Belege zeigt der Abgleich alle betroffenen Positionen in einer Vorher-Nachher-Tabelle. Über **Auswahl bearbeiten** können Sie einzelne Buchungen ein- oder ausschließen. Die Übernahme speichert die geprüften Bestände und die Änderungen am verknüpften Verrechnungskonto gemeinsam.

Automatisch übernommene Bestände bleiben in der Transaktionsliste und bei der Auswahl ausgeblendet. Eine selbst erfasste **Einbuchung (Anfangsbestand)** erscheint in der Liste. Solange gespeicherte Transaktionen auf die Übernahme warten, steht **Mit dem Portfolio abgleichen** über der Liste.

Für eine Bestandskorrektur bei aktivem Verlauf wählen Sie **Position bearbeiten → Bestand korrigieren**. Geben Sie Stichtag, Gesamtmenge und Anschaffungskosten ein. Mit **Korrektur prüfen** sehen Sie den neuen Bestand. Erst **Korrektur übernehmen** beginnt einen neuen Zeitraum. Frühere Transaktionen bleiben gespeichert.

Wählen Sie bei einer einzelnen Transaktion **Bearbeiten**, um die Quelle, eine vorhandene CSV-Referenz und weitere Angaben zu sehen oder die Buchung zu korrigieren. Bei Verkäufen ermittelt die App die Kosten der abgegangenen Stücke nach FIFO. Umbuchungen zwischen Depots können den bisherigen Einstand erhalten. Ein Anfangsbestand ohne bekannte Kosten lässt daher die betreffenden monetären Gewinne offen. Zahlungsdatum, Ausführungstag und die Reihenfolge mehrerer Vorgänge am selben Tag sind unterschiedliche Angaben.

## Futures-Strategien {#futures-strategies}

Wählen Sie bei einem neuen Future **Kapital teilen mit** für eine vorhandene Strategie desselben Kontos und derselben Währung. **Separate Strategie** führt Kapital und Rendite unabhängig. Der Pfeil zeigt einzelne Produkte. Öffnen Sie die Strategie für Verlauf, Kennzahlen, Transaktionen und Details.

## Börsengehandelte Optionen {#options}

Öffnen Sie **Positionen → Optionen → Option hinzufügen** für Calls und Puts auf Aktien oder ETFs. Eine Strategie fasst ein oder mehrere Beine in einem Depot und einer Prämienwährung zusammen.

Unter **Bestand** wählen Sie eine Position zusammen mit ihrem Börsenticker.
Bei direkter Eingabe ordnet die App einen eindeutigen Ticker automatisch der
passenden Aktie oder dem ETF zu. Gibt es mehrere Treffer, wählen Sie die genaue
Position. Bei einer Position ohne Börsenticker ist nur die manuelle Eingabe
möglich. Um den Basiswert zu wechseln, wählen Sie eine andere Position oder
geben Sie deren Ticker ein. Gespeicherte Geschäfte behalten ihre Zuordnung.

Bei USD können Sie online US-Kontrakte nach Verfallstag und Basispreis suchen. Für frühere Geschäfte können Sie alle Bedingungen manuell eingeben.

### Geschäft erfassen

1. Wählen Sie Depot und Handelstag. Erfassen Sie bei einem neuen Konto den tatsächlichen Saldo vor dem ersten Geschäft. Vermeiden Sie eine doppelte Erfassung von Guthaben.
2. Wählen Sie Einzeloption, vertikalen Spread, Butterfly oder individuelle Kombination. Käufe sind positiv, Verkäufe negativ. Geben Sie die tatsächlichen Prämien je Einheit ein und prüfen Sie den Multiplikator.
3. Bei einer gemeinsamen Abrechnung können Sie vor Kosten eine Gutschrift positiv oder eine Belastung negativ angeben. Das Gesamtergebnis bleibt erhalten. Ergebnisse einzelner Beine können offenbleiben. Die App verteilt gemeinsame Kosten nach der absoluten Kontraktzahl auf den Cent genau.
4. Wählen Sie **Transaktion prüfen**. Prüfen Sie Beine, Kosten, Nettozahlung, Konto und Valuta. Bei späterer Valuta bleibt die Forderung oder Verbindlichkeit bis zur Bestätigung unter **Zahlung buchen** offen.

Ein gekaufter Call zu 35 und ein verkaufter Call zu 15 kosten bei Multiplikator 100 zusammen 2.000. Das Schließen zu 55 und 23 bringt 3.200 ein. Auch ohne historische Kurse ergibt sich ein Gewinn von 1.200 vor Kosten.

### Strategie verwalten

Nutzen Sie **Anpassen** für weitere Käufe, Teilverkäufe oder Richtungswechsel. **Rollen** erfasst Schließen und Eröffnen gemeinsam. Schließen Sie gegenläufige Bestände derselben Serie in anderen Strategien zuerst ausdrücklich. Innerhalb des gewählten Beins gilt FIFO. **Korrigieren** erhält den ursprünglichen Beleg. **Bedingungen ersetzen** überträgt die Kosten jedes Loses auf angepasste Standardkontrakte mit ganzzahligen Mengen. Prüfen Sie deren Kurse manuell.

Bestätigen Sie unter **Abwickeln** wertlosen Verfall, Barausgleich, Ausübung oder Zuteilung. Ohne Bestätigung bleibt die Bewertung nach Verfall offen. Wählen Sie für die Lieferung den passenden Aktienbestand, auch bei anfänglich null Stück. Verknüpfen Sie gegebenenfalls ein bereits erfasstes Geschäft zum Basispreis. Die Differenz zwischen Übertragungspreis und Basispreis entfällt auf die Option, die Aktien werden zum Übertragungspreis bewertet. Der gemeinsame Zahlungsbetrag entspricht vor Kosten der Abrechnung zum Basispreis. Für gebuchte Lieferungen können Sie den Übertragungspreis nachreichen. Bei fehlendem Aktienbestand ist eine tatsächlich gleichzeitige Deckung erforderlich. Komplexe Lieferbedingungen, Leerverkäufe von Aktien, Steuern und Margin erfordern eine gesonderte Prüfung.

### Kurse, Rendite und Exposure

Automatische Kurse und Tagesschlusskurse gelten für amerikanische Standardoptionen mit physischer Lieferung von 100 Einheiten. Bei anderen Bedingungen erfassen Sie Kurse manuell mit der vollständigen Kontraktkennung. Fehlt die Währung des Basiswerts oder weicht sie von der Prämienwährung ab, kann die App weiterhin eine gültige Prämie anzeigen. Der automatische Kassakurs und die Modellwerte bleiben dann leer.

Prüfen Sie unter **Kurse und Greeks → Aktuelle Bewertung** vor dem Speichern die Zeile **Bei leerem Feld übernommen**. Für dasselbe Datum bleiben die angezeigten Werte erhalten, wenn Sie Prämie oder Kassakurs leer lassen. Geben Sie etwa nur das Delta des Brokers ein, bleiben beide Kurse mit ihren Quellen erhalten. Jeder eingegebene Kurs gilt als manuell bestätigt, auch bei gleichem Betrag. Bei einem anderen Datum oder Kontrakt entfällt die Übernahme.

Geben Sie zum Speichern eine Prämie oder ein Delta ein. Alternativ können Sie Kassakurs, Jahreszins, Dividendenrendite und IV zusammen angeben. Unter **Greeks schätzen** erfassen Sie Modellannahmen, unter **Greeks des Brokers je Long-Einheit** weitere Sensitivitäten.

Wählen Sie für **Tagesschluss** den Kontrakt aus. Verwenden Sie für **CSV** die angezeigte Kontraktkennung. Ein Symbol, das zu mehreren Kontrakten gehört, reicht für die Zuordnung eines Schlusskurses nicht aus. Manuell bestätigte Kurse bleiben dem Kontrakt zugeordnet. Wechselt die Notierung, entfallen unpassende automatische Kurse und davon abhängige Schätzungen in der Bewertung. Die ursprünglichen Beobachtungen bleiben gespeichert.

Nach einer fehlgeschlagenen Prüfung weist die App auf weiterhin verwendete gespeicherte Prämien hin. Die Kursdetails unter **Exposure** zeigen Quelle und Abrufzeit. Auch bei einer bestätigten Prämie können Modelleingaben fehlen. Liegt für denselben Handel bereits eine vollständige Schätzung vor, bleibt sie mit ihren ursprünglichen Annahmen erhalten. Lücken bei den Schlusskursen aus der letzten Prüfung erscheinen getrennt. **Kurse aktualisieren** prüft laufende und historische Kurse erneut.

- **Kurse und Greeks** erfasst datierte Bewertungen, Kassakurs und Sensitivitäten je Long-Einheit. Das Put-Delta ist negativ. Am selben Tag hat der manuelle Kurs Vorrang. Gelistete Kontrakte aktualisieren sich im Hintergrund. Der letzte Handel darf höchstens vier Kalendertage zurückliegen. Für einen Mittelkurs sind ein eigener Zeitstempel innerhalb von 15 Minuten und positive, ungekreuzte Kurse mit einer Spanne von höchstens 20 % des Mittelkurses erforderlich. Für automatische Berechnungen darf der Kassakurs höchstens 30 Minuten abweichen.
- Verfügbare Schlusskurse werden für die Haltedauer nachgeladen. Ergänzen Sie Lücken unter **Tagesschluss** oder per CSV mit `contract,date,close,currency`. Geben Sie die angezeigte Kontraktkennung, das ISO-Datum, den positiven Schlusskurs je Einheit und die Währung ein. Prüfen Sie die Vorschau. Die aktuelle Bewertung kann als vorläufiger Endwert für heute dienen. Historische Schlusskurse bleiben davon unberührt.
- **Wertentwicklung** zeigt Zeiträume und die gesamte Historie einschließlich geschlossener Positionen. Lücken kennzeichnen fehlende Belege. Guthaben, offene Zahlungen und Optionswerte gehen mit ihrem Vorzeichen einmal ins Portfolio ein. Für den Ergebnisbeitrag zählt der Wechselkurs am jeweiligen Ausführungs- oder Bewertungstag. Unter **Kapital** ordnen Sie vorhandenes Guthaben ab spätestens dem ersten Handelstag für Strategiewert, zeitgewichtete Rendite und annualisierten XIRR zu. Eine vereinnahmte Prämie bildet keine Renditebasis. Die Rendite auf die Anfangsbelastung umfasst Kosten und entfällt bei weiteren Eröffnungen.
- Das Marktexposure ergibt sich aus Kontraktzahl mit Vorzeichen × Einheiten je Kontrakt × Delta je Long-Einheit × Kassakurs, umgerechnet in die Portfoliowährung. Zwei gekaufte Calls mit Delta 0,80 und je 100 Einheiten entsprechen 160 effektiven Aktien. Bei einem Kurs von 200 beträgt das Exposure 32.000, bei einer Prämie von 60 der Optionswert 12.000. Die ETF-Aufschlüsselung gilt für den Basiswert. Auch bei einem Nettoexposure von null kann das Bruttoexposure erheblich sein.

### Szenario untersuchen

**Simulieren** vergleicht eine Vorlage oder Kopie offener Beine mit Aktien und einem Call am Geld. Ändern Sie Datum, Kurs und Volatilität. Der hypothetische Kauf wird aus Guthaben bezahlt. Andere Positionen bleiben konstant. Der Portfoliovergleich setzt vollständige Exposure-Daten in der Szenariowährung voraus. Es erfolgt keine Buchung. Das Auszahlungsprofil bei Verfall erfordert einen gemeinsamen Basiswert und Verfallstag. Vorher verwendet die App Black–Scholes–Merton oder ein Binomialmodell mit vorzeitiger Ausübung und 365 Tagen pro Jahr. Automatische USD-Schätzungen verwenden interpolierte [US-Staatsanleiherenditen](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve) als Näherung für stetige Zinsen und schreiben die Ausschüttungsrendite des letzten Jahres fort. Prüfen Sie diese Annahmen besonders bei langen Laufzeiten.
