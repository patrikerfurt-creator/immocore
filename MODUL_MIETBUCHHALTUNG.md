# Modul Mietbuchhaltung (Mietverwaltung) — Spezifikationsentwurf

**Projekt:** IMMOCORE
**Stand:** 2026-12-06
**Status:** Spezifikationsentwurf v0.1
**Geltungsbereich:** Mietverwaltung (Objekttyp `ZH` / `SEV`), ergänzend zur WEG-Buchhaltung
**Verweis:** baut auf `MODUL_BUCHHALTUNG.md` (WEG) auf; nutzt dieselbe Buchungs-Engine.

---

## 1. Zielsetzung & Abgrenzung

Die bestehende Buchhaltung ist vollständig **WEG-/Eigentümer-gebunden**. Dieses Modul
ergänzt den **zweiten Debitorenstrang: Mieter**, mit eigener Soll-/OP-Verwaltung,
Umsatzsteuer-Behandlung und (nachgelagert) Betriebskostenabrechnung.

**Kernunterschied zur WEG-Buchhaltung:**

| | WEG | Mietverwaltung |
|---|---|---|
| Debitor | Eigentümer | Mieter |
| Vertragsanker | `EigentumsVerhaeltnis` | `Mietvertrag` |
| periodisches Soll | Hausgeld / Rücklage (BA 010/011) | Miete / NK-Vorauszahlung (BA 015/016) |
| Umsatzsteuer | i. d. R. nein | **steuerfrei ODER steuerpflichtig (§ 9 UStG)** |
| Jahresabrechnung | WEG-Jahresabrechnung | Betriebskostenabrechnung (Mieter) |

---

## 2. Getroffene Entscheidungen (Session 2026-12-06)

1. **Steuer-Merkmal sitzt am `Mietvertrag`**, nicht an der Person.
   Begründung: Die Option zur Umsatzsteuer nach § 9 UStG wird je Mietverhältnis/
   Fläche ausgeübt; derselbe Mieter kann eine Wohnung (steuerfrei) und eine
   Gewerbeeinheit (steuerpflichtig) gleichzeitig mieten.
2. **Person bleibt `person_typ = 200 Mieter`** — keine neuen Personentypen.
   Die Kategorien „Mieter steuerfrei" / „Mieter steuerpflichtig" entstehen als
   **abgeleitete Debitoren-Sicht/Filter** aus den aktiven Verträgen.
3. **USt-Satz ist je Vertrag konfigurierbar**, Vorbelegung 19,00 %.
4. **Voller USt-Kreislauf** wird gebaut: Ausgangs-USt auf Miete/NK, Vorsteuer auf
   Kostenrechnungen, USt-Voranmeldung als Auswertung.
