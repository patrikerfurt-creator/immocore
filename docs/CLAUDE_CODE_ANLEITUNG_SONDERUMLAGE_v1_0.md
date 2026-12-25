# Claude-Code-Anleitung — Sonderumlage erheben (v1.0)

> **Anwendung:** In eine **Fable-5**-Claude-Code-Session einfügen. Fable ist
> ausschließlich **Orchestrator und Qualitätsprüfer** und schreibt **keinen
> Produktivcode selbst**. Jede konkrete Arbeit geht über das Agent-Tool an
> `immo-explorer` (Haiku, lesend), `immo-builder` (Sonnet, Umsetzung) oder
> `immo-architect` (Opus, Urteilsfragen). Voraussetzung: die drei Worker liegen
> in `.claude/agents/` und die Session wurde einmal neu gestartet.
>
> Diese Spec folgt dem Muster von `CLAUDE_CODE_ANLEITUNG_PORTAL_SEPA_MANDAT_v1_0.md`.
> Der vollständige Ist-Befund liegt in `IST_BERICHT_SONDERUMLAGE.md` (Repo-Root).

---

## 0. Ist-Befund (vorab erhoben, 2026-12-03)

**Zentrale Frage: Gibt es heute schon einen durchgängigen Weg, eine Sonderumlage
zu erheben? → Nein. Nur das Datenmodell-Fundament existiert; der Erhebungs-,
Verteil-, Beschluss-, Anschreiben- und Lastschrift-Pfad fehlt.**

| Befund | Fundstelle |
|---|---|
| Buchungsart **930 = „Sonderumlage"** (Kürzel SU), Erlöskonto **41930**, `bankkonto_typ='bewirtschaftung'`, `beschluss_pflicht=False`. | `backend/apps/buchhaltung/migrations/0021_seed_buchungsarten.py:17`; Abrechnungsart-Stamm `backend/apps/konten/services/__init__.py:16` |
| **Konflikt:** das manuelle Seed-Command nutzt ein abweichendes Schema (`'012' SU`, `beschluss_pflicht=True`). Maßgeblich für die DB ist die Migration (930). Welches in Test/Prod aktiv ist, ist nicht per DB verifiziert. | `backend/apps/buchhaltung/management/commands/seed_buchungsarten.py:17` |
| `HausgeldSollstellungslauf.TYP_CHOICES` enthält `'sonderumlage'`, aber **kein** Erzeugungspfad und **kein** `_fuehre_lauf_aus`-Zweig dafür. | `backend/apps/buchhaltung/models.py:1465`; `backend/apps/buchhaltung/services/sollstellungslauf_service.py:129-194` |
| `lege_sonderumlage_sollstellung_an(ev, ba, betrag, periode, faellig_am, lauf, user)` legt eine Einzel-Sollstellung (typ='sonderumlage', ba gesetzt, keine Splits) an — **hat aber keinen Aufrufer** außerhalb von Tests. | `backend/apps/buchhaltung/services/sollstellung_service.py:158-177` |
| **Unique-Constraint-Falle 1:** Lauf `unique (objekt, periode) WHERE status='commited'` — blockiert einen Sonderumlage-Lauf im selben Monat wie den Hausgeld-Lauf und mehrere Raten-Läufe im selben Monat. | `backend/apps/buchhaltung/models.py:1511-1519` |
| **Unique-Constraint-Falle 2:** Sollstellung `unique (eigentumsverhaeltnis, periode, sollstellungs_typ, ba)` — Raten brauchen je Termin eine **unterschiedliche `periode`**; zwei Sonderumlagen mit BA 930 in derselben `periode` je EV kollidieren. | `backend/apps/buchhaltung/models.py:1602-1605` |
| Lauf-Lebenszyklus (wiederverwendbar): `simuliere_hausgeld_monat` → `erstelle_lauf_aus_vorschau` (vorschau) → `freigeben_lauf` (Vier-Augen, `settings.HAUSGELD_VIER_AUGEN_PFLICHT`) → `commiten_lauf` → `_fuehre_lauf_aus`; Einschritt via `run_*`. | `backend/apps/buchhaltung/services/sollstellungslauf_service.py:26,75,102,122,129,289,336`; Storno `:414` |
| Verteilung Betrag→Einheit existiert (Wirtschaftsplan): `berechne_verteilung` (Anteil = betrag × anteil_einheit / vs_gesamt, `quantize 0.01`, **kein Restcent-Ausgleich**, Validierung `|diff| ≤ 0.10`), Basis `_ermittle_vs_basis`. **Verteilt je Einheit, nicht je EV.** | `backend/apps/abrechnung_wp/services/wirtschaftsplan_service.py:62,304` |
| Verteilerschlüssel-Stamm: `Verteilerschluessel` (schluessel, `vs_typ` flaeche/mea/kopf/direkt/verbrauch) + `VerteilerschluesselWert` (wert je Einheit/WJ). | `backend/apps/objekte/models.py:168,201` |
| `Beschluss`: `ergebnis` ∈ {angenommen, abgelehnt}; „beschlossen" = `ergebnis='angenommen'`. **Keine** FK von `buchhaltung` auf `versammlung.Beschluss`. Vorbild für Beschluss-Gate: `WirtschaftsplanBeschluss` + `wirtschaftsplan_beschluss_service.beschluss_buchen`. | `backend/apps/versammlung/models.py:1020`; `backend/apps/buchhaltung/models.py:1913`; `backend/apps/buchhaltung/services/wirtschaftsplan_beschluss_service.py:77` |
| **Abrechnungsspitze** filtert nur über `sollstellungs_typ='hausgeld'`, **nicht** über die BA. Sonderumlage (930) fließt heute **nicht** ein; ein Test schließt das ausdrücklich aus. | `berechne_hausgeld_soll` `backend/apps/buchhaltung/services/jahresabrechnung/einzelabrechnung_service.py:61-66`; Test `backend/apps/buchhaltung/tests/test_einzelabrechnung_service.py:135` |
| **SEPA-Bankdatei** (pain.008.003.02): `exportiere_lastschrift`, `commite_lastschriftlauf` (filtert **nicht** nach Typ), `generiere_pain008`, `erstelle_lastschrift_buchungen` → `_tilge_sollstellungen` (**hat bereits einen Sonderumlage-Zweig**). | `backend/apps/buchhaltung/services/sepa_lastschrift.py:30,181,304,455,387,425-441` |
| **Typ-Filter der Lastschrift:** manueller Pfad hat **keinen** Typ-Filter (Sonderumlage würde einfließen, Betrag = `soll_betrag`); der **Autopilot** filtert hart `sollstellungs_typ='hausgeld'`. `views.py:1545` ist nur eine Betrags-Verzweigung, kein Typ-Ausschluss. | manuell `backend/apps/buchhaltung/views.py:1508-1511,1545`; Autopilot `backend/apps/buchhaltung/services/auto_pipeline_service.py:171-172` |
| **Verwendungszweck** ist hart „Hausgeld …" (views) — `baue_verwendungszweck` hat einen korrekten Sonderumlage-Zweig, ist aber **toter Code**. | `backend/apps/buchhaltung/views.py:~1550`; `backend/apps/buchhaltung/services/sepa_lastschrift.py:568,579` |
| SEPA-Mandat-Resolver je EV (Rangfolge Einheiten- > Sammel- > Legacy-Mandat; nur `aktiv`): `mandate_fuer_evs`. Lauf↔Sollstellungslauf-Kopplung: `LastschriftLauf.hausgeld_sollstellungslauf` FK. | `backend/apps/personen/services/sepa_mandat.py:57`; `backend/apps/buchhaltung/models.py:1104,1089` |
| **Editierbares Anschreiben** (wiederverwendbar): `Schreiben` (Status entwurf→zur_pruefung→freigegeben→versendet, `inhalt_angepasst`), `schreiben_service.passe_an` (Edit, verlangt `Vorlage.einzeln_bearbeitbar=True`), `.freigeben` (erzeugt PDF/Dokument), `.versenden`; Serienlauf je EV `serienlauf_service.erzeuge_schreiben`. | `backend/apps/korrespondenz/models.py:361,96`; `backend/apps/korrespondenz/services/schreiben_service.py:348,401,490`; `serienlauf_service.py:148` |
| Platzhalter/Anlass: `registry.ANLAESSE` kennt **kein** `'sonderumlage'`; ein **Betrag je Eigentümer** ist nicht als Platzhalter vorhanden (nur als lauf-weiter Eingabewert, für alle Empfänger identisch). | `backend/apps/korrespondenz/registry.py:17,31`; `serienlauf_service.py:148` |

