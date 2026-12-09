# Datenformate

Für die Arbeit in der App finden Sie Anleitungen unter [Positionen](positions.md), [Import](import.md) und [Aufteilung](allocation.md). Wenn Sie Dateien außerhalb der App bearbeiten, sichern Sie zuerst den Arbeitsbereich und beenden Sie die laufende App.

## Spalten und Kennungen

In `holdings.csv` steht jede Zeile für eine Position. Die Pflichtspalten heißen `id`, `name` und `shares`. Optionale Spalten sind unter anderem `ticker`, `isin`, `account`, `portfolio`, `acquisition_price` und `acquisition_currency`. Zusätzliche Textspalten können als Filter dienen. Reservierte Berechnungsfelder wie `position_id` und `current_value_reporting` dürfen nicht für eigene Spalten verwendet werden.

Die stabile Kennung `id` verbindet die Anlage mit ihren Klassifikationen. Mehrere Positionen dürfen dieselbe Instrumentenkennung verwenden, wenn Name, Ticker und ISIN zusammenpassen. Vergeben Sie getrennte Kennungen für unterschiedliche Börsennotierungen. Eine fehlende Bewertung bleibt offen. Eine Stückzahl von null bezeichnet einen bekannten Nullbestand.

## Zahlen, Datumsangaben und Währungen

Spaltennamen, Kennungen, Einheiten und Dateikonventionen gelten unabhängig von der Oberflächensprache. Die Anzeige desselben Betrags kann je nach Regionalformat beispielsweise **1.234,56 €** oder **€1,234.56** lauten. Beim Bestandsexport oder bei der Wiederherstellung zählen weiterhin die Konventionen des jeweiligen Dateiformats. Beim CSV-Import mit wählbarem Zahlenformat bestimmt die Einstellung **für die Datei** die Bedeutung von Punkt und Komma. Prüfen Sie die Vorschau gerade bei Werten wie `1,234`.

Die Portfoliowährung ist eine eigene Einstellung. Sie bestimmt die Bezugswährung von Bewertungen und Auswertungen. Für eine Rendite in Portfoliowährung können zusätzliche historische Wechselkurse erforderlich sein. Anschaffungswährung, einzelne Zahlungswährungen und Börsennotierung bleiben separat nachvollziehbar.

## Zielwerte und Klassifikationen

Die strategische Aufteilung verwendet stabile Kategoriekennungen. Das Ziel einer Unterkategorie bezieht sich auf die übergeordnete Kategorie. Der Zielanteil am gesamten Portfolio ergibt sich aus dem Produkt der Gewichte entlang des Pfads. Anlagenamen, frei benannte Kategorien und eigene Zuordnungen behalten bei einem Sprachwechsel ihre Schreibweise.

In einer Kategorie mit Positionszielen nimmt ein leerer Bestand ohne Zielgewicht nicht an der Aufteilung teil. Ein positives Ziel kann auch bei null Stück einen Kauf auslösen. In flexiblen Kategorien gelten die dort festgelegten Kaufregeln. Das Ausblenden verkaufter Positionen ändert keine Ziele. Wenn Sie leere Positionen für die Planung ausschließen und ihre Ziele umverteilen, werden deren Zielanteile zu gleichen Teilen auf die verbleibenden Anlagekennungen derselben Kategorie verteilt. Bei vorhandenen Zielen müssen die teilnehmenden Anlagen vollständige Ziele haben.

Unter **Rebalancing → Planung** verteilt **Investieren in → Gesamtes Portfolio** einen Beitrag zunächst auf Kategorien und danach auf einzelne Positionen. Bei der ersten unvollständigen Aufteilung bleibt das Budget der betreffenden Kategorie offen. Wählen Sie eine einzelne Kategorie, um den gesamten Beitrag dort einzusetzen. **Bestände umschichten** erlaubt Ihnen für diese Kategorie eine Planung mit möglichst wenigen Transaktionen oder der geringsten nötigen Einzahlung. Ältere Portfolios ohne Kategorien bieten für das Gesamtportfolio zusätzlich **Einzahlung verteilen**. Einzelheiten finden Sie unter [Rebalancing](rebalance.md#plan-a-contribution-by-level).

Ihre [Sicherung](storage.md#backup) enthält den Portfolio-Arbeitsbereich. Die Sprache und das Regionalformat liegen separat im lokalen Einstellungsbereich der App.

## Speicherung der Portfoliowährung {#currency-storage}

In `portfolio.yaml` enthält `reporting_currency` den ISO-Code der Berichtswährung. Derzeit werden EUR, USD und GBP unterstützt. Fehlt die Datei bei einem älteren Portfolio, verwendet die App EUR. In `holdings.csv` kann die verwaltete Spalte `cost_basis_details` die Anschaffungskosten in ihren Ursprungswährungen und dazugehörige Umrechnungen enthalten. Beim Ersetzen eines Bestands können nicht mehr passende Kostenbelege ihre Gültigkeit für den aktuellen Bestand verlieren.

Die berechneten Felder `current_value_reporting`, `cost_basis_reporting` und `unrealized_gain_reporting` beziehen sich auf die jeweilige Berichtswährung. In Textfeldern gespeicherte Kennungen wie eine ISIN und ursprüngliche Währungscodes behalten ihre Schreibweise. Die mitgelieferten Spaltennamen ändern sich auch dann nicht, wenn der Tabellenkopf auf Deutsch erscheint.
