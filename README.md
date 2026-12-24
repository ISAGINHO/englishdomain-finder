# EnglishDomain Finder

EnglishDomain Finder is a local Python application for researching English domain name ideas. It offers a Streamlit interface and a command-line interface, checks candidates with DNS and RDAP, and stores results in SQLite.

## German summary

EnglishDomain Finder recherchiert englische Domainideen, prüft DNS und RDAP und speichert Ergebnisse lokal in SQLite. Die Anwendung bietet eine Streamlit-Oberfläche und eine Kommandozeile.

## Features

- Research English words and generated name ideas.
- Check domain candidates using DNS pre-checks and RDAP lookups.
- Store results and search history in a local SQLite database.
- Use the Streamlit interface or the command-line interface.
- Export saved results as CSV.

## Technologies

Python, Streamlit, SQLite, HTTP/JSON, DNS, and RDAP.

## Installation

Requires Python 3.10 or newer. Some lookups use public network services and need an internet connection.

```bash
python -m venv .venv
```

Activate the environment, then install the dependencies:

```bash
python -m pip install -r requirements.txt
```

On Windows PowerShell, activate it with:

```powershell
.venv\Scripts\Activate.ps1
```

On Linux or macOS, activate it with:

```bash
source .venv/bin/activate
```

## Run

Start the Streamlit interface:

```bash
streamlit run app.py
```

The command-line interface is available with:

```bash
python -m englishdomain.cli --help
```

On Windows, `Start-EnglishDomain.cmd` starts the application after the virtual environment has been set up.

## Screenshot

<!-- Add a screenshot supplied by the project owner here. -->

## Project structure

- `app.py` — Streamlit entry point.
- `englishdomain/` — application modules for lookup, generation, scoring, and storage.
- `tests/` — automated tests and local fixtures.
- `scripts/` — helper scripts.
- `docs/` — project reference and architecture notes.
- `Projektuebersicht.pdf` — one-page project overview.

## Availability note

A result that says a domain appears available is only an indication based on DNS and RDAP responses. It is not a guarantee that the domain can be registered, purchased, or used as a trademark.
