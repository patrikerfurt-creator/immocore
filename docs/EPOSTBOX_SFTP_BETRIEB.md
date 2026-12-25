# epostbox – automatischer Postversand per SFTP (Betrieb)

Stand: 21.12.2026 · Code: `backend/apps/epostbox/` · eingeführt mit PR 40

Briefe, die immocore über den Kanal **E-Post** verschickt (EV-Einladungen,
Einzelschreiben, Serienbriefe), werden automatisch per SFTP zur epostbox
hochgeladen. Die epostbox druckt, kuvertiert, frankiert und übergibt sie an die
Deutsche Post.

> **Achtung:** Jeder Upload ist ein **echter, kostenpflichtiger Brief**. Die
> epostbox druckt ohne Freigabeschritt. Ein Brief, der einmal hochgeladen ist,
> lässt sich nur im epostbox-Portal stornieren, und nur solange er noch nicht in
> Produktion ist. Was bis 15 Uhr ankommt, geht noch am selben Tag in Produktion.

---

## 1. SFTP-Adresse – wo sie steht und wie man sie ändert

**Die SFTP-Adresse ist als Voreinstellung im Code hinterlegt und lässt sich über
die `.env` überschreiben.** Quelle: `backend/config/settings.py`, Zeilen 288–294:

```python
EPOSTBOX_SFTP_HOST = os.environ.get('EPOSTBOX_SFTP_HOST', 'printing.epostbox.de')
EPOSTBOX_SFTP_PORT = int(os.environ.get('EPOSTBOX_SFTP_PORT', '2222'))
EPOSTBOX_SFTP_VERZEICHNIS = os.environ.get('EPOSTBOX_SFTP_VERZEICHNIS', '/')
```

| Einstellung | Voreinstellung im Code | Bedeutung |
|---|---|---|
| `EPOSTBOX_SFTP_HOST` | `printing.epostbox.de` | SFTP-Server der epostbox |
| `EPOSTBOX_SFTP_PORT` | `2222` | SFTP-Port, **nicht** der Standardport 22 |
| `EPOSTBOX_SFTP_VERZEICHNIS` | `/` | Zielordner für den Upload |

- **Fehlt die Zeile in der `.env`**, gilt die Voreinstellung aus dem Code. Die
  Adresse lautet dann `sftp://printing.epostbox.de:2222/`. In `.env.prod` stehen
  Host und Port derzeit **nicht**, Prod nutzt also die Voreinstellung.
- **Ändert die epostbox Adresse oder Port**, trägt man den neuen Wert in
  `.env.prod` ein und lädt die Container neu (Abschnitt 4). Dafür sind keine
  Code-Änderung und kein Deploy nötig:

  ```
  EPOSTBOX_SFTP_HOST=neuer-host.epostbox.de
  EPOSTBOX_SFTP_PORT=22
  ```
- **Bei einem neuen Host auch `EPOSTBOX_SFTP_HOSTKEY` anpassen.** immocore prüft
  den Hostschlüssel und verweigert sonst die Verbindung. Den aktuellen Schlüssel
  liefert dieser Befehl:

  ```bash
  ssh-keyscan -p 2222 printing.epostbox.de 2>/dev/null | grep ssh-rsa
  ```

  In die `.env` gehören die beiden letzten Felder, also `ssh-rsa AAAA…`.
  Ein falscher oder veralteter Schlüssel fällt sofort auf: Nach 5 gescheiterten
  Verbindungen entsteht eine Frontoffice-Aufgabe „epostbox-Postversand: Problem“.
- **`EPOSTBOX_UPLOAD_AB` ist ein Zeitpunkt, keine Adresse.** Wer hier die
  SFTP-Adresse einträgt, macht die Einstellung ungültig. Der Job lädt dann nichts
  hoch und meldet „EPOSTBOX_UPLOAD_AB fehlt oder ist ungültig“. Das ist am
  21.12.2026 auf Prod passiert.

---

## 2. Alle Einstellungen (`.env` / `.env.prod`)

| Variable | Pflicht | Voreinstellung | Bedeutung |
|---|---|---|---|
| `EPOSTBOX_AKTIV` | ja | `False` | Hauptschalter. Nur bei `True` wird hochgeladen |
| `EPOSTBOX_UPLOAD_AB` | ja | leer | **Zeitpunkt** (z. B. `2026-12-21T17:30`). Nur Versandprotokolle ab diesem Zeitpunkt werden übertragen, ältere nie. Fehlt der Wert oder ist er ungültig, lädt der Job nichts hoch |
| `EPOSTBOX_SFTP_USER` | ja | leer | Benutzername der epostbox |
| `EPOSTBOX_SFTP_PASSWORD` | ja* | leer | Passwort (*oder `EPOSTBOX_SFTP_KEY_FILE`) |
| `EPOSTBOX_SFTP_KEY_FILE` | ja* | leer | Pfad zu einem privaten SSH-Schlüssel im Container (statt Passwort) |
| `EPOSTBOX_SFTP_HOSTKEY` | empfohlen | leer | Hostschlüssel `ssh-rsa AAAA…`. Fehlt er, wird jeder Schlüssel akzeptiert und eine Warnung ins Log geschrieben |
| `EPOSTBOX_SFTP_HOST` | nein | `printing.epostbox.de` | siehe Abschnitt 1 |
| `EPOSTBOX_SFTP_PORT` | nein | `2222` | siehe Abschnitt 1 |
| `EPOSTBOX_SFTP_VERZEICHNIS` | nein | `/` | siehe Abschnitt 1 |
| `EPOSTBOX_RUECKLAUF_DATEI` | nein | `import.csv` | Rückmeldedatei der epostbox |
| `EPOSTBOX_PROBLEM_ORDNER` | nein | `problems` | Ordner, in den die epostbox abgelehnte Dateien legt |
| `EPOSTBOX_RUECKMELDUNG_MINUTEN` | nein | `30` | Frist für die Rückmeldung, danach Status „Keine Rückmeldung“ |
| `EPOSTBOX_INTERVALL_SEC` | nein | `120` | Intervall des Celery-Jobs `epostbox.abgleich` |

