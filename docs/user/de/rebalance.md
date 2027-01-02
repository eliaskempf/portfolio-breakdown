# Rebalancing {#planning}

Unter **Rebalancing → Ziele** sehen Sie, welche Zielgewichtungen für die Planung gelten. Kategorieziele verteilen das Kapital innerhalb der gewählten Hierarchie. Exposure-Ziele beziehen sich auf das konfigurierte Anlageuniversum. Mit **Exposure-Ziele verwenden** oder **Kategorieziele verwenden** wechseln Sie direkt zwischen den gespeicherten Zielen. Die Zieltabelle zeigt die höchsten Gewichte zuerst. Leere Ziele stehen unter ausdrücklich erfassten Nullwerten. Bei gleichem Gewicht bleibt die ursprüngliche Reihenfolge erhalten.

## Einen Beitrag mit Futures planen {#plan-a-contribution-with-futures}

Unter **Ziele → Portfoliohebel** legen Sie die gewünschte Bandbreite fest. Eine **Feste Obergrenze** schließt höhere Vorschläge aus. Bei gespeicherter **Exposure-Verteilung** ändern Sie den Zielhebel über **Exposure-Verteilung bearbeiten**. Der Hebel gilt für das Portfolio. Der Optimierer ändert nur freigegebene Futures.

Wählen Sie unter **Ziele → Futures-Ziele** die Strategien und die Planungsart. Öffnen Sie eine Kontraktzeile, um die Anzahl mit Vorzeichen, die Initial Margin und die Gebühr festzulegen. Ein leeres Ziel folgt dem Bestand. **Kontrakt speichern** übernimmt die Änderung sofort. Die Strategieauswahl und die Planungsart speichern Sie separat mit **Futures-Ziele speichern**. Stellen Sie unter **Sicherheiten** die datierten Prozentsätze ein. Unter **Ziele → Finanzierung** regeln Sie Priorität, Teilbeträge und Freigaben. Die private Datei `futures-policy.json` enthält die Einstellungen. Das Journal bleibt unverändert.

Unter **Futures → Sicherheiten → Strategiedeckung** öffnen Sie die **Kontrakteinstellungen** bei geplanten Produkten direkt über die Zeile, bei gehaltenen Produkten über die Positionsdetails. Nur geplante Produkte lassen sich nach Bestätigung entfernen. Wenn Sie den ersten Kontrakt einer neu ausgewählten Strategie speichern, wird die Strategie in die Planung aufgenommen.

Neue Produkte übernehmen die Kategorie der Strategie. Bei einer Einzelanlage gilt die gemeinsame Kategorie der offenen Kontrakte. Fehlt eine eindeutige Kategorie, wählen Sie diese direkt im Formular. Unter **Erweiterte Einstellungen → Kategorie** können Sie das geplante Marktexposure einer anderen Kategorie zuordnen. Das Kapital der Strategie bleibt in seiner bisherigen Kategorie. Dort finden Sie auch Verfall, Preis, Gebühren und Optimierungseinstellungen.

Bei neuen Produkten folgt **Nächster Quartalsverfall** dem nächsten gelisteten März-, Juni-, September- oder Dezembertermin nach dem heutigen Tag. Ein fest gewählter Termin bleibt erhalten. Ohne eigenen Planungspreis gilt der Eurex-Abrechnungspreis für diesen Verfall, sofern er höchstens sieben Tage alt ist. Ein manueller Preis gilt nur für den gewählten Termin. Prüfen Sie die vorbelegte Initial Margin. Bei einem eindeutigen neuen Bestand in derselben Strategie übernimmt die Planung dessen Laufzeit und behält die Regeln bei. Die Handelsbuchung erfordert weiterhin den genauen Kontrakt.

Unter **Planung → Gesamtes Portfolio** können Sie Futures einbeziehen. Ein externer Beitrag erhöht das Eigenkapital. Bei interner Finanzierung sinkt das Guthaben auf dem gewählten Konto. **Zugeteilt** umfasst Käufe und zugeführte Sicherheiten. Zusammen mit **Nicht zugeteilt** ergibt sich der Beitrag zuzüglich freigegebener Sicherheiten. Unter **Zugeteilt** sehen Sie die freigegebenen Sicherheiten. Die Hilfe dazu zeigt den Betrag je Strategie und die insgesamt verfügbaren Mittel. Gebühren mindern Strategie und Eigenkapital. Die Vorschau vergleicht Hebel und Kategoriegewichte vor und nach der Planung. Prüfen Sie vor dem Handel die Abrechnung und die Margin.

