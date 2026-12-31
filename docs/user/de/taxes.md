# Vorabpauschale schätzen

Öffnen Sie **Steuern → Vorabpauschale**, wählen Sie Berechnungsjahr, Konten und Fonds und prüfen Sie die Eingaben je Fonds und Konto. Die Ansicht zeigt die geschätzte Vorabpauschale und Steuerbelastung einschließlich Solidaritätszuschlag und gegebenenfalls Kirchensteuer. Sie erzeugt keine Kontobuchung.

Für abgeschlossene Jahre zählt der Bestand am 31. Dezember. Die Vorschau für das laufende Jahr schreibt den aktuellen Bestand und letzten verfügbaren Kurs bis zum Jahresende fort. Erwartete weitere Ausschüttungen können Sie ergänzen. Prüfen Sie Kursstichtag und Prognosegrundlage.

Gleichnamige Konten erhalten in der Auswahl, der Prüfung und der CSV
eigene Nummern. Wenn Sie ein Konto im Journal umbenennen, bleiben
Fondsauswahl und Freibetrag erhalten. Eine Änderung der ausgewählten
Fondspositionen setzt den Freibetrag zurück. Getrennte Depots bleiben
auch mit einem gemeinsamen Verrechnungskonto getrennt.

Bei längeren Listen können Sie nach Namen suchen. **Treffer auswählen**
und **Treffer abwählen** ändern nur die angezeigten Einträge. Bereits
ausgewählte Positionen außerhalb der Treffer zählen weiterhin mit.

## Welche Angaben werden benötigt?

Für die zeitanteilige Berücksichtigung benötigt die App Erwerbsmonate und verbleibende Stückzahlen. Verkäufe werden innerhalb des Depots und der Anteilklasse nach FIFO zugeordnet. Ein Übertrag zwischen eigenen Depots behält den ursprünglichen Erwerbszeitpunkt.

Prüfen Sie Rücknahmepreise, Bruttoausschüttungen je Anteil, Teilfreistellung und gegebenenfalls Ersatzkurse. Ausschüttungen beziehen sich auf das ganze Jahr je Anteil und können von Ihren persönlichen Gutschriften abweichen. Eine als Näherung gekennzeichnete Kursgrundlage bleibt in der Auswertung sichtbar. Fondsbezogene Korrekturen für ein Jahr gelten auch für Konten außerhalb des aktuellen Filters.

Unter **Eingaben prüfen** sehen Sie die ermittelten Werte. Sie können die Kurse je Anteil in Euro direkt ändern. Wenn Sie beide Kurse selbst eingeben, können Sie auch die Preisgrundlage wählen. Bereits gespeicherte Notizen bleiben erhalten. Sie müssen keine Quelle angeben. Über das Hilfesymbol am jeweiligen Feld finden Sie die verfügbaren Quellen.

Die Vorschau aktualisiert sich nach einer Auswahl, mit der Eingabetaste oder beim Verlassen eines Feldes. Sie zeigt die Steuer für das angezeigte Konto vor dem Freibetrag. Erst beim Speichern werden die Änderungen übernommen. Über **Zurücksetzen** am jeweiligen Feld verwenden Sie wieder die verfügbaren Daten.

**Erwerbsdaten ergänzen** erscheint bei fehlenden Angaben oder gespeicherten Korrekturen. Der Erwerbsmonat bestimmt, für welchen Teil des Jahres die Anteile zählen. Die Ergänzungen gelten nur für das angezeigte Konto und Jahr und ändern keine Transaktionen. Nach Änderungen des Verlaufs prüfen Sie die gespeicherten Erwerbsdaten erneut.

Die App teilt jeden Kurs und jede Ausschüttung in Fremdwährung durch den
EZB-Referenzkurs in Fremdwährungseinheiten je Euro. An Tagen ohne
Veröffentlichung gilt der letzte frühere Kurs, höchstens sieben Tage
alt. Feldhilfe und CSV mit Quellenangaben nennen das Datum des Vorgangs,
den verwendeten Kurs, seinen Stichtag und den Datenanbieter. Bei älteren
Einträgen können diese Angaben fehlen. Quelle: EZB-Statistik.

## Annahmen und Steuerparameter

**Ertragsverwendung.** Die Automatik übernimmt positive Bruttoausschüttungen oder setzt bei einer als thesaurierend erkannten Anteilklasse null an. Ein leerer Abruf allein belegt keine Ausschüttung von null. Bei unbekannter Ertragsverwendung fragt die App nach der Ausschüttungsart. Bei einem ausschüttenden Fonds benötigt sie den Betrag. Prüfen Sie widersprüchliche Angaben oder Zahlungen bei einer thesaurierenden Anteilklasse.

