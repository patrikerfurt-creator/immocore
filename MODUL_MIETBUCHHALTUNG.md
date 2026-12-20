# Modul Mietbuchhaltung (Mietverwaltung) — Spezifikationsentwurf

**Projekt:** IMMOCORE
**Stand:** 2026-12-08
**Status:** Spezifikationsentwurf v0.6 (Stufe 1–3, 4a/4b/4c/4d/4e-min gebaut; Stufe 3: Miet-Sollstellung, § 7.6; Stufe 4: Zahlung, § 7.7; 4b Erkennung § 7.10; J2 vor Prod offen)
**Pfadkonvention:** Der Django-Code liegt unter `backend/`; alle Code-Pfade in diesem Dokument sind relativ zum Repo-Root angegeben (`backend/apps/...`).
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

## 2. Getroffene Entscheidungen (Sessions 2026-12-06 / 2026-12-07)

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
6. **Die Versteuerungsart (Soll/Ist) ist ein Objekt-Merkmal**, keine globale Einstellung — in der Mietverwaltung gehört jedes Objekt einem anderen Eigentümer/Vermieter, dessen Finanzamt-Status gilt. Neues Feld `Objekt.versteuerung` (`soll` / `ist`), Eingabe bei der Objektanlage, **nur für ZH/SEV mit Steuer**; **Vorbelegung Ist-Versteuerung** (§ 20 UStG), pro Objekt auf Soll umstellbar. Der Buchungszeitpunkt von Erlös und USt ist damit **methodenabhängig** (§ 7).
7. **SEV hat immer genau einen Eigentümer/Unternehmer** — das Steuer-Flag am Objekt sitzt daher auch bei SEV auf der richtigen Ebene.
8. **Ein aktiver Mietvertrag je Einheit** (harte DB-Regel, analog `uniq_aktiver_vertrag_je_einheit` beim `EigentumsVerhaeltnis`); Überlappungen werden nicht zugelassen. Ein Mieterwechsel ist ein neuer Vertrag.
9. **Massenimport:** ZH/SEV-Zeilen ohne Steuerangabe werden abgewiesen (keine stille Default-Annahme).
10. **(2026-12-08) Eingabemaske für den Mietvertrag** wird gebaut (§ 4.1a), **inklusive Staffelmiete** und **Kündigungsverzicht** (Höchstdauer 4 Jahre; bei Überschreitung eine **Warnung**, keine Sperre).
11. **(2026-12-08) Der Objektanlage-Wizard wird für ZH/SEV auf Mietverträge umgestellt** (§ 9a): Schritt 8 erfasst für Mietobjekte Mietverträge statt Eigentumsverhältnisse; WEG bleibt unverändert.
12. **(2026-12-08) Kontonummernbereich 50000–55999 (Kostenkonten des Musterkontenrahmens: Betriebskosten, Verwaltung, Instandhaltung) bleibt für ZH/SEV unverändert** (§ 5). Die neuen Konten für Miet-Erlöse, USt, Vorsteuer und Kaution sind damit noch **nicht** festgelegt (HALT-B).

---

## 3. Ist-Zustand im Code (Stand 2026-12-07, verifiziert)

| Baustein | Fundstelle | Status |
|---|---|---|
| `Mietvertrag` | `backend/apps/personen/models.py:514` | existiert mit `einheit`, `mieter`, `beginn`, `ende`, `kaltmiete`, `nebenkosten_vorauszahlung`; schreibbares `MietvertragViewSet` + Admin, aber **kein Frontend-Konsument**; kein `clean()`/Status; nicht mit Konten/Buchhaltung verbunden |
| `Personenkonto` | `backend/apps/konten/models.py:83` | Felder `objekt` (FK), `eigentuemer` (FK Person, Pflicht), `vertrag` (`OneToOne` auf `EigentumsVerhaeltnis`, Pflicht), `kontonummer`, `status`, `archiviert_am`; `unique_together (objekt, kontonummer)`; Anlage per Signal bei EV-Anlage |
| `HausgeldSollstellung` | `backend/apps/buchhaltung/models.py:1538` | FK nur auf `EigentumsVerhaeltnis`; Sollstellung + `SollstellungSplit` bilden den OP im **Nebenbuch** — bei der Sollstellung entsteht **keine** Sachkontenbuchung und kein `OffenerPosten`; die Erlösbuchung entsteht erst bei Zahlungseingang |
| BA `015 MIETE`, `016 NKVZ` | `backend/apps/buchhaltung/management/commands/seed_buchungsarten.py:20` | angelegt „(ZH/SEV)", **ohne** Sollstellungs-/Buchungslogik; `erloeskonto_default_nr`, `bankkonto_typ`, `buchungstyp` leer |
| `Objekt.umsatzsteuer_pflichtig` | `backend/apps/objekte/models.py:31` | `BooleanField(default=False)`; nur Admin-Filter und Objekt-Bearbeitung (`frontend/src/pages/objekte/ObjektDetail.tsx`); wird im **Objektanlage-Wizard** (`backend/apps/prozesse/views.py:559`) und im Massenimport **nicht gesetzt**; nicht verbucht |
| `Einheit.umsatzsteuer_abrechnungsart` (brutto/netto) | `backend/apps/objekte/models.py:157` | nur bei Objektanlage gesetzt, **nicht verbucht** |
| `Rechnung.betrag_netto/betrag_brutto/mwst_satz` | `backend/apps/rechnungen/models.py:289` | Daten vorhanden, kein USt-Betragsfeld, Vorsteuer **nicht gebucht** |
| Musterkontenrahmen WEG | `backend/fixtures/musterkontenrahmen_weg.csv` | **keine** Miet-Erlös-, USt- oder Vorsteuerkonten |
| `Buchungsart` | `backend/apps/buchhaltung/models.py:13` | keine Steuer-/Split-Konfiguration; Splits liegen in `SollstellungSplit` |
| `Konto` | `backend/apps/konten/models.py:7` | keine Steuer-/Vorsteuer-Kennzeichen |
| `SEPAMandat` | `backend/apps/personen/models.py:11` | an `Person` + optional `EigentumsVerhaeltnis` gebunden, nicht an `Mietvertrag` |

**Fazit:** Datenmodell, Soll-Engine, Kontenrahmen und USt-Verbuchung für Mieter
sind Greenfield. Vorhanden sind nur Platzhalter (Mietvertrag, BA 015/016, USt-Felder).
Die bestehende Soll-Engine arbeitet nach dem Ist-Prinzip (Erlös bei Zahlung) — relevant für § 7.

---

## 4. Datenmodell

### 4.0 Objekt-Ebene — Entscheidung bei der Objektanlage (`backend/apps/objekte`)

Die USt-Grundentscheidung ist **Rahmen und Pflichteingabe bei der Objektanlage**,
**ausschließlich für Mietobjekte** (`objekt_typ in ('ZH', 'SEV')`).

| Feld | Verwendung |
|---|---|
| `Objekt.umsatzsteuer_pflichtig` (bestehend) | `True` = Objekt „mit Steuer", `False` = „ohne Steuer". Heute nur Admin-Filter → jetzt **führendes Steuer-Flag**. |
| `Objekt.versteuerung` (neu) | `ist` = Ist-Versteuerung (§ 20 UStG, **Vorbelegung**), `soll` = Soll-Versteuerung. Nur relevant bei `objekt_typ in ('ZH','SEV')` **und** `umsatzsteuer_pflichtig=True`. Steuert den Buchungszeitpunkt von Erlös/USt (§ 7). |

Regeln:

- **ZH/SEV:** Pflichtfeld im Objektanlage-Dialog (mit Steuer / ohne Steuer).
- **WEG:** Feld entfällt / bleibt `False` — keine Mieter-USt im WEG-Modul.
- **Gate:** Ein Mietvertrag darf nur dann `umsatzsteuer_option=True` haben, wenn das
  Objekt `umsatzsteuer_pflichtig=True` ist (Validierung in `Mietvertrag.clean()`).
- Objekt „ohne Steuer" → **alle** Verträge zwingend steuerfrei, komplette
  USt-/Vorsteuer-Mechanik entfällt für dieses Objekt.
- Objekt „mit Steuer" → Verträge **gemischt** möglich (steuerfrei/steuerpflichtig),
  Vorsteuer-Aufteilung § 15(4) relevant (§ 8).
- **Versteuerungsart:** bei Objekt „mit Steuer" im Anlage-Dialog wählbar (Vorbelegung Ist); bei Objekt „ohne Steuer" und bei WEG ohne Bedeutung.
- **DB-Regel:** `WEG ⇒ umsatzsteuer_pflichtig=False` (CheckConstraint `ck_objekt_weg_ohne_ust`); `versteuerung in ('ist','soll')` (`ck_objekt_versteuerung_gueltig`). `versteuerung` ist `CharField(4)`, nicht nullable, Default `ist`; bei WEG und bei Objekten ohne Steuer gespeichert, aber ohne Wirkung.
- **Pflichtfeld bei Anlage** wird im Wizard-Backend/-Frontend erzwungen (Schlüssel `umsatzsteuer_pflichtig` muss bei ZH/SEV explizit als bool vorhanden sein; Radio ohne Vorbelegung), nicht in der DB, da das Feld einen Default hat. Bestands-ZH/SEV-Objekte behalten ihr Flag; die Werte werden vor Prod-Deploy bestätigt.
- **Sperren:** `umsatzsteuer_pflichtig` True→False ist gesperrt, solange ein Mietvertrag des Objekts `umsatzsteuer_option=True` hat; ein Typwechsel ZH/SEV→WEG ist gesperrt, solange Mietverträge oder Mieterkonten existieren. Durchsetzung in `Objekt.clean()` und `ObjektSerializer.validate()` (DRF ruft `clean()` nicht automatisch).
- **Hinweis § 20 UStG:** Die Ist-Versteuerung setzt einen Antrag beim Finanzamt bzw. eine Umsatzgrenze voraus und gilt rechtlich je Unternehmer. Die Vorbelegung `ist` ersetzt die Prüfung je Vermieter nicht; dieser Hinweis ist auch in der UI bei der Auswahl auszugeben.
- **Umsetzungsort:** Der Objektanlage-Wizard (`backend/apps/prozesse/views.py`, `frontend/src/pages/prozesse/steps/`) setzt die Felder heute nicht — er wird um beide Eingaben erweitert; die Objekt-Bearbeitung (`ObjektDetail.tsx`) ebenso.

### 4.1 `Mietvertrag` zum Vollbürger ausbauen (`backend/apps/personen/models.py`)

Neue/erweiterte Felder:

| Feld | Typ | Zweck |
|---|---|---|
| `umsatzsteuer_option` | `BooleanField(default=False)` | `False` = steuerfrei (§ 4 Nr. 12 UStG), `True` = steuerpflichtig (§ 9) |
| `ust_satz` | `DecimalField(max_digits=5, decimal_places=2, default=19.00)`, Wertebereich 0–100 | greift nur bei `option=True` |
| `vertragsnummer` | `CharField(30)`, global unique, automatisch vergeben im Format `MV-<objektnummer>-<lfd4>` | Mieter-Vertragsnummer (Belegtext, OPOS) |
| `kaution` | `DecimalField(max_digits=10, decimal_places=2, default=0)` | Kautionsbetrag (eigener Durchlauf-/Treuhandposten, s. 5) |
| `status` | `CharField(12)`: `aktiv` / `gekuendigt` / `beendet`, Default `aktiv` | analog `EigentumsVerhaeltnis.ende` |

Bestehende Felder: `einheit`, `mieter` (FK Person), `beginn`, `ende`, `kaltmiete`,
`nebenkosten_vorauszahlung`.

Constraints:

- `ck_mietvertrag_ust_satz_bereich` — `ust_satz` im Bereich 0–100.
- `ck_mietvertrag_ende_nach_beginn` — `ende` null oder ≥ `beginn`.
- `ck_mietvertrag_status_ende` — `status` ≠ `aktiv` ⇒ `ende` gesetzt.
- `uniq_aktiver_mietvertrag_je_einheit` — `UniqueConstraint` auf `einheit`, Bedingung `ende IS NULL`.

Bestands-Backfill `status`: `ende` leer → aktiv; `ende` in der Vergangenheit → beendet; `ende` in der Zukunft → aktiv (ein befristeter Vertrag ist nicht gekündigt).

Hinweis: DRF ruft `Model.clean()` nicht automatisch auf. `clean()` setzt das Objekt-Gate (F2) um und wird im API-Pfad über `MietvertragSerializer.validate()` aufgerufen; kein `full_clean()` in `save()`.

> **Objekt-Gate:** `umsatzsteuer_option=True` ist nur zulässig, wenn das Objekt
> `umsatzsteuer_pflichtig=True` ist (§ 4.0). `clean()` lehnt einen steuerpflichtigen
> Vertrag in einem Objekt „ohne Steuer" ab.
>
> **Konsistenz zur Einheit:** `Einheit.umsatzsteuer_abrechnungsart` (brutto/netto)
> und `umsatzsteuer_option` am Vertrag dürfen sich nicht widersprechen. Empfehlung:
> `clean()` warnt, wenn `option=True` auf einer als „brutto"/Wohnung geführten
> Einheit gesetzt wird. Führend bleibt der Vertrag.
>
> Die Konsistenzwarnung zur Einheit (s. o.) liefert `konsistenz_warnungen()` (nicht blockierend; Serializer-Feld `warnungen`, Admin `messages.warning`). `mieter` und `einheit` sind nicht mehr änderbar, sobald ein Personenkonto existiert. Eine zeitraumbezogene Historie von `umsatzsteuer_option` (§ 10.4) wird jetzt nicht modelliert; Stufe 3 schreibt Option und Satz als Snapshot auf die Sollstellung und sperrt Änderungen nach der ersten Sollstellung.

### 4.1a Staffelmiete und Kündigungsverzicht (Nachtrag 1D)

**Kündigungsverzicht** — neue Felder am `Mietvertrag`:

| Feld | Typ | Zweck |
|---|---|---|
| `vertragsabschluss` | `DateField(null=True, blank=True)` | Datum des Vertragsabschlusses; Fristbeginn für den Kündigungsverzicht (Fallback: `beginn`) |
| `kuendigungsverzicht_bis` | `DateField(null=True, blank=True)` | Ende des beiderseitigen Kündigungsverzichts; leer = kein Verzicht |

- Constraint `ck_mietvertrag_verzicht_nach_beginn`: `kuendigungsverzicht_bis` leer oder ≥ `beginn`.
- **Warnung (nicht blockierend):** `kuendigungsverzicht_bis` > Fristbeginn + 4 Jahre → „Kündigungsverzicht überschreitet 4 Jahre ab Vertragsabschluss/-beginn; insbesondere bei Wohnraum kann die Klausel (teilweise) unwirksam sein — bitte rechtlich prüfen." Der Warntext nimmt keine Rechtsberatung vor; die Gewerbe-Ausnahme wird nicht automatisch unterschieden.

**Staffelmiete** — eigenes Modell `Mietstaffel` (Erhöhungsstufen), `Mietvertrag.kaltmiete` bleibt die **Anfangsmiete** (gilt ab `beginn`):

