# Kennzahlen und Risiko {#analytics}

## Historisches Risiko {#risk}

Unter **Nicht zugeordnetes Konto** stehen Positionen ohne Kontonamen.
Anfangs sind alle Konten ausgewählt. Gleichnamige Konten erhalten eigene
Nummern. Wenn Sie ein Konto umbenennen, bleibt Ihre Auswahl diesem Konto
zugeordnet. Importierte Depots bleiben auch bei einem gemeinsamen
Verrechnungskonto getrennt. Für Positionen ohne Zuordnung im Journal
gilt der eingetragene Kontoname.

Wählen Sie in der Übersicht **Kennzahlen → Risiko berechnen**. Die Analyse verwendet die heutigen Gewichte und historische Wochenrenditen. Sie beschreibt, wie die heutige Zusammensetzung im betrachteten Zeitraum geschwankt hätte. Die persönliche historische Rendite finden Sie unter [Wertentwicklung](performance.md#performance).

Die Voreinstellung nutzt drei Jahre bereinigter Börsenkurse des iShares MSCI ACWI ETF (`IUSQ.DE`) in Berichtswährung. Fondskosten und Abweichungen vom Index beeinflussen die Rendite. Über **Benchmark-Ticker**, **Betrachtungszeitraum** und **Konten** ändern Sie den Vergleich und die Auswahl. Für die gemeinsame Stichprobe sind mindestens 52 Wochenrenditen erforderlich. Die Umrechnung in die Berichtswährung lässt das Währungsrisiko bestehen.

Volatilität beschreibt die Schwankungsbreite. Beta misst die Sensitivität gegenüber der gewählten Benchmark. Die Korrelationsmatrix zeigt den Gleichlauf von Renditen. Ein leeres Feld bedeutet, dass die Korrelation nicht definiert oder die Datenbasis unzureichend ist.

**Positionen → Risiko** verwendet dasselbe Nettovermögen wie die ungefilterte
Übersicht. Die Berechnung erfasst auch das Wechselkursrisiko von
Kontoüberziehungen und offenen Forderungen in Fremdwährung. Bei gruppierten
Futures sehen Sie die einzelnen Kontrakte und die zugeordneten Geldbestände
in der Übersicht unter **Kennzahlen**. Die separate Simulation gehört nicht
zur Positionsliste.

## Bewertung, Erträge und Kosten {#metrics}

Prüfen Sie unter **Positionen** die Kennzahlen der Anlage. Achten Sie bei Durchschnittswerten auf die Abdeckung. Bei Fonds unterscheiden sich laufende Fondskosten von den Gebühren einer einzelnen Transaktion.

## Quellen {#sources}

Unter **Details** in der Übersicht oder **Kennzahlen: Quellen und Abdeckung** in der Positionsliste sehen Sie die einbezogenen und ausgeschlossenen Zeitreihen. Schlägt die Aktualisierung fehl, kann die Berechnung ältere gespeicherte Daten verwenden. Auch bei einer neu abgerufenen Reihe kann ein erwarteter Schlusskurs fehlen.

**Stand** nennt den letzten vorliegenden Kurs. **Bestätigt bis** zeigt, bis zu welchem Handelstag die Daten reichen. **Abgerufen** bezeichnet den Abrufzeitpunkt. Für die aktuelle Bewertung kann bereits ein neuerer Kurs vorliegen.

Prüfen Sie bei einer Umrechnung jedes Währungspaar und den Rechenschritt. Der Referenzwert eines Futures und der Wechselkurs für die Variation Margin können unterschiedliche Datenstände haben. Geldbestände, Schulden und offene Forderungen erscheinen getrennt, auch wenn sie dieselbe Kursreihe verwenden.

In den Kennzahlendetails stehen Datenquelle und Berechnungsgrundlage. Prüfen Sie den Datenstand und die betroffene Anteilklasse, bevor Sie eine abweichende laufende Gebühr hinterlegen.
