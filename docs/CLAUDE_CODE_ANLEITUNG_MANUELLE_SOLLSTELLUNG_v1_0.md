# Manuelle Sollstellung je Personenkonto — Spec & Umsetzungsplan v1.0

**Status:** Abgestimmt (Design-Entscheidungen E1–E5 geklärt) · **Branch:** `feature/manuelle-sollstellung-personenkonto` · **Datum:** 2026-12-04
**Modulkontext:** Hausgeld-Nebenbuch (`apps.buchhaltung`), siehe `docs/CLAUDE_CODE_ANLEITUNG_HAUSGELD_NEBENBUCH_v1_1.md`

---

## 1. Ziel & Abgrenzung

### 1.1 Was fehlt heute
Sollstellungen entstehen aktuell **ausschließlich automatisch** über Massenläufe
(`HausgeldSollstellungslauf`): Hausgeld-Monat, Sonderumlage, Abrechnungsergebnis.
Es gibt **keine Möglichkeit, für ein einzelnes Personenkonto eine Forderung manuell
zu erfassen** — z. B. eine nachträglich beschlossene Einzelforderung, eine vergessene
Position, eine Korrektur außerhalb des Eigentümerwechsel-Workflows.

Der `HausgeldSollstellungViewSet` ist heute `ReadOnly` — es existiert kein Create-Pfad
für den Sachbearbeiter.

### 1.2 Was gebaut wird
Ein Dialog **„Manuelle Sollstellung"**, mit dem der Sachbearbeiter für **ein
Personenkonto** (= ein aktives `EigentumsVerhaeltnis`) eine Sollstellung mit
frei wählbarem Betrag, Periode und Fälligkeit anlegt.

Kernanforderung des Nutzers:
> „Es muss eine entsprechende Buchungsart geben. Wenn diese Buchungsart ausgewählt ist,
> muss der Betrag auf die im Objekt vorhandenen BA verteilt werden können — also z. B.
> die Sollstellung von Hausgeld auf 900 und 911."

Das heißt: Bei einer **Sammel-Forderungsart „Hausgeld"** wird der eingegebene Gesamtbetrag
auf die im Objekt vorhandenen Forderungsarten (Buchungsarten der 9xx-Reihe) aufgeteilt —
z. B. 900 (Hausgeld-Bewirtschaftung) und 911 (Rücklage I). Technisch ist das exakt der
Mechanismus, den der automatische Hausgeld-Lauf heute schon nutzt
(`SollstellungSplit` je BA), nur manuell ausgelöst für genau ein Personenkonto.

### 1.3 Nicht Teil dieser Spec
- Massenläufe (bleiben unverändert)
- Zahlungszuordnung / Lastschrift (greift automatisch, da `SollstellungSplit` die
  `bankkonto_ziel`- und `erloeskonto`-Routings bereits trägt)
- Mahnwesen (greift automatisch über den offenen Posten)

---

## 2. Fachlicher Hintergrund — die zwei BA-Welten

Wichtig zum Verständnis (häufige Verwechslungsquelle):

| BA-Reihe | Modell-Feld | Zweck | Beispiele |
|----------|-------------|-------|-----------|
| **0xx** (`010`, `040`, …) | `Buchungsart.nr`, `buchungstyp` gesetzt | Doppische Buchungsarten der **Dialogbuchhaltung** (Hauptbuch) | 010 HGV, 040 Sachkonto-Aufwand |
| **9xx** (`900`, `911`, `930`, `950` …) | `Buchungsart.nr`, `system_buchungsart=True` | **Forderungsarten** des Eigentümer-**Nebenbuchs** (Sollstellungen) | 900 Hausgeld, 911 Rücklage I, 930 Sonderumlage |

Die **9xx-Reihe** (seed: `migrations/0021_seed_buchungsarten.py`) ist für diese Spec
relevant. Jede 9xx-BA trägt:
- `erloeskonto_default_nr` (z. B. `41900`) → wird beim Zahlungseingang zum Erlöskonto
- `bankkonto_typ` (`bewirtschaftung` / `ruecklage_nach_index`) → Lastschrift-Routing
- `ruecklagen_relevant` (True bei 91x) → fließt in die Rücklagen-Zuführung der Jahresabrechnung