| Feld | Typ | Zweck |
|---|---|---|
| `mietvertrag` | `FK(Mietvertrag, CASCADE, related_name='staffeln')` | |
| `gueltig_ab` | `DateField` | Stufenbeginn, muss > `Mietvertrag.beginn` sein |
| `kaltmiete` | `DecimalField(10,2)`, ≥ 0 | neue absolute Kaltmiete (kein Prozentwert, § 557a Abs. 1 BGB: Betrag in Euro) |

- Eine Staffelmiete liegt vor, sobald ≥ 1 `Mietstaffel` existiert (kein separates Flag, damit nichts auseinanderläuft). `unique (mietvertrag, gueltig_ab)`, Sortierung nach `gueltig_ab`.
- Methode `Mietvertrag.kaltmiete_am(stichtag)` liefert die gültige Kaltmiete; Stufe 3 liest daraus und schreibt den Betrag als Snapshot auf die Sollstellung. Änderungen an Staffeln nach der ersten Sollstellung sperrt Stufe 3.
- **Warnungen (nicht blockierend):** Abstand zwischen zwei Stufen (inkl. Beginn → 1. Stufe) < 12 Monate (§ 557a Abs. 2 BGB); Stufe nicht höher als die Vorstufe; Stufe liegt nach `ende`.
- **Eine Quelle der Warnlogik:** reine Funktion `mietvertrag_vertragswarnungen(...)` im Backend; sie speist `Mietvertrag.konsistenz_warnungen()` und den zustandslosen Endpunkt `POST /api/v1/mietvertraege/warnungen/` (Live-Anzeige in Maske und Wizard, ohne Duplikat im Frontend).
- Serializer: `staffeln` als verschachtelte, beschreibbare Liste; `warnungen` bleibt read-only.

### 4.2 `Personenkonto` für Mieter öffnen (`backend/apps/konten/models.py`)

Heute: `objekt = FK(Objekt)`, `vertrag = OneToOneField(EigentumsVerhaeltnis)` (Pflicht), `eigentuemer = FK(Person)` (Pflicht), `kontonummer`, `status`, `archiviert_am`; `unique_together (objekt, kontonummer)`. Die Soll-Seite des Kontos wird heute über `HausgeldSollstellung.eigentumsverhaeltnis` gelesen (`backend/apps/konten/services/personenkonto_service.py`), die Haben-Seite über `Buchung.personenkonto`.

**Empfohlene Variante — ein Personenkonto-Modell für beide Debitorenarten:**

| Änderung | Beschreibung |
|---|---|
| `vertrag` → `null=True` | EV-Bindung optional |
| `mietvertrag` (neu) | `OneToOneField(Mietvertrag, null=True)` |
| `kontoinhaber` | fachlich neutraler Name für `eigentuemer` (FK Person) — Feld bleibt, Verwendung generalisiert |
| CheckConstraint | genau **eines** von (`vertrag`, `mietvertrag`) gesetzt |
| `kontoart`/`debitor_typ` (neu) | `eigentuemer` \| `mieter` (für Debitoren-Sicht/Filter) |

**Festgelegte Umbauform (HALT-A)**

- `vertrag`: `null=True, blank=True`, CASCADE unverändert (WEG unverändert).
- `mietvertrag`: `OneToOneField(Mietvertrag, null=True, blank=True, on_delete=PROTECT, related_name='personenkonto')` — PROTECT, weil ein Mieterkonto Buchungsbezug bekommt.
- `debitor_typ`: `CharField(12)`, `eigentuemer` / `mieter`, Default `eigentuemer`, Index.
- Ein CheckConstraint `ck_personenkonto_debitor_anker`: Typ `eigentuemer` ⇔ nur `vertrag` gesetzt; Typ `mieter` ⇔ nur `mietvertrag` gesetzt.
- `eigentuemer` wird **nicht umbenannt** (bleibt Pflicht; beim Mieterkonto = `mietvertrag.mieter`); Property `kontoinhaber`; weitere Properties `vertragsanker`, `einheit`, `ist_mieterkonto`. Anzeige im UI „Kontoinhaber". Eine Umbenennung ist höchstens ein späterer reiner Refactoring-PR.
- Kontonummern: gemeinsamer Nummernraum je Objekt, getrennte Bereiche — Eigentümerkonten 0001–4999, Mieterkonten 5000–9999; die bestehenden EV-Vergaben werden auf `kontonummer < '5000'` eingeschränkt; Mieter-Vergabe mit Zeilensperre auf dem Objekt.
- Anlage per Service `personenkonto_fuer_mietvertrag_anlegen(mv)` (idempotent, nur ZH/SEV), nicht per Signal; **keine Unterkonten** für Mieter in Stufe 1; Abrechnungsart-Signal wird auf Konten mit `vertrag` begrenzt.
- **Stufe-1-Grundsatz:** Mieterkonten sind Stammdaten; jede Buchungsaktion darauf (Zahlungszuordnung, Abgang, Saldovortrag) wird bis Stufe 4 hart abgewiesen (Sollstellungen entstehen ab Stufe 3 ausschließlich über die Engine, § 7.6). Hintergrund: Ohne Sperre würde `verrechne_eingang_manuell` bei fehlendem EV ersatzweise auf BA 900 Hausgeld buchen.
- Soll-Seite: zentrale Hilfsfunktion `sollstellungen_fuer(personenkonto)`; Abfragen mit `eigentumsverhaeltnis=None` würden zu `IS NULL`.
- Löschverhalten: Einheit –CASCADE→ Mietvertrag –PROTECT→ Personenkonto.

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

> **Festlegung 2026-12-08:** Die Kostenkonten im Bereich **50000–55999** (Betriebskosten 50100–50800, Verwaltung/Instandhaltung/Bank 55100–55905 des Musterkontenrahmens) bleiben für ZH/SEV **unverändert**. Offen (HALT-B) sind nur die neuen Konten der Tabelle (Erlöse Miete/NK, USt, Vorsteuer, Zahllast, Kaution).

### 5.1 Festlegung HALT-B (2026-12-08) und Umsetzung Stufe 2

Freigegeben: 41500 Erlöse Miete, 41600 Erlöse NK-Vorauszahlung, 1776 Umsatzsteuer (Verbindlichkeit), 1576 Abziehbare Vorsteuer, 1780 USt-Zahllast/-Vorauszahlung; Kostenkonten 50100–50800 und 55100–55905 unverändert. **Kaution: Vorschlag 1650 „Erhaltene Mietkautionen (Treuhand)"** (Verbindlichkeit, nicht erfolgswirksam) — **noch nicht bestätigt**, Umsetzung läuft mit diesem Vorschlag, Umnummerierung vor Prod wäre rein ein Seed-Wert.

**Musterkontenrahmen Miete** (`backend/fixtures/musterkontenrahmen_miete.csv`, gleiches Format wie `musterkontenrahmen_weg.csv`):

- **Unverändert aus dem WEG-Rahmen übernommen** (Zeilen byte-gleich, per Test gesichert): neutrale Bank-/Bestandskonten 13600, 13650, 13700, 14600, 15900, 16000, 18000, 19000, 39000; Erlöse 41940, 41941, 41950, 49600, 49700; **alle Kostenkonten 50100–50800 (inkl. Summierungs-/Unterkonten 50299, 50300–50360) und 55100–55905**; Vorträge 90000, 90080, 90090, 91000.
- **Neu:** 41500, 41600, 1776, 1576, 1780, 1650 (alle `direktes_buchen=nein`, werden von der Engine gebucht).
- **Nicht übernommen (WEG-spezifisch):** 09911, 18911, 41900, 41911, 41930, 49500, 49911, 57911 (Hausgeld, Rücklage, Sonderumlage, Hausgeldklagen, Rücklage-Entnahme).
- Bestandsobjekte: nur **additive** Nachführung der fehlenden Konten in das neueste offene Wirtschaftsjahr (Management-Command mit `--dry-run`, kein stilles Schreiben beim Deploy); bereits vorhandene Konten, auch die über den alten Wizard angelegten WEG-Konten, werden nicht verändert oder gelöscht. Folgejahre erben per `_kopiere_konten`.
- Entschieden in Stufe 3 (§ 7.6): ein Konto 1776 für alle Sätze plus Steuerschlüssel an der Buchung (`ust_satz`, `steuer_kz`). `Buchungsart.erloeskonto_default_nr` für BA 015/016 (→ 41500/41600) und der BA-Seed 010–024/098 kommen per Datenmigration 0064.

> Steuerfreie Miete bucht **ohne** USt-Konto (Brutto = Netto).
> Erlös-/USt-Konten werden über `Buchungsart.erloeskonto_default_nr` bzw. den
> Sollstellungs-Split aufgelöst (vgl. WEG, `backend/apps/buchhaltung/models.py:57`).

> Ist-Stand: `Buchungsart.erloeskonto_default_nr` ist für BA 015/016 leer; `Konto` trägt keine Steuerkennzeichen (relevant für § 8).

---

## 6. Buchungsarten

BA **015 MIETE** und **016 NKVZ** existieren bereits (`backend/apps/buchhaltung/management/commands/seed_buchungsarten.py:20`),
sind aber reine Platzhalter. Zu ergänzen:

- `erloeskonto_default_nr` setzen (41500 bzw. 41600).
- Sollstellungs-/Split-Logik implementieren (Netto/USt-Aufteilung bei `option=True`).
- Zahlungs-BA: Eingang Personenkonto **020 EING-P** wird wiederverwendet (debitor-
  neutral), ebenso Mahnung (023), Verzugszinsen (024), Umbuchung (022).

Prüfen, ob eine eigene BA für **Kaution** (Durchlauf, kein Erlös) nötig ist.

---

## 7. Buchungsflüsse (Beispiele)

Annahme: Gewerbemiete, steuerpflichtig, 19 %, Kaltmiete 1.000 € netto + 200 € NK netto.

### 7.0 Buchungszeitpunkt — abhängig von `Objekt.versteuerung`

| | **Ist-Versteuerung** (Vorbelegung) | **Soll-Versteuerung** |
|---|---|---|
| Sollstellung | nur Nebenbuch (Sollstellung + Splits als Brutto-OP), **keine** Sachkontenbuchung — wie die bestehende WEG-Engine | Sachkontenbuchung sofort: Erlös netto + USt (7.1) |
| Zahlungseingang | Erlös netto + USt werden **bei Zahlung** gebucht, bei Teilzahlung anteilig (7.3a) | nur OP-Ausgleich Bank an Personenkonto (7.3) |
| USt entsteht | mit Vereinnahmung | mit Sollstellung/Leistung |

Die Sollstellungs- und Zahlungslogik für BA 015/016 muss **beide Methoden** tragen.

### 7.1 Monatliche Miet-Sollstellung — **steuerpflichtig** (Soll-Versteuerung)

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

Ohne USt ist `versteuerung` ohne Bedeutung; der Buchungszeitpunkt des Erlöses bei steuerfreien Verträgen ist in § 10 als offener Punkt geführt.

### 7.3 Zahlungseingang (BA 020 EING-P, § 367 BGB wie WEG) — Soll-Versteuerung

```
Soll  Bank                          1.428,00
  Haben  Personenkonto (Mieter)            1.428,00   (OP-Ausgleich)
```

### 7.3a Zahlungseingang — Ist-Versteuerung

```
Soll  Bank                          1.428,00
  Haben  41500 Erlöse Miete                1.000,00
  Haben  41600 Erlöse NK-VZ                  200,00
  Haben  1776  Umsatzsteuer 19 %             228,00
```

Der Brutto-OP im Nebenbuch wird ausgeglichen; bei Teilzahlung werden Erlös und USt anteilig gebucht.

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

### 7.6 Festlegungen Stufe 3 (HALT-C, vom Nutzer freigegeben 2026-12-09)

**Nebenbuch und Modelle.** Eigene Modelle `MietSollstellungslauf`, `MietSollstellung` (Kopf, eine je Vertrag und Monat) und `MietSollstellungPosition` (je BA 015/016). `HausgeldSollstellung` bleibt unberührt (F8). `OffenerPosten` wird nicht genutzt; Anbindung an Mahnwesen/OP-Liste ist Stufe 4. Die Sollstellung trägt unveränderliche Snapshots (`umsatzsteuer_option`, `ust_satz`, `objekt_ust_pflichtig`, `versteuerung_objekt`, `buchungsmethode`, `kaltmiete_monat`, `nk_monat`).

**Buchungszeitpunkt.** `buchungsmethode = 'soll'`, wenn das Objekt USt-pflichtig ist und `versteuerung = 'soll'`, sonst `'ist'`. Sie gilt für alle Verträge des Objekts, **auch steuerfreie** (§ 10 Nr. 7). Soll: je Position eine Buchung (Personenkonto-Bein ohne Sachkonto an 41500/41600 netto, USt an 1776; steuerfrei nur Erlös). Ist: keine Sachbuchung, nur Nebenbuch. Die Zahlungsseite 7.3/7.3a gehört zu Stufe 4.

**Steuerschlüssel.** Ein Konto 1776 für alle Sätze; `Buchung.ust_satz` und `Buchung.steuer_kz` (`ust_pflichtig` / `ust_frei_4_12`) tragen den Satz. Phase 5 aggregiert danach, kein Konto je Satz.

**Rechnen.** Vertragsbeträge gelten bei `umsatzsteuer_option = True` als netto; steuerfrei netto = brutto. Teilmonat kalendertaggenau, USt je Position auf Cent (ROUND_HALF_UP), Kopf = Summe der Positionen. Option an und `ust_satz = 0` → Vertrag wird abgewiesen. Staffeln gelten nur zum Monatsersten. Fälligkeit am Monatsersten (Karenz bis 3. Werktag im Mahnwesen, Stufe 4).

**Sperren** nach der ersten nicht stornierten Sollstellung: `beginn`, `umsatzsteuer_option`, `ust_satz`, `kaltmiete` (Anfangsmiete), Staffeln bis zur letzten gestellten Periode, `Objekt.versteuerung` und `Objekt.umsatzsteuer_pflichtig`. Frei bleiben künftige Staffeln und `nebenkosten_vorauszahlung` (wirkt ab der nächsten ungestellten Periode).

**Lauf/Storno.** Eigener Service `miet_sollstellungslauf_service` (`simuliere`, `fuehre_aus`, `storniere_lauf`), Savepoint je Vertrag, rückwirkende Läufe erlaubt, nicht in abgeschlossene Wirtschaftsjahre. Storno nur ohne Zahlung; bei Soll mit Gegenbuchungen (BA 098), die im Saldo nicht als Zahlung zählen. REST: `/api/v1/miet-laeufe/`, `/api/v1/miet-sollstellungen/`.

**Zahlungssperren (Stufe 1B):** In Stufe 3 unverändert; Zahlungseingang und E-Banking-Debitor wurden in Stufe 4a geöffnet (§ 7.7).