Bei eindeutiger ISIN wertet die App den ETF-Klassifizierungscode aus [ESMA FIRDS](https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_firds_files) aus. Sie lädt die öffentliche Wochendatei nach Datum, ordnet die ISIN lokal zu und speichert das Ergebnis je Jahr zwischen. Maßgeblich ist der letzte Samstag im gewählten Jahr bis heute. Bei verspäteter Veröffentlichung kann die App die Vorwoche heranziehen. Über **Aktualisieren** starten Sie einen neuen Abruf. Änderungen innerhalb eines Jahres sind aus einem einzelnen Stichtag nicht ersichtlich.

Die App nutzt auch bereits geprüfte Angaben zur Anteilklasse. Angaben aus dem Berechnungsjahr haben Vorrang. Eine Übernahme aus einem anderen Jahr wird als Annahme gekennzeichnet. Die Eingaben zum Fonds zeigen Quelle und Prüfdatum. Das Prüfdatum sagt nichts über den Beginn der Gültigkeit aus.

Die erkannte Ertragsverwendung ist bereits ausgewählt. Die Automatik gilt auch rückwirkend. Ihre ausdrückliche Auswahl je Fonds und Jahr bleibt erhalten, bis Sie sie ändern. Wählen Sie bei Bedarf **Thesaurierend** oder **Ausschüttend**. Bei **Ausschüttend** übernimmt die App bei leerem Betragsfeld verfügbare Ausschüttungen aus Marktdaten. Ein geänderter Betrag lässt die automatische Erkennung der Ertragsverwendung aktiv. Alternativ können Sie einen Gesamtbetrag eingeben oder den abgerufenen Betrag einschließlich null ausdrücklich übernehmen. Bei der Prognose für das laufende Jahr werden erwartete zusätzliche Ausschüttungen einmal hinzugerechnet.

**Teilfreistellung.** Für die automatische Auswahl benötigt die App eine ausdrückliche deutsche steuerliche Einstufung der Anteilklasse aus gespeicherten Anbieterangaben. Diese ist nur vereinzelt verfügbar, etwa bei der Prüfung einer WKN anhand deutscher Xtrackers-Daten. Fondsname, Index und Portfolioaufteilung reichen dafür nicht aus. Eine Einstufung aus einem anderen Jahr wird als Annahme gekennzeichnet.

**0 % angenommen** bedeutet, dass die App zunächst den vollen Betrag ansetzt. Prüfen Sie die Fondsunterlagen für das Jahr und wählen Sie den passenden Satz. Eine bestätigte Auswahl von 0 % bleibt erhalten. Ältere Versionen konnten 0 % als Vorgabe speichern. **0 % gespeichert · prüfen** bleibt bestehen, bis Sie den Wert bestätigen, einen anderen Satz wählen oder **Satz zurücksetzen** wählen. Die CSV-Datei enthält Hinweise zu Annahmen und offenen Prüfungen in der Statusspalte.

Der verfügbare Freibetrag gehört zum Zuflussjahr nach dem Berechnungsjahr. Er wird einmal auf die zusammengefasste steuerpflichtige Summe der Auswahl angewandt. Wenn Sie das Jahr oder die Auswahl ändern, prüfen Sie den verfügbaren Betrag erneut. Die Einzelzeilen zeigen die Steuer vor dem Freibetrag. Bei unvollständigen Eingaben ist die Überschrift als Teilsumme gekennzeichnet.

## Rechenweg

Die CSV-Datei der Fondsübersicht nennt im **Status** die Ableitung aus
ETF-Klassifizierungscodes von ESMA FIRDS, wenn diese für die
Ertragsverwendung maßgeblich sind. Die Tabelle der Steuerbestandteile nennt
die Deutsche Bundesbank als Quelle für den
[Basiszins](https://www.bundesbank.de/de/statistiken/banken-und-andere-finanzielle-unternehmen/investmentgesellschaften).
Geben Sie die Quellenhinweise beim Weiterleiten mit.

Unter **Berechnung und Quellen** ergänzt **Quellen in CSV aufnehmen** die
Herkunft der Eingaben und den Link zur Zeitreihe des Basiszinses. Eine
Angabe aus einer selbst erfassten Fondsgebühr erscheint im Export als
**Saved fund fee** mit Datum. Der private Quelleneintrag bleibt lokal,
auch wenn er auf dieselbe Internetadresse wie ein Registereintrag verweist.

Für einen Anteil berechnet die App einen Basisertrag aus dem Jahresanfangspreis, 70 % und dem Basiszins des Jahres. Er wird durch die Kursänderung einschließlich der Bruttoausschüttungen begrenzt. Nach Abzug der Ausschüttungen bleibt mindestens null. Der Betrag je Anteil wird anschließend den noch gehaltenen Anteilen und ihren Erwerbsmonaten zugeordnet. In der App finden Sie unter der Berechnung die amtlichen Quellen für das gewählte Jahr. Prüfen Sie die Eingaben bei Sonderfällen wie Fondsverschmelzungen oder Eigentümerwechseln gesondert.
