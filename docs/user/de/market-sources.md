# Quellen der Marktdaten

Prüfen Sie zuerst den **Stichtag**. Ein Referenzzins kann erst am folgenden
Geschäftstag veröffentlicht werden. Der Abrufzeitpunkt zeigt, wann die App
die Daten erhalten hat. Bei einem fehlgeschlagenen Abruf kann der zuletzt
gespeicherte Wert erhalten bleiben. Bei älteren Daten fehlen mitunter Angaben
zum Abruf.

## Wenn die erste Quelle ausfällt

Ist eine Veröffentlichung nicht verfügbar, kann die App dieselben Daten
auf einem anderen Weg abrufen. Ein zweites Format kann bei einer unlesbaren
Datei helfen. Bei einem Ausfall des Herausgebers bleiben Lücken möglich.
Manuelle Werte und ausdrücklich gewählte Quellen bleiben erhalten. Die App
setzt eine Berechnung nie aus mehreren unvollständigen Dateien zusammen.

| Benötigte Daten | Reihenfolge der verfügbaren Quellen |
| --- | --- |
| EZB-Kurse für Steuerbelege | EZB-Archiv, Datenportal der EZB, Bundesbank, dann Frankfurter mit der EZB als Quelle. Die Auswahl hängt von Währung und Datum ab. |
| €STR | Zuerst das Datenportal der EZB. Für den aktuellen Satz kann die App danach die EZB-Webseite prüfen. Zuletzt folgt [Agent Data Hub](https://api.agentdatahub.de/nutzungsbedingungen). |
| SONIA | CSV, dann XML vom selben Dienst der Bank of England. |
| SOFR | Zuerst die New York Fed. Das [Office of Financial Research](https://www.financialresearch.gov/short-term-funding-monitor/api/) kann abgeschlossene Zeiträume bestätigen, wenn ein späterer Wert vorliegt. |
| US-Staatsanleihen | Offizielle CSV, offizielle XML, dann [YieldWatch](https://yieldwatch.io/methodology/) für geeignete Jahresdaten. |

Alle Abrufwege hängen von der ursprünglichen Veröffentlichung ab. Fehlt
ein fälliger Wert oder widersprechen sich die Quellen, können Teile der
Berechnung offenbleiben. So kann eine Optionsprämie vorliegen, während
der Modellwert fehlt. Die App unterscheidet zwischen Marktkursen für
Währungen und den EZB-Referenzkursen für die Steuerberechnung.

## Kurse, Währungen und Handelsplätze

Die App ruft Daten direkt von Ihrem Computer aus ab. Die Anbieter sehen Ihre
IP-Adresse und je nach Anfrage etwa einen Suchbegriff, ein Kürzel, eine
Kennnummer, ein Währungspaar oder einen Zeitraum. Die Marktdatenanbieter
erhalten weder Kontostände noch Stückzahlen oder Anschaffungskosten. Der
Abruf ausgewählter Brokerkonten läuft über eine eigene lokale Verbindung.

Beim Zuordnen von CSV-Transaktionen kann die App nach einer ISIN, einem
Börsenkürzel oder einem Währungspaar suchen. Auch eine Bezeichnung mit
einem bis fünf Großbuchstaben kann wie ein Kürzel aussehen. Prüfen Sie
die Spalte für das Wertpapier vor dem Import auf private Bezeichnungen.
Geben Sie bei der Suche nur öffentliche Angaben ein.

* [Yahoo Finance](https://finance.yahoo.com/) liefert Suchergebnisse,
  Tageskurse, Wechselkurse, Unternehmenskennzahlen und Optionsketten.
  [Business Insider Markets](https://markets.businessinsider.com/) liefert
  Vorschläge für Kennnummern. Die App prüft sie zusätzlich anhand der Notierung
  oder der Angaben des Emittenten. Prüfen Sie beim Verknüpfen den Handelsplatz
  und die Währung. Fehlende Kennnummern können Sie manuell eintragen.
* [Gold API](https://gold-api.com/) liefert für physische Edelmetalle Kurse in
  USD je Feinunze. Der Zeitstempel bezeichnet die Aktualisierung beim Anbieter.
  Beim Abruf darf dieser Zeitpunkt höchstens zwei Minuten zurückliegen.
  Bereits gespeicherte Kurse können älter sein.
  Ein börsengehandeltes Edelmetallprodukt hat einen eigenen Kurs und eigene Kosten.
* Für die [Bewertung und Wertentwicklung](performance.md) verwendet die App je
  nach Berechnung aktuelle Kurse, historische Wechselkurse oder bereinigte
  Kursreihen. Ein laufender Tageskurs kann sich noch ändern. Historische
  Wechselkurse zählen erst nach Tagesende in UTC und in der Zeitzone der
  Kursreihe. Für einen Kauf prüft die App den Kauftag und die sieben
  vorangegangenen Kalendertage. Eine neue Kostenschätzung mit aktuellen
  Wechselkursen erfordert einen erfolgreichen Abruf. Der älteste verwendete
  Wechselkurs darf höchstens sieben Tage alt sein.

Passende Anfragen können denselben Abruf nutzen. Auch beim manuellen
Aktualisieren gelten die Grenzen der Anbieter. Bei einer Störung oder einem
erreichten Abruflimit kann die App Anfragen in mehreren Ansichten pausieren.
Nach einer Zugriffsverweigerung bei einer öffentlichen Quelle stoppt sie
automatische Abrufe über diesen Zugang für die verbleibende Laufzeit des
Prozesses. Beim lokalen Broker können Sie sich erneut anmelden. Ein gespeicherter Kurs
bleibt mit seinem ursprünglichen Datum erkennbar.
Bei der Portfoliobewertung kennzeichnet die App Marktpreise und Wechselkurse,
die älter als sieben Tage sind, auch nach erfolgreichem Abruf als veraltet.
Der Wert bleibt in der Berechnung. Bei Kreuzkursen genügt dafür ein veralteter
Teilkurs. Manuelle Preise behalten ihr eigenes Datum. Für die Überwachung
gilt die Altersgrenze der jeweiligen Regel.

Die Positionsdetails und
die Kursdetails der Ausgangspositionen unter den Ergebnissen der
Exposure-Ansicht zeigen die Kursquellen und die Umrechnung von Kontosalden.
Bei manuellen Kursen sehen Sie die ursprünglichen Währungspaare und ihre
Kursdaten, bei Kreuzkursen die einzelnen verwendeten Kurse.
Der Abrufzeitpunkt gibt an, wann die App den Kurs
erhalten hat. Das Kursdatum zeigt, wann er festgestellt wurde. Die
Steuerprognose kennzeichnet gespeicherte Kurse, deren Aktualisierung
fehlgeschlagen ist. Bei älteren Einträgen kann die Quellenangabe fehlen.

Manuelle Werte, ausgewählte
Näherungen, bestätigte Umrechnungen und Buchungen bleiben erhalten. Die App
ersetzt fehlende Schlusskurse weder durch Indexstände oder andere Laufzeiten
noch durch Referenzwechselkurse. Prüfen Sie bei veralteten oder fehlenden
Daten die [Überwachung](monitoring.md).

Eine verfügbare Funktion ist keine Erlaubnis zur automatischen Erhebung
oder Weiterverwendung der Daten. Beachten Sie die Einschränkungen zum
automatischen Abruf in den [Yahoo-Bedingungen](https://legal.yahoo.com/ie/de/yahoo/terms/otos/index.html).
Die [Bedingungen von Business Insider](https://www.businessinsider.com/terms)
gelten auch für die Markets-Seite und untersagen das automatisierte Kopieren.
Eine gesonderte Erlaubnis für diese Nutzung ist ungeklärt. Prüfen Sie die
Bedingungen vor dem Abruf und der Weitergabe. In Sicherungskopien können
Kurse erhalten bleiben, die die App für neue Berechnungen nicht mehr verwendet.

## Bankzinsen in Studien

Der Herausgeber legt den Zinssatz fest. Ein anderer Dienst kann dieselbe
Veröffentlichung liefern. Bei einem €STR-Eintrag mit dem Hinweis
**Agent Data Hub** stammt der Zinssatz weiterhin von der EZB. Prüfen
Sie Bezugsdatum und Abrufzeit in den gespeicherten Annahmen. Bei einer
verspäteten oder unvollständigen Veröffentlichung kann der zuletzt
bestätigte Wert erhalten bleiben.

Wählen Sie in den [erweiterten Futures-Studien](futures.md) unter **Guthaben,
Sicherheiten und Währung** die Währung des Referenzzinses. Der Abruf aktualisiert den Bankzins für die
gewählte Währung an den gelieferten Stichtagen. Beginnt die Studie am
Wochenende oder an einem Feiertag, umfasst der Abruf auch den letzten
planmäßigen Stichtag in den sieben Tagen davor. Der Zinssatz behält sein
ursprüngliches Datum. Ein späterer Zinssatz füllt keine frühere Lücke.
Manuelle Bankzinsen und die
Soll- und Habenzinsen beim Broker bleiben unverändert. Bei Widersprüchen
zu gespeicherten Beobachtungen bleibt die bisherige Tabelle erhalten.
Entfernen Sie die manuelle Vorgabe, um den Stichtag erneut zu importieren.
Die App teilt den veröffentlichten Jahreszins in Prozent durch 100.
Aus 2 % wird so der Dezimalwert 0,02. Der Satz gilt ab dem angegebenen Datum
bis zur nächsten Änderung. Eine Projektion kann den letzten bekannten Zins
also weit in die Zukunft fortschreiben. Prüfen Sie vor dem Start das letzte
Beobachtungsdatum.

| Währung | Veröffentlichter Tagesgeldsatz | Tage im Zinsjahr |
| --- | --- | --- |
| EUR | [Europäische Zentralbank, €STR](https://data.ecb.europa.eu/data/datasets/EST/EST.B.EU000A2X2A25.WT) | 360 |
| USD | [Federal Reserve Bank of New York, Secured Overnight Financing Rate (SOFR)](https://www.newyorkfed.org/markets/reference-rates/sofr) | 360 |
| GBP | [Bank of England, SONIA](https://www.bankofengland.co.uk/markets/sonia-benchmark) | 365 |

Die kostenlose [SONIA-Datenbank](https://www.bankofengland.co.uk/markets/sonia-benchmark/sonia-key-features-and-policies)
kann den Satz früher anzeigen. Die App erwartet ihn bis 10 Uhr Londoner Zeit
am Geschäftstag nach der ersten Veröffentlichung. Historische Studien
verwenden die heute verfügbaren Werte zum
jeweiligen Stichtag. Durch spätere Korrekturen und die Veröffentlichung mit
Verzug können sie vom damaligen Kenntnisstand abweichen.

Die Hilfe am Referenzzins zeigt die Quelle. Bei abgerufenen Werten enthält
auch die CSV-Datei der Tabelle die schreibgeschützte Spalte **Details zum
Bankzins**. Ältere Zinsreihen nennen mitunter nur die Währung und den Link
zum Herausgeber. In diesem Fall bleiben Anbieter und Abrufzeit unbekannt.
Wenn Sie Bankzins, Datum oder Währung ändern, entfällt die
Zuordnung zur abgerufenen Quelle. Eine Änderung der Brokerzinsen lässt die
Zuordnung bestehen. **Bankzinsvorgaben** in den Ergebnissen nennt die
importierten Zinsreihen. Liefert ein anderer Anbieter später dieselben
Zinsen, behalten die Ergebnisse und ihre Exporte bis zur nächsten Berechnung
die ursprüngliche Quelle. Ein einzelner Verlauf kann nur einen Teil der
Stichtage verwenden. In der CSV-Datei zum Beispielverlauf steht der Hinweis einmal
in der ersten Zeile.

## Hinweise der Herausgeber

- **Europäische Zentralbank.** Die EZB stellt die Originalstatistiken kostenlos
  bereit. Die App rechnet Einheiten um und berechnet Zinsen, Aufschläge und
  Szenarien. Beachten Sie die [Bedingungen der EZB](https://www.ecb.europa.eu/services/using-our-site/disclaimer/html/index.en.html)
  und die [Regeln für ESZB-Statistiken](https://www.bundesbank.de/en/homepage/user-information/terms-of-use-regarding-the-reuse-of-escb-statistics-621188).
- **SOFR © Federal Reserve Bank of New York.** Es gelten die [Nutzungsbedingungen
  und Haftungsausschlüsse für Referenzzinssätze](https://www.newyorkfed.org/privacy/termsofuse#use_restrictions).
  Die New York Fed steht mit Portfolio Breakdown in keiner Verbindung und hat
  die Anwendung weder genehmigt noch unterstützt oder empfohlen. Sie übernimmt
  keine Verantwortung für die Weiterveröffentlichung und keine Haftung für die
  Nutzung. Auch DTCC Solutions LLC, verbundene Unternehmen und Datenlieferanten
  schließen eine Haftung aus. Die App rechnet Prozentsätze in jährliche
  Dezimalzinssätze um und berechnet die Studienergebnisse. Prüfen Sie
  vor der Darstellung der SOFR-Daten oder zugehöriger Ergebnisse die
  vorgeschriebenen Hinweise. Die App und ihre Exporte enthalten eine
  Zusammenfassung.
- **SONIA © Governor and Company of the Bank of England.** Die Bank of England
  ist Inhaberin der eingetragenen Marken „Bank of England“ und „SONIA“.
  Beachten Sie den [Quellenhinweis der Bank zu SONIA](https://www.bankofengland.co.uk/legal)
  und die [Open Government Licence v3.0](https://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/).

## Steuer- und Fondsdaten

Wählen Sie unter [Steuern](taxes.md) **Quellen in CSV aufnehmen**, um bei
jeder Eingabe eigene Korrekturen, gespeicherte Beobachtungen und abgerufene
Daten unterscheiden zu können.
Schlägt eine Aktualisierung fehl, zeigt die Quellenspalte bei weiter
verwendeten Abrufdaten den ursprünglichen Abruf und das Datum des
fehlgeschlagenen Versuchs.

- Die [EZB-Referenzkurse](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html)
  geben Einheiten der Fremdwährung je Euro an. Die App teilt den Betrag in
  Fremdwährung durch den Kurs vom jeweiligen Tag oder von höchstens sieben
  Kalendertagen zuvor. Prüfen Sie das Kursdatum. Der Abrechnungskurs Ihres
  Brokers kann abweichen.
- Jährlicher Basiszins · Quelle: Deutsche Bundesbank. Das Bundesfinanzministerium
  veröffentlicht den Satz gemäß [§ 18 InvStG](https://www.gesetze-im-internet.de/invstg_2018/__18.html).
  Vergleichen Sie die [Zeitreihe der Deutschen Bundesbank](https://statistiken.bundesbank.de/statistiken-de/zeitreihen/BBSIS/D.I.ZAR.ZI.EUR.S1311.B.A604.R15XX.R.A.A._Z._Z.A)
  mit dem Schreiben des Bundesfinanzministeriums für das gewählte Jahr, etwa [2026](https://www.bundesfinanzministerium.de/Content/DE/Downloads/BMF_Schreiben/Steuerarten/Investmentsteuer/2026-01-13-basiszins-berechnung-vorabpauschale.html).
- [ESMA FIRDS](https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_firds_files)
  ist kostenlos zugänglich. Die App leitet die Ertragsverwendung aus dem
  Klassifizierungscode ab. Prüfen Sie Anteilklasse und Ausschüttungen beim
  Anbieter. Es gelten die [Nutzungsbedingungen der ESMA](https://registers.esma.europa.eu/publication/legalNoticePage).

Prüfen Sie bei Fondskosten und Beständen die genaue ISIN, den Stichtag und
Hinweise auf Ersatzfonds. Für Dokumente und Daten gelten die jeweiligen
Bedingungen der Anbieter, darunter
[iShares](https://www.blackrock.com/de/privatanleger/compliance/terms-and-conditions),
[Xtrackers](https://etf.dws.com/de-de/footer/nutzungsbedingungen/),
[Vanguard](https://www.vanguard.co.uk/professional/terms-and-conditions),
[State Street](https://www.ssga.com/de/en_gb/footer/terms-and-conditions),
[Amundi](https://www.amundietf.lu/en/individual/terms-of-use) und
[VanEck](https://www.vaneck.com/corp/en/legal).

Bei Consors-Abrechnungen prüft die App Währungs- und Fondscodes anhand
einer lokalen Liste von [SIX](https://www.six-group.com/en/products-services/financial-information/market-reference-data/data-standards.html).
Ein bekannter Code liefert noch keinen Wechselkurs. Die [Anleitung zu
Exposure](exposure.md) erklärt die Zuordnung der Länder zu Regionen.

## Derivate

Ist der Aktienkurs neuer als der Optionshandel, kann das Modell für
USD-Optionen die implizite Volatilität anhand des letzten abgeschlossenen
Minutenkurses zum Handelszeitpunkt schätzen. Der Kurs darf höchstens
30 Minuten zurückliegen und muss vom selben New Yorker Handelstag stammen.
Für die Sensitivitäten zum neueren Aktienkurs hält das Modell diese
Volatilität konstant. Unter **Annahmen** stehen Zeitpunkte und Quelle.
Fehlt ein passender Kurs, bleibt die Prämie auch ohne diese Schätzung verfügbar.

Das Optionsmodell nutzt die [täglichen nominalen Par-Renditen des US-Finanzministeriums](https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve).
Die App verwendet eine höchstens sieben Tage alte Kurve, interpoliert zwischen
verfügbaren Laufzeiten und hält außerhalb dieses Bereichs die nächstgelegene
Rendite konstant. Daraus schätzt sie einen stetig verzinsten Zinssatz.
Die Spalte „Annahmen“ und ihr Export nennen die Datenquelle, gegebenenfalls
auch [YieldWatch](https://yieldwatch.io/methodology/). Für eine Bewertung
im Januar kann nach Prüfung der Januardaten eine Dezemberrendite gelten.
Bei unterschiedlichen Quellen nennt die Zusammenfassung beide. Am ersten
vorgesehenen Handelstag im Januar kann das Modell vor 12 Uhr New Yorker
Zeit die letzte veröffentlichte Dezemberkurve verwenden. Die Annahmen
zeigen dann, dass die erste Januarkurve bei der Prüfung noch ausstand.
Eine spätere Aktualisierung kann die Schätzung ersetzen.

Für den gesonderten Futures-Referenzzins verwendet die App einen einzelnen
€STR-Wert aus den sieben vorangegangenen Kalendertagen. Prüfen Sie vor
der Übernahme den Stichtag. Eine spätere offizielle Korrektur im gespeicherten
Verlauf kann den Einzelwert für diesen Tag ungültig machen. Ein korrigierter
Einzelwert kann wiederum den historischen Zins für Guthaben oder Finanzierung
ungültig machen. Aktualisieren Sie die betroffenen Daten in der Futures-Studie.
Bis dahin behalten beide Dateien ihre eigenen Zinssätze. Manuelle Annahmen
und Berechnungen für andere Stichtage bleiben verfügbar.

Im [Kontraktverlauf](futures.md) bezieht sich das Datum aus dem Eurex-Katalog
auf die Kontraktdaten. Der Kurs kann aus einer anderen Quelle stammen.
Prüfen Sie bei [Eurex-Abrechnungspreisen](https://www.eurex.com/ex-en/data/statistics/market-statistics-online)
Laufzeit und Geschäftstag. Die historische Rekonstruktion verwendet einen
Ersatzwert. Die [Übernacht-Margins von IBKR](https://www.interactivebrokers.ie/en/trading/margin-futures-fops.php)
sind Richtwerte je Kontrakt. Die Anforderungen für Ihr Konto können abweichen.

Entfernen Sie persönliche Angaben, bevor Sie CSV-Dateien, Berichte oder
Sicherungen weitergeben. Prüfen Sie die Bedingungen der Datenanbieter für
den jeweiligen Empfängerkreis einschließlich vorgeschriebener Hinweise.
Die kostenlose Verfügbarkeit allein garantiert kein Recht zur Weitergabe.