**Deploy-Hinweis:** Entschieden (J1, § 7.7): Stufe 3 geht nur zusammen mit Stufe 4a/4b-min/4e-min auf Prod, ohne Flag.

### 7.7 Festlegungen Stufe 4a/4b-min/4e-min (Zahlung, vom Nutzer freigegeben 2026-12-10)

**Schnitt.** Prod-fähig ist Stufe 3 + 4a (Zahlung) + 4b-min (E-Banking manuell) + 4e-min (UI, Mieter-OP-Liste), gemeinsam und ohne Flag (J1). Bis zu 4c zahlen Mieter per Überweisung/Dauerauftrag, bis 4d wird manuell gemahnt. Folgen später: 4c SEPA-Lastschrift (inkl. Rücklastschrift und Fix `sepa_mandat.py`: Mieter-Mandate dürfen nie als WEG-Sammelmandat gelten), 4b Erkennung (nur Vorschlag), 4d Mahnwesen (Quellen-Abstraktion, Karenz, `schuldner_typ`), 4f Rest (Guthaben-Auszahlung, Altrückstände, Kaution, Auto-Buchung, camt054).

**Datenmodell.** Eigene Modelle `MietZahlung` (Kopf je Geldeingang, Status aktiv/storniert/zurückgegeben, Guthaben = Betrag − zugeordnet) und `MietZahlungZuordnung` (Zeilen je Sollstellung/Position mit `netto_teil`/`ust_teil`, nie gelöscht); `Buchung.miet_zahlung`. Zahlungsbuchungen setzen **nie** `miet_sollstellung` (sonst würde der Sollstellungs-Storno sie doppelt umdrehen). Belegnummern `MZ-JJJJ-NNNNNN`.

**Buchung.** Soll-Methode: nur Kopf Bank an Personenkonto (BA 020), Erlös schon bei der Sollstellung. Ist-Methode: zusätzlich Teilbuchungen Personenkonto an 41500/41600 (netto) und 1776 (USt) mit Steuerschlüssel. USt-Anteil je Position anteilig (`round(teil·ust/brutto)`, ROUND_HALF_UP), die letzte Teilzahlung bucht den exakten Rest. Tilgung: Bestimmung des Mieters (§ 366 Abs. 1) vor Default (fällige vor nicht fälligen, älteste zuerst; innerhalb der Sollstellung 016 NK-VZ vor 015 Miete, Seed `tilgungs_prioritaet`). Konten werden im Wirtschaftsjahr des Zahlungsdatums aufgelöst; fehlen sie, harter Fehler. Eine Überzahlung (oder Zahlung ohne offene Sollstellung) wird **Guthaben**, nie BA 900.

**Saldo (J3).** Mieter-Haben = Summe aktiver Zahlungen nach Zahlungsdatum; Soll = Brutto der nicht stornierten Sollstellungen; negativ = Rückstand. Kontoauszug mit Zahlungszeilen, `ist_betrag` als OP-Spalte.

**J2 — OFFEN / vor Prod-Deploy mit Steuerberater abzustimmen.** Guthaben auf steuerpflichtigen Verträgen wird im Default ohne USt geführt, USt entsteht erst bei der Verrechnung (UI-Warnung, Endpunkt `miet-zahlungen/guthaben-uebersicht/` als Monatsendliste für Stufe 5). Eine Vorauszahlung löst die USt nach § 13 Abs. 1 Nr. 1a/1b UStG aber bereits mit der Vereinnahmung aus. **Nicht als prod-fest behandeln.**

**Storno.** `storniere_miet_zahlung` (Gegenbuchungen BA 098, Datum max(Original, heute), Konten strikt im Stornojahr) und `hebe_zuordnung_auf` (Kopf bleibt, Betrag wird Guthaben). Bezahlte Sollstellungen sind erst danach stornierbar. E-Banking-Storno einer Mietzahlung storniert die ganze Zahlung; der generische Buchungs-Storno bleibt gesperrt.

**Riegel.** `verbuche()` lehnt Eingänge auf 41500/41600/1776 (in Mietobjekten) und auf Konten aus `MietSollstellungPosition` hart ab, unabhängig von `direktes_buchen`; gelernte BankMatchRegeln darauf werden ignoriert. Folge: Erstattungen vom Finanzamt auf 1776 sind über E-Banking nicht buchbar. **Entscheidung des Nutzers (2026-12-10):** Der Riegel bleibt, es gibt keine E-Banking-Ausnahme; die Finanzamt-Verrechnung (Zahllast/Erstattung, 1776/1780) gehört in Stufe 5 (Voranmeldung) mit eigenem Buchungsweg.

**Sperren Stufe 1B.** Zahlungseingang und E-Banking-Debitor sind für Mieter geöffnet; Abgang, Saldovortrag, Dialogbuchung und `verrechne_eingang_manuell` bleiben gesperrt.

**REST.** `/api/v1/miet-zahlungen/` (Liste, stornieren, zuordnung-aufheben, verrechnen, guthaben-uebersicht), `personenkonten/<id>/zahlungseingang/` (Mieter), `miet-sollstellungen/offene-posten/` (+ `-export`).

### 7.8 Festlegungen Stufe 4c (SEPA-Lastschrift Mieter, freigegeben 2026-12-10)

**Mandat.** `SEPAMandat.mietvertrag` (Migration personen 0031): höchstens ein aktives Mandat je Vertrag, nicht zugleich EV und Mietvertrag, Mandatsgeber = Mieter. Mieter-Mandate werden bei der EV-/Sammelmandat-Auflösung **nie** berücksichtigt (Fix `sepa_mandat.py`, `ist_sammelmandat`); für Mieter gilt nur das vertragsgebundene Mandat (J6), kein Sammel- und kein Legacy-Mandat. API: vorhandenes `/api/v1/sepa-mandate/` (`?mietvertrag=`), Mietvertrag-Serializer mit `sepa_mandat_aktiv`/`sepa_mandat`.

**Lauf.** `LastschriftLauf.quelle` (`hausgeld`/`miete`, Migration buchhaltung 0067), Miet-Läufe über `miet-lastschriftlaeufe` (`kandidaten`, `erstellen`, `<id>/xml`); WEG-Endpunkte filtern auf `quelle='hausgeld'`. Eine Position je Mietvertrag; Betrag = Summe der offenen **Restbeträge** der fälligen Sollstellungen, E2E-ID = `opos_nr` der ältesten, Sequenz RCUR. Ausgeschlossen werden: kein/inaktives Mandat, Mandatsgeber nicht mehr Mieter, keine IBAN, Mandat-Typ FRST (wie der WEG-Autopfad; Erstlastschrift folgt), Vertrag `beendet`, kein Mieterkonto.

**Verbuchung bei Erzeugung** (Datum = Fälligkeit, wie WEG): je Position `erfasse_miet_zahlung` mit Bank-Sachkonto 13650, `quelle='lastschrift'`: Kopf Soll 13650 / Personenkonto; Ist-Methode zusätzlich Erlös-/USt-Teilbuchungen zum Fälligkeitsdatum, Soll-Methode nur Nebenbuch. Die XML enthält nur verbuchte Positionen; ohne einziehbare Position entsteht kein Lauf. Ein zweiter Lauf zieht nicht doppelt ein (Rest 0). Die Sammelgutschrift der Bank (Bank an 13650) läuft über den bestehenden E-Banking-Sachkonto-Zweig und die Summenerkennung 1b2.

**Rücklastschrift** (manuell, `miet-zahlungen/<id>/ruecklastschrift/`): nur `quelle='lastschrift'`, Status aktiv; Gegenbuchungen wie Storno, aber Kopf Soll Personenkonto / Haben **Bank** (nicht 13650); Zahlung `zurueckgegeben`, Sollstellungen wieder offen, erneuter Einzug möglich. Bankgebühr (BA 941) wird nicht gebucht; Weiterbelastung folgt in 4d. camt.054/R-Codes, FRST und Pre-Notification folgen (4f).

**Offen.** Der Rückbuchungs-Kontoumsatz wird nicht an die Zahlung gehängt (OneToOne gehört dem positiven Umsatz); ein E-Banking-Storno darauf bleibt abgelehnt.

**Entscheidungen 4c (2026-12-10).** Verträge mit Status `beendet` sind vom Mieter-Lastschriftlauf ausgeschlossen; FRST/leerer Sequenztyp ausgeschlossen (Mieter-Mandate müssen RCUR sein); der CheckConstraint auf `LastschriftLauf` sichert nur „Miete ohne Hausgeld-Lauf“ (Gegenrichtung entfällt wegen Bestandsdaten); der Mieter-Kontoauszug trägt `quelle` und `lastschrift_lauf_id` je Zahlungszeile.

### 7.9 Festlegungen Stufe 4d (Mahnwesen Mieter; Entwurf: Architekt, freigegeben 2026-12-10)

Design: `design_stufe4d.md` (Scratchpad der Sitzung). Das Mahnwesen Mieter ist **gebaut, aber nicht prod-fest**: Es bleibt hinter dem Schalter `MIET_MAHNWESEN_AKTIV` (Default aus), bis Steuerberater/Anwalt die mit `*` markierten Punkte bestätigt haben und der Nutzer freigibt (zusätzlich zu J2, das weiter offen ist).

- **M1\*** Tilgung §367 BGB: Kosten → Zinsen → Hauptforderung; ausdrückliche Bestimmung des Mieters geht vor (Rechtsanwalt bei Wohnraum). **M2\*** Zinsertragskonto 49800 „Zinserträge aus Verzug (Mieter)“ (Steuerberater: V+V oder Kapitalvermögen). **M3** BA 023/024/941 → 41940/49800/41941 über Konstanten, Bestands-BAs unverändert. **M4\*** Mahngebühr 2,50 € je Mahnung, Warnung über 5 € (Anwalt). **M5** Zinsen bei jeder Mahnung kumulativ, Tag/365, Stichtag exklusiv, Bagatellgrenze 1 €. **M6\*** `Mietvertrag.schuldner_typ` Pflicht (verbraucher/unternehmer), `Objekt.vermieter_unternehmer` Default False; 9 Punkte über Basiszins nur, wenn beide Unternehmer, sonst 5 (§288 BGB; Anwalt). **M7** keine automatische 40-€-Pauschale (§288 Abs. 5). **M8** Fristen 7/14/10 Tage, höchstens 2 Stufen, Mindestrückstand 5 €, keine automatische Eskalation/Kündigungsandrohung. **M9** Karenz bis 3. Werktag (§556b), Feiertage nach Bundesland des Objekts. **M10** Verbraucher: Wirksamkeit = Gutschrift minus 1 Bankarbeitstag. **M11** Rücklastschriftgebühr nur manuell, nur bis zur tatsächlichen Bankgebühr, nur bei vom Mieter zu vertretender Rückgabe. **M12** Lastschrift zieht keine Gebühren/Zinsen ein. **M13\*** Schalter `MIET_MAHNWESEN_AKTIV` (Default aus). **M14** Freigabe durch denselben Nutzer zulässig, protokolliert. **M15\*** Nebenforderungen als eigene `MietSollstellung`-Typen (`mahngebuehr`, `verzugszinsen`, `ruecklastschriftgebuehr`), ohne USt (`steuer_kz='nicht_steuerbar'`), Buchungszeitpunkt folgt der Versteuerungsmethode (Steuerberater).
- **Vor Merge/Prod offen:** Basiszinswerte gegen die Bundesbank prüfen (aus dem Gedächtnis eingetragen, Halbjahr 2026-07 fehlt); Umbau der Unique-Constraint an `MietSollstellung` (nur lockernd) auf Prod-Daten nur mit separater Freigabe; BGH-Zitat in der Stufe-4-Design-Notiz korrigieren (VIII ZR 129/09 = Samstag ist kein Werktag; VIII ZR 222/15 = bei Wohnraum genügt die rechtzeitige Überweisung).
- **Bekannte WEG-Mängel (nur vermerkt, F8):** WEG-Mahnwesen bucht Gebühren/Zinsen als Nullbuchung auf `_fallback_konto`, rechnet Zinsen ohne Schuldnertyp und Halbjahreswechsel (stiller Rückfall 3,62 %), fängt Fehler im Mahnlauf ohne Savepoint ab; `sepa_fristen_service` kennt Feiertage nur vorwärts.

### 7.10 Festlegungen Stufe 4b (Erkennung Mieterzahlungen, nur Vorschlag; Entwurf: Architekt, Stand 2026-12-11)

**Grundsatz.** Die Erkennung **bucht für Mieter nie**: kein `erfasse_miet_zahlung`, kein `verrechne_eingang_manuell`, Status immer `vorschlag`, Konfidenz nie 1.00, kein Lernen und keine `BankMatchRegel` für Mieter (Auto-Buchung und Regeln erst Stufe 4f). Bestätigt wird über den vorhandenen Debitor-Weg (`verbuchen` mit `buchungs_typ='debitor'`); wählt der Nutzer ein anderes Konto, wird dieses gebucht (Abweichung nachvollziehbar über `erkannt_personenkonto` ≠ `MietZahlung.personenkonto`).

**Pipeline.** Neue Stufe `1m` nach 1a/1b/1b2 und vor 1b3/1c/2/2b/3/4 (`ebanking_erkennungs_service`, Savepoint; Fehler brechen die Pipeline nicht). Nur Eingänge (`betrag>0`) mit gesetztem Objekt; Kandidaten = aktive Mieterkonten des Objekts. Ohne Mieter-Treffer läuft der Eigentümerpfad unverändert (F8). Ausgänge und Rücklastschrift-Rückbuchungen bleiben außen vor (4f).

**Signale und Konfidenz.** (a) gültige `opos_nr` (Luhn) einer offenen `MietSollstellung` des Objekts in E2E/Verwendungszweck; (b) Vertragsnummer `MV-…` im Rohtext; (c) Auftraggeber-IBAN = `Person.ibans` oder aktive Mandats-IBAN des Vertrags (nur innerhalb der Kandidaten); (d) Betrag = Rest einer offenen Sollstellung oder Summe der fälligen Reste (nie allein). Name ist kein Signal. Konfidenz: Referenz + (IBAN/Betrag) 0.95; Referenz allein 0.90; IBAN + Betrag 0.90; IBAN allein 0.75; mehrdeutig 0.50 (Quelle `miet_mehrdeutig`, erste Alternative im Feld, im UI **nicht** vorselektiert). Eine Hausgeld-`opos_nr` ergibt keinen Mieter-Treffer.

**Riegel `miet_ls_einzel`.** Verweist die E2E auf eine Sollstellung mit aktiver Lastschrift-Zuordnung (bei Lauferzeugung bereits auf 13650 verbucht), gibt es **keinen** Mieterkonto-Vorschlag, sondern Vorschlag Gegenkonto 13650 (Quelle `miet_ls_einzel`, Konfidenz 0.90) – sonst würde doppelt auf das Mieterkonto gebucht.

**Stufe-2-Sperre.** Bei Eingang von einer Mieter-IBAN des Objekts (auch archivierte Konten/beendete Verträge, Mandats-IBAN) wird eine gelernte `BankMatchRegel` verworfen (Defense in Depth gegen `auto_verbuchen_aktiv`). Folge: Eingänge einer ehemaligen Mieter-IBAN, die zugleich Kreditor mit Regel ist, laufen nicht mehr über die Regel.

