# Architektur

## Überblick

```
 Eingabe (Weboberfläche / CLI)
          |
       [ Brain ]  wählt Strategien nach gemessener Trefferquote, Checkpoint/Fortsetzen
          |
  [ Generatoren ] + [ Lexikon ] -> Kandidaten
          |
       [ Judge ]  Bewertung, harte Ausschlüsse, Markenrisiko-Hinweise
          |
   Prüfkette Verfügbarkeit
   Cache (SQLite) -> DNS-Vorfilter -> RDAP beim Registry-Server
          |
   SQLite (nur belegte Ergebnisse, nie doppelt)  ->  Anzeige / CSV-Export
```

Die Teilsysteme kennen sich nicht gegenseitig, sie hängen nur an den Schnittstellen in `englishdomain/contracts.py`
(Dataclasses und Protocols). Das macht sie einzeln testbar: Die Tests ersetzen Nachbarn durch kleine Fakes
(`tests/fakes_*.py`).

## Teilsysteme

| Paket | Aufgabe |
|---|---|
| `http.py` | HTTP-Client nur mit der Standardbibliothek: Abstand pro Host, Wiederholungen mit Backoff und Jitter, `Retry-After`, Anfragebudget, Cache |
| `rdap.py` | RDAP-Abfragen. Der Dienst für eine Endung kommt aus der IANA-Bootstrap-Datei und wird erst nach einem Selbsttest benutzt |
| `avail/` | Prüfkette Cache -> DNS -> RDAP, begrenzte Parallelität, adaptive Rate (AIMD), Schutzschalter, Speicher aller je gesehenen Namen |
| `db.py` | SQLite-Schema, Trigger, additive Migrationen mit Backup |
| `wiktionary.py` | Wörter und Bedeutungen aus der Wiktionary-API, Umgang mit HTTP 429 |
| `lex/`, `gen/` | Wortbausteine und Generatoren für Namen (Kombinationen, Kürzungen, erfundene Namen) |
| `judge/` | Bewertung und Erklärung jedes Ergebnisses, Ausschlusslisten |
| `brain/` | Steuerung: Multi-Armed-Bandit (Thompson Sampling) wählt, welcher Generator als Nächstes dran ist, Eskalationsstufen statt Absenken der Qualitätsgrenze, Checkpoints |
| `ui/` | Teile der Streamlit-Oberfläche, Hintergrund-Thread für laufende Suchen (Stop-Knopf funktioniert jederzeit), optionale KI-Anbindung |

## Entscheidungen und Begründung

**Konservative Aussagen.** Aus HTTP 404 beim RDAP folgt nur „anscheinend nicht registriert“. Alles andere
(Timeout, 429, 5xx, 404 mit unerwartetem Fehlercode, Endung ohne geprüften Dienst) bleibt *nicht verifiziert* und wird
nie angezeigt. Ein falsches „frei“ ist schlimmer als ein fehlendes.

**DNS nur als Vorfilter.** Eine positive NS-Antwort beweist, dass eine Domain vergeben ist, spart also die teure
RDAP-Abfrage. NXDOMAIN beweist dagegen nichts (Sperren, Resolver-Eigenheiten, umgeleitete Antworten). Solche Namen werden
nur zuerst an RDAP gegeben. Ein Selbsttest pro Endung schaltet die DNS-Stufe ab, wenn der Resolver unzuverlässig ist.

**Rate-Steuerung pro Server.** Nach einer Serie sauberer Antworten wird die Rate langsam erhöht, bei 429 oder Timeouts
halbiert (additive increase, multiplicative decrease). So passt sich das Programm an Server und Netz an, ohne feste
Zahlen. Nach 30 Fehlern in Folge stoppt die Prüfung, der Rest bleibt unverifiziert.

**Datenbank.** Dass ein Name nie zweimal angezeigt wird, garantiert die Datenbank selbst (Eindeutigkeit und Trigger),
nicht eine Liste im Speicher. Schema-Änderungen sind nur additiv. Vor einer Migration entsteht ein Backup, dessen
Zeilenzahlen mit dem Original verglichen werden. Weichen sie ab, wird nichts verändert.

**Fortsetzen nach Abbruch.** Zustand und Strategie-Statistik werden als Checkpoint gespeichert. Ein Abbruch mit Strg+C
oder ein Absturz kostet nur die letzte Runde, die nächste Suche macht an derselben Stelle weiter.

**Optionale KI.** Ein KI-Helfer (lokal über Ollama oder per API) darf Vorschläge machen. Er entscheidet nie über
Verfügbarkeit, und seine Ausgabe wird wie jeder andere Kandidat geprüft. Ohne KI funktioniert alles. Schlüssel werden
nicht gespeichert und aus Meldungen entfernt.

## Tests

`python -m unittest discover -s tests` führt 276 Tests offline aus. Ein eigener HTTP-Mock-Server
(`tests/mockserver.py`) und ein DNS-Mock (`tests/mock_dns.py`) simulieren Wiktionary, RDAP und DNS, auch Fehlerfälle
wie 429, Timeouts und abweichende Antworten. Zusätzlich gibt es `scripts/bench.py`, einen Lauf über mehrere Sitzungen
mit Abbruch und Fortsetzen (ca. 15 Minuten, gegen eine simulierte Welt).

## Bekannte Schwächen

- Tests und Benchmark verwenden simulierte Server. Latenz und Rate-Limits der echten Dienste sind nicht nachgebildet.
- Am Ende der Ergebnisliste kommen teils zu viele ähnliche Vorsilben vor. Geplant: Wiederholungsstrafe über alle
  gezeigten Namen.
- Echte Wörterbuchwörter bekommen hohe Bewertungen, sind aber in der Praxis fast immer schon vergeben.
