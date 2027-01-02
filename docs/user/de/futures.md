# Futures und Hebel {#futures-and-leverage-development}

Die Produktsuche beginnt leer. Datum, Kontraktzahl, Preis und Gebühren können Sie sofort eintragen. Suchen Sie nach Produktcode oder Name und wählen Sie vor der Prüfung die genaue Fälligkeit.

Für eine Futures-Position benötigen Sie das zugehörige Konto und den konkreten Kontrakt mit seiner Fälligkeit. Prüfen Sie Produkt, Multiplikator, Währung und Vorzeichen der Kontraktzahl. Ein negativer Bestand bezeichnet eine Short-Position.

## Marktexposure, Kapital und Margin

Das Marktexposure bildet die Marktposition aus Kontraktzahl, Multiplikator und Referenzkurs ab. Der Netto Portfoliowert berücksichtigt Vermögen und Verbindlichkeiten. Der Nominalwert eines Futures erhöht das Vermögen nicht um denselben Betrag. Die Margin-Anforderung beschreibt die vom Broker verlangte Sicherheit. Prüfen Sie deren Währung, Stichtag und anrechenbare Sicherheiten in den Kontodetails.

## Abrechnung und Kontraktwechsel

Unterscheiden Sie einen Ausführungskurs, einen Schlussabrechnungskurs und eine Schätzung. Beim Rollen wird ein Kontrakt geschlossen und eine andere Fälligkeit eröffnet. Erfassen Sie beide Ausführungen mit den tatsächlichen Gebühren. Eine Preisdifferenz zwischen zwei Fälligkeiten ist für sich genommen kein realisierter Gewinn.

## Fondszusammensetzung als Näherung

Bei entsprechender Konfiguration kann ein ETF die Zusammensetzung des Basiswerts annähern. Die Exposure-Ansicht zeigt den Beitrag aus dem Future separat. Die Näherung beschreibt keine direkt gehaltenen Fondsanteile.

## Eröffnung oder vorhandenen Kontrakt erfassen

Bei einer neuen Eröffnung geben Sie den tatsächlichen Ausführungskurs, die Gebühren und eine ganzzahlige Kontraktzahl mit Vorzeichen ein. Bei einem bereits offenen Kontrakt benötigen Sie den letzten Abrechnungskurs und das vorhandene Guthaben am Stichtag. Frühere Abrechnungen sind in diesem Guthaben bereits enthalten. Wählen Sie die genaue Fälligkeit anhand Ihrer Abrechnung. Ein Produktkürzel allein bezeichnet bei Futures keine eindeutige Laufzeit.

Bei **FTAW** (FTSE All-World Net Total Return in USD, TAWNT01U) wählen Sie die Ausführungsart laut Abrechnung. Ein Punkt entspricht 10 USD pro Kontrakt. Für Einzelabschlüsse im **Orderbuch** beträgt die Schrittweite 0,5 Punkte (5 USD), bei **T7 Trade Entry** 0,01 Punkte (0,10 USD). Prüfen Sie beim Rollen mit zwei Einzelabschlüssen beide Ausführungen getrennt. Abrechnungskurse behalten ihre gemeldete Genauigkeit. Frühere Geschäfte behalten die gespeicherten Konditionen. Eine unbekannte Ausführungsart wird bei der Korrektur als **Nicht erfasst** angezeigt.

Ein vorhandenes Konto beginnt mit seinem bekannten Saldo. Für ein tatsächlich neu finanziertes Konto können Sie den bestätigten Anfang bei null und die erste Einzahlung getrennt erfassen. Der Einzahlungstag muss spätestens auf den Handelstag fallen. Stammen die Mittel aus einem anderen mitgeführten Konto, verwenden Sie eine Umbuchung. Geben Sie den Geldbestand an. Der vom Broker ausgewiesene Nettoliquidationswert kann zusätzlich offene Positionen enthalten.

## Gebundenes Kapital und Rendite