**Dev (:3001) und Test (:3000) nie scharf schalten.** Dort liegen Kopien echter
Eigentümerdaten. Jeder Test-Serienbrief wäre ein echter Brief an echte Personen.

---

## 3. Ablauf

Der Celery-Job `epostbox.abgleich` (`backend/apps/epostbox/tasks.py`) läuft
standardmäßig alle 120 s:

1. **Erfassen:** Jede neue Versandprotokollzeile mit Kanal `epost` ab
   `EPOSTBOX_UPLOAD_AB` bekommt eine `EpostboxUebertragung`. Erfasst werden
   `EVVersandprotokoll` und `SchreibenVersandprotokoll`.
2. **Hochladen:** Die PDF aus `MEDIA_ROOT/epost/…` geht unter einem eindeutigen
   Namen `IC-<8 Zeichen>_<dateiname>.pdf` hoch. Die `versand.csv` wird nicht
   hochgeladen.
3. **Rückmeldung:** Die epostbox holt die Datei innerhalb von Sekunden ab und
   schreibt eine Zeile in `import.csv`:
   `zeit|datei|auftragsnr|simplex|color|versandart|kuvert|seiten|status`.
   Steht dort `successfully imported`, gilt der Brief als **bestätigt**, und
   Auftragsnummer und Seitenzahl werden gespeichert. Landet die Datei in
   `problems/`, ist sie **abgelehnt**.
4. **Überwachung:** Kommt innerhalb der Frist keine Rückmeldung, ist der Status
   **keine Rückmeldung**.

**Schutz vor Doppelbriefen:** Nur nach einem Verbindungsfehler *vor* dem
Schreiben wird erneut versucht. Bei einem abgebrochenen Upload, einer Ablehnung
oder fehlender Rückmeldung wird **nicht** wiederholt. Stattdessen entsteht eine
Frontoffice-Aufgabe vom Typ `epostbox_problem`. Inhaltsgleiche Dateien werden nur
einmal hochgeladen. Eine Redis-Sperre verhindert parallele Läufe.

**Wo man den Stand sieht:**
- EV-Detail → Versandprotokoll, Zeile „epostbox: …“ mit Auftragsnummer
- Django-Admin → „epostbox-Übertragungen“, für alle Briefe
- Aufgabenliste: Typ „epostbox-Postversand: Problem“

---

## 4. Einstellungen ändern (Prod)

```bash
ssh pmaurer@192.168.161.50 -t nano /home/pmaurer/immocore/.env.prod
```

In nano: `Strg+O` und `Enter` speichern, `Strg+X` beendet. Danach die Container
neu laden und das Frontend neu starten, sonst gibt es beim Login einen 502:

```bash
ssh pmaurer@192.168.161.50 "cd ~/immocore && docker compose -f docker-compose.prod.yml up -d backend celery-worker celery-beat && docker restart immocore_frontend"
```

Ob der Job läuft, zeigt das Worker-Log:

```bash
ssh pmaurer@192.168.161.50 "docker logs immocore_celery_worker 2>&1 | grep 'epostbox.abgleich' | tail -3"
```

Mögliche Ergebnisse:
- `'uebersprungen': 'EPOSTBOX_AKTIV ist nicht gesetzt.'` heißt: ausgeschaltet.
- `'uebersprungen': 'EPOSTBOX_UPLOAD_AB fehlt oder ist ungültig …'` heißt: Der
  Stichtag fehlt oder ist falsch (siehe Abschnitt 1).
- `{'ok': True, 'hochgeladen': 1, …}` heißt: Der Job läuft und hat hochgeladen.

---

## 5. Erster Produktivtest

Am 21.12.2026 um 17:31 ging ein Testbrief an die eigene Anschrift
(Coventrystraße 32, 65934 Frankfurt) von Prod aus hoch. Die epostbox hat ihn um
17:33 als **Auftrag 13971** bestätigt (`simplex|color|Sbf|DL|1`). Die epostbox
druckt laut Voreinstellung **farbig**. Wenn Schwarz-Weiß reicht, sollte das im
epostbox-Portal unter den Versandeinstellungen umgestellt werden.