**Folge:** Zu bauen sind (a) ein **Sonderumlage-Header** mit Beschluss-Gate und
Raten, (b) ein **Verteil-/Erhebungs-Service** (Einheit→EV-Mapping + Sollstellungen
BA 930 über den Lauf-Lebenszyklus), (c) ein **editierbares Anschreiben** je
Eigentümer (neuer Korrespondenz-Anlass mit Pro-EV-Betrag), (d) eine **automatische
SEPA-Bankdatei je Fälligkeit**, (e) die **Einrechnung von 930 in die
Abrechnungsspitze** bei separatem Ausweis. Zwei Unique-Constraints sind
architektonisch aufzulösen (§4.3).

---

## 1. Ziel & Scope

Die Verwaltung soll eine **Sonderumlage erheben** können — als außerordentliche
Erhöhung des Wirtschaftsplans:

1. Menüpunkt **„Sonderumlage"** in der Gruppe **Abrechnung & WP** (neben
   Wirtschaftsplan/Jahresabrechnung), `/abrechnung-wp/sonderumlage`, objektbezogen.
2. **Erstellen:** freie **Bezeichnung** (Pflicht), **Gesamtbetrag**, **wählbarer
   Verteilerschlüssel**, Fälligkeit(en) — **einmalig** oder als **Raten** (mehrere
   Termine). Vorschau der Verteilung je Eigentümer.
3. **Anschreiben:** vor der Erhebung wird je Eigentümer ein **Anschreiben**
   erzeugt, das **individuell angepasst** werden kann, dann freigegeben/versendet.