Das anfangs zugewiesene Kapital ordnet bereits vorhandenes Kontoguthaben der Futures-Anlage zu. Es entsteht keine weitere Einzahlung. Der Wert der Anlage setzt sich aus zugeordnetem Kapital und kumuliertem Nettoergebnis zusammen. Darin können realisierte und offene Handelsergebnisse, Kosten, erfasste Steuern und ausdrücklich zugeordnete Zinsen enthalten sein. Eine prozentuale Rendite benötigt positives Anfangskapital. Eine Sicherheitsleistung wird nicht noch einmal zum Anlagewert addiert.

Öffnen Sie die Kontoansicht für Buchungen und ausstehende Zahlungen in ihrer jeweiligen Währung. Eine Abrechnung kann einen zuvor offenen Gewinn in Guthaben überführen, ohne denselben Gewinn ein zweites Mal zu erzeugen. Beachten Sie im Portfolio die Grenze zwischen Geldbewegungen innerhalb des erfassten Bereichs und Zahlungen von außen.

## Futures-Strategie verwalten

Unter **Futures** können Sie bereits für eine einzelne Anlage **Strategie bearbeiten**
wählen. Der Strategiename ist unabhängig von der Produktbezeichnung. Prüfen
und speichern Sie die Änderungen. Bei vollständiger Handelshistorie ermittelt
die App den Beginn aus dem ersten Handel und dem Anfangskapital. Das gilt auch
für ältere Anlagen, wenn Anfangskapital und datierte Änderungen zum heutigen
Kapital passen. Bei unvollständiger Historie bestätigen Sie mit
**Strategiebeginn festlegen** den ersten verlässlichen Schlusswert.

Neben dem Titel der Anlage finden Sie **Bearbeiten** für die Einstellungen
von Strategie, Anlage und verwaltetem Kontrakt. Unter **Transaktion** können
Sie Buchungen erfassen und Kontrakte rollen. **Details** zeigt die Aufteilung
des Ergebnisses und die Kapitalzuweisung.

**Wertentwicklung** aktualisiert sich bei der Auswahl eines Zeitraums.
**Seit dem ersten Handel** schließt Gewinne, Verluste und Gebühren des ersten
Tages ein. Unter **Benutzerdefiniert** können Sie die Option deaktivieren,
um zwei genaue Schlusswerte zu vergleichen. Bei fehlenden Indexkursen
zeigt das Vergleichsdiagramm Quelle und Datum des gespeicherten Kurses.
Die Strategierendite verwendet die erfassten Kontraktkurse und Abrechnungen.
Fehlt der heutige Schlusskurs, schlägt die App den letzten verfügbaren
Schlusswert für den aktuellen Bestand und die Kapitalzuteilung vor.
Die annualisierte XIRR benötigt zwei unterschiedliche Kalendertage.

Mit **Produkt hinzufügen** erfassen Sie eine weitere Anlage für dieselbe
Strategie, dasselbe Konto und dieselbe Abrechnungswährung. Das neue Produkt
nutzt das vorhandene Kapital. Unter **Wertentwicklung** sehen Sie den Gewinn,
die kumulierte TWR und die annualisierte XIRR. Die Berechnung berücksichtigt
datierte Zu- und Abflüsse.

Die **Historie der Sicherheitenquoten** zeigt die Mindest-, Ziel- und Obergrenze
je Stichtag. Sie dient dem Vergleich mit den damaligen Zielwerten. Änderungen
der Quoten lassen das Guthaben und die tatsächlichen Renditen unverändert.

## Gemeinsames Kapital für mehrere Produkte

Wählen Sie unter **Futures** eine Anlage und **Anlagen zusammenfassen**. Sie können weitere Anlagen desselben Kontos mit derselben Abrechnungswährung auswählen. Legen Sie den Strategienamen, den Starttag und gegebenenfalls die Kapitalkategorie fest. Prüfen Sie die Beträge und speichern Sie die Strategie. Wenn das Geld für ein neues Produkt bereits einer anderen Anlage zugeordnet ist, erfassen Sie das neue Produkt vor der Zusammenfassung mit einem Anfangskapital von null.