**Persistenz.** `Kontoumsatz.erkannt_personenkonto` (buchhaltung 0072; Quellen-Choices `miet_referenz|miet_iban|miet_mehrdeutig|miet_ls_einzel`, dazu Nachtrag der bisher fehlenden Choices). `BankErkennungsLog` `stufe_erreicht='1m'` mit Alternativen/Signalen in `details_json` (IBAN maskiert, keine Klarnamen). Erneute Erkennung setzt Altfelder zurück.

**Tilgungsvorschau (nur Anzeige).** `tilgungsvorschau()` (reine Lesefunktion, gleiche Filter/Sortierung wie die echte Tilgung); eine im Verwendungszweck genannte `opos_nr` wird nur markiert, **keine** § 366-Bestimmung. Verbucht wird mit Default-Tilgung (4a/4d, § 367).

**API/UI.** `bank-buchungen` liefert `erkannt_personenkonto`, `erkannt_personenkonto_detail`, `mieter_alternativen`, `mieter_tilgungsvorschau` (read-only); Filter `mieter_vorschlag=1`. E-Banking-UI: Vorschlagsbox mit Ampel (≥0.90 grün, 0.75 gelb, sonst rot), klickbare Alternativen, Tilgungsvorschau, Vorselektion nur bei `miet_referenz`/`miet_iban`.

**Offen / vor Prod.**
- **H1 (Anwalt):** Gilt eine im Verwendungszweck genannte `opos_nr`/Vertragsnummer als Tilgungsbestimmung nach § 366 Abs. 1 BGB? In 4b: nein, nur Anzeige; Entscheidung in 4f.
- **H2 (Datenschutz):** `Person.ibans` und Mandats-IBAN werden nun auch zur Zuordnung von Überweisungen genutzt (Einschätzung: Art. 6 Abs. 1 lit. b, Abs. 4 DSGVO; Name kein Signal, objektintern, IBAN maskiert) – **H2 vom Nutzer bestätigt (2026-12-11; Einschätzung, keine externe Rechtsprüfung).** Nicht erkannte Mieterumsätze gehen weiterhin an die KI-Stufe 4 (Verwendungszweck + Name an die Anthropic-API; bestehend, 4b verringert das).
- **Altlücke (nur vermerkt):** `erkennung-neu` sperrt Umsätze im Status `ignoriert` nicht (kann 1a/1b dann auto-buchen).
- **Separater Prüfpunkt (nicht angefasst, Nutzerentscheidung 2026-12-11):** `Objekt.auto_verbuchen_aktiv` hat **im Modell** `default=True` (`objekte/models.py:60`; Default prüfen, ob für Bestands-/Neuobjekte gewollt); ein Regeltreffer wurde im Test sofort `verbucht`. Bestandsverhalten, in 4b unverändert; für Mieter durch die Stufe-2-Sperre ohne Wirkung.
- `miet_ls_einzel` erscheint nicht im Filter `mieter_vorschlag=1` (kein Mieterkonto); UI erkennt ihn über `erkennungs_quelle`.
- Im Browser nicht visuell geprüft (nur tsc/jsdom-vitest).

### 7.11 Stufe 4f (Rest) – Schnitt, Reihenfolge-Vorschlag, gebaut: 4f-0 und 4f-1 (Stand 2026-12-11)

**Gebaut (nicht finanzwirksam).** *4f-0:* Gate-Statusendpunkt `GET /api/v1/miet-mahnlaeufe/status/` (Gate, fehlender Basiszins im laufenden/vorherigen Halbjahr, Objekte ohne/ungültiges Bundesland, fehlende `MahnEinstellung`, Vorlagenfreigabe; rein lesend) mit Banner in „Mahnwesen Mieter“; veraltete Sperrtexte aktualisiert; Banner der Mieter-OP-Liste korrigiert. *4f-1:* camt.054-Parser (`camt054_parser.py`, ISO 20022 .02/.08, nur R-Transaktionen), Modell `MietRuecklastschriftHinweis` (Migration buchhaltung 0073, **kein** Kontoumsatz, weil sonst Doppelzählung mit camt.053 und Autobuchung durch die Erkennungspipeline), Zuordnung per E2E=`opos_nr` zu `MietZahlung` (Ergebnisse eindeutig/betrag_abweichend/mehrdeutig/bereits_zurueckgegeben/storniert/keine_lastschrift/doppelt), REST `miet-ruecklastschrift-hinweise` (nur Lesen + Verwerfen mit Pflichtgrund), Tabelle im Tab „camt.054“. **Es wird nichts gebucht**; Bestätigen/Buchen ist 4f-2. WEG-Pfad von `verarbeite_camt054` bit-identisch (Snapshot-Test). Neuer `CamtImportLog`-Status `miet_hinweise` (nur wenn alle R-Einträge Miete; gemischte Dateien bleiben `pending_mahnwesen_spec`).

**Bewusst NICHT gebaut (Freigabe nötig).** UI-Upload-Routing (`camt-vorschau`/`scanMut` zeigt camt.054 weiter nur als Hinweis; Umstellung auf `camt054-upload` würde auch WEG-Dateien als pending-Log speichern), Ordner-Scan/`camt_watch` für camt.054, Basiszins-Datenmigration (Werte ungeprüft, nur Fixture).

**Offen vor Prod (4f-1).** Parser nur gegen synthetische Standard-Fixtures geprüft: vor Prod mit 3–5 anonymisierten echten camt.054 der Hausbank verifizieren (Gebühr in `Ntry/Amt`?, `RtrInf` oder nur GVC?, `Dt`/`DtTm`, Bedeutung `IntrBkSttlmDt`, E2E gekürzt/`NOTPROVIDED`?). Original-XML wird nirgends abgelegt (GoBD-Ablage eigener Punkt, Steuerberater). Zuordnung R-Code→Gebührengrund (M11) Anwalt. Prod-Bestand `CamtImportLog(typ='camt054')` nicht angefasst und nicht gezählt.

**Reihenfolge-Vorschlag (Architekt; vom Nutzer zu bestätigen, nichts davon ab 4f-2 begonnen).** 4f-2 Rücklastschrift bestätigen → 4f-3 FRST + Pre-Notification → 4f-4 Saldovortrag steuerfrei (J4 aufheben) → **Phase 5a** (J2-Umsetzung, Voranmeldung aus `steuer_kz`/`ust_satz`, Finanzamt-Verrechnung 1776/1576→1780→Bank) → 5b Vorsteuer Kreditorrechnungen (nur ZH/SEV, F8) → 5c § 15 Abs. 4 → 4f-5 Saldovortrag steuerpflichtig, 4f-6 automatische Guthaben-Verrechnung, 4f-7 Guthaben-Auszahlung → 4f-8 Kaution → 4f-9 Auto-Buchung (eigenes Opt-in-Flag, nicht `auto_verbuchen_aktiv`) → Phase 6 Betriebskostenabrechnung. Begründung: J2 (USt auf Guthaben/Vorauszahlung) bestimmt den Bau von 4f-5/6/7/8b und ist Steuerberater-Entscheidung; die Voranmeldung (5a) ist der stärkste Prod-Blocker steuerpflichtiger Objekte (1776 sonst ohne Ausweg, Riegel sperrt Erstattungen).

### 7.12 Stufe 4f-2a – Rücklastschrift aus camt.054 bestätigen (FINANZWIRKSAM, Nutzerentscheidungen 2026-12-11)

**Entscheidungen (C1–C9).** C1 gebucht wird nur auf Klick (`POST miet-ruecklastschrift-hinweise/<id>/bestaetigen/`), nie aus Import/Erkennung/Upload; Automatik erst 4f-9 mit eigenem Opt-in. C2 R-Codes: Gebühr vorbelegt für AM04 (keine_deckung), AC04 (konto_erloschen), MS02 (widerspruch_unberechtigt); **hart gesperrt** MD01, MD06, MD07, AG01, AM05, BE05; übrige Codes ohne Vorbelegung (Auswahl Pflicht); Liste vor Prod vom Anwalt zu bestätigen. C3 WEG-camt.054 bleibt geparkt (Upload speichert nur den pending-Log). C4 Kontoumsatz der Rückbuchung (camt.053) Pflicht, Ausweg `ohne_kontoumsatz_grund`. C5 kein Gegenkonto 13650 (Netto-Sammelgutschrift/Reject vor Settlement nicht gebaut; immer Gegenbein Bank). C6 kein Undo (`zurueckgegeben` ist Endzustand), mit Vorschau (`GET …/bestaetigen-vorschau/`). C7 Gebühr ohne `MIET_MAHNWESEN_AKTIV`-Gate, Default aus, Betrag nur bis `hinweis.gebuehr`. **C9 (Abweichung von der Architekten-Empfehlung): Das vertragsgebundene Mieter-Mandat wird bei modus=buchen und R-Code AC04/MD01/MD07 in derselben Transaktion automatisch gesperrt** (`SEPAMandat.aktiv=False`; kein Sperrdatum/-grund im Modell, nur Log/Response; Reaktivierung über `PATCH sepa-mandate/<id>/ {aktiv:true}`).

**Ablauf.** `bestaetige_hinweis` (eine Transaktion; Sperren Hinweis → Personenkonto → Kontoumsatz → Zahlung): nur aus Status `offen` (sonst 409), Ergebnis `eindeutig` (bei `mehrdeutig` Pflicht-`zahlung_id` aus den Kandidaten `in_frage`), gesperrt `betrag_abweichend`/`storniert`/`keine_lastschrift`/`doppelt` (nur Verwerfen); inzwischen manuell zurückgegebene Zahlung → Modus `nur_verknuepfen` (bucht nichts). Datum = Buchungs-/Valutadatum des Hinweises; Konten strikt im offenen Wirtschaftsjahr dieses Datums, geschlossenes WJ → harter Fehler (kein Ausweichen auf heute). Der Buchungskern `ruecklastschrift_miet_zahlung` und `belaste_ruecklastschriftgebuehr` sind **unverändert**; die Gebühr (`nicht_steuerbar`, 41941 bei Soll-Methode) wird in derselben Transaktion nach dem Kern gebucht, ein Fehler rollt alles zurück. Migration buchhaltung 0074 (nur CheckConstraint `uebernommen ⇒ uebernommen_am und ruecklastschrift_buchung`).

**Weitere Änderungen.** E-Banking-Storno des Rückbuchungs-Umsatzes bleibt abgelehnt, jetzt mit eigener Meldung „Rücklastschrift – nicht stornierbar“. Erkennung Stufe 2: gelernte Regel wird verworfen bei Ausgang zu einer Mieter-IBAN des Objekts, dessen Betrag einer Lastschrift-Zahlung des Objekts entspricht (eng gebaut; Guthaben-/Kautionsrückzahlungen per Regel bleiben unverändert).

**Offen / vor Prod.** Migration 0074 nur mit separater Freigabe; C8 Anwalt (Verzugszinsen nach Rücklastschrift rückwirkend ab 3. Werktag?, wirkt nur hinter dem Mahn-Gate); USt-Minderung im Voranmeldungszeitraum des Rücklastschrift-Datums (Ist-Versteuerung) Steuerberater; MD01 sperrt das aktive Vertragsmandat, nicht das im Hinweis genannte (fachlich bestätigen); Mandat ohne Sperrdatum/-grund (ggf. spätere Migration); echte Bankdateien (Betrag/Gebühr getrennt? Rückbuchung unter welcher IBAN?). **UI 4f-2b gebaut** (Dialog `MietRuecklastschriftBestaetigenDialog`: Vorschau, Zahlungsauswahl bei mehrdeutig ohne Vorwahl, Kontoumsatz-Picker oder Ausweg mit Begründung, Gebührenblock Default aus, Mandat-Hinweis ohne Abwahl, fester Text „kann nicht rückgängig gemacht werden“); nur mit tsc/jsdom-vitest geprüft, **nicht im Browser**. Bekannte Lücken: die Vorschau nimmt kein `datum` entgegen (ohne Hinweisdatum keine Buchungszeilen/WJ-Prüfung vorab, Fehler erst als 400 beim Buchen); die Bestätigen-Antwort nennt die Gebühren-Sollstellung nicht.

### 7.13 Stufe 4f-3 – Erstlastschrift (FRST/RCUR) Mieter (indirekt finanzwirksam, Nutzerentscheidungen 2026-12-11)

**Entscheidungen.** **Keine Vorabankündigung (Pre-Notification) im System**: keine Frist, keine Dokumentation, keine Warnung/Sperre beim Lauf (Nutzerantworten „gar keine“, „gar nicht“, „Nichts“); die Teilstufe 4f-3b des Entwurfs entfällt. FRST bleibt nach Rückgabe einer Erstlastschrift (C6); neue Mieter-Mandate starten als FRST, Bestandsmandate mit RCUR werden nicht migriert (C11); die **IBAN eines Mieter-Mandats bleibt auch nach einem Vor-Einzug änderbar** (C12, Abweichung von der Empfehlung); 36-Monats-Verfall als Ausschluss (C10); nur SEPA-Core, kein B2B (C9).

**Logik.** Wirksame Sequenz **abgeleitet, nicht gespeichert**: `RCUR`, wenn unter genau diesem Mandat eine aktive Lastschrift-`MietZahlung` existiert (neues Feld `MietZahlung.sepa_mandat`, Migration buchhaltung 0075 mit Rückbefüllung über `lauf.positionen`; nicht auffindbar → NULL, konservativ), sonst `sequence_type or 'FRST'`. `SEPAMandat.sequence_type` wird nie automatisch umgeschrieben. Der FRST-Ausschluss aus 4c entfällt (Konstante `GRUND_FRST` bleibt für alte Lauf-JSONs); Positionen tragen `seq_typ` FRST/RCUR; der pain.008-Generator gruppiert schon je Sequenz (eigener `PmtInf`-Block), WEG-Dateien (`sepa_lastschrift.py`, `auto_pipeline_service.py`, `sepa_fristen_service.py`) sind unverändert. Neuer Ausschlussgrund `mandat_verfallen`: es gab einen aktiven Einzug und der jüngste liegt > 36 Monate vor dem Einzugsdatum (genau 36 Monate noch zulässig; Mandate ohne Vor-Einzug nie verfallen).

**Risiken / offen.** Bisher als FRST/leer ausgeschlossene Verträge werden ab dem nächsten Lauf **eingezogen und gebucht** (inkl. aufgelaufener Reste): vorher Kandidatenvorschau auf Test prüfen. Frist FRST rechtlich/bankseitig ungeklärt (EPC-Rulebook 2016: FRST optional, D-1 bei Core) – ersten FRST-Lauf auf Test mit der Bank abstimmen. Neue IBAN unter Mandat mit Vor-Einzug geht als RCUR raus (C12). Bank-Reject einer Lastschrift vor Settlement ohne camt.054 lässt die Zahlung aktiv (nächster Einzug RCUR). **Fristwarnung** `SEPA_MIET_VORLAUF_BD` (Einzugsdatum in der Vergangenheit/zu kurzer Vorlauf) bewusst nicht gebaut (Folgepunkt; schließt die Lücke „Einzugsdatum Vergangenheit wird rückdatiert verbucht“). Migration 0075 nur mit separater Freigabe. Prod-Bestand (Mieter-Mandate/Miet-Läufe auf .50) unbekannt, Zählabfragen nicht ausgeführt. Nebenbefund (nicht angefasst): `CreDtTm` im XML ist das Fälligkeitsdatum (WEG und Miete). UI nur mit tsc/jsdom-vitest geprüft.