4. **Beschluss-Gate:** **erst wenn die Sonderumlage beschlossen ist**, wird sie
   **sollgestellt** (BA 930).
5. **Fälligkeit:** zu jedem Termin wird für **Lastschrift-Zahler** automatisch die
   **SEPA-Bankdatei** erzeugt; Überweiser bleiben offen.
6. **Abrechnung:** 930 wird **separat ausgewiesen**, aber bei der
   **Abrechnungsspitze wie 900** behandelt (Soll der Sollstellung hinzugerechnet).

**In Scope (v1):** Header + Verteilung + Raten; Anschreiben-Workflow (editierbar);
Beschluss-Bindung; Erhebung als Sollstellungslauf (BA 930); automatische
SEPA-Bankdatei je Fälligkeit; Abrechnungsspitze-Einrechnung + separater Ausweis;
Seite + Wizard im Frontend.

**Out of Scope (v1):** Mahnlauf-Sonderlogik für 930 (läuft über das bestehende
Mahnwesen mit); Teil-Erlass/Stundung einzelner Eigentümer; Rückabwicklung nach
Anfechtung des Beschlusses (nur Storno solange keine Tilgung); Portal-Ansicht
spezifisch für Sonderumlage (erscheint über das bestehende Personenkonto).

---

## 2. Fachliche Regeln (verbindlich)

- **R1 Bezeichnung** — Jede Sonderumlage hat eine **frei eingebbare Bezeichnung**
  (Pflichtfeld). Sie erscheint im Anschreiben, im **Verwendungszweck** der
  Lastschrift/Buchung und im separaten Ausweis der Abrechnung.
- **R2 Verteilung** — Beim Erstellen wird **genau ein** Verteilerschlüssel
  (`objekte.Verteilerschluessel`) gewählt (Default MEA). Der Gesamtbetrag wird
  über `wirtschaftsplan_service.berechne_verteilung`-Logik **je Einheit** verteilt
  und dann auf das **aktive `EigentumsVerhaeltnis` je Einheit** gemappt. Die
  **Summe der Anteile = Gesamtbetrag**; der heute fehlende **Restcent-Ausgleich**
  ist festzulegen (HALT, §4.2).
- **R3 Beschluss-Gate** — Eine Sonderumlage wird **erst sollgestellt, wenn sie
  beschlossen ist**: Verknüpfung mit einem `versammlung.Beschluss`
  (`ergebnis='angenommen'`) **oder** manuell erfasstes Beschluss-Datum/TOP. **Vor
  Beschluss:** nur Entwurf + Anschreiben — **keine Sollstellung, keine Bankdatei**.
- **R4 Buchungsart/Konto** — Sollstellung unter **Buchungsart 930** (Kürzel SU),
  Erlöskonto **41930** (`erloeskonto_default_nr`, Auflösung via
  `sollstellung_service._erloeskonto_fuer_ba`). `ba` ist **gesetzt** (nicht NULL).
- **R5 Anschreiben zuerst** — Vor der Erhebung wird je Eigentümer ein Anschreiben
  erzeugt, das **individuell editierbar** ist (`Schreiben`-Workflow:
  entwurf → zur_pruefung → `passe_an` → `freigeben`/`versenden`). Die Erhebung
  setzt ein freigegebenes Anschreiben **und** einen Beschluss voraus. Der **Betrag
  der Sonderumlage muss im Anschreiben als Platzhalter** verfügbar sein — sowohl der
  **Gesamtbetrag** als auch der **Betrag je Eigentümer** (dazu Bezeichnung und
  Fälligkeiten/Raten), damit er automatisch personalisiert eingesetzt wird (§4.4).
- **R6 Einmalig + Raten** — Standard: **eine** Fälligkeit. Optional wird der Anteil
  je Eigentümer auf **mehrere Termine (Raten)** verteilt; **je Rate** entsteht eine
  eigene Sollstellung mit eigener `faellig_am`. **Summe der Raten je Eigentümer =
  Anteil des Eigentümers** (Restcent in die letzte Rate).
- **R7 Fälligkeit → Lastschrift** — Zu **jedem** Fälligkeitstermin wird für EVs mit
  **aktivem SEPA-Lastschriftmandat** automatisch eine **SEPA-Bankdatei** (pain.008)
  erzeugt — **ein `LastschriftLauf` je Termin**, gekoppelt an den Sonderumlage-Lauf
  (`hausgeld_sollstellungslauf`). EVs **ohne** Mandat bleiben offen (Überweiser,
  `ohne_mandat`).