In der Positionsliste steht das Kapital einmal bei der Strategie. Der Pfeil zeigt einzelne Produkte und deren Ergebnisse. Im Marktexposure behalten die Produkte ihre Kategorien. Über **Strategie bearbeiten** können Sie vorhandenes Guthaben zuordnen oder freigeben. Tatsächliche Ein- und Auszahlungen erfassen Sie getrennt. Über **Positionen trennen** verteilen Sie das verbleibende Kapital auf die Produkte. Dafür muss das zugeordnete Kapital mindestens null betragen. Frühere Vergleiche bleiben unter **Frühere Strategien** verfügbar.

Öffnen Sie eine Produktzeile für die Einzelansicht. Über die Zurück-Schaltfläche gelangen Sie wieder zur Strategie. **Wertentwicklung** verwendet die gewählten Schlusswerte und historische Wechselkurse in Berichtswährung. Der Währungseffekt auf gemeinsames Kapital steht separat. Sie können zur Abrechnungswährung wechseln und einzelne Fälligkeiten vergleichen. Der Gesamtgewinn der Produkte kann auch Zeiträume vor dem Strategiestart umfassen. Die zeitgewichtete Rendite berücksichtigt spätere Zuflüsse am Tagesanfang und Abflüsse am Tagesende. Der annualisierte XIRR berücksichtigt deren Zeitpunkt und Höhe. Die Beiträge in Prozentpunkten ergeben zusammen die kumulierte Strategierendite.

**GuV / Zielbetrag** vergleicht den Gewinn im Zeitraum mit dem mittleren täglichen Höchstbetrag der rechnerischen Sicherheit an aktiven Tagen. Maßgeblich sind der Bruttonominalwert zum Eröffnungswert und die Ausführungskurse neuer Einheiten. Ein Wechsel der Laufzeit ersetzt die alte Position. Der Vergleichssatz ändert keine Buchungen. Fehlende Kurse können einzelne Kennzahlen einschränken.

Mit **Finanzierung korrigieren** ersetzen Sie einen datierten Betrag. Null hebt den Eintrag auf. Der ursprüngliche Betrag bleibt im Journal. **Kapital zwischen Strategien verschieben** erfasst beide Seiten der Umbuchung innerhalb desselben Kontos und derselben Währung. Eine Gegenbuchung macht die Umbuchung rückgängig.

## Sicherheiten der Strategie {#strategy-collateral}

Unter **Futures → Sicherheiten → Strategiedeckung** gelten Minimum, Ziel und Obergrenze für die Summe der absoluten Nominalwerte. Offene Verluste und ausstehende Belastungen reduzieren die **Barsicherheiten**. Der **Puffer zur Maintenance Margin** zieht davon die geschätzte Maintenance Margin über Nacht für die aktuell gehaltenen Kontrakte ab. Negative Werte zeigen eine Unterdeckung. Fehlt für einen offenen Kontrakt ein Wert, ist der Puffer nicht verfügbar. Ungebuchte Gewinne und erwartete Eingänge stehen noch nicht zur Verfügung. Reservierungen und Kontogrenzen beschränken die Freigabe. Bei unbekannter Margin kann die Lücke sichtbar bleiben, obwohl keine Empfehlung möglich ist.

**Verfügbar zur Freigabe** zeigt den möglichen Betrag vor Anwendung der Freigaberegeln. Die **Geplante Freigabe** berücksichtigt die gespeicherten Kontraktziele und die Finanzierungseinstellungen. Bei **Behalten** oder ausgeschalteter Finanzierung bleibt sie null. Über **Finanzierungseinstellungen** können Sie die Regel ändern. Eine andere Kontraktaufteilung im Plan kann den Betrag ändern.