### Verteilung {#cash-priorities}

**Aus** belässt die bisherige Planung und deaktiviert Zuweisungen und Freigaben. **Zuerst Minimum** deckt zuerst die Mindestbeträge und verteilt dann proportional zu den offenen Beträgen. **Zuerst Ziel** deckt nach den Mindestbeträgen die Zielbeträge vor weiteren Käufen. **Proportional** verteilt ab dem ersten Cent. **Nur Freigaben** ermöglicht Käufe aus Überschüssen ohne weitere Zuweisungen an Strategien.

Bei **Proportional** und **Zuerst Minimum** erhält jede flexible Kategorie ein gemeinsames Budget. Für Käufe innerhalb der Kategorie gilt die gespeicherte Kaufreihenfolge. Rang 1 allein genügt. Wenn Sie alle Kaufprioritäten leer lassen, können Sie die Beträge über **Käufe bearbeiten** selbst zuweisen.

Bei **Minimum erforderlich** oder **Ziel erforderlich** entfällt ein unzureichender Anteil. Warnungen unter der Aufteilung erklären ausgelassene Zuweisungen oder Transaktionen und nennen die zugehörigen Einstellungen. Bei ungedeckter Initial Margin zeigt die Warnung den Fehlbetrag. Der Plan verteilt das Geld neu. Wenn nur eine Schwelle erreichbar ist, gilt die kleinere Reihenfolgenummer, bei Gleichstand die Auswahlreihenfolge. Die Initial Margin kann den erforderlichen Betrag erhöhen. **Käufe bearbeiten** lässt die Kontraktzahlen unverändert und prüft die Handelsregeln.

### Kontraktzahlen wählen {#choose-the-contract-quantities}

Geplante Futures-Trades stehen in allen drei Modi über den Beitragszielen.

**Manuell** verwendet das gespeicherte Ziel oder bei leerem Feld den Bestand. Mengenlimits und Gruppenregeln gelten weiterhin. Die Einstellungen des Optimierers bleiben für die anderen Modi gespeichert.

**Mit Empfehlung** öffnet bei einem abweichenden Vorschlag automatisch **Futures-Aufteilung prüfen**. Vergleichen Sie Kontraktzahlen, Hebel, Umbuchung der Sicherheiten und Kaufbudget. Wählen Sie **Als Ziel speichern** oder **Ziel beibehalten**. Sie können die Prüfung im Plan erneut öffnen.

**Dynamisch** berechnet die Käufe und den Hebel für jede Kombination neu und übernimmt die Empfehlung direkt in die Vorschau. Mit **Gespeichertes Ziel verwenden** kehren Sie zu den gespeicherten Mengen zurück. **Alternativen vergleichen** öffnet die gleiche Prüfung wie im Modus **Mit Empfehlung**. Die aktuelle Aufteilung des Plans ist vorausgewählt. Vergleichen Sie den geplanten Hebel und die Zahl der Trades. Mit **In den Plan übernehmen** ändern Sie nur die Vorschau. Wenn Sie die Prüfung ohne Übernehmen oder Speichern schließen, bleibt der Plan unverändert.

Auch mit Futures können Sie die Aufteilung bearbeiten und einzelne Kategorien oder Käufe überspringen. Die geplanten Sicherheiten bleiben dabei unverändert. In einer Sicherheitenzeile legen Sie mit **Sicherheiten bearbeiten** eine vorübergehende Zuzahlung fest. **Überspringen und neu verteilen** setzt sie auf null. Die App berechnet die Käufe neu und behält übersprungene Kategorien und Anlagen sowie zurückbehaltene Beträge bei. Andere Umbuchungen, Freigaben und Kontraktmengen bleiben unverändert. Die übersprungene Zeile bleibt zum Bearbeiten und Rückgängigmachen sichtbar.

Der Plan zeigt Fehlbeträge bei den Mindestsicherheiten oder der Initial Margin an. Die Änderungen gelten nur für die Vorschau. Wenn Sie den Beitrag ändern oder eine Futures-Aufteilung übernehmen oder speichern, werden die Änderungen zurückgesetzt.