**„Im Objekt vorhandene BA"** = die 9xx-Forderungsarten, die sich für das Objekt real
auflösen lassen, d. h. im Wirtschaftsjahr des Objekts ein passendes Erlöskonto
(`41900`, `41911`, …) existiert. Für ein Standard-Objekt mit einem Bewirtschaftungs-
und einem Rücklagenkonto sind das typischerweise **900 + 911**.

---

## 3. Bestehende Bausteine (werden wiederverwendet)

| Baustein | Pfad | Rolle |
|----------|------|-------|
| `HausgeldSollstellung` | `buchhaltung/models.py:1538` | Offener Posten im Nebenbuch (Header) |
| `SollstellungSplit` | `buchhaltung/models.py:1642` | Aufteilung je BA (`betrag`, `bankkonto_ziel`, `erloeskonto`) |
| `lege_hausgeld_sollstellung_an(ev, periode, betraege_je_ba, lauf, user)` | `services/sollstellung_service.py:107` | **Legt Header + Splits an — genau unser Kern** |
| `_bankkonto_fuer_ba` / `_erloeskonto_fuer_ba` | `services/sollstellung_service.py:24/68` | Routing-Auflösung je BA (wiederverwenden) |
| `storniere_sollstellung(ss, grund, user)` | `services/sollstellung_service.py:203` | Storno (nur solange `ist_betrag == 0`) |
| `naechste_opos_nr(objekt)` | `services/opos_nr_service.py` | Race-sichere OPOS-Nummer |
| `HausgeldSollstellungViewSet` | `views.py:1848` | Heute ReadOnly — wird um Create-Action ergänzt |

Der automatische Hausgeld-Lauf ruft `lege_hausgeld_sollstellung_an` mit einem
`betraege_je_ba`-Dict auf und erzeugt pro BA einen Split. **Die manuelle Sollstellung
ist derselbe Aufruf — nur mit vom Sachbearbeiter eingegebenen Beträgen, für genau ein EV.**

---

## 4. Datenmodell-Änderungen

Minimal. Die Split-Mechanik existiert bereits.

### 4.1 Neuer `sollstellungs_typ = 'manuell'`
`HausgeldSollstellung.TYP_CHOICES` um `('manuell', 'Manuelle Sollstellung')` erweitern.

**Begründung:** Manuelle Forderungen müssen von automatischen Hausgeld-Läufen
unterscheidbar bleiben (GoBD-Nachvollziehbarkeit, Reporting, Filter). `sollstellungs_typ`
ist das vorhandene Unterscheidungsmerkmal.

- Splits sind bei `typ='manuell'` **erlaubt und erwünscht** (analog `typ='hausgeld'`):
  `SollstellungSplit`-Docstring/Constraint-Kommentar entsprechend erweitern.
- `ba` am Header bleibt `NULL` (die echten BAs hängen an den Splits) — konsistent mit `hausgeld`.

### 4.2 Herkunfts-Dokumentation (optional, empfohlen)
Freitext-Grund für Audit-Trail. Entweder neues Feld
`manuell_grund = models.CharField(max_length=255, blank=True)` **oder**
Wiederverwendung eines vorhandenen Bemerkungsfelds (prüfen: hat `HausgeldSollstellung`
bereits ein `bemerkung`/`buchungstext`? — falls nein, Feld ergänzen).

### 4.3 Migration
Umgesetzt als `0062_remove_hausgeldsollstellung_negative_betrag_nur_korrektur_and_more.py`:
- `AlterField` auf `sollstellungs_typ.choices` (`'manuell'` ergänzt)
- `RemoveConstraint` + `AddConstraint` `negative_betrag_nur_korrektur` — `'manuell'` in
  die erlaubten Typen für negativen `soll_betrag` aufnehmen (für E1-Guthaben):
  `Q(soll_betrag__gte=0) | Q(sollstellungs_typ__in=['korrektur','abrechnungsergebnis','saldovortrag','manuell'])`
- ggf. `AddField` `manuell_grund`

Keine Datenmigration nötig (additive Änderung).

---

## 5. Service-Schicht

Neue Funktion in `services/sollstellung_service.py`:

