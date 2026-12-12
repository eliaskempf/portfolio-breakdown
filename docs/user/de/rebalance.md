# Rebalancing {#planning}

Unter **Rebalancing → Ziele** sehen Sie, welche Zielgewichtungen für die Planung gelten. Kategorieziele verteilen das Kapital innerhalb der gewählten Hierarchie. Exposure-Ziele beziehen sich auf das konfigurierte Anlageuniversum. Über **Planungsregel ändern** wählen Sie die Grundlage für den Plan. Die Zieltabelle zeigt die höchsten Gewichte zuerst. Leere Ziele stehen unter ausdrücklich erfassten Nullwerten. Bei gleichem Gewicht bleibt die ursprüngliche Reihenfolge erhalten.

## Einen Beitrag auf Kategorien und Positionen verteilen {#plan-a-contribution-by-level}

1. Öffnen Sie **Rebalancing → Planung**. Wählen Sie unter **Investieren in** **Gesamtes Portfolio** oder eine gespeicherte Kategorie. Aus der **Übersicht → Kapitalaufteilung** gelangen Sie über **In diese Kategorie investieren** mit vorausgewählter Kategorie zur selben Planung.
2. Geben Sie unter **Beitrag** den Betrag in der Berichtswährung ein und wählen Sie **Plan berechnen**. Bei aktiven Kategoriezielen verteilt die App das Geld von Ebene zu Ebene anhand der gespeicherten Ziele oder Kaufprioritäten.
3. Öffnen Sie in der **Aufschlüsselung des Beitrags** die gewünschte Kategorie. Übergeordnete Zeilen zeigen Zwischensummen. Darunter sehen Sie vorgeschlagene Käufe und unter **Noch zuzuordnen** den offenen Betrag. Bei einer unvollständigen Aufteilung bleibt das Geld in der betreffenden Kategorie. **Ohne Zuweisung anzeigen** blendet auch Kategorien ein, die kein Geld erhalten.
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
