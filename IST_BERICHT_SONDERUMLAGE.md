# IST-Bericht — Sonderumlage erheben (erhoben 2026-12-03, Stand main `86589d5`)

Lesende Verifikation durch vier parallele immo-explorer. Keine Änderungen, keine
Tests ausgeführt, DB/Fixtures nicht abgefragt. Pfade relativ zu `backend/apps/`.

## 1. Datenmodell (buchhaltung/models.py)

- **HausgeldSollstellungslauf** (`:1463`): `TYP_CHOICES` (`:1465`)
  `hausgeld_monat | sonderumlage | abrechnungsergebnis_jahr`; `STATUS_CHOICES`
  (`:1470`) `vorschau | freigegeben | commited | storniert`; Felder u. a. `objekt`,
  `wirtschaftsjahr` (null), `typ`, `periode`, `status`, `summe`, Audit.
  **Unique `(objekt, periode) WHERE status='commited'`** (`:1511-1519`) — gilt für
  **alle** Typen.
- **HausgeldSollstellung** (`:1538`): `sollstellungs_typ` (`:1555`,
  `hausgeld | sonderumlage | abrechnungsergebnis | korrektur | saldovortrag`);
  `ba` FK Buchungsart null (`:1556`, „NULL bei hausgeld, gesetzt bei sonderumlage");
  `periode` (`:1558`), `faellig_am` (`:1559`), `opos_nr` unique (`:1560`),
  `soll_betrag` (`:1561`), `sollstellungslauf` FK (`:1564`, related `sollstellungen`).
  **Unique `(eigentumsverhaeltnis, periode, sollstellungs_typ, ba)`** (`:1602-1605`);
  negative Beträge nur für korrektur/abrechnungsergebnis/saldovortrag (`:1606`).
  `SollstellungSplit` (`:1636`) nur für hausgeld.
- **Buchungsart** (`:13`): `nr(3)`, `kuerzel`, `erloeskonto_default_nr(10)` (`:57`),
  `bankkonto_typ` (`:50`), `beschluss_pflicht` (`:37`, **wird nirgends gelesen**,
  nur gesetzt).

## 2. Buchungsart 930 / Erlöskonto 41930

- Migration-Seed (**maßgeblich für DB**): `{'nr':'930','kuerzel':'SU',
  'bezeichnung':'Sonderumlage','bankkonto_typ':'bewirtschaftung',
  'erloeskonto_default_nr':'41930'}` (`migrations/0021_seed_buchungsarten.py:17`),
  `beschluss_pflicht=False`.
- **Konflikt:** `management/commands/seed_buchungsarten.py:17` nutzt
  `('012','SU','Sonderumlage', … beschluss_pflicht=True)` — anderes nr. **In Test/Prod
  nicht per DB verifiziert.**
- Abrechnungsart-Stamm: `konten/services/__init__.py:16` `('930','Sonderumlage')`.

## 3. Sollstellung/Lauf-Services

- `sollstellung_service.lege_sonderumlage_sollstellung_an(ev, ba, betrag, periode,
  faellig_am, lauf=None, user=None)` (`:158-177`) — typ='sonderumlage', ba gesetzt,
  keine Splits. **Kein Aufrufer** außer Tests. `_erloeskonto_fuer_ba` (`:68`) löst
  41930 über WJ+Kontonummer auf. `naechste_opos_nr` (`opos_nr_service.py:26`).
- `sollstellungslauf_service`: `simuliere_hausgeld_monat` (`:26`),
  `erstelle_lauf_aus_vorschau` (`:75`, status vorschau), `freigeben_lauf` (`:102`,
  Vier-Augen, `settings.HAUSGELD_VIER_AUGEN_PFLICHT`), `commiten_lauf` (`:122`),
  `_fuehre_lauf_aus` (`:129-194`, **nur Hausgeld-Zweig**), Einschritt `run_hausgeld_monat`
  (`:289`)/`run_abrechnungsergebnis` (`:336`), `storniere_lauf` (`:414`, Abbruch bei
  Tilgung). **Kein Erzeugungspfad/Zweig für typ='sonderumlage'.**

## 4. Verteilung Betrag → Einheit → EV

- `abrechnung_wp/services/wirtschaftsplan_service.berechne_verteilung(position)`
  (`:62`): `betrag_anteil = betrag × anteil_einheit / vs_gesamt`, `quantize 0.01
  ROUND_HALF_UP`, **kein Restcent-Ausgleich**, Validierung `|diff| ≤ 0.10`.
  `_ermittle_vs_basis(vs_code, objekt, wj)` (`:304`) → `{gesamt, per_einheit}`.
  **Verteilt je Einheit, nicht je EV** — Einheit→EV (aktiv = `ende IS NULL`) selbst
  mappen.
- Jahresabrechnung (ohne Fallback): `jahresabrechnung/verteilerschluessel_service`
  `anteil_einheit_fuer_vs_code` (`:82`), `alle_werte_und_gesamt` (`:115`).
- Stamm: `objekte/models.py` `Verteilerschluessel` (`:168`, `vs_typ`
  flaeche/mea/kopf/direkt/verbrauch), `VerteilerschluesselWert` (`:201`, Wert je
  Einheit/WJ). `konten/models.py:107` `Abrechnungsart` (code je Objekt).
- `versammlung/.../stimmkraft_service.vs_werte` (`:101`) ist **Stimmrecht**, nicht
  Kostenverteilung.

## 5. Beschluss

- `versammlung/models.py Beschluss` (`:1020`): `objekt`, `nummer`, `ev` (null =
  Umlaufbeschluss), `top` (OneToOne TOP), `beschluss_datum`, `ueberschrift`,
  `wortlaut`, `ergebnis` (angenommen|abgelehnt). **„Beschlossen" = `ergebnis='angenommen'`**.
- **Keine** FK von `buchhaltung` auf `Beschluss`. Vorbild Gate:
  `buchhaltung/models.py:1913 WirtschaftsplanBeschluss` +
  `wirtschaftsplan_beschluss_service.beschluss_buchen` (`:77`).

## 6. Abrechnungsspitze

- `jahresabrechnung/einzelabrechnung_service.berechne_hausgeld_soll(ev, wj)`
  (`:61-66`): filtert **nur** `sollstellungs_typ='hausgeld'` (nicht nach BA) →
  Sonderumlage fließt **nicht** ein. Formel `_berechne_einheit` (`:341-343`):
  `abrechnungsergebnis = (kostenanteil + ruecklagen_zufuehrung) − hausgeld_soll`.
  Objektgesamt `obj_hg_soll` (`pdf_service.py:217`). Freigabe erzeugt
  Abrechnungsergebnis-Sollstellung (`freigabe_service.py:55-66`).
- **Kein** separater BA-Ausweis in der Einzelabrechnung (nur `positionen`/`ruecklagen`
  JSON + Kontoauszug nach `split__ba__nr`, aber typ='hausgeld'-beschränkt).
- Test `test_einzelabrechnung_service.py:135` legt eine `typ='sonderumlage'`-Soll an
  und erwartet, dass sie **nicht** zählt (Wert 100.00). Bricht bei Einrechnung →
  muss angepasst werden; `_create_soll` setzt kein `ba`.

## 7. SEPA-Lastschrift / Bankdatei

- `sepa_lastschrift.py`: `exportiere_lastschrift` (`:30`, pain.008.003.02),
  `commite_lastschriftlauf(objekt, stichtag, kandidaten, user, …)` (`:181`,
  **kein Typ-Filter**, Betrag = Summe Splits mit `bankkonto_ziel`, Fallback
  `soll_betrag`, setzt `hausgeld_sollstellungslauf`), `generiere_pain008` (`:304`),
  `erstelle_lastschrift_buchungen` (`:455`) → `_tilge_sollstellungen` (`:387`,
  **Sonderumlage-Zweig `:425-441`** via `ss.ba`-Erlöskonto), `baue_verwendungszweck`
  (`:568`, Sonderumlage-Zweig `:579`, **toter Code**).
- Manueller Endpoint `views.py:1445 LastschriftLaufViewSet.create` — Param
  `hg_lauf_id`, Auswahl `views.py:1508-1511` (**kein Typ-Filter**), `:1545`
  `if ss.sollstellungs_typ == 'hausgeld':` ist nur **Betrags-Verzweigung**;
  Verwendungszweck hart „Hausgeld …" (`~:1550`). Lauf-Kopplung
  `hausgeld_sollstellungslauf` (`models.py:1104`).
- **Autopilot** `auto_pipeline_service.py:171-172` filtert hart
  `sollstellungs_typ='hausgeld'` → schließt Sonderumlage aus; erzeugt nur
  `hausgeld_monat`.
- Mandat je EV: `personen/services/sepa_mandat.mandate_fuer_evs` (`:57`, Rangfolge
  Einheiten- > Sammel- > Legacy, nur `aktiv`); Modell `SEPAMandat`
  (`personen/models.py:11`). Kein eigenes „Lastschrift-Flag" — es ist das aufgelöste
  Mandat je EV.

## 8. Korrespondenz / editierbares Anschreiben

- `korrespondenz/models.py`: `Vorlage` (`:60`, `einzeln_bearbeitbar` `:96`,
  `ANLASS_CHOICES` `:63`), `VorlagenVersion` (`:129`, `inhalt` JSON, Status),
  `Serienlauf` (`:269`), `Schreiben` (`:361`, Status
  entwurf→zur_pruefung→freigegeben→versendet, `inhalt_angepasst` `:423`,
  `html_gerendert`).
- `schreiben_service`: `erstelle_aus_version` (`:282`, rendert sofort → zur_pruefung),
  `passe_an` (`:348`, Edit; verlangt `einzeln_bearbeitbar=True` und Status
  zur_pruefung), `freigeben` (`:401`, erzeugt PDF/Dokument), `versenden` (`:490`).
  `serienlauf_service.erzeuge_schreiben` (`:148`, ein Schreiben je EV, **gleiche
  Eingabewerte für alle**).
- Platzhalter: `registry.ANLAESSE` (`:17`, **kein `sonderumlage`**),
  `GRUPPEN_JE_ANLASS` (`:31`), `kontext_service.baue_kontext` (`:454`),
  `render_service.render` (`:401`, Jinja-Sandbox). **Pro-EV-Betrag nicht abbildbar**
  (Lauf-Eingabewerte für alle gleich) → neue Kontextgruppe nötig. `test_registry.py:55`
  verlangt Mengengleichheit ANLAESSE↔ANLASS_CHOICES.
- `versammlung/.../einladung_anschreiben_service` ist **fest codiert** (kein
  Schreiben/Status-Workflow) — als PDF-/Kontext-Baustein brauchbar, nicht als
  Editor-Muster.

## Nicht verifiziert (Phase 0 nachholen)

- BA-930-Stand in Test/Prod-DB (Migration vs. Seed-Command-Konflikt).
- Existenz Konto 41930 im Musterkontenrahmen (`fixtures/musterkontenrahmen_weg.csv`).
- Frontend-Pfade für Sonderumlage (keine vorhanden).
- Keine Tests ausgeführt.
