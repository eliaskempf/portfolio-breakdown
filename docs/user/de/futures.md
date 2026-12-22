# Futures und Hebel {#futures-and-leverage-development}

Für eine Futures-Position benötigen Sie das zugehörige Konto und den konkreten Kontrakt mit seiner Fälligkeit. Prüfen Sie Produkt, Multiplikator, Währung und Vorzeichen der Kontraktzahl. Ein negativer Bestand bezeichnet eine Short-Position.

## Marktexposure, Kapital und Margin

Das Marktexposure bildet die Marktposition aus Kontraktzahl, Multiplikator und Referenzkurs ab. Der Netto Portfoliowert berücksichtigt Vermögen und Verbindlichkeiten. Der Nominalwert eines Futures erhöht das Vermögen nicht um denselben Betrag. Die Margin-Anforderung beschreibt die vom Broker verlangte Sicherheit. Prüfen Sie deren Währung, Stichtag und anrechenbare Sicherheiten in den Kontodetails.

## Abrechnung und Kontraktwechsel

Unterscheiden Sie einen Ausführungskurs, einen Schlussabrechnungskurs und eine Schätzung. Beim Rollen wird ein Kontrakt geschlossen und eine andere Fälligkeit eröffnet. Erfassen Sie beide Ausführungen mit den tatsächlichen Gebühren. Eine Preisdifferenz zwischen zwei Fälligkeiten ist für sich genommen kein realisierter Gewinn.

## Fondszusammensetzung als Näherung

Bei entsprechender Konfiguration kann ein ETF die Zusammensetzung des Basiswerts annähern. Die Exposure-Ansicht zeigt den Beitrag aus dem Future separat. Die Näherung beschreibt keine direkt gehaltenen Fondsanteile.

## Eröffnung oder vorhandenen Kontrakt erfassen

Bei einer neuen Eröffnung geben Sie den tatsächlichen Ausführungskurs, die Gebühren und eine ganzzahlige Kontraktzahl mit Vorzeichen ein. Bei einem bereits offenen Kontrakt benötigen Sie den letzten Abrechnungskurs und das vorhandene Guthaben am Stichtag. Frühere Abrechnungen sind in diesem Guthaben bereits enthalten. Wählen Sie die genaue Fälligkeit anhand Ihrer Abrechnung. Ein Produktkürzel allein bezeichnet bei Futures keine eindeutige Laufzeit.

Ein vorhandenes Konto beginnt mit seinem bekannten Saldo. Für ein tatsächlich neu finanziertes Konto können Sie den bestätigten Anfang bei null und die erste Einzahlung getrennt erfassen. Der Einzahlungstag muss spätestens auf den Handelstag fallen. Stammen die Mittel aus einem anderen mitgeführten Konto, verwenden Sie eine Umbuchung. Geben Sie den Geldbestand an. Der vom Broker ausgewiesene Nettoliquidationswert kann zusätzlich offene Positionen enthalten.

## Gebundenes Kapital und Rendite

Das anfangs zugewiesene Kapital ordnet bereits vorhandenes Kontoguthaben der Futures-Anlage zu. Es entsteht keine weitere Einzahlung. Der Wert der Anlage setzt sich aus zugeordnetem Kapital und kumuliertem Nettoergebnis zusammen. Darin können realisierte und offene Handelsergebnisse, Kosten, erfasste Steuern und ausdrücklich zugeordnete Zinsen enthalten sein. Eine prozentuale Rendite benötigt positives Anfangskapital. Eine Sicherheitsleistung wird nicht noch einmal zum Anlagewert addiert.

Öffnen Sie die Kontoansicht für Buchungen und ausstehende Zahlungen in ihrer jeweiligen Währung. Eine Abrechnung kann einen zuvor offenen Gewinn in Guthaben überführen, ohne denselben Gewinn ein zweites Mal zu erzeugen. Beachten Sie im Portfolio die Grenze zwischen Geldbewegungen innerhalb des erfassten Bereichs und Zahlungen von außen.