**Nahe am Zielhebel** ist die reguläre Empfehlung. Im Modus **Mit Empfehlung** zählt für die Rangfolge der geschätzte Hebel vor der Finanzierung. Die angezeigten Werte berücksichtigen die geplante Finanzierung.

- **Wenigste Trades** minimiert die Zahl der Futures-Positionen, deren Menge sich gegenüber dem Bestand ändert. Mehrere Kontrakte derselben Position zählen als ein Trade. Liegt der Hebel mit dem aktuellen Bestand nach der Finanzierung im Zielbereich, kann die Variante ohne Futures-Trades gewinnen. Der Beitrag und die geplanten Käufe können den Hebel trotzdem verändern.
- **Geringste Sicherheiten** minimiert die **Zielsicherheiten insgesamt**. Je Strategie zählt der höhere Betrag aus Zielsicherheiten und Initial Margin. Bereits hinterlegte Sicherheiten sind enthalten. Die Umbuchung zeigt, wie viel der Plan zusätzlich einzahlt oder freigibt.

Alternativen müssen nach der Finanzierung innerhalb der Hebelbandbreite liegen und das jeweilige Kriterium verbessern. Identische Aufteilungen erscheinen nur einmal. Bei Gleichstand entscheidet die übliche Rangfolge. Entspricht die Empfehlung dem gespeicherten Ziel, können Sie verfügbare **Alternativen vergleichen**, ohne dass sich automatisch ein Dialog öffnet.

**Als Ziel speichern** sichert die gewählten Kontraktzahlen. Es werden keine Trades gebucht. Beim Übernehmen oder Speichern einer Aufteilung werden vorübergehende Kaufänderungen zurückgesetzt. Bei unveränderten Eingaben bleibt die Auswahl erhalten. Bei geänderten Beiträgen, Kursen oder Einstellungen kann eine neue Empfehlung erscheinen. Käufe und Portfolioauswirkungen sehen Sie im Plan. Das Kaufbudget enthält auch noch nicht zugewiesene Beträge.

Mit **Optimierte Anzahl** lassen sich Grenzen mit Vorzeichen und Mindestgrößen festlegen. Für ungeöffnete Produkte benötigen Sie Kurs, Multiplikator, Fälligkeit, Kategorie und Margin. Ersetzen Sie nach der Eröffnung den Planungseintrag durch die erfasste Anlage.

Der Hebel bezieht sich auf das gespeicherte Exposure-Universum oder das Marktexposure mit Vorzeichen, geteilt durch das Eigenkapital nach externen Beiträgen und Gebühren. Beide Modi bevorzugen Kombinationen innerhalb der Bandbreite, auch wenn das gespeicherte Ziel darin liegt. Danach entscheiden Zielabstand, Zusammensetzung, Kapitallücken, Handelsaufwand und Produktpräferenz. Eine feste Grenze kann Überschreitungen ausschließen. Die Suche filtert nach Kontraktzahlen, Handelsumfang und Exposure-Anteilen, bevor die Grenze von 20.000 Kombinationen greift. Anhand der möglichen Hebelwerte überspringt sie Änderungen, die zu wenig Verbesserung bringen können. Die tatsächliche Verbesserung wird nach der Finanzierung geprüft. Das Zeitlimit umfasst auch die Filterung. Bei unvollständiger Suche bleibt das gespeicherte Ziel ohne Empfehlung verfügbar. Nach der Prüfung der Empfehlung vergleicht der Modus **Mit Empfehlung** innerhalb des Zeitlimits noch höchstens eine Sekunde lang Alternativen. Bei einer Zeitüberschreitung bleibt die geprüfte Empfehlung erhalten und die Alternativen entfallen.

### Erweiterte Regeln {#advanced-rules}

Wählen Sie unter **Futures-Ziele → Erweiterte Regeln** die Aktion **Regel hinzufügen** oder öffnen Sie eine gespeicherte Zeile. **Regel speichern** übernimmt nur diese Regel sofort. Speichern Sie neue Strategien zuerst. Beim Abbrechen oder Schließen wird der Entwurf verworfen. Um eine gespeicherte Regel zu entfernen, öffnen Sie sie und bestätigen **Regel löschen**.