```python
@transaction.atomic
def lege_manuelle_sollstellung_an(
    ev, periode: date, faellig_am: date,
    betraege_je_ba: dict,          # {Buchungsart(9xx): Decimal}  — Positivwerte
    richtung: str = "forderung",   # 'forderung' (+Soll) | 'guthaben' (-Soll)
    grund: str = "", user=None,
) -> HausgeldSollstellung:
    """
    Manuelle Einzel-Sollstellung für ein Personenkonto.
    Legt Header (typ='manuell', ba=None) + je BA einen SollstellungSplit an.
    richtung='guthaben' → Header-soll_betrag und alle Split-betrag negativ (−Soll).
    Keine Sachkontenbuchung — erst Zahlungseingang/Auszahlung löst die
    doppische Buchung aus (identisch zum automatischen Hausgeld-Lauf bzw.
    zum Guthaben-Handling der Abrechnung).
    """
```

**Validierungen (ValidationError bei Verstoß):**
1. `betraege_je_ba` nicht leer, Summe > 0.
2. Jede BA ist eine 9xx-Forderungsart (`system_buchungsart=True`, `nr` startet mit `9`)
   **und** lässt sich für das Objekt auflösen (Erlöskonto existiert im WJ der Periode).
   → verhindert Sollstellung auf nicht im Objekt vorhandene BA.
3. **Richtung** (Parameter `richtung`, **Entscheidung E1**): `forderung` oder `guthaben`,
   gilt für die **ganze** Sollstellung. Eingabe der Split-Beträge stets als Positivwert > 0;
   bei `guthaben` werden Header-`soll_betrag` **und** alle Split-`betrag` als `−Soll`
   (negativ) gespeichert. Gemischte Vorzeichen je Zeile sind nicht vorgesehen.
   → setzt die Constraint-Erweiterung aus 4.3 voraus.
4. `faellig_am >= periode` (Warnung, kein harter Fehler).

Die Funktion nutzt intern `_bankkonto_fuer_ba` und `_erloeskonto_fuer_ba` (Jahr aus
`periode.year`) — identisch zu `lege_hausgeld_sollstellung_an`. Faktisch kann sie als
dünne Variante davon implementiert werden (Parametrisierung `sollstellungs_typ`).

### 5.1 Vier-Augen-Prinzip
**Entscheidung E3: Kein Vier-Augen-Prinzip in v1.0** (manuelle Einzel-Sollstellung ist
Sachbearbeiter-Routine). Stattdessen:
- Vollständiger Audit-Trail: `erstellt_von`, `erstellt_am`, `manuell_grund`.
- Stornierbar nur solange keine Zahlung zugeordnet (`storniere_sollstellung` deckt das ab).

Die `vier_augen_schwelle` der 9xx-BAs bleibt für diesen Pfad ungenutzt; eine spätere
Nachrüstung (Freigabe ab Schwelle) ist additiv möglich.

### 5.2 Kein Lauf-Objekt
Die manuelle Sollstellung wird **ohne** `HausgeldSollstellungslauf` angelegt
(`sollstellungslauf=NULL`, Feld ist bereits nullable). Sie ist ein Einzelvorgang,
kein Massenlauf. Der Storno läuft über `storniere_sollstellung` (Einzel-Storno existiert).

---

## 6. API

Create-Action am bestehenden `HausgeldSollstellungViewSet` (`views.py:1848`),
ViewSet bleibt sonst ReadOnly für Listen/Detail:

```
POST /api/buchhaltung/hg-sollstellungen/manuell-anlegen/
{
  "ev_id": "<uuid>",                     # EigentumsVerhaeltnis (Personenkonto)
  "periode": "2026-03-01",
  "faellig_am": "2026-03-15",
  "richtung": "forderung",               # 'forderung' | 'guthaben'
  "grund": "Nachforderung lt. Beschluss TOP 4",
  "splits": [                            # Beträge immer positiv; Vorzeichen setzt 'richtung'
    { "ba_nr": "900", "betrag": "250.00" },
    { "ba_nr": "911", "betrag": "50.00"  }
  ]
}
→ 201 { HausgeldSollstellung inkl. splits[] }
```

Zusätzlicher Lese-Endpoint für die UI (Befüllung der BA-Auswahl):

