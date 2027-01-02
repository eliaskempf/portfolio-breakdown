# Überwachung und Hinweise {#monitoring}

## Gleitende Durchschnitte {#moving-averages}

Wählen Sie ein Instrument, den Vergleich und den Schwellenwert. Ein Durchschnitt über 200 Handelstage benötigt 200 abgeschlossene Kursbeobachtungen. Ein Zehnmonatsdurchschnitt verwendet zehn aufeinanderfolgende abgeschlossene Monatsendkurse. Fehlende Monate bleiben offen.

Vergleichen Sie den Kurs mit seinem gleitenden Durchschnitt oder zwei Durchschnitte miteinander. Bei einer unteren Schwelle von −2 % wird eine Kursregel ausgelöst, wenn der Kurs höchstens 98 % des Durchschnitts beträgt. In den Regeldetails sehen Sie, welche Beobachtung und welche Kursreihe zugrunde liegen.

Neue Regeln und automatische Prüfungen der Sicherheiten nutzen die für
den gewählten Börsenplatz freigegebenen Quellen. Beim Bearbeiten einer
bestehenden Regel bleibt der gespeicherte Anbieter erhalten. Ein Wechsel
des Anbieters ändert weder den ETF noch die Kursbasis. Die erste
Beobachtung aus einer anderen Quelle muss aktueller sein. Frühere Lücken
bleiben beim Wechsel offen.

Fehlt der letzte Schlusskurs, bleibt der bisherige Verlauf sichtbar und
Warnungen pausieren. Bei eindeutig zugeordnetem Handelskalender erkennt
die App auch einen vollständig fehlenden Handelstag ab 15 Minuten nach
dem vorgesehenen Börsenschluss. Ein neuer Intraday-Kurs ersetzt diesen
Schlusskurs nicht. Monatliche Regeln verwenden den letzten abgeschlossenen
Monat für die Entscheidung. Für die Aktualität zählt der jüngste abgeschlossene
Handelstag mit Kurs, auch bei Durchschnitten über Handelstage.

## Kontoregeln {#account-alerts}

Kontobezogene Regeln verwenden die Daten des ausgewählten Kontos. Prüfen Sie Konto, Währung und verfügbare Beobachtungen, bevor Sie einen Hinweis als Aussage über das ganze Portfolio lesen.

## Benachrichtigungen {#notifications}

Öffnen Sie die Benachrichtigungen in der Kopfzeile, um einen Hinweis und seine auslösende Regel zu prüfen. Der Zeitstempel der Prüfung und der Stand der zugrunde liegenden Daten können voneinander abweichen.

## Einen früheren Stand betrachten {#historical-browsing}

Wählen Sie für die historische Ansicht den gewünschten Zeitraum. Der verwendete Vergleichswert gehört zum damals verfügbaren Datenstand. Ein gleitender Durchschnitt kann Kursdaten vor dem dargestellten Beginn benötigen, um am ersten sichtbaren Tag aussagekräftig zu sein. Fehlende Beobachtungen können einzelne Werte offenlassen. Beim Zurückkehren zur aktuellen Ansicht verwendet eine gespeicherte Regel wieder die jüngste geeignete Beobachtung. Das Betrachten eines früheren Datums löst keine nachträgliche Benachrichtigung aus.