### 7.14 Stufe 4f-4 – Saldovortrag Mieter, steuerfreie Verträge (finanzwirksam, Nutzerentscheidungen 2026-12-12)

**J4 aufgehoben** für steuerfreie Verträge (kein USt-Flag am Mietvertrag); steuerpflichtige Verträge bleiben gesperrt (kommt mit 4f-5, hängt an J2).

**Entscheidungen.** D1 Objektmethode: Ist-Objekt nur Nebenbuch, Erlös (41500/41600, `ust_frei_4_12`) erst bei Zahlung; Soll-Objekt Buchung Personenkonto an 90080 (BA 99, ohne Steuerschlüssel). D3 Tilgung älteste zuerst (Stufe Hauptforderung). D4 kein SEPA-Einzug. D5 kein Mahnen/Verzinsen, im Mahnschreiben nur Info-Zeile. D6 **kein Guthaben-Vortrag**. D7 nur Einzelerfassung, **kein CSV-Import**. D8 Stichtag = Monatserster, danach Sperre für Mietperioden davor; Vortrag nur ohne Miet-Sollstellung vor dem Stichtag. D9 beendete Verträge zugelassen. D2 (nicht gefragt, Standard): Miete (BA 015) und NK-Vorauszahlung (016) getrennt, NK optional.

**Umsetzung.** `MietSollstellung(typ='saldovortrag')` mit Migration buchhaltung 0076 (Typ, `vortrag_referenz`, höchstens ein aktiver Vortrag je Vertrag, Check steuerfrei/ohne Lauf), Service `miet_saldovortrag_service` (Vorschau, Anlage, Abstimmung), REST `miet-saldovortraege` (Liste mit Abstimmung, `vorschau/`, Anlage), Storno über den vorhandenen Sollstellungs-Storno (nur ohne zugeordnete Zahlung). Aktiver Vortrag sperrt `Mietvertrag.umsatzsteuer_option` und `Objekt.versteuerung`/`umsatzsteuer_pflichtig`. Folgestellen angepasst (Tilgung, Kontoauszug, Mahnwesen-Info-Zeile, OP-CSV mit Spalte „Typ“). Der WEG-Saldovortrag (`saldovortrag_service`, WEG-Endpunkt) ist unverändert, durch einen neuen Charakterisierungstest (vorher fehlte ein positiver Test) abgesichert; Mieter bleiben am WEG-Endpunkt gesperrt. UI: Dialog mit Pflicht-Vorschau im Mieterkonto, Storno mit Grund, Abstimmungsbox je Objekt.

**Risiken / offen.** Bei Ist entsteht der Erlös erst bei Zahlung: hat das Altsystem offene Mieten schon als Erlös gebucht, wird er **doppelt** erfasst (Steuerberater klären; Abstimmung der Summen gegen das Altsystem vor Prod durch Patrik). Steuerlich unklar: Kz 48/Voranmeldung im Zahlungsmonat, Zuflussjahr Anlage V/EÜR, früher steuerpflichtiger Vertrag. Verzugszinsen auf Altbeträge (Anwalt) und Lastschrift-Mandatsumfang ungeklärt, daher gesperrt. Mahnwesen-Kündigungsschwelle unterschätzt den Rückstand (Vortrag zählt nicht mit), vor `MIET_MAHNWESEN_AKTIV` zu entscheiden. Kein Rollenmodell (nur `IsAuthenticated`, `erstellt_von` protokolliert). Freitext `text` wirkt nur auf den Buchungstext der Soll-Methode (kein Modellfeld). Nebenbefund (eigener Fix): `erfasse_miet_zahlung` akzeptiert jedes Sachkonto des Objekts als „Bank“. Migration 0076 nur mit separater Freigabe; vor Go-Live `kontenrahmen_miete_nachziehen --dry-run` (90080/41500/41600 im WJ des Stichtags). UI nur mit tsc/jsdom-vitest geprüft.

### 7.15 Phase 5a – USt-Voranmeldung Mieter (Nutzerentscheidungen 2026-12-13; 5a-1 und 5a-2 gebaut, 5a-3 (J2) wartet auf Steuerberater, 5a-4 UI gebaut)

**Entscheidungen.** E1 Voranmeldung **je Objekt** (Mehrfachauswahl nur als Summe; kein Steuerpflichtigen-Modell, die Auswertung ist ein Beitrag zur UStVA des Unternehmers). E2 **Auswertung + CSV + Druckansicht, kein ELSTER** (beantwortet Frage 5 in § 10). E3 Die Verwaltung zahlt die USt vom Objektkonto, daher wird der Zahlungsweg ans Finanzamt gebaut (5a-2). E4 J2: **vorerst Status quo** (USt erst bei Verrechnung) mit Hinweisblock in der Auswertung; die Umsetzung (Option D: Monatsend-Abgrenzung in der Voranmeldung mit Kennzeichen je Zahlung und Abgrenzungskonto) wartet auf den Steuerberater (5a-3, nicht gebaut). E5 **harte Sperre** (abweichend von der Empfehlung): In einen verbuchten Voranmeldungszeitraum eines Objekts wird nichts Steuerrelevantes mehr gebucht; Berichtigung = Voranmeldung stornieren, nachbuchen, neu verbuchen (Kz 10). E6 nach gebuchten Cent-Werten, keine automatische Rundungsbuchung. E7 Riegel verstärken (Ausgänge auf 1776/1576 in ZH/SEV gesperrt, 1780 in beide Richtungen nur über den Finanzamt-Pfad). E8 5a-2 jetzt bauen (Vorsteuerzeile generisch, bis 5b immer 0), Prod je Objekt erst mit 5b oder bei Objekten ohne Vorsteuer. E9 Zeitraum (Monat/Quartal) je Verbuchung, Überschneidungen gesperrt. E10 Konto 1780 gleicht je Wirtschaftsjahr nicht von allein aus; abgestimmt wird über den offenen Posten je Zeitraum.

**5a-1 gebaut (nur lesend, keine Migration, keine Buchung).** Service `ust_voranmeldung_service.werte_aus` (Kz 81, 86, 35/36, 48 inkl. „davon Saldovortrag“, 66 = 0 mit Hinweis, 83 nur als Beitrag des Objekts), Abstimmungen 1–5 (USt je Satz, 1776 ohne Schlüssel = Fehler, Herkunft, Nebenbuchabgleich Soll/Ist, Entwürfe), J2-Hinweisblock inkl. Soll-Lücke (Zahlung vor Leistungsbeginn), REST `ust-voranmeldungen/auswertung/` und `auswertung-export/` (CSV). Stornos saldieren sich über die Gegenbuchung (Haben +, Soll −); nicht mit `exclude(status='storniert')` filtern.

**5a-2 gebaut (bucht; Migrationen 0077 Schema + 0078 BA 045/046, nur nach Freigabe auf Prod).** `UStVoranmeldung` (je Objekt und Zeitraum Monat/Quartal; Snapshot der Auswertung, `zahllast`, Hash der Vorschau, Berichtigung = Kz 10 mit `ersetzt`), `Buchung.ust_voranmeldung`, `UStFinanzamtZahlung`. **Verbuchen** nur auf Nutzeraktion: Vorschau mit Hash ist Pflicht (veralteter Hash, Überschneidung, bereits verbucht = 409); Voraussetzungen: ZH/SEV mit `umsatzsteuer_pflichtig`, Zeitraum abgelaufen, **nur die Abstimmungen 2 und 5 sperren** (4a/4b, 1, 6 nicht), Wirtschaftsjahr offen, Konten 1776/1780 strikt im WJ. Buchungssatz Soll 1776 / Haben 1780 = gebuchte USt des Zeitraums (negativ: Beine getauscht, 0: Nullmeldung ohne Buchung), Datum = Zeitraumende, BA 045; Vorsteuer Soll 1780 / Haben 1576 generisch (bis 5b immer 0). Keine Auto-Rundung (E6). **Storno** mit Pflichtgrund: Gegenbuchungen zum Originaldatum; **Berichtigung** = stornieren, nachbuchen, neu verbuchen (`berichtigung=True`) oder atomar `berichtigen/`. **Harte Sperre (E5):** `Buchung.save`/`bulk_create` lehnen die Neuanlage steuerrelevanter Buchungen (Schlüssel `ust_pflichtig`/`ust_frei_4_12` oder Konto 1776/1576) in einen verbuchten Zeitraum des Objekts mit 400 ab (auch Entwürfe); Verrechnungsbuchungen der VA sind ausgenommen und gegen generischen Storno/PUT/DELETE geschützt; `ust_voranmeldung` im `BuchungSerializer` read-only; globaler DRF-Exception-Handler (nur diese Fehlerklasse → 400). **Zahlweg Finanzamt:** E-Banking-Zweig `buchungs_typ='ust_finanzamt'`, Service `verbuche_finanzamt_zahlung` (Zahlung Soll 1780 / Haben Bank, Erstattung umgekehrt, BA 046, Teilzahlung erlaubt, Betrag ≤ offener Betrag, Richtung muss passen, Säumniszuschläge nicht auf 1780), eigener Storno (E-Banking-Storno umgeleitet); offener Posten je Zeitraum = Zahllast − aktive Zahlungen (E10: 1780 je WJ nicht ausgeglichen). **Riegel (E7):** in ZH/SEV sind 1776/1576/1780 im Sachkonto-Weg in beide Richtungen gesperrt (unabhängig von `direktes_buchen`), nie gelernt, Regeln/KI-Vorschläge darauf verworfen; `test_miet_zahlung_riegel.py` (Ausgang auf 1776) bewusst angepasst. WEG unverändert (Charakterisierungstests).

**5a-4 UI gebaut.** Seite „USt-Voranmeldung“ (`/buchhaltung/ust-voranmeldung`, Sidebar, nur ZH/SEV): Auswertung mit Kennzahlen, Abstimmungen, J2-Block, Fragen an den Steuerberater, CSV, Druck; Verbuchen nur über Vorschau-Dialog mit Bestätigung (409 lädt die Vorschau neu); Liste mit Storno, Berichtigung, Finanzamt-Zahlungen. E-Banking: Buchungsart „USt-Zahlung/Erstattung Finanzamt“ nur für ZH/SEV; 1776/1576/1780 dort nicht mehr als Sachkonto wählbar. Nur in jsdom geprüft (Druckansicht, CSV-Download, Optik im Browser offen). Backend-Wunsch: die Vorschau einer bereits verbuchten Voranmeldung meldet „bereits verbucht“ als Hindernis, der Berichtigen-Dialog kann deshalb nicht auf `verbuchbar` prüfen. Nebenbefund: `Sollstellungen.tsx` und `Buchungsjournal.tsx` zeigen den Backend-Text einer Zeitraumsperre (400) nicht lesbar an.

**Offen nach 5a-2.** Manuelle Journalbuchung (`POST /buchungen/`) kann 1780 weiterhin direkt bebuchen (kein Bankweg, nicht Teil des Riegels); Finanzamt-Zahlung hat keine Untergrenze für das Umsatzdatum; Storno einer VA mit aktiven Zahlungen bleibt erlaubt (nur Hinweis); Parallelität: Objektzeilensperre serialisiert Verbuchen/Storno/Zahlung, nicht gegen gleichzeitig committete Buchungen (fällt über Abstimmung 6 auf); Vorsteuer bis 5b nicht erfasst (Zahllast zu hoch bei Vorsteuerabzug, E8); Prod: Konten 1780 (und 1576) müssen in den WJ der Objekte vorhanden sein; keine Rollenprüfung (IsAuthenticated).

**Offen / Steuerberater.** J2 (USt auf Guthaben/Vorauszahlung, auch Soll-Lücke); S1 Kz 48 für Saldovortrag-Altbestand im Zahlungsmonat; S2 Storno einer Sollstellung im aktuellen oder Ursprungszeitraum; S3 USt-Minderung bei Rücklastschrift im Zeitraum des Rücklastschrift-Datums; S4 Ist-USt bei Lastschrift zur Fälligkeit (J10); S5 Nebenforderungen nicht steuerbar (M15); S6 steuerfreie Umsätze von Objekten „ohne Steuer“ desselben Unternehmers in Kz 48; Zuflussjahr; Rundungskonto/-grenze; Nachmeldungen in den Folgezeitraum. Kz-Nummern und Abrundung auf volle Euro noch nicht gegen das UStVA-Formular des Anmeldejahres geprüft. USt-Konto fest 1776 plus `MietSollstellungPosition.ust_konto`. Ohne Steuerberater baubar: 5a-1, 5a-2 (mit vorläufigem E6), 5a-4. **5a-2 geplant:** Migration 0077 (Modelle `UStVoranmeldung`, `UStFinanzamtZahlung`, `Buchung.ust_voranmeldung`) und 0078 (Buchungsarten 045/046), Verbuchen/Storno/Berichtigung mit Vorschau-Hash, Sperre, E-Banking-Zweig `ust_finanzamt`, Riegel-Verstärkung (ändert `test_miet_zahlung_riegel.py:313-318`). Migrationen nur mit separater Freigabe.

### 7.16 Phase 5b – Vorsteuer auf Eingangsrechnungen ZH/SEV (Nutzerentscheidungen 2026-12-14; 5b-1 bis 5b-3 gebaut)

**Entscheidungen.** F2 Freigabe (Phase 1) bei Vorsteuer sofort **festgeschrieben** (WEG/Altbestand bleibt Entwurf). F4 gemischte Objekte: Pflichtwahl `voll`/`nicht`, `voll` nur wenn der Kostenverursacher eine Einheit mit steuerpflichtigem Vertrag ist, Gemeinkosten `nicht` mit Hinweis „Aufteilung offen (5c)“. F7 neuer Freigabe-Storno nur für unbezahlte Rechnungen, Originaldatum; Lieferantenkorrekturen als Gutschrift. Übrige Punkte wie empfohlen: Steuerschlüssel `vorsteuer` nur am 1576-Bein (F3), Journalbuchung auf 1576 in ZH/SEV gesperrt (F9), mehrere Sätze nur über Splits (F11), USt laut Rechnung mit harter Prüfung brutto = netto + ust und Warnung ab 0,05 € (F12), WKZ/Direktaufwand ohne Vorsteuer nur mit Hinweis (F14), Pflichtangaben bei Freigabe (F15), Abstimmung 7a sperrt (F17); vorläufig bis Steuerberater: Skonto-Korrektur automatisch (F5), Ausbuchung/Vortrag für Rechnungen mit Vorsteuer gesperrt (F8q), Anzahlungen nur Warnung (F6), Altrechnungen nicht nachgezogen (F16).