Alle aktiven Regeln gelten für die geplanten Endbestände einschließlich fester Mengen. Wählen Sie **Immer** oder einen Schwellenwert für den gewünschten Futures-Nominalwert. Er bezieht sich auf die positive Exposure-Lücke nach geschätzten Käufen und festen Futures vor der Rundung auf Kontrakte. Bei Gleichheit greift nur **≥**.

- **Mindestanzahl** verlangt eine gemeinsame Anzahl von Long-, Short- oder absoluten Kontrakten der gewählten Produkte.
- **Mindestanteil am Exposure** verlangt eine Long-Position im Hauptprodukt und einen Mindestanteil am gesamten Long-Nominalwert der Gruppe. Bei 50 % muss das Hauptprodukt mindestens so viel Exposure wie alle übrigen zusammen liefern. Die Berechnung berücksichtigt Kontraktpreise und Multiplikatoren. Nehmen Sie alle Produkte in die Gruppe auf, die mitzählen sollen.
- **Kontraktverhältnis** vergleicht Long-Kontraktzahlen. Bei einem Verhältnis von 2 sind je weiterem Kontrakt mindestens zwei Kontrakte des Hauptprodukts erforderlich. Beide Mengen dürfen null sein. Bei Anteilen und Verhältnissen werden Short-Positionen nicht mit Long-Positionen verrechnet.
- **Höchstanteil am Exposure** begrenzt den Anteil des Hauptprodukts am gesamten Long-Nominalwert der gewählten Gruppe. Bei einer Grenze von 40 % sind genau 40 % zulässig. Die Gruppe darf leer sein.
- **Maximaler Handelsumfang** begrenzt die Anzahl gehandelter Kontrakte über alle verwalteten Futures hinweg. Ausgangspunkt ist der aktuelle Bestand. Ein Verkauf und drei Käufe zählen als vier Kontrakte. Der Wechsel von zwei Long-Kontrakten auf einen Short-Kontrakt zählt als drei. Null lässt keine Änderung zu.
- **Mindestverbesserung** verlangt, dass eine Änderung der Kontraktzahlen den absoluten Abstand zum Zielhebel um mindestens die angegebene Zahl an Prozentpunkten verringert. Bei einem Ziel von 1,30× verbessert ein Wechsel von 1,24× auf 1,25× den Abstand um einen Prozentpunkt. Verglichen wird der endgültige Hebel mit dem Hebel bei unveränderten Kontrakten und gleichem Beitrag. Käufe, Sicherheiten und Gebühren fließen ein. Auch der Modus **Mit Empfehlung** prüft die Verbesserung nach der Finanzierung. Verletzt der unveränderte Bestand eine andere feste Vorgabe, sind Korrekturtrades unter Einhaltung der übrigen Regeln einschließlich des Handelsumfangs zulässig.

Eine Regel kann auch die Kombination ausschließen, die dem Zielhebel am nächsten kommt. Prüfen Sie dann die Regeln, Mengenlimits und Finanzierung.

## Einen Beitrag auf Kategorien und Positionen verteilen {#plan-a-contribution-by-level}

1. Öffnen Sie **Rebalancing → Planung**. Wählen Sie unter **Investieren in** **Gesamtes Portfolio** oder eine gespeicherte Kategorie. Aus der **Übersicht → Kapitalaufteilung** gelangen Sie über **In diese Kategorie investieren** mit vorausgewählter Kategorie zur selben Planung.
2. Geben Sie unter **Beitrag** den Betrag in der Berichtswährung ein und wählen Sie **Plan berechnen**. Bei aktiven Kategoriezielen verteilt die App das Geld von Ebene zu Ebene anhand der gespeicherten Ziele oder Kaufprioritäten.
3. In der **Aufschlüsselung des Beitrags** öffnen sich alle Zweige mit Kaufvorschlägen automatisch, auch bei nur einem Kauf in einer Untergruppe. Sie können jeden Zweig einzeln ein- und ausklappen. Die obersten Kategorien behalten ihre gespeicherte Reihenfolge. Innerhalb jeder Kategorie stehen Anlagen und Untergruppen mit den größten Beiträgen zuerst. Darunter sehen Sie vorgeschlagene Käufe und unter **Noch zuzuordnen** den offenen Betrag. Bei einer unvollständigen Aufteilung bleibt das Geld in der betreffenden Kategorie. **Ohne Zuweisung anzeigen** blendet auch Kategorien ein, die kein Geld erhalten.
4. Über **Auswirkungen ansehen** vergleichen Sie aktuelle und geplante Gewichte sowie die jeweilige Abweichung vom Ziel in Prozentpunkten. Die Ansicht beginnt beim gewählten Anlageziel. Unter **Anteil an** wechseln Sie die Bezugsgröße.