```
GET /api/buchhaltung/hg-sollstellungen/verfuegbare-forderungsarten/?objekt=<id>&periode=2026-03-01
→ [ { "ba_nr": "900", "kuerzel": "HG",  "bezeichnung": "Hausgeld",    "erloeskonto": "41900" },
    { "ba_nr": "911", "kuerzel": "RL1", "bezeichnung": "Rücklage I",  "erloeskonto": "41911" }, … ]
```
Liefert nur die im Objekt (im WJ der Periode) **auflösbaren** 9xx-Forderungsarten —
das ist die technische Umsetzung von „die im Objekt vorhandenen BA".

**Serializer:** neuer `ManuelleSollstellungCreateSerializer` (Input-Validierung +
Auflösung `ba_nr → Buchungsart`, `ev_id → EigentumsVerhaeltnis`). Response über den
bestehenden `HausgeldSollstellungSerializer` (Splits ergänzen, falls nicht vorhanden).

---

## 7. Frontend

**Entscheidung E4: Einstiegspunkte**, alle öffnen denselben Dialog:
1. Buchhaltung → **Sollstellung** (`frontend/src/pages/buchhaltung/Sollstellungen.tsx`,
   Menü `Sidebar.tsx:24`): Button **„Manuelle Sollstellung"**; Personenkonto im Dialog wählen.
2. **Debitoren-/Personenkonto-Detailsicht** (`pages/buchhaltung/Debitoren.tsx`):
   Button **„Forderung erfassen"**; Personenkonto ist dort bereits gesetzt (vorbelegt,
   nicht mehr wählbar).