**Umsetzung.** Migrationen rechnungen 0030 (`Rechnung.ust_betrag`, `vorsteuer_kz` ''|voll|nicht als Snapshot bei Freigabe, `vorsteuer_betrag`, Split-USt, Constraints) und buchhaltung 0079 (`Buchung.eingangsrechnung`, `steuer_kz='vorsteuer'` nur mit Rechnung). Freigabe bei `voll`: Soll 15900 netto / Haben Kreditor und je Steuersatz Soll 1576 / Haben Kreditor (festgeschrieben, gleiche Belegnummer); Bezahlen bucht den Aufwand netto, Skonto wird in Netto und Vorsteuer geteilt (§ 17, Zahlungsdatum); Gutschrift vertauscht die Beine; für `''`/`nicht`/WEG byte-gleich (F8-Charakterisierungstests). Freigabe-Storno `storniere_rechnung_freigabe` (nur `voll`, unbezahlt, Gegenbuchungen zum Originaldatum, atomar), Guards gegen generischen Storno/PUT/DELETE auf diesen Buchungen, Splits ab Freigabe fest. Anbindung an 5a: Kz 66 = Vorsteuer aus 1576-Beinen mit Schlüssel `vorsteuer`, Kz 83 = USt − Kz 66, Verbuchen bucht Soll 1780 / Haben 1576; neue Abstimmungen 7a (1576 ohne Schlüssel = Fehler, sperrt das Verbuchen), 7b/7c Warnungen, 7d Hinweis; Zeitraumsperre E5 gilt auch für Freigabe, Skonto und Storno. UI: Erfassung (USt-Betrag, Abzug voll/nicht, Split-USt, Kleinbetragsvorschlag), Freigabe-Dialog mit Buchungsvorschau, Freigabe-Storno, Kz 66/Abstimmung 7 auf der Voranmeldungsseite.

**Offen / Steuerberater.** F1 Zeitpunkt des Vorsteuerabzugs (Rechnungsdatum bzw. gewähltes Freigabedatum; Ist-Versteuerung nur Umsatzseite?); F4 Abzug in gemischten Objekten konservativ unterlassen und später berichtigen, Leerstand; F5 Skonto-Korrektur; F6 Anzahlungen (§ 15 Abs. 1 Nr. 1 S. 3); F8q Ausbuchung § 17 Abs. 2 Nr. 1; F10 Beginn/Wechsel der USt-Pflicht (§ 15a); F13 Kleinbetragsrechnung; F16 Altbestand nacherfassen. Technisch offen: manuelle Journalbuchung auf 1780 (nicht gesperrt, fließt nicht in Auswertung/offenen Betrag); 7d erscheint als Status „ok“ mit Hinweistext; Legacy-Freigabe im Prüffall-Dialog ohne Vorsteuer-Dialog (liefert 400-Text); `erfassen` prüft Split-Satz nicht auf 0–100 und die Split-USt-Summe erst bei der Freigabe; `splits_speichern` löscht vor der Konto-Prüfung; Reparatur-Command gibt vorab erfasste `voll`-Rechnungen ohne OP regulär mit Vorsteuer frei; Prod: Migrationen rechnungen 0030/buchhaltung 0079 nur mit separater Freigabe, Konto 1576 muss in den WJ der Objekte vorhanden sein, Vorsteuer in Zeiträumen vor dem Deploy ist unvollständig, 5a-2 für Objekte mit Vorsteuer erst nach 5b auf Prod nutzen.

### 7.17 Phase 5c – Vorsteuer-Aufteilung gemischt genutzter Objekte (Nutzerentscheidungen B1–B10 2026-12; 5c-0 bis 5c-5 gebaut, „anteilig“ per Flag gesperrt)

**Entscheidungen.** Variante C: vorläufige Jahresquote bei Freigabe, festgeschrieben anteilig gebucht, am Jahresende Jahresausgleich mit der Endquote (Berichtigung 1576 ↔ Aufwandskonto zum 31.12.). `anteilig` gibt es nur für Gemeinkosten (ohne Kostenverursacher) in gemischt genutzten Objekten (≥ 1 Einheit steuerpflichtig, ≥ 1 nicht), nur bei eingeschaltetem Flag `VORSTEUER_ANTEILIG_AKTIV` (Standard aus) und nur mit aktivem vorläufigem `VorsteuerSchluessel` des Buchungsjahres; die Quote setzt immer der Server (Snapshot an der Rechnung), nie der Client. B1 (Korrektur zu 5b): `voll` nur, wenn die Kostenverursacher-Einheit einen aktiven Vertrag mit USt-Option hat; Gemeinkosten `voll` nur, wenn alle Einheiten steuerpflichtig vermietet sind; Leerstand = steuerfrei. Abziehbar je Position ROUND_DOWN (auch bei Gutschrift, symmetrisch auf den Absolutbetrag — Stufe 5c-6a; die 1576-Beine von Rechnung und Gutschrift gleicher Höhe saldieren exakt 0), nur die Skonto-Korrektur ROUND_UP; der nicht abziehbare Anteil bleibt auf demselben Aufwandskonto.

**Umsetzung.** 5c-0 Regeln gemischt/Leerstand. 5c-1 `VorsteuerSchluessel` (versioniert, auto = Fläche × Tage mit Leerstand nur im Nenner, manuell mit Begründung ≥ 20 Zeichen, endgültig erst nach Jahresende, Flag aus ⇒ nur Quote 0,00; Migration buchhaltung 0080) + REST `/api/v1/vorsteuer-schluessel/`. 5c-2 Freigabe/Zahlung/Skonto/Gutschrift/Storno anteilig (Migration rechnungen 0031: `vorsteuer_quote`, `vorsteuer_schluessel`, Split.`vorsteuer_abziehbar`; Abzug nach Freigabe gesperrt). 5c-3 Voranmeldung: Abstimmung 7e (Quote-Plausibilität), 7f (Jahresausgleich-Hinweis), Gemeinkosten-Hinweis, Kz-66-Text. 5c-4 Jahresausgleich: Modelle `VorsteuerAusgleich`/`-Position`, `Buchung.vorsteuer_ausgleich`, Buchungsart 047 „VST-BER“ (Storno 098), Migrationen buchhaltung 0081/0082; Berechnung je Bewegung mit derselben Buchungsfunktion für Soll und Ist (rundungsunabhängig), Bündel je Aufwandskonto × Steuersatz, Beleg `VSTA-J-Objekt-NN`, Vorschau-Hash, Hindernisse H2–H12; Verbuchen/Storno atomar unter Objektsperre; E5-Zeitraumsperre ohne Ausnahme (Weg: Voranmeldung stornieren → Ausgleich → Voranmeldung als Berichtigung); ein Nullausgleich erzeugt keine Buchung und braucht weder E5- noch WJ-Prüfung (Review-Auflage W2); Sperren nur bei `anteilig` und aktivem Ausgleich (Freigabe, Skonto-Zahlung, Freigabe-Storno, endgültiger Schlüssel, Ausgleichsbeine nur über den Ausgleich stornierbar, Netz in `Buchung.save`/`bulk_create`); Freigabe-Storno sperrt die Objektzeile (Race-Schutz auch für `voll`); Voranmeldung: Ausgleichsbeine in Kz 66, Abstimmung 7g (Hauptbuch = Nebenbuch, nur Warnung). REST `/api/v1/vorsteuer-ausgleiche/` (Liste, Detail, Vorschau, Verbuchen, Stornieren; nicht an das Flag gebunden). 5c-5 UI: Option „anteilig“ in Erfassung/Freigabe/Liste, Seite „Vorsteuer-Aufteilung“ (Schlüssel und Jahresausgleich), Voranmeldung 7e–7g.

**Offen / Steuerberater (nichts davon prod-fest, `anteilig` bleibt gesperrt).** A1–A13: Schlüsselwahl (Fläche/Umsatz), direkte vs. gemeinsame Zuordnung, Flächenmaß, Leerstand/Verwendungsabsicht, § 15a/Großmaßnahmen, vorläufige Quote + Endberichtigung, Quote bei Skonto/Gutschrift/Storno (§ 17; A7 inkonsistent: Skonto mit Endquote des Ursprungsjahres, Gutschrift mit Quote des Gutschriftjahres), Ort der Endberichtigung (Dezember-/Q4-Voranmeldung, A8), Bagatellgrenze (A9), Teiloption (A10), Nachholung der 5b-„nicht“-Rechnungen (A11), Abrunden (A12), Quote bei Nachläufer-Skonto (A13). Neu aus dem Review: S1 Berichtigung und Abflussprinzip (§ 21 EStG) für die Überschussrechnung, S2 Quote bei Leistung in J / Eingang in J+1, S3 Umlagefähigkeit des nicht abziehbaren Anteils gegenüber steuerfreien Mietern und Ausgleich nach der Betriebskostenabrechnung, S4 Nullausgleich als Nachweis (§ 22 UStG). Nutzerentscheidung W2 (Rundung der Gutschrift) getroffen: symmetrisch ROUND_DOWN, umgesetzt in Stufe 5c-6a.

**Technisch offen.** Rechte nur `IsAuthenticated` (keine Rollenprüfung, kein Objekt-Scoping, wie UStVA/Schlüssel); Freigabe-Buchungsdatum ist standardmäßig das Rechnungsdatum, eine Freigabe `anteilig` nach verbuchtem Ausgleich J braucht ein Buchungsdatum ab 1.1.J+1 (UI bietet kein Buchungsdatum an); Quote 0 erzeugt kein 1576-Bein, dort schützt nur der Service-Guard; 7g erscheint in jeder ZH/SEV-Voranmeldung (CSV eine Zeile mehr); Periodenverschiebung des Aufwands bei unbezahlten Rechnungen (relevant für Phase 6); manuelle Pfade auf 1576/1780 (Kontoumsatz-buchen, Kreditor-Ausbuchung Gegenkonto, Dialogbuchhaltung) noch nicht überall gesperrt. Prod: Migrationen rechnungen 0031 und buchhaltung 0080–0082 nur mit separater Freigabe, Rückwärts-Migration unmöglich sobald Daten existieren; 5b und 5c gemeinsam nach Prod, nur mit Flag aus.

### 7.18 Stufe 4f-5 – Saldovortrag Mieter, steuerpflichtige Verträge (4f-5a Backend, 4f-5b UI gebaut; Schalter `MIET_SALDOVORTRAG_UST_AKTIV` standardmäßig AUS)

**Einordnung (Architekt).** Der Vortrag ist eine Altforderung aus bereits erbrachten Leistungen, kein neuer Umsatz (Steuersubjekt ist der Vermieter). Behandlung nach `Objekt.versteuerung`: **Ist** (`vortrag_ust_behandlung='bei_zahlung'`) – Anlage ohne USt-Buchung, die USt entsteht bei Zahlung im Zahlungsmonat (Satz der Position, anteilig, Restregel; Kz 81/86/35/36 plus Zeile „davon Saldovortrag“); **Soll** (`'bereits_versteuert'`) – nur Brutto auf 90080, 1776 unberührt, keine Kennzahl. Eingabe brutto je Position plus ein Satz je Vortrag; USt = brutto × Satz/(100+Satz) (HALF_UP), optional abweichend je Position (Toleranz 0,10 €, USt ≤ brutto × Satz/100, Warnung). Pflichtbestätigung je Vortrag, gebunden an die Behandlung (`bestaetigung_behandlung`), Zeitpunkt in `vortrag_ust_bestaetigt_am`. Guthaben-Vorträge und Mischsätze bleiben gesperrt. Zahlungen mit Datum vor dem Stichtag tilgen einen steuerpflichtigen Vortrag nicht (steuerfreie Vorträge unverändert).

**Umsetzung.** Migration buchhaltung 0083 (Feld `vortrag_ust_behandlung`, `vortrag_ust_bestaetigt_am`; Constraints `ck_miet_ss_saldovortrag_ust` ersetzt `..._steuerfrei`, `ck_miet_ss_nebenford_ohne_ust_lauf` für Saldovortrag gelockert; additiv, Rückweg scheitert sobald ein steuerpflichtiger Vortrag existiert). Service `miet_saldovortrag_service`, Zahlungszweig `_buche_ist_zuordnung`, Voranmeldung (Abstimmung 4a schließt Soll-Vorträge aus, „davon“-Zeile je Satz nur bei vorhandenen Vorträgen, S7, Abstimmung 1 warnt bei Override-Abweichung statt Fehler, J2-Block ohne Soll-Vorträge), REST `miet-saldovortraege` (neue Eingabe-/Ausgabefelder, `ust_vortrag_aktiv`). UI: Dialog im Mieterkonto (Vorschau mit Brutto/Netto/USt, Warnungen, Pflicht-Checkbox), Label „Saldovortrag (inkl. x % USt)“, Abstimmungsbox, Voranmeldungszeile.

**Offen / Steuerberater (blockiert nur das Einschalten).** SB1 (Ist: USt bei Zahlung im Zahlungsmonat, Satz zum Leistungszeitpunkt, anteilig), SB2 (Soll: keine erneute USt, § 17 Abs. 2 Nr. 1 bei Uneinbringlichkeit – nicht gebaut), S7 (Zeile „davon Saldovortrag“ in Kz 81/86), SB4/J2 (Guthaben-Vortrag), SB5 (Mischsätze 16/5 % 2020), SB6 (Ist-Objekt mit bereits angemeldeter USt, Wechsel der Versteuerungsart, Option im Altzeitraum). **Nutzerentscheidung offen:** Soll die Sperre „Zahlung vor Stichtag tilgt den Vortrag nicht“ auch für steuerfreie 4f-4-Vorträge gelten (Verhaltensänderung)? **Prod:** Migration 0083 nur mit separater Freigabe (nach dem ersten steuerpflichtigen Vortrag praktisch nicht rücknehmbar); Schalter je Instanz erst nach SB1/SB2/S7; vorher Abgleich der Vortragssummen (brutto, USt je Satz) mit Altsystem und letzter Voranmeldung sowie `kontenrahmen_miete_nachziehen --dry-run` (1776/41500/41600/90080 im Wirtschaftsjahr des Stichtags). Texte „Saldovortrag bei steuerfreien Verträgen“ in `mieterkonto.ts`/`Mietlauf.tsx` sind veraltet (nicht angepasst).

### 7.19 Stufe 4f-8 – Mietkaution (1650, § 551 BGB; 4f-8a Backend-Kern, 4f-8b Zinsen/Rückzahlung/Verrechnung, 4f-8c UI gebaut; Schalter `MIET_KAUTION_AKTIV` standardmäßig AUS)