## Gemeinsames Kapital für mehrere Produkte

Wählen Sie unter **Futures** eine Anlage und **Anlagen zusammenfassen**. Sie können weitere Anlagen desselben Kontos mit derselben Abrechnungswährung auswählen. Legen Sie den Strategienamen, den Starttag und gegebenenfalls die Kapitalkategorie fest. Prüfen Sie die Beträge und speichern Sie die Strategie. Wenn das Geld für ein neues Produkt bereits einer anderen Anlage zugeordnet ist, erfassen Sie das neue Produkt vor der Zusammenfassung mit einem Anfangskapital von null.

In der Positionsliste steht das Kapital einmal bei der Strategie. Der Pfeil zeigt einzelne Produkte und deren Ergebnisse. Im Marktexposure behalten die Produkte ihre Kategorien. Über **Strategie bearbeiten** können Sie vorhandenes Guthaben zuordnen oder freigeben. Tatsächliche Ein- und Auszahlungen erfassen Sie getrennt. Über **Positionen trennen** verteilen Sie das verbleibende Kapital auf die Produkte. Dafür muss das zugeordnete Kapital mindestens null betragen. Frühere Vergleiche bleiben unter **Frühere Strategien** verfügbar.

**Renditen vergleichen** verwendet die Schlusswerte vom Strategiestart bis zum gewählten Stichtag in Abrechnungswährung. Der Gesamtgewinn der Produkte kann auch Zeiträume vor dem Strategiestart umfassen. Die zeitgewichtete Rendite berücksichtigt spätere Zuflüsse am Tagesanfang und Abflüsse am Tagesende. Der annualisierte XIRR berücksichtigt deren Zeitpunkt und Höhe. Die Beiträge in Prozentpunkten ergeben zusammen die kumulierte Strategierendite.

**GuV / Zielbetrag** vergleicht den Gewinn im Zeitraum mit dem mittleren täglichen Höchstbetrag der rechnerischen Sicherheit an aktiven Tagen. Maßgeblich sind der Bruttonominalwert zum Eröffnungswert und die Ausführungskurse neuer Einheiten. Ein Wechsel der Laufzeit ersetzt die alte Position. Der Vergleichssatz ändert keine Buchungen. Fehlende Kurse können einzelne Kennzahlen einschränken.

## Kurse, Abrechnungen und Sicherheiten

Die gespeicherten täglichen Abrechnungskurse gehören zur konkreten Kontraktfälligkeit. In den Verlaufsdetails können Sie Beobachtungen vergleichen und fehlende Abrechnungstage abrufen. Eine spätere Fälligkeit oder der Kurs eines fortlaufenden Referenzkontrakts ersetzt keinen fehlenden Abrechnungskurs. Ein Geldsaldo darf nicht aus einer bloßen Kursschätzung rekonstruiert werden. Bei einer Korrektur bleiben frühere Beobachtungen nachvollziehbar.

Für eine Marginprüfung benötigt die App die einschlägigen Anforderungen des Kontos, eigene Mittel, berücksichtigte Verbindlichkeiten und anrechenbare Sicherheiten. Reservierte Wertpapiere bleiben dieselben gehaltenen Einheiten. Prüfen Sie den Bewertungsabschlag und die Währung. Die App platziert keine Orders. Eine modellierte Deckung ersetzt die Auskunft des Brokers über die tatsächlich verfügbare Margin.

## Szenarien und Vergleiche

In den Studien können Sie hypothetische Finanzierungsstrategien und historische Zeiträume vergleichen. Prüfen Sie Startguthaben, Finanzierungssätze, angenommene Indexentwicklung, Cash-Verzinsung und Regeln für Nachschüsse. Diese Eingaben gehören zum Szenario. Änderungen am tatsächlichen Konto erfassen Sie in dessen Journal. Ältere EUR-Modellpositionen können andere Ausgangsannahmen haben als ein Konto mit nachgewiesenen Transaktionen.
