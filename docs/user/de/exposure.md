# Exposure und ETFs {#look-through}

## Direkte und indirekte Positionen {#filters}

Öffnen Sie **Exposure** und wählen Sie die Quellpositionen aus, die Sie untersuchen möchten. Mit dem **ETF breakdown** sehen Sie die Anlagen innerhalb eines unterstützten Fonds. Halten Sie eine Aktie direkt und zusätzlich über einen ETF, zeigt die gemeinsame Position beide Beiträge. Öffnen Sie die Zeile, um die Herkunft und die verwendeten Gewichte zu prüfen.

Ein Filter auf die Quellpositionen verändert den betrachteten Ausschnitt. Die Suche innerhalb der daraus berechneten Liste blendet Zeilen aus. Ihr Prozentwert bezieht sich weiterhin auf denselben Ausschnitt. Eine geografische Zuordnung zum Sitz eines Unternehmens beschreibt seinen Standort. Sie sagt allein nichts über die Herkunft seiner Umsätze aus.

Nach der Länderzuordnung gruppiert die App die Länder anhand von
[UN M49](https://unstats.un.org/unsd/methodology/m49/). Für die zwei- und
dreistelligen Ländercodes verwendet sie [Debian iso-codes](https://salsa.debian.org/iso-codes-team/iso-codes).
Die USA bilden eine eigene Gruppe. Taiwan erscheint unter Asien, die
Antarktis bleibt geografisch ohne Zuordnung.

## Marktexposure und Netto Portfoliowert

Bei Futures berücksichtigt das **Marktexposure** den Nominalwert mit Vorzeichen. Eine Short-Position kann einen negativen Beitrag liefern. Die Bezugsgröße einer Prozentangabe steht an der jeweiligen Spalte. Ein Anteil am **Netto Portfoliowert** kann bei Hebeleinsatz über 100 % liegen. Kontoguthaben fließt in den Netto Portfoliowert ein und hat ein Marktexposure von null.

## Restanteil und Datenstand {#other}

Deckt eine veröffentlichte Bestandsliste nur einen Teil des ETF ab, bleibt der Rest als eigener Anteil erhalten. Fehlende Branchenangaben und fehlende Kursdaten haben unterschiedliche Auswirkungen. Prüfen Sie den Datenstand und die Abdeckung beim betreffenden Fonds.

## Datenquellen {#sources}

Ändert sich eine Bestandsliste oder ein Ersatzkorb während des Abrufs oder nach der Vorschau, laden Sie den Fonds vor der Aktualisierung erneut. Liefert der Anbieter die ursprünglichen Daten erneut, kann die App eine zuvor beschädigte Datei reparieren. Vor dem Überschreiben einer geänderten CSV-Datei am selben Pfad sichert die App deren Inhalt unter `etfs/.backups/`.

Öffnen Sie **Exposure → ETF-Quellen**. Unter **Aktualisieren** sehen Sie den Stichtag der Bestandsliste, den Abrufzeitpunkt, falls bekannt, und die Prüfung der aktuellen Quelle. Ältere Prüfungen ohne eindeutige Zuordnung können die Häufigkeit der Abrufe begrenzen. Sie bestätigen die aktuelle Liste nicht. Das Datum der Bestandsliste kann vom Kursdatum abweichen. Nach einem Fehler oder einer Unterbrechung kann die App die Prüfung nach fünf Minuten wiederholen.

Unter **Einzelne ETFs** legen Sie fest, welche Fonds aufgeschlüsselt werden. Bei einer langen Liste können Sie nach Namen oder ISIN suchen. Die Auswahl der übrigen Fonds bleibt erhalten. Bei einem mehrdeutigen Ticker benötigen Sie eine eindeutige Kennung der Anteilsklasse. Das Ausblenden eines Fonds reicht dafür nicht aus.

Unter **Gespeicherte Aufteilungen** finden Sie die Quelle und den erfassten Anteil auch dann, wenn der Kurs fehlt. Unter **ETF breakdown einrichten** können Sie eine offizielle Produktseite oder eine CSV-Datei für die ausgewählte Position und Anteilsklasse prüfen. Nach einem Wechsel des Portfolios, der Position oder der Eingaben ist eine neue Vorschau erforderlich. Eine manuelle Bestandsliste deaktiviert die automatische Aktualisierung und blendet die bisherigen Meldungen des Anbieters aus. Sie können später wieder eine geprüfte offizielle Quelle speichern.

Bei einem bekannten synthetischen Fonds verwenden Sie die offizielle Produktseite. Die Wertpapiere im Ersatzkorb dürfen nicht als physische Fondsaufteilung übernommen werden.

## Anleihe- und Tagesgeld-ETFs {#bonds}

Die Fondsübersicht kann Anleihen nach Emittent, Land, Nennwährung, Fälligkeit und Bonität zusammenfassen. Die Fälligkeitsgruppen beziehen sich auf den Stichtag der Bestandsliste. Eine veröffentlichte Ratingverteilung des Gesamtfonds lässt sich unabhängig von den Einzelanleihen ansehen. Prüfen Sie bei Duration und Rendite den jeweils angegebenen Datenstand.

Fehlt eine vollständige Bestandsliste, behalten bekannte Anleihen ihren veröffentlichten Anteil am Gesamtfonds. Der verbleibende Anteil wird gesondert ausgewiesen. Beim synthetisch replizierenden Tagesgeld-ETF XEON verwendet die App für das wirtschaftliche Exposure den EUR-Tagesgeldzins. Unter **Ersatzkorb** sehen Sie getrennt davon die vom Fonds gehaltenen Wertpapiere.

## Zusammengefasste Unternehmen prüfen {#merges}

Öffnen Sie die Unternehmenszuordnungen und vergleichen Sie Bezeichnungen, Kennungen, Fondsquellen und Stichtage. Ein Stern kennzeichnet eine geschätzte Übereinstimmung anhand des Namens. Sie können eine Zusammenfassung aufheben und bei Bedarf wiederherstellen. Die Zuordnung wirkt auf die Auswertung der Unternehmensanteile. Direkte Positionen und Kaufbuchungen behalten ihre Identität.

## Marktexposure und Eigentumsanteil

Das Marktexposure eines Futures folgt der Richtung und Größe der Kontraktposition. Für die wirtschaftliche Aufteilung kann ein festgelegter ETF die Indexzusammensetzung annähern. In den Quellen sehen Sie getrennt, aus welchen gehaltenen Anlagen und welchen Futures die Beiträge stammen. Die Summe der Marktpositionen und der Netto Portfoliowert haben unterschiedliche Bezugsgrößen. Eine Short-Position kann einen negativen Beitrag liefern.

Unter **Vergleichs-ETFs für Futures** in den Dateneinstellungen sehen Sie den ETF, die ISIN und den Stand der Bestandsdaten. Verknüpfte ETFs haben Vorrang. Für FMEU wird der iShares Core MSCI Europe (IE00B4K48X80) verwendet. Für MSCI World, STOXX Europe 600, EURO STOXX 50, DAX und FTSE 100 stehen Standardquellen zur Verfügung. Sie benötigen weder eigene ETF-Anteile noch einen API-Schlüssel.

Für andere gelistete Produkte können Sie die ISIN eines physisch replizierenden ETF ohne Hebel hinterlegen. Prüfen Sie selbst, ob der Index übereinstimmt. Leeren Sie das Feld, um die Standardquelle wiederherzustellen. Ohne geeignete Bestandsdaten bleibt das Exposure auf Indexebene sichtbar. Geschlossene Kontrakte verschwinden aus der Aufschlüsselung, sobald Nominalwert und offene Zahlungsansprüche nachweislich null sind. Die Historie bleibt erhalten.

Mit dem Filter für Unternehmen zeigt die Vermögenswerttabelle die gemeinsamen Anteile aus direkt gehaltenen Aktien und den erfassten Fondsbeständen. Verschiedene Aktiengattungen oder ähnliche Namen können eine Prüfung der Zuordnung erfordern. Futures-Nominalwerte gehören nicht zum finanzierten Eigentumsanteil an einem Unternehmen. Für einen ETF mit Hebel kann ein dokumentierter Faktor das effektive Exposure verändern. Fehlen Angaben zum Faktor oder Vergleichsindex, bleibt die betroffene Aufteilung offen. Schulden mindern das Nettovermögen, ohne einen zusätzlichen Aktienbestand zu erzeugen.

## Überlappende Klassifikationen {#labels}

Eine ausgewählte Klassifikation umfasst ihre Unterkategorien. Gehört eine Anlage zu mehreren ausgewählten Zweigen, treffen Sie eine ausdrückliche Wahl. Bei gleichmäßiger Aufteilung wird der Wert auf die passenden Zweige verteilt. Bei vollständiger Anrechnung in jedem Zweig darf die Summe der Anteile 100 % überschreiten. Das Balkendiagramm zeigt diese Überschneidungen. Die Abdeckung gibt an, welcher Wert außerhalb der Auswahl liegt. Eine KI-Klassifikation beschreibt beispielsweise die geschäftliche Rolle eines Unternehmens. Sie misst keinen Anteil am Umsatz.

## Geschätzter Beitrag einer Aktie {#estimate-a-stocks-contribution-to-wealth}

Klappen Sie eine Aktien- oder Unternehmenszeile auf, um die beitragenden Positionen zu sehen. Über die Details öffnen Sie den geschätzten Beitrag zum Vermögenszuwachs für den gewählten Zeitraum. Direkt gehaltene Aktien und Beiträge über ETFs werden gesondert ausgewiesen. Geöffnete Zeiträume können nur bis zum letzten gemeinsam verfügbaren abgeschlossenen Handelstag reichen. Die Schätzung verwendet je Tag den Anfangswert, den zugeordneten Aktienanteil und die um Ausschüttungen und Splits bereinigte Rendite in Berichtswährung. Fehlende Kurse, Wechselkurse oder Fondsbestände können die Abdeckung begrenzen.

Die Auswahl berücksichtigt direkte Aktienpositionen und aktivierte physisch replizierende Aktien-ETFs, deren veröffentlichte Bestände die Aktie ausweisen. Auch ein ETF, der die Aktie inzwischen verkauft hat, kann dazugehören, wenn eine Bestandsmeldung einen Teil der untersuchten Haltedauer abdeckt. Ohne Beleg für einen Bestand erscheint der ETF nicht als Quelle. Die Auswahl der Quellpositionen und **Verkaufte Positionen anzeigen** bestimmen, welche Positionen in die Schätzung eingehen.

Wählen Sie unter **Exposure → Vermögenswerte** die **Details** einer Aktie und öffnen Sie **Beitrag**. Der Zeitraum **Alle** zeigt den geschätzten Gewinn oder Verlust seit dem ersten Kauf. Die Rendite bezieht sich auf die der Aktie zugerechneten Anschaffungskosten. Dafür muss der Verlauf mit einem Bestand von null beginnen und alle Käufe und Verkäufe enthalten. Bei unvollständigem Verlauf sehen Sie für diesen Zeitraum nur eine Zwischensumme der vollständig abgedeckten Quellen. Ihre Rendite verwendet die Anschaffungskosten genau dieser Quellen.

Bei einem ETF mit unvollständigem Verlauf kann die Tabelle zusätzlich den Gewinn oder Verlust für den letzten lückenlos belegten Teilzeitraum ausweisen. Maßgeblich sind datierte Fondsbestände, Stückzahlen und Marktdaten. Der Teilzeitraum hat eigene Anfangs- und Enddaten. Sein Ergebnis fließt weder in die Zwischensumme seit dem ersten Kauf noch in deren Rendite ein. Für kürzere Zeiträume bildet die App eine Zwischensumme nur bei übereinstimmenden Stichtagen. Andernfalls zeigt sie die Werte je Quelle.