Bei 20 %, 25 % und 30 % von 80.000 € fehlen mit 14.000 € noch 2.000 € zum Minimum und 6.000 € zum Ziel. Mit 26.000 € liegt das Guthaben 2.000 € über der Obergrenze. Vor weiteren Einschränkungen wären bis zum Ziel 6.000 € freigebbar. Automatische Freigaben erfordern übereinstimmende Kontraktzahlen und abgeschlossene Zahlungen. Bei der Obergrenze zählt nur eine Überschreitung. Nach Trades ausgewiesene Freigaben bleiben bedingt. Prüfen Sie vollständig geschlossene Strategien manuell.

Die Einstellungen unter [Rebalancing → Ziele → Finanzierung](rebalance.md#plan-a-contribution-with-futures) regeln die Verteilung. Für die gemeinsame Planung müssen Berichts- und Abrechnungswährung übereinstimmen. Der historische Vergleich verwendet die am jeweiligen Tag gültigen Zielsätze oder ein ausdrücklich gewähltes Szenario.

## Kurse, Abrechnungen und Sicherheiten

Die Suche unterstützt ausgewählte Eurex-Indexfutures, darunter MSCI World und STOXX Europe 600 (FXXP). Chartreferenzen und Handelszeiten sind nur für einen Teil der Produkte verfügbar.

Im **Kontraktverlauf** zeigt die Tabelle **Kontraktbuchhaltung und Kursquellen**
auch geschlossene Kontrakte. Unter **Kontraktdaten** steht das Prüfdatum
des Eurex-Katalogeintrags, wenn Quelle, Datum und Konditionen mit den
gespeicherten Angaben übereinstimmen. Manuelle und ungeprüfte Angaben
bleiben davon getrennt. Das **Kursdatum** ist der Geschäftstag des
verwendeten Kurses. **Kurszeit** und **Abgerufen oder erfasst** können
voneinander abweichen. Fehlt der Nachweis, bleibt das Zeitfeld leer.
Die CSV-Datei der Tabelle enthält diese Angaben ebenfalls.

Die gespeicherten täglichen Abrechnungskurse gehören zur konkreten Kontraktfälligkeit. In den Verlaufsdetails können Sie Beobachtungen vergleichen und fehlende Abrechnungstage abrufen. Eine spätere Fälligkeit oder der Kurs eines fortlaufenden Referenzkontrakts ersetzt keinen fehlenden Abrechnungskurs. Ein Geldsaldo darf nicht aus einer bloßen Kursschätzung rekonstruiert werden. Bei einer Korrektur bleiben frühere Beobachtungen nachvollziehbar.

Unter **Futures → Sicherheiten → Kontraktmargin** sehen Sie für offene Positionen die geschätzte Initial und Maintenance Margin je Kontrakt und für die gehaltene Stückzahl. Die Schätzung verwendet die Overnight-Margin von IBKR für die jeweilige Richtung. Der Abruf der öffentlichen Tabelle übermittelt keine Bestände. Der Zeitstempel gibt den Abrufzeitpunkt an. Ein Strich kennzeichnet fehlende Werte. Der Planer übernimmt die Initial Margin auf Wunsch in den Entwurf. Veraltete Werte lassen sich nicht übernehmen.

Für **IBKR-Margin importieren** melden Sie sich am lokalen Client Portal Gateway über HTTPS auf Port 5000 an. Verwenden Sie ein vertrauenswürdiges Zertifikat für localhost. Bei Bedarf verweist `IBKR_GATEWAY_CA` auf die PEM-Datei Ihrer Zertifizierungsstelle. Wählen Sie unter **Kontomargin** das Zielkonto und anschließend das IBKR-Konto aus. Prüfen Sie Datum und Währung vor dem Speichern der Gesamtbeträge. Eine manuelle Eingabe bleibt möglich.

Unter **Sicherheiten → Kontomargin** prüfen Sie das gesamte Konto. Für eine Marginprüfung benötigt die App die einschlägigen Anforderungen des Kontos, eigene Mittel, berücksichtigte Verbindlichkeiten und anrechenbare Sicherheiten. Reservierte Wertpapiere bleiben dieselben gehaltenen Einheiten. Prüfen Sie den Bewertungsabschlag und die Währung. Die App platziert keine Orders. Eine modellierte Deckung ersetzt die Auskunft des Brokers über die tatsächlich verfügbare Margin.

## Szenarien und Vergleiche

Bei offenen Anlagen zeigt der **Stresstest für Sicherheiten** die Auswirkungen einer gemeinsamen Marktbewegung auf alle offenen Fälligkeiten der gewählten Strategie. Beide Guthaben unterstellen eine einmalige Abrechnung zum jeweiligen Kurs einschließlich ausstehender Belastungen und ohne ausstehende Gutschriften. Zusätzliches Guthaben zählt nur im Szenario. Die Sicherheitsziele beziehen sich auf den neuen Bruttonominalwert. Die geschätzte Maintenance Margin bleibt konstant und berücksichtigt keine Kontoverrechnung oder Zwangsschließung.

Unter **Erweiterte Studien** können Sie mit **Beispiel ausprobieren** und **Studie starten** zwei Finanzierungsregeln auf denselben fiktiven Kurspfaden vergleichen. Ändern Sie die Bankreserve oder öffnen Sie **Finanzierungsregeln**, um Auslöser, Zielbetrag und Überweisungsdauer anzupassen.

Wählen Sie für ein eigenes Szenario die Strategie oder Anlage und eine Fälligkeit. Die Studie simuliert nur diese Position. Bei einer offenen Fälligkeit übernimmt sie das zugeordnete Guthaben nach Abrechnung zum angezeigten Kurs und Abzug ausstehender Belastungen. Bei mehreren offenen Fälligkeiten dient das gemeinsame Guthaben nur zum Vergleich. Geben Sie das Brokerguthaben für die gewählte Position separat ein. Kontoweite Sicherheiten und Marginausgleich bleiben außen vor.

Prüfen Sie Menge, Kurs und Margin je Kontrakt. Positionsbezogene Marginbeträge werden durch die absolute Kontraktzahl geteilt. Alternativ kann die Studie passende Übernachtschätzungen oder die geplante Initial Margin übernehmen. Ergänzen Sie fehlende Annahmen. Die Bankreserve beginnt bei null. Der vorgeschlagene Nachschuss verwendet die Mindest- und Zielquoten für das Nominalvolumen der gewählten Position. Ohne diese Vorgaben füllt er das Brokerguthaben bei Unterschreiten von 90 % auf den Anfangsbetrag auf.

Unter **Gespeichertes Szenario** können Sie eine Variante mit **Neues Szenario** und einem eigenen Namen getrennt speichern.

Für eine historische Vergleichsreihe lädt die App Wechselkurse für den Kontrakt, die Notierung und die Währungen der verwendeten Konten, Sicherheiten und Zahlungen. Andere Währungsspalten bleiben leer. Kommt eine Währung hinzu, laden Sie die Reihe erneut oder tragen für jedes Kursdatum den passenden Wechselkurs ein. Die App schreibt fehlende Kurse nicht fort.

Unter **Kurs- und Währungsdaten** und in den exportierten Tabellen stehen die verwendeten Quellen. Ein späterer Abruf ändert die Quellen einer vorhandenen Auswertung nicht. Bei einer manuellen Wechselkursänderung entfällt der Herkunftsnachweis für diese Währung. Bei Änderungen der Kurse oder Daten müssen Sie die Quelle und die Zuordnung zum Index erneut prüfen.

**Liquidation** zeigt den Anteil der Pfade mit Zwangsschließung. Fehlgeschlagene Eröffnungen erscheinen separat. Der größte Fehlbetrag ist der höchste einzelne Zuschuss, der bei einer Prüfung für Margin und Abrechnungsguthaben zusammen nötig wäre. Das Endvermögen umfasst auch Zahlungen unterwegs und separate Sachsicherheiten. Vergleichen Sie im **Beispielpfad** den ersten Pfad für jede Regel. Historische Verfahren finden Sie im **Untersuchungsmodus**. Die Studie ändert keine Kontobuchungen.

Ältere EUR-Modellpositionen können andere Ausgangsannahmen haben als ein Konto mit nachgewiesenen Transaktionen.