5. **Die USt-Grundentscheidung fällt bereits bei der Objektanlage** (Pflichtfeld
   „mit Steuer / ohne Steuer"), **nur für Mietobjekte (ZH/SEV)** — bei WEG entfällt
   sie. Dieses Objekt-Flag ist der **Rahmen**: Nur in einem Objekt „mit Steuer"
   dürfen einzelne Verträge steuerpflichtig sein. **Gemischte Objekte sind erlaubt**
   (z. B. eine steuerfreie Wohnung im steuerpflichtigen Gewerbehaus) → die
   Vertrags-Ebene und die Vorsteuer-Aufteilung (§ 8) bleiben erforderlich.

---

## 3. Ist-Zustand im Code (Stand 2026-12-06)

| Baustein | Fundstelle | Status |
|---|---|---|
| `Mietvertrag` | `apps/personen/models.py:514` | existiert, **isoliert** (nur Read-only-Liste), nicht mit Konten/Buchhaltung verbunden |
| `Personenkonto` | `apps/konten/models.py:83` | `OneToOne` nur auf `EigentumsVerhaeltnis` + FK `eigentuemer` |
| `HausgeldSollstellung` | `apps/buchhaltung/models.py:1538` | FK nur auf `EigentumsVerhaeltnis` |
| BA `015 MIETE`, `016 NKVZ` | `seed_buchungsarten.py:20` | angelegt „(ZH/SEV)", **ohne** Sollstellungs-/Buchungslogik |
| `Objekt.umsatzsteuer_pflichtig` | `apps/objekte/models.py:31` | nur Admin-Filter, **nicht verbucht** |
| `Einheit.umsatzsteuer_abrechnungsart` (brutto/netto) | `apps/objekte/models.py:157` | nur bei Objektanlage gesetzt, **nicht verbucht** |
| `Rechnung.betrag_netto/betrag_brutto/mwst_satz` | `apps/rechnungen/models.py:289` | Daten vorhanden, Vorsteuer **nicht gebucht** |
| Musterkontenrahmen WEG | `fixtures/musterkontenrahmen_weg.csv` | **keine** Miet-Erlös-, USt- oder Vorsteuerkonten |

**Fazit:** Datenmodell, Soll-Engine, Kontenrahmen und USt-Verbuchung für Mieter
sind Greenfield. Vorhanden sind nur Platzhalter (Mietvertrag, BA 015/016, USt-Felder).

---

## 4. Datenmodell

### 4.0 Objekt-Ebene — Entscheidung bei der Objektanlage (`apps/objekte`)

Die USt-Grundentscheidung ist **Rahmen und Pflichteingabe bei der Objektanlage**,
**ausschließlich für Mietobjekte** (`objekt_typ in ('ZH', 'SEV')`).

| Feld | Verwendung |
|---|---|
| `Objekt.umsatzsteuer_pflichtig` (bestehend) | `True` = Objekt „mit Steuer", `False` = „ohne Steuer". Heute nur Admin-Filter → jetzt **führendes Steuer-Flag**. |

Regeln:

- **ZH/SEV:** Pflichtfeld im Objektanlage-Dialog (mit Steuer / ohne Steuer).
- **WEG:** Feld entfällt / bleibt `False` — keine Mieter-USt im WEG-Modul.
- **Gate:** Ein Mietvertrag darf nur dann `umsatzsteuer_option=True` haben, wenn das
  Objekt `umsatzsteuer_pflichtig=True` ist (Validierung in `Mietvertrag.clean()`).
- Objekt „ohne Steuer" → **alle** Verträge zwingend steuerfrei, komplette
  USt-/Vorsteuer-Mechanik entfällt für dieses Objekt.
- Objekt „mit Steuer" → Verträge **gemischt** möglich (steuerfrei/steuerpflichtig),
  Vorsteuer-Aufteilung § 15(4) relevant (§ 8).

### 4.1 `Mietvertrag` zum Vollbürger ausbauen (`apps/personen/models.py`)

Neue/erweiterte Felder:

| Feld | Typ | Zweck |
|---|---|---|
| `umsatzsteuer_option` | `BooleanField(default=False)` | `False` = steuerfrei (§ 4 Nr. 12 UStG), `True` = steuerpflichtig (§ 9) |
| `ust_satz` | `DecimalField(max_digits=5, decimal_places=2, default=19.00)` | greift nur bei `option=True` |
| `vertragsnummer` | `CharField` | Mieter-Vertragsnummer (Belegtext, OPOS) |
| `kaution` | `DecimalField` | Kautionsbetrag (eigener Durchlauf-/Treuhandposten, s. 5) |
| `status` | choices (aktiv/beendet/gekündigt) | analog `EigentumsVerhaeltnis.ende` |

Bestehende Felder: `einheit`, `mieter` (FK Person), `beginn`, `ende`, `kaltmiete`,
`nebenkosten_vorauszahlung`.

> **Objekt-Gate:** `umsatzsteuer_option=True` ist nur zulässig, wenn das Objekt
> `umsatzsteuer_pflichtig=True` ist (§ 4.0). `clean()` lehnt einen steuerpflichtigen
> Vertrag in einem Objekt „ohne Steuer" ab.
>
> **Konsistenz zur Einheit:** `Einheit.umsatzsteuer_abrechnungsart` (brutto/netto)
> und `umsatzsteuer_option` am Vertrag dürfen sich nicht widersprechen. Empfehlung:
> `clean()` warnt, wenn `option=True` auf einer als „brutto"/Wohnung geführten
> Einheit gesetzt wird. Führend bleibt der Vertrag.

### 4.2 `Personenkonto` für Mieter öffnen (`apps/konten/models.py`)

Heute: `vertrag = OneToOneField(EigentumsVerhaeltnis)`, `eigentuemer = FK(Person)`.

**Empfohlene Variante — ein Personenkonto-Modell für beide Debitorenarten:**

| Änderung | Beschreibung |
|---|---|
| `vertrag` → `null=True` | EV-Bindung optional |
| `mietvertrag` (neu) | `OneToOneField(Mietvertrag, null=True)` |
| `kontoinhaber` | fachlich neutraler Name für `eigentuemer` (FK Person) — Feld bleibt, Verwendung generalisiert |
| CheckConstraint | genau **eines** von (`vertrag`, `mietvertrag`) gesetzt |
| `kontoart`/`debitor_typ` (neu) | `eigentuemer` \| `mieter` (für Debitoren-Sicht/Filter) |

Damit erben Mieterkonten automatisch Mahnwesen, Forderungsfall, E-Banking-Zuordnung,
Kontoauszug und OP-Liste, die alle am `Personenkonto` hängen.

*Alternative (verworfen): separates `Mieterkonto`-Modell — würde die komplette
OP-/Mahn-/Bank-Logik duplizieren. Nicht empfohlen.*

### 4.3 Debitoren-Sicht „zwei Mieter"

Keine eigene Tabelle. In Debitoren-/Personenliste wird nach `debitor_typ='mieter'`
gefiltert und zusätzlich nach `mietvertrag.umsatzsteuer_option` gruppiert:

- **Mieter steuerfrei** → `umsatzsteuer_option = False`
- **Mieter steuerpflichtig** → `umsatzsteuer_option = True`

---

## 5. Kontenrahmen-Erweiterung

Der Musterkontenrahmen für ZH/SEV braucht **eigene Konten** (im WEG-Rahmen nicht
vorhanden). Nummern **Vorschlag** — final gegen den Kontenrahmen abstimmen:

| Konto (Vorschlag) | Name | Zweck |
|---|---|---|
| `41500` | Erlöse Miete | Netto-Mieterlös (Kaltmiete) |
| `41600` | Erlöse NK-Vorauszahlung | Netto-NK-Vorauszahlung |
| `1776` *(o. Rahmen-Äquiv.)* | Umsatzsteuer 19 % (Verbindlichkeit) | Ausgangs-USt auf steuerpfl. Miete/NK |
| `1576` *(o. Rahmen-Äquiv.)* | Abziehbare Vorsteuer 19 % | Vorsteuer aus Kostenrechnungen |
| `1780` | USt-Zahllast / -Vorauszahlung | Verrechnungskonto Voranmeldung |
| `16xx` | Mietkautionen (Treuhand) | Durchlaufposten, **nicht** erfolgswirksam |

> Steuerfreie Miete bucht **ohne** USt-Konto (Brutto = Netto).
> Erlös-/USt-Konten werden über `Buchungsart.erloeskonto_default_nr` bzw. den
> Sollstellungs-Split aufgelöst (vgl. WEG, `apps/buchhaltung/models.py:57`).

---

## 6. Buchungsarten

BA **015 MIETE** und **016 NKVZ** existieren bereits (`seed_buchungsarten.py:20`),
sind aber reine Platzhalter. Zu ergänzen:

- `erloeskonto_default_nr` setzen (41500 bzw. 41600).
- Sollstellungs-/Split-Logik implementieren (Netto/USt-Aufteilung bei `option=True`).
- Zahlungs-BA: Eingang Personenkonto **020 EING-P** wird wiederverwendet (debitor-
  neutral), ebenso Mahnung (023), Verzugszinsen (024), Umbuchung (022).

Prüfen, ob eine eigene BA für **Kaution** (Durchlauf, kein Erlös) nötig ist.

---

## 7. Buchungsflüsse (Beispiele)

Annahme: Gewerbemiete, steuerpflichtig, 19 %, Kaltmiete 1.000 € netto + 200 € NK netto.

### 7.1 Monatliche Miet-Sollstellung — **steuerpflichtig**

Erzeugt OP gegen Mieter über **Brutto** und splittet erfolgswirksam netto + USt:

```
Soll  Personenkonto (Mieter)        1.428,00   (Brutto-OP)
  Haben  41500 Erlöse Miete                1.000,00
  Haben  41600 Erlöse NK-VZ                  200,00
  Haben  1776  Umsatzsteuer 19 %             228,00
```

### 7.2 Monatliche Miet-Sollstellung — **steuerfrei** (Wohnraum)

```
Soll  Personenkonto (Mieter)        1.200,00
  Haben  41500 Erlöse Miete                1.000,00
  Haben  41600 Erlöse NK-VZ                  200,00
```

### 7.3 Zahlungseingang (BA 020 EING-P, § 367 BGB wie WEG)

```
Soll  Bank                          1.428,00
  Haben  Personenkonto (Mieter)            1.428,00   (OP-Ausgleich)
```

### 7.4 Kostenrechnung mit Vorsteuer (Kreditor, steuerpfl. genutzte Fläche)

Rechnung 1.190 € brutto / 1.000 € netto / 190 € USt:

```
Soll  Aufwandskonto                 1.000,00
Soll  1576 Vorsteuer 19 %             190,00
  Haben  Kreditor                          1.190,00
```

### 7.5 USt-Voranmeldung (Zeitraum)

```
Soll  1776 Umsatzsteuer             228,00
  Haben  1576 Vorsteuer                     190,00
  Haben  1780 USt-Zahllast                   38,00   (an Finanzamt)
```

---

## 8. Vorsteuer-Aufteilung (§ 15 Abs. 4 UStG) — der Knackpunkt

Betrifft nur Objekte „mit Steuer" (§ 4.0). Bei **gemischt genutzten Objekten**
(steuerfreie Wohnungen + steuerpflichtige Gewerbeeinheiten) ist die Vorsteuer auf
**gemeinsame Kosten** (Dach, Verwaltung, Allgemeinstrom, Hausreinigung) nur
**anteilig** abziehbar.

- **Direkt zurechenbare Kosten** einer Einheit → 100 % (steuerpfl.) oder 0 % (steuerfrei).
- **Gemeinschaftskosten** → Aufteilung nach **Vorsteuerschlüssel** (i. d. R.
  steuerpflichtige Fläche / Gesamtfläche; andere sachgerechte Schlüssel möglich).

Umsetzungsbedarf:

- Pro Kostenbuchung/Konto Kennzeichen: `vorsteuer_voll` / `vorsteuer_anteilig` /
  `vorsteuer_nicht`.
- Vorsteuerschlüssel je Objekt/WJ (ableitbar aus `Verteilerschluessel` Fläche +
  `umsatzsteuer_option` der Einheiten/Verträge).
- Nicht abziehbarer Vorsteueranteil fließt in den Aufwand (und in die
  Betriebskostenabrechnung).

Dies ist der aufwändigste Teil und sollte als **eigene Ausbaustufe** geplant werden.

---

## 9. Anbindung bestehender Prozesse

| Prozess | Anbindung |
|---|---|
| **SEPA-Lastschrift** | Mietvertrag → SEPA-Mandat (Modell `SEPAMandat` existiert, heute nur EV/Person). Mandats-Bindung auf `Mietvertrag` erweitern. Einzug über Brutto-OP. |
| **Mahnwesen / Forderungsfall** | laufen über `Personenkonto` — automatisch nutzbar, sobald Mieterkonten existieren. |
| **E-Banking / CAMT** | `BankMatchRegel` + Zuordnung auf Mieter-OPs erweitern (Verwendungszweck/IBAN). |
| **Dialogbuchhaltung** | BA-Filter nach `buchungstyp='personenkonto'` greift bereits. |
| **Betriebskostenabrechnung** | nachgelagert; bei steuerpfl. Verträgen netto + USt ausweisen; nicht abziehbare Vorsteuer als Kostenbestandteil. |

---

## 10. Offene Punkte / Entscheidungsbedarf

1. **Konkrete Kontonummern** für Miet-Erlöse, USt, Vorsteuer, Kaution im
   ZH/SEV-Kontenrahmen festlegen (Abschnitt 5).
2. **Kleinunternehmer-/Nullsatz-Fälle** — relevant? (aktuell nicht vorgesehen).
3. **Kaution**: Treuhandkonto-Modellierung + separater Zahlungsverkehr?
4. **Nutzungsänderung** (Wohnung→Gewerbe o. Options-Widerruf) unterjährig: Historie
   des `umsatzsteuer_option` am Vertrag (zeitraumbezogen) nötig?
5. **USt-Voranmeldung**: nur Auswertung/Report oder ELSTER-Export?
6. **Gemischte Objekte**: Vorsteuerschlüssel-Quelle und WJ-Bezug (Abschnitt 8).

---

## 11. Umsetzung in Stufen (Vorschlag)

1. **Stufe 1 — Datenmodell & Stammdaten:** Objektanlage um Pflichtfeld „mit/ohne
   Steuer" für ZH/SEV erweitern (`umsatzsteuer_pflichtig`, § 4.0); `Mietvertrag`
   ausbauen (Steuerfelder inkl. Objekt-Gate, Status); `Personenkonto` für Mieter
   öffnen (Migration + Constraints); Debitoren-Sicht/Filter.
2. **Stufe 2 — Kontenrahmen:** ZH/SEV-Musterkontenrahmen inkl. Miet-Erlös-, USt-,
   Vorsteuer-, Kautionskonten; Seed + Migration für Bestandsobjekte.
3. **Stufe 3 — Miet-Sollstellung:** BA 015/016 aktivieren, Sollstellungslauf mit
   Netto/USt-Split, OP-Erzeugung; Buchungsbeispiele 7.1–7.3.
4. **Stufe 4 — Zahlung/SEPA/Mahnwesen:** Mandatsbindung Mietvertrag, Einzug,
   E-Banking-Zuordnung (meist durch Stufe 1 bereits abgedeckt).
5. **Stufe 5 — Vorsteuer & Voranmeldung:** Vorsteuerbuchung auf Kostenrechnungen,
   USt-Voranmeldung; danach Vorsteuer-Aufteilung § 15(4) für gemischte Objekte.
6. **Stufe 6 — Betriebskostenabrechnung** (Mieter) mit USt-Ausweis.

> Reihenfolge analog zum WEG-Ausbau: erst Stammdaten/Konten, dann Soll-Engine,
> dann Zahlungsverkehr, zuletzt Abrechnung. Jede Stufe eigener Feature-Branch/PR.