**Entscheidungen (Nutzer N1–N16, alle wie vom Architekten empfohlen; Konto 1650 bestätigt).** Eigenes Nebenbuch statt Sollstellungstyp: `MietKaution` (je Mietvertrag; `soll_betrag` führend, `Mietvertrag.kaution` nur Spiegel, nach Anlage per Serializer gesperrt), `MietKautionRate` (nur Rückstandsanzeige, nicht mahnbar, kein SEPA), `MietKautionBewegung` (eingang, eroeffnung, zins, verrechnung, rueckzahlung, storno; Bestand = Summe, nie negativ). 1650 ist Sammelkonto je Objekt, das Nebenbuch je Vertrag ist die Wahrheit; Kautionsbank als Sammel-Treuhandkonto (Sachkonto 18100, Einzelkonten nur als IBAN/Text), nur Barkautionen sind buchungsrelevant (Bürgschaft/Versicherung/Sparbuch = Stammdaten mit Status). Kein Sachkonten-Saldovortrag: Bestand über alle Wirtschaftsjahre, Abstimmung K1 (Hauptbuch 1650 = Nebenbuch, Fehler), K2 (Bank-Hinweis), K3 (Verrechnung ohne Zahlung, Fehler); Altbestand per Eröffnung (Soll 90000 / Haben 1650, Vorschau-Hash, Pflichtbestätigung).

**Buchungen.** Eingang Soll Bank / Haben 1650 (BA 048), Zins Soll Bank / Haben 1650 (049, netto; Sammelverteilung nach Bestand × Tage, Restcent nach größtem Rest), Rückzahlung Soll 1650 / Haben Bank (057), Eröffnung (059), Storno BA 098. Kein Steuerschlüssel, kein Personenkonto-Bein; jede 1650-Buchung trägt `Buchung.miet_kaution_bewegung`. **Ausnahme Verrechnung (Abweichung von N4, Review-Befund):** Kopf Soll 1650 / Haben Personenkonto (BA 058) über die Tilgungs-Engine (`MietZahlung.quelle='kaution'`), sonst wäre der Beleg einseitig; enge Netz-Ausnahme. Verrechnung nur in Phase „Abrechnung“, nur gegen **fällige** Miet-Sollstellungen; Storno atomar. Split eines Umsatzes in Kautions- und Mietanteil (Summe exakt, Storno nur gemeinsam). Erkennung nur als Hinweis „Verwendungszweck nennt Kaution“ (nie Vorauswahl, nie lernen, nie automatisch).

**Riegel (ohne Schalter sofort wirksam).** 1650 in ZH/SEV nur über den Kautionsservice: Netz in `Buchung.save`/`bulk_create` (auch bei Kontoänderung bestehender Buchungen; `QuerySet.update` bleibt dokumentierte Lücke), lesbare 400 in E-Banking-Sachkontoweg, Journal, Dialogbuchhaltung, Kontoumsatz-buchen, Kreditor-Ausbuchung, Bankabgang, Mietzahlung; gelernte Regeln/KI-Vorschläge auf 1650 werden verworfen, ebenso Regeln bei Ausgängen an Mieter-IBAN mit Kautionsbestand oder Stichwort „Kaution“ (schließt die Lücke aus 4b). Bankkonto nur über Positivliste (18xxx, 16000) und IBAN-Bindung der Anlage; Kontoumsatz wird in `ebanking verbuche` gesperrt. Tilgung und OP-Liste filtern defensiv auf bekannte Sollstellungstypen. Sperrreihenfolge Objekt (no_key) → Kaution → Personenkonto → Kontoumsatz → Sollstellungen (dabei in Zahlung, Lastschrift, Sollstellung anlegen/stornieren angepasst; Belegnummernvergabe `no_key`).

**Umsetzung.** Migrationen buchhaltung 0084 (Modelle, FK, `MietZahlung.quelle`), 0085 (BA 048/049/057/058/059, überschreibt nichts Fremdes, bricht bei Kollision ab), 0086 (Split-Feld, Constraints). Services `miet_kaution_service`/`_zins_`/`_verrechnung_`/`_split_`/`_sperre_service`, REST `/api/v1/miet-kautionen/`, E-Banking-Zweig `buchungs_typ='mietkaution'`. UI: Karte „Kaution“ am Mieterkonto, Dialoge mit Pflicht-Vorschau, Mietvertrag-Stammdaten, E-Banking-Art, Seite „Mietkautionen“ (`/buchhaltung/mietkautionen`, nur ZH/SEV) mit K1–K3 und CSV; 1650 nirgends als Sachkonto wählbar. Architekt-Reviews 4f-8a (B1/B2, W1–W7) und 4f-8b (Blocker Verrechnungs-Kopf, W2–W5) umgesetzt. Schalter `MIET_KAUTION_VERRECHNUNG_UST_AKTIV` (aus) sperrt die Verrechnung bei steuerpflichtigen Verträgen bis zur Antwort SB2 (Fragenliste Q45).

**Offen.** Steuerberater: Q44–Q50 (Kaution-SB1–SB7, v. a. SB2). Anwalt: RA1–RA8 (RA1/RA2 sperren das Einschalten). Nutzerentscheidungen offen: (a) Zinsen nach Abschluss/Auszug (heute: für abgeschlossene Kaution nicht buchbar, eine Sammelverteilung mit solcher Kaution im Zeitraum bricht hart ab); (b) Verrechnung nur gegen fällige Posten (Systemannahme, RA2/RA3); (c) Ausnahme N4 bei der Verrechnung. Nicht modelliert: § 566a, Wiederauffüllung, mehrere Kautionsformen je Vertrag, Kautionsverzug, Einbehalt für Schäden/BK (braucht die fehlende manuelle Einzel-Sollstellung), Sachkonten-Vortrag (eigenes Projekt). Technisch: Rechte nur `IsAuthenticated`; `KontoumsatzViewSet.buchen` (Alt-FieldError) nur abgesichert; Thread-Tests für Mahnwesen/Saldovortrag/Verzugszins/Voranmeldung-Sperrreihenfolge fehlen (nur Code-Analyse); UI nur jsdom, nie im Browser; Backend-Wünsche: Storno-/Phasen-Vorschau, § 551-Warnungen aus Formularwerten, `hat_mietkaution` am Vertrag. **Prod:** Migrationen 0084–0086 nur mit separater Freigabe (nach der ersten Kautionsbuchung praktisch nicht rücknehmbar); vorher Zählabfragen (1650 in ZH/SEV = 0, BA 048/049/057/058/059 frei), `kontenrahmen_miete_nachziehen --dry-run` (1650/18100/90000), Altbestands-Abgleich Kautionen gegen Altsystem/Bank durch Patrik; Schalter je Instanz erst nach RA1/RA2; die Erkennungs-Riegel (Regeln auf 1650, Ausgang an Mieter mit Kaution) wirken sofort auch bei ausgeschaltetem Schalter.

### 7.20 Stufe 4f-9 – Auto-Buchung Mieterzahlungen (eigenes Opt-in; 4f-9a Probelauf, 4f-9b scharf/Prüfliste/Rückgängig, 4f-9c UI gebaut; Schalter `MIET_AUTOBUCHUNG_AKTIV` standardmäßig AUS)

**Zuschnitt.** Die Erkennung (4b) bucht für Mieter weiterhin nie (Status `vorschlag`, Konfidenz nie 1,00, kein Lernen; Stufe-2-Sperre unverändert). Die Auto-Buchung ist ein **eigener, nachgelagerter Lauf** (`miet_autobuchung_service`), der die Erkennungs-Pipeline nicht anfasst und `Objekt.auto_verbuchen_aktiv` weder liest noch ändert (WEG/Eigentümer byte-gleich, F8-Charakterisierung). Automatisiert werden nur **Überweisungen/Daueraufträge** mit eindeutiger Mieter-Erkennung; Lastschrift-Gutschriften sind Sachkontobuchungen (13650), Rücklastschrift bleibt Klick (C1). Gebucht wird über `erfasse_miet_zahlung(quelle='ebanking', …, sollstellungs_ids=None)` = byte-gleich zum Klick (einzige Abweichung: Buchungstext-Suffix „Auto-Buchung, Regel v…“), Benutzer = Systemuser `immocore-autopilot` (fail-closed, wenn dieser Superuser/Staff/Passwort hat).

**Opt-in-Ebenen (alle müssen zustimmen).** (1) `MIET_AUTOBUCHUNG_AKTIV` (Instanz, Standard aus: dann weder Task noch Abfrage); (2) `MIET_AUTOBUCHUNG_UST_AKTIV` (steuerpflichtige Verträge, Standard aus bis SB-A); (3) `Objekt.miet_autobuchung_modus` aus|probelauf|scharf (nur ZH/SEV, nur über `POST /objekte/<id>/miet-autobuchung/` mit unveränderlichem `MietAutobuchungEinstellungsprotokoll`; im Admin/Objekt-PATCH nicht änderbar; der Lauf bucht zusätzlich nur, wenn das jüngste Protokoll „scharf“ lautet = fail-closed); `miet_autobuchung_seit` verhindert Rückstau; (4) `Mietvertrag.autobuchung_ausgeschlossen` (+ Grund) als Opt-out je Vertrag.

**Kriterien (Probelauf und scharf identisch, Grundcodes im Protokoll).** Genau 1 Alternative, Art eindeutig, Signalpaar IBAN **und** Betrag (Referenz allein bleibt manuell); Betrag = Summe der fälligen Mieten bzw. Rest der ältesten Miete (Guthaben 0, nur Typ `miete`, Vorlauf 7 Tage, steuerpflichtig ohne Fenster). **Nie automatisch:** Kaution, `miet_ls_einzel`/mehrdeutig, Überzahlung/Teilzahlung/Soll-Lücke, Sollstellungen ≠ `miete` (Saldovortrag, Mahngebühr, Verzugszinsen, RL-Gebühr), steuerpflichtig ohne UST-Schalter, Datum in verbuchtem Voranmeldungszeitraum (E5)/WJ geschlossen/Konto fehlt, Zahlung vor Leistungsbeginn, Vertrag beendet/Forderungsfall/ausgeschlossen, aktives SEPA-Mandat, OPOS-Nummer im Verwendungszweck mit abweichender Tilgung, Rücklagen-Bankkonto (18911), Betrag > 5.000 €, Tages-/Altersgrenzen (100 Buchungen/50.000 €/45 Tage), vorher stornierte Auto-Zahlung. Je Umsatz eigener Savepoint, Sperrreihenfolge Objekt (no_key) → Personenkonto → Kontoumsatz, frische Neuprüfung unter Sperre, deterministischer Idempotenzschlüssel (`miet-auto:<ku>`), Nachkontrolle (Guthaben 0, getilgte Sollstellungen = Plan, Hauptbuch-Kopf/Teilbuchungen) mit Rollback und Sperre, Schutzschalter (> 3 Fehler je Objekt/Lauf), Dauerfehler werden gesperrt (nur manuell buchbar).

**Storno-Sperre (B3).** Jeder Weg, der einen Auto-Umsatz wieder auf `vorschlag` brächte (Mietzahlung-Storno, E-Banking-Storno, Zuordnung aufheben, Rücklastschrift, Rückgängig, Umbuchen, Kautions-Storno), setzt im Service atomar `rueckgaengig` + `gesperrt`; der Umsatz wird nie wieder automatisch gebucht. Prüfliste „Automatisch gebucht – bitte prüfen“ (geprüft einzeln/Sammel, Rückgängig mit Pflichtgrund, Umbuchen auf anderes Mieterkonto), Zähler/Badge.

**Scharfschaltung (nur Superuser, N8).** Alle Bedingungen zugleich: globaler Schalter an; Probelauf ≥ 28 Tage; mindestens `MIET_AUTOBUCHUNG_SCHARF_MIN_VERGLEICHE` (Standard 10) manuell gebuchte, mit dem Probelauf verglichene Umsätze aus ≥ 2 Kalendermonaten und ≥ 28 Tagen Spanne; Quote 100 % „gleich“ (ignorierte/stornierte Umsätze zählen als Abweichung; nur aktuelle Regelversion/Phase); Bestätigung + Begründung. **Ausnahme (4f-9d, Nutzerentscheidung 2026-12-19):** Ein Superuser darf NUR die Mindest-Lauf-/Mengenhürden (Probelauf-Dauer, Mindestzahl Vergleiche, Monate/Spanne) mit Pflicht-Begründung (≥ 10 Zeichen, `ausnahme_begruendung`) überspringen; die 100-%-Quote (jede Abweichung blockiert), Superuser, Schalter und Bestätigung sind nicht übersteuerbar, und mindestens 1 verglichener Umsatz bleibt Pflicht (Systemannahme). Protokolleintrag mit Präfix „AUSNAHME (übersprungen: …)“ (keine Migration), im UI als Badge „Ausnahme“. Rückfall auf Probelauf/Aus jederzeit ohne Bestätigung (Systemannahme: aus → Probelauf braucht Bestätigung + Begründung).

**Umsetzung.** Migrationen objekte 0027, personen 0034, buchhaltung 0087 (additiv). Services/Views/Serializer `*_miet_autobuchung*`, Celery `buchhaltung.miet_autobuchung` (nach camt.053-Import per `on_commit`, Nachzügler alle 30 Min). REST `/api/v1/objekte/<id>/miet-autobuchung/`, `/api/v1/miet-autobuchung/{entscheide,laeufe}/`. UI: Karte „Auto-Buchung Mieter“ (ObjektDetail, nur ZH/SEV), Vertragsschalter, Seite `/buchhaltung/auto-buchung-mieter` mit Badge, E-Banking-Banner/Hinweis. Architekt-Review 4f-9b (Blocker Admin-Umgehung, W2–W4, H5–H8) umgesetzt.

**Offen.** Steuerberater: SB-A (steuerpflichtig automatisch, USt im Zahlungsmonat), SB-B (GoBD: Protokoll/Regelversion/Verfahrensdokumentation; Scharfschaltung Prod erst nach Antwort), SB-C (Rückgängig nach gemeldeter Voranmeldung). Anwalt: RA-A (§ 366/367 BGB bei Vollausgleich/älteste Miete), RA-B (Schonfristzahlung). Nutzerentscheidungen N1–N12 des Architekten (alle wie empfohlen) sowie die strengeren Scharf-Regeln (Mindestvergleiche 10 UND 2 Kalendermonate UND 28 Tage Spanne, Quote 100 %, keine Ausnahme mit Begründung), aus→Probelauf mit Bestätigung/Begründung, Tageszähler = Kalenderdatum und Referenz-allein manuell wurden vom Nutzer am 2026-12-19 **freigegeben („so freigeben“, so lassen)**. Das ist keine Freigabe für Merge, Deploy, Prod-Migrationen oder das Einschalten der Schalter. Technisch: Hook nur für camt.053 (ältere camt_watch/BankImport-Wege über den 30-Min-Nachzügler), Rechte nur `IsAuthenticated` (scharf: Superuser), Entscheide-Liste ohne Paginierung, Umbuchen ohne Backend-Vorschau/eigenen Entscheid (Verweis im Plan-JSON), `auto_verbuchen_aktiv`-Default True (separater Prüfpunkt, nicht Teil von 4f-9), UI nur jsdom, nie im Browser. **Prod:** Migrationen objekte 0027/personen 0034/buchhaltung 0087 nur mit separater Freigabe; Schalter je Instanz aus; Betriebsreihenfolge Aus → Probelauf Test (.51) → Probelauf Prod → scharf je Objekt (Superuser); `CAMT_SCAN_INTERVAL_SEC=180` vor Scharfschaltung zurücknehmen (N9); nach Deploy Celery-Worker prüfen.