Bei gleichen Toleranzen in Prozentpunkten und ohne weitere Beschränkungen erhält zunächst die Kategorie mit der größten Untergewichtung Geld. Maßgeblich sind die Zielbeträge **nach** dem Beitrag. Sobald eine weitere Kategorie dieselbe Lücke aufweist, teilen sich die Kategorien das zusätzliche Geld. Unter **Details zur Allokation** sehen Sie Ist-, Ziel- und geplante Gewichtung sowie den reservierten Betrag. Die Schwelle für die gemeinsame Zuteilung bezieht sich auf den gesamten Beitrag zur übergeordneten Kategorie vor der Rundung auf Cent. Der Betrag, mit dem die erste Kategorie ihr Ziel genau erreicht, setzt voraus, dass sie den gesamten Beitrag erhält.

### Einen Vorschlag anpassen

- Wählen Sie in einer Kategoriezeile **Überspringen und neu verteilen**, um deren Budget auf andere Kategorien derselben Ebene zu verteilen. Mit **Aufteilung bearbeiten → Überspringen und als Guthaben behalten** bleibt der Betrag frei. Bestand und gespeichertes Ziel der übersprungenen Kategorie bleiben erhalten.
- Bei der Neuverteilung bleiben bereits zurückbehaltene Beträge und die bisherigen Budgets der anderen Kategorien bestehen. Für das frei gewordene Geld gelten die Kaufgrenzen. Haben alle übrigen Kategorien ihr Ziel erreicht, gleicht die Verteilung ihre Übergewichtungen in Prozentpunkten möglichst weit an. Erhält eine Kategorie mehr Budget, berechnet die App ihre Käufe unter Beachtung der dort geltenden Grenzen neu.
- **Kauf überspringen** verteilt den frei werdenden Betrag innerhalb derselben Kategorie. Fehlt ein zulässiger Kauf, bleibt der Betrag unter **Noch zuzuordnen**. **Letztes Überspringen rückgängig machen** stellt die vorherige Aufteilung wieder her. **Kauf bearbeiten** öffnet die Aufteilung mit der gewählten Position an erster Stelle.
- Über **Aufteilung bearbeiten** legen Sie einmalige Beträge oder Grenzen fest. Die App verteilt geänderte Budgets auf die erreichbaren Unterkategorien. Bereits bearbeitete, unabhängige Zweige behalten ihre Aufteilung.

Eine Änderung an Beitrag, Finanzierungsquelle oder zugrunde liegender Bewertung ersetzt den angezeigten Vorschlag einschließlich einmaliger Änderungen. Während Sie die **Handelsregeln** bearbeiten, bleibt der Vorschlag sichtbar. Wenn Sie das Fenster mit geänderten Regeln schließen, wird er neu berechnet. Schließen Sie es mit den ursprünglichen Regeln, behalten Sie Ihre Aufteilung.

## Kaufregeln und Grenzen {#constraints}

In der Planung für das Gesamtportfolio sind anfangs 500 Einheiten der Berichtswährung vorgesehen. Alle Positionen sind für Käufe zugelassen, einzelne dürfen übersprungen werden. Der anfängliche **Mindestkaufbetrag** beträgt 25. Eine Änderung gilt auch in späteren Sitzungen für dieses Portfolio und diese Berichtswährung. Für Kategorie- und Positionsziele beträgt die anfängliche Toleranz jeweils ±0,5 Prozentpunkte.