- **R8 Verwendungszweck** — Lastschrift-/Buchungs-Verwendungszweck nennt die
  **Sonderumlage** (Bezeichnung, ggf. „Rate x/n"), **nicht** „Hausgeld". Der
  vorhandene `baue_verwendungszweck`-Sonderumlage-Zweig wird genutzt bzw. der
  View-Hardcode typabhängig gemacht.
- **R9 Abrechnung — Spitze & Ausweis** — Das **930-Soll wird wie 900** behandelt:
  der Sonderumlage-Soll wird der Vorauszahlungs-Seite der **Abrechnungsspitze
  hinzugerechnet** und auf der **Soll-Seite NICHT separat ausgewiesen**
  (zusammengeführt mit dem Hausgeld-Soll). **Separat ausgewiesen wird nur die
  Zahlung** — im Kontoauszug/Zahlungsnachweis der Abrechnung als Abrechnungsart 930
  „Sonderumlage". *(Soll-Seite umgesetzt 2026-12-03, §4.6.)*
- **R10 Lebenszyklus/Storno** — Die Erhebung nutzt den Lauf-Lebenszyklus
  (vorschau → freigegeben → commited). Vier-Augen folgt
  `settings.HAUSGELD_VIER_AUGEN_PFLICHT` bzw. Architekt-Entscheid. **Storno** nur
  solange **keine Tilgung** erfasst ist (`storniere_lauf`).
- **R11 GoBD/Audit** — Jede Erhebung/Storno/Beschlussbindung wird protokolliert;
  Beträge, Bezeichnung und Beschlussdatum sind **nach Commit unveränderlich**.
- **R12 Constraints/Isolation** — Die bestehenden Unique-Constraints (Lauf
  `(objekt, periode)` commited; Sollstellung `(ev, periode, typ, ba)`) sind für
  Sonderumlage **und Raten** sauber aufzulösen (§4.3). EV/Einheit kommen **nur**
  aus dem Objekt-/Beschlusskontext, nie aus einer Client-ID.
- **R13 Mehrere je Monat** — Sonderumlagen sind **ereignisgetrieben, nicht
  getaktet**: je **Objekt und Monat** sind **mehrere** Sonderumlagen zulässig (z. B.
  zwei Beschlüsse einer ETV, Dach + Rechtsstreit). Das Datenmodell blockiert das
  **nicht**; die Eindeutigkeit wird an die **konkrete Sonderumlage** gebunden, nicht
  an den Kalendermonat (§4.3).

---

## 3. Wiederverwendbare Bausteine (nicht neu bauen)

| Zweck | Vorhandenes Teil |
|---|---|
| Lauf-Lebenszyklus + Vier-Augen + Storno | `sollstellungslauf_service.py` (`erstelle_lauf_aus_vorschau`, `freigeben_lauf`, `commiten_lauf`, `_fuehre_lauf_aus`, `storniere_lauf`) |
| Einzel-Sollstellung BA 930 anlegen | `sollstellung_service.lege_sonderumlage_sollstellung_an` (`:158`) + `_erloeskonto_fuer_ba` (`:68`) + `naechste_opos_nr` |
| Betrag→Einheit-Verteilung über vs_code | `abrechnung_wp/services/wirtschaftsplan_service.berechne_verteilung` (`:62`), `_ermittle_vs_basis` (`:304`); je Einheit `verteilerschluessel_service.anteil_einheit_fuer_vs_code` (`:82`) |
| Verteilerschlüssel-Stamm + Werte | `objekte.Verteilerschluessel` (`:168`), `VerteilerschluesselWert` (`:201`) |
| Beschluss-Gate-Vorbild | `WirtschaftsplanBeschluss` + `wirtschaftsplan_beschluss_service.beschluss_buchen` (`:77`); Beschluss-Modell `versammlung.Beschluss` (`:1020`) |
| SEPA-Bankdatei (pain.008) | `sepa_lastschrift.commite_lastschriftlauf` (`:181`), `generiere_pain008` (`:304`), `erstelle_lastschrift_buchungen`/`_tilge_sollstellungen` (`:455/:387`, Sonderumlage-Zweig `:425-441`), `baue_verwendungszweck` (`:568`) |
| Mandat je EV + Lauf-Kopplung | `personen/services/sepa_mandat.mandate_fuer_evs` (`:57`); `LastschriftLauf.hausgeld_sollstellungslauf` (`models.py:1104`) |
| Editierbares Anschreiben je EV | `korrespondenz` `Schreiben` + `schreiben_service.{passe_an,freigeben,versenden}`; `serienlauf_service.erzeuge_schreiben` (`:148`); PDF `pdf_service.erzeuge_pdf` |
| Platzhalter/Rendering | `registry.py`, `kontext_service.baue_kontext` (`:454`), `render_service.render` (`:401`, Jinja-Sandbox) |
| Abrechnungsspitze | `einzelabrechnung_service.berechne_hausgeld_soll` (`:61`), `_berechne_einheit` (`:264`), PDF/Template `jahresabrechnung/einzelabrechnung.html:158-160` |

---

## 4. Architektur-Entscheidungen

> **Die endgültige Modellform, die Constraint-Auflösung (§4.3) und die
> Beschluss-/Anschreiben-Kopplung sind ein HALT für `immo-architect` (Phase 1).**
> Unten steht die **empfohlene** Richtung.

### 4.1 Datenmodell — empfohlene Richtung (App `abrechnung_wp`)

```
Sonderumlage                         # Header, in abrechnung_wp
  id
  objekt            FK(objekte.Objekt, PROTECT)
  wirtschaftsjahr   FK(objekte.Wirtschaftsjahr, PROTECT, null=True)
  bezeichnung       CharField            # R1, Pflicht, frei
  betrag_gesamt     Decimal(12,2)
  verteilerschluessel FK(objekte.Verteilerschluessel, PROTECT)   # R2
  beschluss         FK(versammlung.Beschluss, null=True, SET_NULL)  # R3
  beschluss_datum   DateField(null=True)
  beschluss_top     CharField(null=True)
  status            CharField  # entwurf | anschreiben | beschlossen | erhoben | storniert
  sollstellungslauf FK(HausgeldSollstellungslauf, null=True, SET_NULL)  # Ergebnis der Erhebung
  erstellt_am/von, erhoben_am/von, storniert_am/von/grund

SonderumlageRate                     # R6; 1..n je Sonderumlage
  sonderumlage      FK(Sonderumlage, related_name='raten')
  nr                Int                 # 1..n
  faellig_am        DateField
  anteil_prozent    Decimal(5,2)        # oder fester Teilbetrag; Summe = 100 %

SonderumlageAnteil                   # Nachweis je EV (analog WirtschaftsplanAnteil)
  sonderumlage      FK(Sonderumlage, related_name='anteile')
  eigentumsverhaeltnis FK(personen.EigentumsVerhaeltnis, PROTECT)
  einheit_nr_snapshot, vs_wert_snapshot
  betrag_anteil     Decimal(12,2)       # Summe über alle = betrag_gesamt
```

- **Warum eigener Header statt nur Lauf:** Beschluss-Gate, freie Bezeichnung,
  Raten und das editierbare Anschreiben leben **vor** der Sollstellung. Der
  `HausgeldSollstellungslauf` ist nur das **Ergebnis** der Erhebung.
- **Alternative (Architekt bewertet):** die Felder direkt am
  `HausgeldSollstellungslauf` führen (minimalinvasiv), aber dann fehlt der
  Entwurfs-/Anschreiben-Zustand vor der Sollstellung → Header bevorzugt.

### 4.2 Verteilung (R2)

- `berechne_verteilung` verteilt **je Einheit**; für die Sollstellung braucht es
  das **aktive `EigentumsVerhaeltnis` je Einheit** (Einheit→EV-Mapping; „aktiv" =
  `ende IS NULL`). Mehrere Einheiten eines Eigentümers werden je EV einzeln
  sollgestellt (konsistent zum Hausgeld-Nebenbuch).
- **Restcent-Ausgleich:** `berechne_verteilung` macht **keinen** Restcent-Ausgleich
  (nur `quantize`, Toleranz `|diff| ≤ 0.10`). Für eine Sonderumlage muss die Summe
  der Anteile **exakt** `betrag_gesamt` ergeben → **Restcent-Regel festlegen**
  (empfohlen: Differenz auf den größten Anteil / letzte Einheit). **HALT-B.**

### 4.3 Erhebung + Constraint-Auflösung (**HALT-C**)

**Fachliche Vorgabe (R13):** Je Objekt und Monat sind **mehrere** Sonderumlagen
zulässig. Das Modell muss das erlauben — die Eindeutigkeit hängt an der konkreten
Sonderumlage, nicht am Monat.

Erhebung (nach Beschluss) erzeugt **einen** Sonderumlage-Lauf je Sonderumlage
(`typ='sonderumlage'`) und darunter **je EV × Rate** eine Sollstellung über
`lege_sonderumlage_sollstellung_an` (BA 930, `faellig_am` = Rate-Termin, `periode`
= Fälligkeitsmonat der Rate). Beide bestehenden Unique-Constraints blockieren das
heute und sind aufzulösen:

1. **Lauf `unique (objekt, periode) WHERE commited`** (`models.py:1511`) ist eine
   reine **Hausgeld-/Abrechnungs-Regel** („ein getakteter Lauf je Objekt + Monat").
   **Empfehlung:** die Bedingung auf die getakteten Typen einschränken, damit
   Sonderumlage **ausgenommen** ist (beliebig viele je Monat):
   ```python
   condition=Q(status='commited', typ__in=['hausgeld_monat', 'abrechnungsergebnis_jahr'])
   ```
   **Nicht ausreichend:** die Constraint nur um `typ` erweitern
   (`(objekt, periode, typ)`) — zwei Sonderumlage-Läufe im selben Monat kollidierten
   dann weiter (beide `typ='sonderumlage'`).
2. **Sollstellung `unique (ev, periode, sollstellungs_typ, ba)`** (`models.py:1602`,
   greift **immer**, nicht nur bei commited): zwei Sonderumlagen für denselben EV im
   selben Monat sind als `(ev, periode, 'sonderumlage', 930)` ununterscheidbar.
   **Empfehlung:** die eine Constraint in **zwei bedingte** aufteilen —
   - alles außer Sonderumlage wie heute:
     `(ev, periode, typ, ba)` mit `condition=~Q(sollstellungs_typ='sonderumlage')`;
   - Sonderumlage mit eigenem Schlüssel an der konkreten Sonderumlage/dem Lauf:
     `(ev, sollstellungslauf, faellig_am)` mit `condition=Q(sollstellungs_typ='sonderumlage')`.

   Das erlaubt **mehrere Sonderumlagen je Monat** (unterschiedlicher `sollstellungslauf`),
   trennt **Raten** über `faellig_am` und verhindert weiterhin eine echte
   Doppel-Sollstellung **innerhalb derselben** Sonderumlage.

**Verworfen:** `periode` des Laufs als technischen Schlüssel zweckentfremden (ein
Nicht-Monatserster je Sonderumlage) — das überlädt ein fachliches Feld semantisch,
ist auf Tagesebene nicht garantiert eindeutig und fehleranfällig.

Der Architekt bestätigt die genauen Felder und die Django-Umsetzung (mehrere
bedingte `UniqueConstraint`s); **Migration nur nach Freigabe** (Bestandsdaten).

### 4.4 Anschreiben (editierbar, R5)

Neuer Korrespondenz-**Anlass `'sonderumlage'`** (`Vorlage.ANLASS_CHOICES`
`models.py:63`, `registry.ANLAESSE :17`, `GRUPPEN_JE_ANLASS :31`,
`test_registry.py:55` angleichen) mit einer **Platzhaltergruppe `sonderumlage`**
(`bezeichnung`, `betrag_gesamt`, **`betrag_anteil` je Eigentümer**, Fälligkeiten).
Der **Pro-EV-Betrag** ist heute nicht abbildbar (Serienlauf-Eingabewerte sind für
alle gleich) → neue Kontextgruppe in `kontext_service._GRUPPEN` + `registry`, die
den `SonderumlageAnteil` des jeweiligen EV liest. Erzeugung je EV über
`serienlauf_service.erzeuge_schreiben`; Editieren via `schreiben_service.passe_an`
(Vorlage `einzeln_bearbeitbar=True`); Freigabe/Versand wie gehabt. **HALT-D:**
Architekt bestätigt Kontextgruppe vs. Pro-Schreiben-Eingabewert.

### 4.5 Lastschrift/Bankdatei (R7/R8)

Zu jeder Rate-Fälligkeit wird ein `LastschriftLauf` aus dem Sonderumlage-Lauf
gebildet (Kopplung `hausgeld_sollstellungslauf`). **Wiederverwendung:**
`commite_lastschriftlauf` (kein Typ-Filter) + `mandate_fuer_evs` + `generiere_pain008`
+ `erstelle_lastschrift_buchungen` (`_tilge_sollstellungen` hat den Sonderumlage-Zweig
schon). **Anzupassen:** (a) Autopilot-Filter `auto_pipeline_service.py:171-172`
(`'hausgeld'` → `__in=['hausgeld','sonderumlage']` oder Typ-Parameter) **oder** ein
dedizierter Sonderumlage-Lastschrift-Trigger je Fälligkeit; (b) Verwendungszweck
typabhängig (`baue_verwendungszweck` nutzen statt Hardcode „Hausgeld",
`views.py:~1550`). **Automatik vs. manuell** (sofort bei Fälligkeit per Job oder per
Knopf „Bankdatei erzeugen"): Architekt/Nutzer-Entscheid.

### 4.6 Abrechnungsspitze (R9)

**Soll-Seite — umgesetzt 2026-12-03:** `berechne_hausgeld_soll`
(`einzelabrechnung_service.py`) filtert jetzt
`sollstellungs_typ__in=('hausgeld', 'sonderumlage')`. Der Sonderumlage-Soll fließt
damit wie 900 in `hausgeld_soll_gesamt` und über die unveränderte Formel in die
Abrechnungsspitze ein — **ohne eigene Soll-Zeile** (R9). `obj_hg_soll`
(`pdf_service.py`) und die Freigabe-Sollstellung profitieren automatisch. Tests
angepasst/ergänzt (`test_storniert_und_vorjahr_zaehlen_nicht_sonderumlage_schon`,
`test_sonderumlage_erhoeht_soll_und_mindert_spitze`).

**Zahlungs-Seite — offen (Teil der Erhebung):** Der Kontoauszug/Zahlungsnachweis in
der Abrechnung (`pdf_service.py` `ka_gruppen`, gruppiert nach `split__ba__nr`,
filtert heute `sollstellungs_typ='hausgeld'`) soll die **Sonderumlage-Zahlung als
Abrechnungsart 930 separat ausweisen**. Hürde: Sonderumlage-Sollstellungen haben
**keine Splits** (`SollstellungSplit` nur für Hausgeld) — der split-basierte
Kontoauszug erfasst sie heute nicht. Lösung (Architekt): den Zahlungs-Kontoauszug um
Sonderumlage-Zahlungen erweitern (ohne Split, BA direkt aus `ss.ba`). Erst relevant,
sobald der Erhebungs-/Zahlungspfad existiert.

---

## 5. Backend — zu bauen

1. **Migration** (`immo-builder`, nach HALT-A/-C): Modelle §4.1; Constraint-Auflösung
   §4.3; Buchungsart-930-Stand verifizieren/vereinheitlichen (Migration vs.
   Seed-Command-Konflikt). Idempotent, vorwärts **und** rückwärts lauffähig.
2. **Verteil-Service** `sonderumlage_service.py` (abrechnung_wp): `simuliere(objekt,
   betrag, vs_code, raten) -> Vorschau je EV` (Verteilung + Einheit→EV + Restcent R2);
   `erstelle_entwurf(...)`, `binde_beschluss(su, beschluss|datum/top)`.
3. **Erhebungs-Service** (Brücke zu buchhaltung): `erhebe(su, user)` — **nur wenn
   beschlossen** (R3) **und** Anschreiben freigegeben (R5); legt Sollstellungslauf
   (typ='sonderumlage') + je EV×Rate `lege_sonderumlage_sollstellung_an` (BA 930,
   `faellig_am`); setzt `su.sollstellungslauf`, `status='erhoben'`. Storno via
   `storniere_lauf`.
4. **Lastschrift je Fälligkeit** (R7/R8): Trigger, der je Rate-Termin
   `commite_lastschriftlauf` für 930-Sollstellungen anstößt; Autopilot-/
   Verwendungszweck-Anpassung §4.5.
5. **Abrechnungsspitze** §4.6 (Filter + separater Ausweis + Testanpassung).
6. **Anschreiben** §4.4 (Anlass + Kontextgruppe + Serienlauf-Anbindung).
7. **API** `SonderumlageViewSet` + Actions `simulieren` / `anschreiben-erzeugen` /
   `beschluss-binden` / `erheben` / `bankdatei` / `stornieren`.

## 6. Frontend — zu bauen

1. **Menüpunkt** „Sonderumlage" in `Sidebar.tsx` Gruppe `abrechnungWpItems`
   (`:42-45`), Route in `App.tsx` (`/abrechnung-wp/sonderumlage`).
2. **Seite + Wizard**: Bezeichnung (Pflicht) → Gesamtbetrag → Verteilerschlüssel →
   Fälligkeit(en)/Raten → **Vorschau je Eigentümer** → Anschreiben erzeugen/anpassen
   → (nach Beschluss) **Erheben** → **Bankdatei**. Liste bestehender Sonderumlagen
   mit Status. Bausteine wie `Sollstellungen.tsx` / Wirtschaftsplan-Seiten.
3. **API-Client** `frontend/src/api/…` analog bestehender Buchhaltungs-/WP-Clients.

---

## 7. Orchestrierungs-Modell (Fable = nur Kontrolle)

**Fable schreibt keinen Produktivcode.** Fable zerlegt jede Phase, wählt je
Teilaufgabe den **günstigsten passenden** Subagenten, prüft dessen Ergebnis gegen
diese Spec und gibt erst dann frei.

| Subagent | Modell | Einsatz |
|---|---|---|
| `immo-explorer` | Haiku | Lesende Verifikation, Feld-/Zählabfragen, Ist-Sichtung. **Immer zuerst.** |
| `immo-builder` | Sonnet | Migration, Services, Endpunkte, Frontend, Tests. |
| `immo-architect` | Opus | **Nur** Urteilsfragen: Modellform (§4.1), Restcent (§4.2/HALT-B), Constraint-Auflösung (§4.3/HALT-C), Anschreiben-Kontext (§4.4/HALT-D), Beschluss-Gate-Rechtsregel. |

Regeln für Fable: jede Phase mit `immo-explorer` beginnen, so spät wie möglich
eskalieren, jede Agenten-/Modellwahl in **einem Satz** begründen; Subagenten können
**nicht** weiter delegieren (alle Infos im Auftrag mitgeben); an **jedem HALT**
anhalten und kompakt berichten; **irreversible/finanzwirksame** Schritte (Migration,
Commit eines Laufs, Erzeugen einer Bankdatei) **nie** ohne ausdrückliche Freigabe.

---

## 8. Phasenplan mit HALT-Punkten

### Phase 0 — Ist-Verifikation (`immo-explorer`)
Bestätige §0 am laufenden Code und ergänze: V1 Feldlisten der betroffenen Modelle;
V2 **tatsächlicher BA-930-Stand in Test-DB** (Migration vs. Seed-Command-Konflikt);
V3 Existenz Konto 41930 im Musterkontenrahmen; V4 genaue Signaturen
`commite_lastschriftlauf`/`mandate_fuer_evs`/`berechne_verteilung`; V5 Frontend-Muster
(Sollstellungen/WP-Seiten, api-Clients). **HALT 0** — Befunde vorlegen, dann
Feldnamen der Spec angleichen.

### Phase 1 — Architektur-Entscheid (`immo-architect`) — **HALT-A**
(a) Datenmodell §4.1 (eigener Header vs. Lauf-Felder); (b) **HALT-B** Restcent §4.2;
(c) **HALT-C** Constraint-Auflösung §4.3; (d) **HALT-D** Anschreiben-Kontext §4.4;
(e) Beschluss-Gate: welcher Beschluss-Zustand genügt (`ergebnis='angenommen'` bzw.
manuelles Datum). **Keine Migration vor Freigabe.**

### Phase 2 — Datenmodell & Migration (`immo-builder`)
Modelle §4.1 + Constraint-Auflösung + BA-930-Vereinheitlichung. **Akzeptanz:**
`makemigrations --check` sauber; vorwärts/rückwärts in leerer Test-DB; Bestands-
Hausgeldläufe unverändert. **HALT 2** vor Anwendung auf Bestand.

### Phase 3 — Verteilung & Erhebung (`immo-builder`)
`sonderumlage_service` (Simulation/Entwurf/Verteilung/Restcent) + Erhebung
(Sollstellungslauf 930, Raten). **Akzeptanz:** Tests Verteilungssumme = Gesamtbetrag;
Raten-Summe = Anteil; Erhebung **blockiert ohne Beschluss** (R3); Storno sauber.

### Phase 4 — Anschreiben (`immo-builder`)
Anlass + Kontextgruppe (Pro-EV-Betrag) + Serienlauf-Anbindung + Edit/Freigabe.
**Akzeptanz:** je EV ein Schreiben mit korrektem `betrag_anteil`; `passe_an`
überschreibt; Freigabe erzeugt PDF; Erhebung erst nach Freigabe (R5).

### Phase 5 — Lastschrift je Fälligkeit (`immo-builder`)
Trigger je Rate + Autopilot-/Verwendungszweck-Anpassung (§4.5). **Akzeptanz:**
Bankdatei (pain.008) enthält nur Lastschrift-EVs mit korrektem Zweck (nicht
„Hausgeld"); Überweiser in `ohne_mandat`; bestehende Lastschrift-Tests grün.
**HALT 5** vor Erzeugen einer echten Bankdatei.

### Phase 6 — Abrechnungsspitze (`immo-builder`)
Filter §4.6 + separater Ausweis + Testanpassung. **Akzeptanz:** 930-Soll fließt in
die Spitze (Test ~600 statt 100); separater Ausweis in PDF/Serializer; bestehende
Abrechnungstests grün.

### Phase 7 — Frontend (`immo-builder`)
Menüpunkt + Wizard + Liste + API-Client. **Akzeptanz:** End-to-End im Dev-Stack:
Erstellen → Vorschau → Anschreiben → (Beschluss) → Erheben → Bankdatei.

### Phase 8 — Abnahme (`immo-explorer` liest gegen, Fable prüft)
Smoke-Test gegen R1–R12, Gesamt-Testlauf. **HALT 8:** Schlussbericht an Nutzer.

---

## 9. Tests (Minimum)

- Verteilung: Summe der Anteile == `betrag_gesamt` (inkl. Restcent-Fall).
- Raten: Summe der Raten je EV == EV-Anteil; je Rate eigene `faellig_am`/`periode`.
- Beschluss-Gate (R3): Erhebung ohne Beschluss wird abgewiesen; mit Beschluss ok.
- Erhebung: Sollstellungen typ='sonderumlage', `ba.nr='930'`, Erlöskonto 41930.
- Constraints (§4.3): zwei Raten + ein Hausgeldlauf im selben Monat kollidieren nicht.
- Lastschrift: nur Lastschrift-EVs in pain.008; Zweck nennt die Bezeichnung, nicht
  „Hausgeld"; Überweiser in `ohne_mandat`; `_tilge_sollstellungen` tilgt 930.
- Abrechnungsspitze (R9): 930-Soll in der Spitze (Test ~600); separat ausgewiesen;
  900-Verhalten unverändert.
- Anschreiben (R5): je EV ein editierbares Schreiben mit korrektem `betrag_anteil`.
- Storno: solange keine Tilgung; danach abgewiesen.

---

## 10. Offene Punkte / Risiken

- **BA-930-Konflikt** (Migration `930` vs. Seed-Command `012`) — in Phase 0 am
  Test-DB-Stand klären und vereinheitlichen, sonst zeigt die Erhebung auf die
  falsche/fehlende Buchungsart.
- **Unique-Constraints** (§4.3) sind der riskanteste Teil — Migration erst nach
  HALT-C; auf Bestandsdaten nur mit Freigabe.
- **Restcent** (§4.2): ohne klare Regel weicht die Summe der Anteile vom
  Gesamtbetrag ab (heute nur Toleranz `0.10`).
- **Lastschrift-Automatik vs. Knopf** (§4.5): ob die Bankdatei automatisch zum
  Fälligkeitstermin oder manuell erzeugt wird, ist eine Nutzer-/Prozessfrage.
- **Beschluss-Anfechtung**: Rückabwicklung nach erfolgreicher Anfechtung ist v1 nur
  über Storno (solange ungetilgt) abgedeckt — ggf. v1.1.
- **Mahnwesen**: 930-OPs laufen über das bestehende Mahnwesen; prüfen, ob
  Sonderumlagen dort gesondert behandelt werden sollen (out of scope v1).

---

*Diese Anleitung ist als Orchestrator-Prompt für eine Fable-5-Session gedacht:
Fable startet mit Phase 0 und schlägt zuerst die Agenten-/Modellzuordnung für die
V1–V5-Erhebung vor, bevor der erste Subagent aufgerufen wird.*