### 7.21 Phase 6 – Betriebskostenabrechnung Mieter (ZH/SEV) und Guthaben-Auszahlung (Stand 2026-12-20; 6a–6e gebaut, **Verbuchen/Versand hart gesperrt**; Schalter `MIET_BK_ABRECHNUNG_AKTIV`, `MIET_BK_ABRECHNUNG_UST_AKTIV`, `MIET_GUTHABEN_AUSZAHLUNG_AKTIV`, `MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV` standardmäßig AUS)

**Zuschnitt.** Abrechnungslauf je Objekt und Wirtschaftsjahr (Kopf `MietBKAbrechnung`, Zeilen je Mieter `MietBKMieterabrechnung`, Positionen/Nutzungsabschnitte, Versionskette). Zweistufige Verteilung: Position → Einheit nach Verteilerschlüssel (Fläche, Personen, Einheiten, MEA, direkt, extern/Messdienst), dann tagegenau auf Nutzungsabschnitte; Leerstand trägt der Vermieter; Restcent nach größtem Rest. Steuerpflichtige Verträge: netto + USt, die USt wird direkt auf die Netto-Differenz gerechnet (K2); steuerfreie Verträge: Belegbrutto, USt 0. Alles aus Snapshots der Mieterabrechnung, nie aus Live-Vertragswerten.

**Buchung (nach Verbuchen).** Nachzahlung = `MietSollstellung(typ='bk_abrechnung')` (BA 017, Erlöskonto 41610, USt 1776); Erstattung = `MietZahlung(quelle='bk_erstattung')` (Kopf Soll 41610 netto, BA 018, Teilbuchung Soll 1776, `parent_buchung` = Kopf). Korrektur = neue Version mit Differenzverfahren (netto/USt getrennt), Vorversion wird erst beim Verbuchen „ersetzt“; Storno immer als ganze Kette und nur unbezahlt/unverrechnet/ungemahnt/nicht ausgezahlt. Fristsperre § 556 Abs. 3 BGB (Wohnraum-Nachzahlung nach `frist_bis` = Hindernis, Gewerbe Warnung, Guthaben immer; Superuser-Ausnahme mit Begründung ≥ 10 Zeichen). Verbuchen ist eine atomare Transaktion mit `vorschau_hash`, Sperrreihenfolge Objekt (no_key) → Abrechnung → Vorversion → Personenkonten (ID), nie Mietvertrag sperren. Folgestellen: Kontoauszug/OP-Liste, **Mahnwesen jetzt einbezogen** (Nutzerentscheidung, ersetzt N22: die Nachzahlung ist Hauptforderung der Mahnung wie die Miete – gleiche Stufen, Karenz und Gebühren –, aber **erst mahnbar, wenn die Mieterabrechnung als versendet vermerkt ist (`versendet_am`) und `faellig_am` überschritten ist**; vor dem Versand wird nie gemahnt, storniert/ersetzt/bezahlt/verrechnet nie; Bezeichnung „Nachzahlung Betriebskostenabrechnung <Zeitraum>“), **Verzugszins weiter ausgeschlossen** (ebenso Lastschrift, Kündigungsschwelle, Mietlauf, Auto-Buchung), Tilgungsrang Miete vor BK (N23), Voranmeldung (Zeilen „davon BK-Abrechnung“, Abstimmung 4d, J2-Ausschluss, offene Fragen S8/S9), Vertrags-/Objektsperre ab verbuchter Abrechnung, Abstimmung A-BK1/A-BK2.

**Ausgabe (6d).** Entwurfs-PDF mit Wasserzeichen (nie im DMS); finales PDF erst ab Kopfstatus `verbucht`, einmalig, sofort revisionssicher (sha256, Kontext Mieter). Steuerfreie Verträge: PDF/Anschreiben/Dateiname **ohne jeden Steuerbegriff, Prozentsatz oder „Gutschrift“** (§ 14c UStG); steuerpflichtig: Tabelle netto/USt/brutto mit Rundungsausgleich, Pflichtangaben § 14 Abs. 4 UStG, Rechnungsnummer, Steuerangaben des Vermieters am Objekt (Migration objekte 0029). Versand je Mieterabrechnung als Einzelschreiben über die Korrespondenz (Anlass `bk_abrechnung_mieter`, Anschreiben ohne Steuerwerte + PDF-Anlage; Brief über Druckstapel, E-Mail nur mit Zustimmung). Fälligkeit im Dokument nur relativ („N Tage nach Zugang“); `faellig_am` wird nur nach hinten verschoben. Zugang (`zugang_am`) wird nie automatisch gesetzt (Vorschlag nur per Klick; Änderung nur Superuser mit Nachweis-Journal) und kann nur erfasst werden, wenn das finale PDF vorliegt **und der Versand vermerkt ist** (W3; Codes `zugang_ohne_pdf`/`zugang_ohne_versand`; persönliche Übergabe/Bote über „Versand manuell vermerken“). Fristampel (§ 556 Abs. 3). Migrationen: korrespondenz 0010, buchhaltung 0094.

**Guthaben-Auszahlung (ersetzt 4f-7).** Dokumentiert eine bereits ausgeführte Überweisung (kein pain.001): Buchung Soll Personenkonto / Haben Bank, BA 019 „GH-AUS“, `steuer_kz=''`, **keine USt-Buchung** (N42), kein `miet_zahlung` an der Buchung. Quellen FIFO je `MietZahlung` (`betrag_ausgezahlt`, DB-Constraint `zugeordnet + ausgezahlt ≤ betrag`); Kaution/Split-Mietanteil nie auszahlbar, Lastschrift erst nach 56 Tagen, Kautionskonto nie als Bank (Sicherheitsvoreinstellung), Rücklauf nur auf dasselbe Bankkonto. Storno der BK-Abrechnung/Zahlung gesperrt, solange daraus ausgezahlt ist (`storno_ausgezahlt`). Saldo, Kontoauszug, J2, E-Banking-/Buchungs-Riegel und Abstimmung A-GA1 berücksichtigen die Auszahlung. Migrationen buchhaltung 0092/0093.

**Harte Sperren (Code, nicht per Einstellung lösbar).** `_FOLGESTELLEN_6C4_FERTIG = False` (`bk_verbuchung_service.py`) und `_GUTHABEN_AUSZAHLUNG_FREIGEGEBEN = False` (`miet_guthaben_auszahlung_service.py`): Verbuchen, finales PDF, Versand, Zugang, Auszahlung sind trotz eingeschaltetem Schalter gesperrt. Entsperren ist ein eigener Commit nach ausdrücklicher Nutzerfreigabe; Voraussetzung u. a. Steuerberater/Anwalt zu Q51/Q52/Q55/Q56/Q60, S8/S9, RA9–RA12 (Teil G/H der Fragenliste).

**Design-Annahmen (zur Bestätigung durch den Nutzer).** N1–N20 (Stammdaten, Verteilung, Kostenermittlung), N21–N33 (Verbuchung: Abrechnungsdatum D, N22 BK-Nachzahlung nicht verzinsbar – Mahnwesen seit Nutzerentscheidung einbezogen (nur nach vermerktem Versand und überschrittener Fälligkeit), N23 Tilgungsrang, N24 Fälligkeit D + Tage nur nach hinten, N25 Differenz netto/USt getrennt, N26 Storno ganze Kette, N29 leere Art = Wohnraum, N30 VZ-Filter Saldovortrag-016 **nicht gebaut**), N40–N58 (Auszahlung), N50–N68 (Ausgabe/Versand/Zugang), N60–N75 (UI). N16 (Konto 50050 Grundsteuer) bewusst **nicht gebaut**. Wohnraum/Gewerbe wird ausschließlich per ausdrücklichem Klick bestätigt.

**Offen / nicht gebaut.** Serienversand und Messdienst/HeizkostenV (6f), Zweitversand in der UI, Rechte nur `IsAuthenticated`, Ablesung/Heizkosten extern je Mieter manuell. Prod: alle Migrationen (rechnungen 0031; buchhaltung 0080–0094; objekte 0027–0029; personen 0034/0035; korrespondenz 0010) nur mit gesonderter Freigabe; BA 017/018/019 pro Instanz auf Freiheit prüfen; Seed `--bk-vorlagen` und Vorlagenfreigabe nur durch den Nutzer; Steuerangaben je Objekt pflegen.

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
- Ist-Stand: `Rechnung` hat `betrag_netto`/`betrag_brutto`/`mwst_satz`, aber kein USt-Betragsfeld; `kreditor_buchung_service` bucht keine Vorsteuer.

Dies ist der aufwändigste Teil und sollte als **eigene Ausbaustufe** geplant werden.

---

## 9a. Objektanlage-Wizard für ZH/SEV (Nachtrag 1D)

Ist: Schritt 8 („Verträge") legt in `abschliessen` für alle Objekttypen `EigentumsVerhaeltnis` + `Personenkonto` + `HausgeldHistorie` an (`backend/apps/prozesse/views.py`, Sub-Schritt 9). Ziel für ZH/SEV:

- Schritt 8 heißt für ZH/SEV **„Mietverträge"**: je Einheit optional ein Mietvertrag (Mieter = bestehende Person, Beginn, Kaltmiete, NK-Vorauszahlung, Kaution, USt-Option mit Satz — nur wählbar, wenn das Objekt „mit Steuer" ist —, Vertragsabschluss, Kündigungsverzicht, Staffeln). Dieselben Formularfelder wie die Mietvertrag-Maske (gemeinsame Komponente).
- `abschliessen` legt für ZH/SEV **keine** EV, **keine** `HausgeldHistorie` an, sondern je Eintrag `Mietvertrag` (Gate F2 über `clean()`) und das Mieterkonto über `personenkonto_fuer_mietvertrag_anlegen`. WEG unverändert (F8).
- Entwürfe: Ein ZH/SEV-Entwurf mit Schritt-8-Daten im alten EV-Format (`hausgeld_eintraege`) wird abgewiesen („Schritt 8 bitte neu erfassen"); er wird nicht stillschweigend umgedeutet.
- Randbefund: Die Review-Seite (`Step10_Review.tsx`) beschriftet ihre Abschnitte gegen die Schrittnummern verschoben; wird bei dieser Gelegenheit korrigiert.

---

## 9. Anbindung bestehender Prozesse

| Prozess | Anbindung |
|---|---|
| **SEPA-Lastschrift** | Mietvertrag → SEPA-Mandat (Modell `SEPAMandat` existiert, heute an `Person` + optional `EigentumsVerhaeltnis` gebunden). Mandats-Bindung auf `Mietvertrag` erweitern. Einzug über Brutto-OP. |
| **Mahnwesen / Forderungsfall** | laufen über `Personenkonto` — automatisch nutzbar, sobald Mieterkonten existieren. |
| **E-Banking / CAMT** | `BankMatchRegel` + Zuordnung auf Mieter-OPs erweitern (Verwendungszweck/IBAN). Die IBAN-Erkennung löst heute über `EigentumsVerhaeltnis` auf. |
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
7. **Steuerfreie Verträge und Buchungszeitpunkt**: Wird der Erlös steuerfreier Verträge wie in der bestehenden Engine erst bei Zahlung gebucht — auch in einem Objekt mit Soll-Versteuerung?
8. **Wechsel der Versteuerungsart** (`Objekt.versteuerung`) nach ersten Buchungen: sperren oder mit Stichtag zulassen?
9. **Ist-Versteuerung (§ 20 UStG)** braucht Finanzamt-Antrag — Vorbelegung ersetzt die Prüfung je Vermieter nicht (UI-Hinweis).
10. **GoBD-Altlast WEG (außerhalb des Moduls, nur vermerkt):** `Buchung.personenkonto` ist SET_NULL und `Personenkonto.vertrag` CASCADE — das Löschen eines `EigentumsVerhaeltnis` entkoppelt gebuchte Sätze still vom Debitor.
11. **Seed der Buchungsarten 010–024 (u. a. 015/016)** fehlt in den lokalen Test-/Entwicklungs-DBs — für Stufe 3 per Migration sicherstellen.

> **Randbefund (nicht Teil dieses Moduls, nur vermerkt):** `backend/apps/buchhaltung/services/buchungserkennung.py:123` filtert `person_typ='Eigentuemer'`, der aktuelle Code für Eigentümer ist `'100'`.

---

## 11. Umsetzung in Stufen (Vorschlag)

1. **Stufe 1 — Datenmodell & Stammdaten:** Objektanlage um Pflichtfeld „mit/ohne
   Steuer" für ZH/SEV erweitern (`umsatzsteuer_pflichtig`, § 4.0) und `versteuerung` (Soll/Ist, Vorbelegung Ist) — Wizard + Objekt-Bearbeitung; `Mietvertrag`
   ausbauen (Steuerfelder inkl. Objekt-Gate, Status); `Personenkonto` für Mieter
   öffnen (Migration + Constraints); Debitoren-Sicht/Filter; Sperren und Null-Sicherungen für Mieterkonten (Zahlungszuordnung, Debitorenliste), Massenimport mit Pflichtangabe für ZH/SEV.
   **Stufe 1D (Nachtrag, 2026-12-08):** Mietvertrag-Maske mit Staffelmiete und Kündigungsverzicht (§ 4.1a), Wizard-Schritt 8 für ZH/SEV auf Mietverträge (§ 9a).
2. **Stufe 2 — Kontenrahmen:** ZH/SEV-Musterkontenrahmen inkl. Miet-Erlös-, USt-,
   Vorsteuer-, Kautionskonten; Seed + Migration für Bestandsobjekte.
3. **Stufe 3 — Miet-Sollstellung:** BA 015/016 aktivieren, Sollstellungslauf mit
   Netto/USt-Split, OP-Erzeugung für beide Versteuerungsarten (§ 7.0); Buchungsbeispiele 7.1–7.3a.
4. **Stufe 4 — Zahlung/SEPA/Mahnwesen:** Mandatsbindung Mietvertrag, Einzug,
   E-Banking-Zuordnung (meist durch Stufe 1 bereits abgedeckt).
5. **Stufe 5 — Vorsteuer & Voranmeldung:** Vorsteuerbuchung auf Kostenrechnungen,
   USt-Voranmeldung; danach Vorsteuer-Aufteilung § 15(4) für gemischte Objekte.
6. **Stufe 6 — Betriebskostenabrechnung** (Mieter) mit USt-Ausweis. **Gebaut 2026-12 (6a–6e, Guthaben-Auszahlung), Verbuchen/Versand/Auszahlung hart gesperrt, siehe § 7.21.**

> Reihenfolge analog zum WEG-Ausbau: erst Stammdaten/Konten, dann Soll-Engine,
> dann Zahlungsverkehr, zuletzt Abrechnung. Jede Stufe eigener Feature-Branch/PR.