Unter **Kategoriegrenzen** legen Sie die Höchstzahl der Unterkategorien mit einer Zuweisung und den Mindestbeitrag je berücksichtigter Unterkategorie fest. Individuelle Vorgaben haben Vorrang vor dem gemeinsamen Mindestbeitrag. Bei automatischer Aufteilung reserviert die App je neu berücksichtigter Kategorie genug für mindestens einen Kauf zum Mindestbetrag. Manuell können Sie einen kleineren Betrag zuweisen. Einzelne Käufe müssen den Mindestkaufbetrag erreichen. Sind bei einer erst teilweise verteilten Kategorie Käufe unterhalb des Mindestbetrags ausgewiesen, sind sie vorläufig.

Ein Budget kann reserviert bleiben, obwohl es keinen zulässigen Kauf gibt. Bei einer gemeinsamen Transaktionsgrenze kann die stufenweise Verteilung weniger Geld investieren als ein vollständiger Plan für denselben Bereich. Eine Kategorieobergrenze bezieht sich auf das tatsächliche Kapital nach Käufen und Umbuchungen. Unter **Handelsregeln → Vollständige Pläne vergleichen** sehen Sie einen über alle Ebenen berechneten Plan und können die Zahl der Transaktionen vergleichen.

## Bankkonto und separat verwaltete Futures {#results}

Eine Einzahlung von außen erhöht das Kapital um den gesamten Beitrag. Wählen Sie unter **Finanzierungsquelle** ein erfasstes Bankkonto, vermindern nur die vorgeschlagenen Käufe dessen simulierten gebuchten Saldo. Der Rest bleibt auf dem Konto. Liegt das Konto in der gewählten Kategorie, fließt auch die Abbuchung in deren geplante Gewichtung ein. Unter **Auswirkungen ansehen** können Sie dies vor einer Transaktion prüfen.

Ein separat verwalteter Future ohne eigenes Positionsziel behält seinen finanzierten Kapitalwert. Die Positionsziele gelten für die Anlagen, die zur Aufteilung gehören. Beispiel: Zwei Fonds mit Werten von 500 € und 300 € und Zielen von 60 % und 40 % erhalten von einem Beitrag von 100 € jeweils 40 € und 60 €. Das gilt auch, wenn in derselben Kategorie weitere 200 € in einem separat verwalteten Future gebunden sind. Beim Vergleich von Unterkategorien zählt dagegen das gesamte finanzierte Kapital jeder Unterkategorie.

## Bestände umschichten {#modes}

Wählen Sie unter **Investieren in** eine Kategorie und anschließend **Bestände umschichten**. Sie können Käufe und Verkäufe mit möglichst wenigen Transaktionen planen oder die geringste zusätzliche Einzahlung ermitteln, mit der sich die Zielbereiche ohne Verkäufe erreichen lassen. Ältere Portfolios ohne Kategorien bieten diese beiden Verfahren direkt für das gesamte Portfolio und zusätzlich den Modus **Einzahlung verteilen**.

Bei Positionszielen müssen die teilnehmenden Unterkategorien und direkt zugeordneten Anlagen auf jeder benötigten Ebene zusammen 100 % ergeben. Eine Position mit Nullbestand und leerem Ziel bleibt außen vor. Mit einem positiven Ziel kann sie für einen Kauf berücksichtigt werden. In einer flexiblen Kategorie gilt das Ziel für die gesamte Kategorie. Die Verteilung auf einzelne Anlagen folgt den gespeicherten Kaufprioritäten.

In einem vollständigen Plan finden Sie Käufe und Verkäufe unter **Vorgeschlagene Transaktionen**, die Gewichte unter **Auswirkungen auf das Portfolio** und weitere Angaben, etwa unveränderte Positionen und Transaktionszahlen, unter **Einzelheiten des Plans**. Die Planung löst keine Order oder Buchung aus.


## Kategorieziel nach Abzug der Sicherheiten

Der kombinierte Plan berücksichtigt zuerst die Sicherheiten im Gesamtportfolio.
Die Kategoriegewichte gelten für das verbleibende Kapital. Hat eine Kategorie
nur eine Unterkategorie und keine direkten Anlagen oder festen Guthaben, setzt
die Planung bei einem leeren Ziel für diese Unterkategorie 100 % an. Das
gespeicherte Ziel bleibt leer. Eine ausdrücklich eingetragene Null bleibt
erhalten. Bei mehreren möglichen Zielen öffnet die Schaltfläche neben dem
Hinweis die passende übergeordnete Kategorie.