3. **Dialogbuchhaltung → Personenkontobuchung** (`pages/buchhaltung/Dialogbuchhaltung.tsx`):
   synthetische Buchungsart-Auswahl **„Manuelle Sollstellung"** im BA-Dropdown öffnet den
   Dialog (vom Nutzer gewünschter Haupteinstieg — dort sucht der Sachbearbeiter die „BA").

Der Dialog wird als gemeinsame Komponente gebaut und nimmt ein optionales
`ev_id`-Prop (gesetzt = Personenkonto-Auswahl ausgeblendet).

**Dialog-Ablauf:**
1. **Objekt** (aus `objektStore` vorbelegt) + **Personenkonto wählen** (Dropdown aller
   aktiven EV des Objekts, Anzeige „Einheit – Eigentümername").
2. **Periode** + **Fälligkeit** (Datumsfelder).
2b. **Richtung** (Umschalter, Default „Forderung"): „Forderung" (+Soll) / „Guthaben" (−Soll).
   Bei „Guthaben" zeigt die Summenzeile den Betrag sichtbar als Gutschrift/−Soll an.
3. **Forderungsarten-Split-Editor:** Tabelle **aller für das Objekt auflösbaren 9xx-BAs**
   (aus `verfuegbare-forderungsarten`, **Entscheidung E5**: alle auflösbaren, inkl.
   940/941/950), je Zeile Betragsfeld. Summenzeile unten.
   - **Entscheidung E2:** Zeilen 900 + 911 werden aus der HausgeldHistorie des gewählten
     EV als **editierbarer Vorschlag** vorbefüllt; übrige Zeilen starten leer.
   - Betrag 0 lassen = BA wird nicht bebucht (kein Split).
4. **Grund** (Freitext, optional aber empfohlen).
5. **Anlegen** → POST, Toast, Liste/Invalidate `['hg-sollstellungen', …]`.

API-Client: `buchhaltungApi.manuelleSollstellung(payload)` und
`buchhaltungApi.verfuegbareForderungsarten({objekt, periode})` in
`frontend/src/api/buchhaltung.ts`. Typen in `frontend/src/types/`.

---

## 8. Getroffene Entscheidungen (geklärt 2026-12-04)

| # | Frage | Entscheidung |
|---|-------|--------------|
| **E1** | Forderung oder Guthaben? | **Beides** — Umschalter „Richtung" je Sollstellung (die ganze Sollstellung ist einheitlich Forderung *oder* Guthaben, keine gemischten Vorzeichen je Zeile). *Forderung* = Split-Beträge als `+Soll`; *Guthaben* = als `−Soll`. Ein Guthaben wird systemweit als **negativer `soll_betrag` („−Soll")** im Debitoren-Nebenbuch geführt — keine separate Haben-Buchung; die echte Gegen-Buchung (Hauptbuch) entsteht erst bei **Auszahlung/Verrechnung**. Dafür wird `'manuell'` in die Check-Constraint `negative_betrag_nur_korrektur` aufgenommen. |
| **E2** | Vorbefüllung Hausgeld-Splits? | **Ja** — 900 + 911 aus der HausgeldHistorie des EV als editierbarer Vorschlag; übrige BAs leer. |
| **E3** | Vier-Augen-Freigabe? | **Nein in v1.0.** Audit-Trail + Storno genügen; spätere Nachrüstung additiv möglich. |
| **E4** | Einstiegspunkt? | **Beide** — zentrale Sollstellung-Seite **und** Debitoren-/Personenkonto-Detailsicht (gemeinsame Dialog-Komponente mit optionalem `ev_id`-Prop). |
| **E5** | Welche 9xx-BAs anbieten? | **Alle für das Objekt auflösbaren** (900, 911–918, 930, 940, 941, 950). Hinweis: bei 940/941 (Mahnwesen) und 950 (Jahreslauf) ist auf Doppelerfassung zu achten — im UI ggf. dezenter Warnhinweis. |

---

## 9. Umsetzungsplan (Phasen)

| Phase | Inhalt | Dateien | Tests |
|-------|--------|---------|-------|
| **1** | Modell + Migration: `typ='manuell'`, `manuell_grund`, Split-Freigabe für typ=manuell | `buchhaltung/models.py`, neue Migration | Model-/Migrations-Smoke |
| **2** | Service `lege_manuelle_sollstellung_an` + Validierungen (9xx-Auflösung, Summe>0) | `services/sollstellung_service.py` | `test_manuelle_sollstellung_service.py` |
| **3** | API: Create-Action + `verfuegbare-forderungsarten`, Serializer | `views.py`, `serializers.py`, `urls.py` | `test_manuelle_sollstellung_api.py` |
| **4** | Frontend: Dialog + Split-Editor + API-Client + Typen | `pages/buchhaltung/Sollstellungen.tsx`, `api/buchhaltung.ts`, `types/` | Component-Test |
| **5** | Integrationscheck: Zahlungszuordnung/Lastschrift/Jahresabrechnung ziehen den manuellen OP + Splits korrekt | — | bestehende End-to-End-Tests laufen lassen |

**Testschwerpunkte:**
- Split-Summe = Header-Soll (Invariante, vgl. `test_invariants.py`).
- Routing: 900 → Bewirtschaftungskonto/41900, 911 → Rücklagenkonto/41911.
- Zahlungseingang bucht Erlös pro Split korrekt (vgl. `test_lastschrift_end_to_end.py`).
- 911-Split zählt in der Jahresabrechnung als Rücklagen-Zuführung (vgl. `EinzelAbrechnung`-Logik).
- Storno nur bei `ist_betrag == 0`.
- Ablehnung: BA, die im Objekt-WJ kein Erlöskonto hat.
- Richtung `guthaben`: Header-`soll_betrag` + alle Splits negativ, Personenkonto-Saldo
  sinkt ins Guthaben; Check-Constraint lässt `typ='manuell'` negativ zu.

---

## 10. Risiken & Hinweise

- **Reihenfolge:** Laut Projektentscheidung kommt die manuelle Sollstellung **nach dem
  Sonderumlage-Deploy** — Sonderumlage-Erhebung ist seit 2026-12-04 in `main` (PR #30), die
  Reihenfolge ist also erfüllt. Branch `feature/manuelle-sollstellung-personenkonto` ist auf
  `main`-Stand (`22b9fc7`). Im Working Tree liegt noch unverwandter Zustell-Service-WIP —
  beim Commit der Umsetzung nicht mit einchecken.
- **GoBD:** Manuelle Forderungen sind buchungsrelevant → Audit-Trail (`erstellt_von`,
  `manuell_grund`) ist Pflicht, Storno statt Löschen (schon durch `storniere_sollstellung` gegeben).
- **Keine neue Buchungslogik:** Es werden keine Sachkontenbuchungen beim Anlegen erzeugt —
  die manuelle Sollstellung verhält sich exakt wie der automatische Hausgeld-OP.
```
