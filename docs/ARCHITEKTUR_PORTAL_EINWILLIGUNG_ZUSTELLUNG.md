# Architektur Portal-Einwilligung & Portal-Zustellung (Phase 1, HALT-A)

Basis: Worktree `claude/portal-einwilligung` (= origin/main 397e750 + Spec). E1–E16 gelten unverändert. Verfasser: immo-architect. HALT-A entschieden 2026-12-21: F1 ja, F2 alles über E-Post, F3 einseitig, F5 ja; F4 ersetzt durch Spec E18/E19 (Bevollmächtigter bekommt eigenen Zugang mit allen Rechten; Nachtrag folgt in §10).

## 0. Kernentscheidungen
- **K1 Migrationen:** keine Modelländerung an `korrespondenz`/`versammlung`; alle Verknüpfungen von `PortalZustellung` auf die fremden Modelle. Neue Migrationen in `portal` (0004–0006). Ausnahme: reine choices-Migration `buchhaltung 0064` (Aufgabentyp, §6).
- **K2 Kein neuer Protokollstatus `bereitgestellt`.** Portal-Zeile bleibt `SchreibenVersandprotokoll(kanal='portal', status='abgelegt')` bzw. `EVVersandprotokoll(kanal='portal', status='erfolgreich')`. Bereitgestellt/benachrichtigt/abgerufen kommt nur aus `PortalZustellung`. UI zeigt „Im Portal bereitgestellt“ bzw. „In Akte abgelegt (Altbestand)“ ohne PortalZustellung. (Bewusste Abweichung von Spec §4.4.)
- **K3 Jede Postkopie** (kostenpflichtig oder E8 kostenfrei) = zusätzliche Versandprotokoll-Zeile `kanal='epost'` + PDF im E-Post-Ordner der Quelle. epostbox übernimmt ohne Codeänderung (`epostbox/services/uebertragung_service.py:100-129`). Druckstapel unverändert (vorbehaltlich F2).
- **K4 Portal-Weiche zentral** in `kanal_service.kanal_aufloesen` (Einzelschreiben) und `zustell_service.automatischer_kanal` (Serien). Bevollmächtigte sind Typ 500, Portal nur Typ 100 → R10 automatisch über `zustell_adressat()`.

## 1. Datenmodell (portal/models.py)
FKs auf Mitarbeiter über `settings.AUTH_USER_MODEL`.

### 1.1 PortalEinwilligung (nur anhängen)
id UUID · zugang FK PortalZugang PROTECT `einwilligungen` · person FK Person PROTECT `portal_einwilligungen` · art Char(30) {portal_zustellung, zusatzkopie, werbung_demme, werbung_maurer} · wert Char(15) {erteilt, widerrufen, keine, email, post} · text_version Char(30) · text Text · text_sha256 Char(64) · quelle Char(20) {erstanmeldung, meine_daten, verwaltung} · zeitpunkt DateTime default now db_index · ip GenericIP null · user_agent Text blank · forwarded_for_roh Char(255) blank · portal_session_id UUID null (kein FK) · erfasst_von FK User null PROTECT.
Meta: Index (zugang, art, -zeitpunkt); Checks `pe_wert_passt_zur_art` (zusatzkopie ⇒ wert∈{keine,email,post}, sonst {erteilt,widerrufen}), `pe_session_bei_portalquelle` (quelle='verwaltung' OR portal_session_id NOT NULL), `pe_mitarbeiter_bei_verwaltung` (quelle≠'verwaltung' OR erfasst_von NOT NULL).
Service-Regel: Verwaltung darf nur `widerrufen` und `zusatzkopie` erfassen, nie Erteilung (F5).
Unveränderlich: save() wirft bei not _state.adding, delete() wirft; QuerySet update()/delete() werfen; Admin nur lesbar. Muster `dokumente/models.py:365-380`.
Erstanmeldung schreibt immer portal_zustellung + zusatzkopie; Werbung nur bei Haken.

### 1.2 PortoStaffel
id UUID · bezeichnung Char(60) · bis_blatt PositiveSmallInt · preis_cent PositiveInt · gueltig_ab Date · erstellt_am auto · erstellt_von FK User PROTECT. Unique (gueltig_ab, bis_blatt). Preisliste = Zeilen gleichen gueltig_ab; gilt Liste mit größtem gueltig_ab ≤ Stichtag, darin kleinste bis_blatt ≥ Blatt. Kein Update; Löschen nur unbenutzt; UI „Liste kopieren ab Datum“.

### 1.3 PortalZustellung
id UUID · zugang FK PROTECT `zustellungen` · person FK PROTECT `portal_zustellungen` · quelle Char(20) {serienlauf, einzelschreiben, versammlung, manuell} · objekt FK objekte.Objekt null PROTECT · einheit FK objekte.Einheit null PROTECT · dokument FK dokumente.Dokument PROTECT · titel Char(255) · kategorie Char(100) blank · schreiben FK korrespondenz.Schreiben null PROTECT `portal_zustellungen` · serienlauf FK korrespondenz.Serienlauf null PROTECT `portal_zustellungen` · ev FK versammlung.Eigentuemerversammlung null PROTECT `portal_zustellungen` · versandprotokoll OneToOne SchreibenVersandprotokoll null SET_NULL `portal_zustellung` · ev_versandprotokoll OneToOne EVVersandprotokoll null SET_NULL `portal_zustellung` · kopie_versandprotokoll OneToOne SchreibenVersandprotokoll null SET_NULL `portal_postkopie` · kopie_ev_versandprotokoll OneToOne EVVersandprotokoll null SET_NULL `portal_postkopie` · einwilligung FK PortalEinwilligung PROTECT `zustellungen` · bereitgestellt_am DateTime default now db_index · benachrichtigt_am null · benachrichtigung_fehler Text blank · erinnert_am null · erinnerung_fehler Text blank · zuerst_abgerufen_am, zuletzt_abgerufen_am null · abruf_anzahl PositiveInt 0 · kopie_kanal Char(10) {keine,email,post} · kopie_status Char(15) {nicht_noetig,offen,erledigt,fehlgeschlagen} · kopie_fehler Text blank · post_kostenfrei Bool False · seiten, blatt PositiveSmallInt null · doppelseitig Bool False · porto_stufe FK PortoStaffel null PROTECT · porto_cent, seitenpreis_cent, kosten_cent PositiveInt null · zurueckgezogen_am null · zurueckgezogen_grund Text blank · zurueckgezogen_von FK User null PROTECT · aufgabe_gemeldet Bool False.
Meta: Indizes (zugang,-bereitgestellt_am), (serienlauf), (ev), (benachrichtigt_am, zuerst_abgerufen_am, erinnert_am). UniqueConstraint (zugang, dokument) condition zurueckgezogen_am IS NULL `uniq_portal_zustellung_dokument_aktiv`. Check `pz_hoechstens_eine_quelle` (höchstens eines von schreiben/ev).
`stelle_bereit` idempotent: existierende aktive Zeile zurückgeben ohne neue Mail; IntegrityError beim Wettlauf abfangen, neu laden. Nur Status-/Zählerfelder über Services änderbar; Rückzug löscht nichts.

### 1.4 PortalDokumentAbruf (nur anhängen)
id UUID · zustellung FK PROTECT `abrufe` · zugang FK PROTECT · portal_session_id UUID null · zeitpunkt default now · art Char(10) {ansicht, download} · ip GenericIP null · user_agent Text blank. Index (zustellung,-zeitpunkt). Schutz wie 1.1.

### 1.5 WerbeExport (nur anhängen)
id UUID · zeitpunkt default now · erstellt_von FK User PROTECT · firma Char(10) {maurer, demme} · anzahl_neu, anzahl_widerrufen PositiveInt · einwilligungen M2M PortalEinwilligung `werbe_exporte` (einmalig in erstelle_export gesetzt).

### 1.6 Bestehende Modelle
- SchreibenVersandprotokoll, EVVersandprotokoll: unverändert.
- `buchhaltung.FrontofficeAufgabe.AUFGABE_TYP_CHOICES` (`buchhaltung/models.py:1798-1811`) += ('portal_zustellung', 'Portal-Zustellung: Problem') → `buchhaltung 0064_alter_frontofficeaufgabe_aufgabe_typ`.
- settings.py unter PORTAL_VERWALTER_NAME (~Z.210): PORTAL_EINWILLIGUNG_AKTIV, PORTAL_ZUSTELLUNG_AKTIV (False, Parser wie KORRESPONDENZ_MAHNWESEN_AKTIV Z.217-219), PORTAL_ERINNERUNG_NACH_TAGEN=3, PORTAL_POST_SEITENPREIS_CENT=30, PORTAL_POST_DRUCK_DOPPELSEITIG=False.

## 2. Migrationen
main: portal 0003, korrespondenz 0009, versammlung 0015, buchhaltung 0063. Branch mietbuchhaltung-5882b3 nicht rebased (eigene buchhaltung 0063…0094, korrespondenz 0010, personen 0027–0035).
Gewählt (b): portal 0004_einwilligung (dep portal 0003, personen 0026) · portal 0005_postfach (dep korrespondenz 0009, versammlung 0015, dokumente 0015, objekte-Blatt main) · portal 0006_werbeexport · buchhaltung 0064 (Merge in buchhaltung später ohnehin nötig; choices vereinigen).
Code-Konflikte mit Mietbuchhaltung: nur schreiben_service.versenden (2 Zeilen), settings.py. druckstapel_service nicht anfassen.

## 3. Sperrlogik
`portal/auth.py:102-114` IstPortalNutzer.has_permission nach isinstance-Prüfung:
```python
if not settings.PORTAL_EINWILLIGUNG_AKTIV or getattr(view, 'einwilligung_frei', False):
    return True
if einwilligung_service.einwilligung_erforderlich(request.portal_zugang):  # auf request cachen
    raise EinwilligungErforderlich()  # APIException 403, detail={'code':'einwilligung_erforderlich','detail':'…'}
return True
```
- Freistellung per View-Attribut `einwilligung_frei=True`: nur AbmeldenView (views.py:132) und neue EinwilligungView. Anonyme Token-Views unberührt.
- Name/Anrede für Willkommen-Seite aus GET einwilligung/.
- einwilligung_erforderlich: jüngste portal_zustellung-Zeile fehlt / widerrufen / text_version ≠ aktuell. Werbe-Versionen erzwingen nichts.
- zustellung_gueltig: jüngste portal_zustellung-Zeile = erteilt (versionsunabhängig).
- Schalter aus: keine Sperre, Endpunkte funktionieren, erforderlich=False. MagicLinkEinloesenView liefert immer `einwilligung_erforderlich`.
- Widerruf `zustellung_widerrufen(zugang, request|mitarbeiter)` atomar: Zeile widerrufen; zugang.sessions.all().delete(); zugang.aktiv unverändert; FrontofficeAufgabe portal_zustellung je Objekt aus einheiten_service.aktive_evs(person); bestehende Zustellungen bleiben; Erinnerungen entfallen.
- Bestandsnutzer: keine Datenmigration; Sperre beim nächsten Request.

## 4. Anbindung (nur mit PORTAL_ZUSTELLUNG_AKTIV)
- `portal/services/zustellweg_service.py`: portal_moeglich(zusteller) = Schalter ∧ person_typ=='100' ∧ Zugang status=='aktiv' ∧ zustellung_gueltig ∧ zugang_service.person_email(zusteller).
- `portal/services/postfach_service.py`: stelle_bereit(person, dokument, *, quelle, titel, kategorie='', objekt=None, einheit=None, schreiben=None, serienlauf=None, ev=None, post_kostenfrei=False) → legt an, Seiten/Blatt/Porto, kopie_kanal aus aktuellem Stand, kopie_status (offen bei post/kostenfrei sonst nicht_noetig), on_commit benachrichtige_zustellung.delay(id). Kein E-Post-PDF. vermerke_postkopie(zustellung, protokoll=None, ev_protokoll=None, fehler=''), zurueckziehen(zustellung, grund, user). Physischer E-Post-Teil macht die Quelle.

### 4.1 Serienbriefe (zustell_service.py)
- automatischer_kanal (Z.62-73): Schalter an → portal_moeglich; Schalter aus → altes _hat_portalzugang byte-gleich.
- zustelle (Z.228): Override portal ohne portal_moeglich (Schalter an) → Rückfall auf automatischen Kanal ohne Portal, Hinweis.
- _zustelle_portal (Z.189-207): Schalter an → _zustelle_portal_postfach: stelle_bereit(quelle='serienlauf', serienlauf, schreiben, einheit, objekt), Protokoll PORTAL/'abgelegt' verknüpfen, keine Mail-Brücke, Schreiben → versendet, bei Kopie post _zustelle_postkopie (Logik _zustelle_epost Z.172-186 ohne Statusübergang, Zeile EPOST/'erfolgreich'). Fehlende Anschrift → kopie_status fehlgeschlagen + Aufgabe.

### 4.2 Einzelschreiben
- kanal_service.kanal_aufloesen (Z.80-99) nach Wunschprüfung, vor `if wunsch=='brief'`: `if kanal != 'brief' and zustellweg_service.portal_moeglich(person): return KanalEntscheidung('portal')` (lazy import; Docstring anpassen).
- kanal_service.auch_brief (Z.102-108): `if schreiben.kanal == 'portal': return False` → braucht_brief False → _schliesse_ab_wenn_fertig setzt versendet; nie im Druckstapel.
- schreiben_service.versenden (Z.515) einzige Einfügung:
```python
schreiben.kanal = entscheidung.kanal
if entscheidung.kanal == 'portal':
    portal_anbindung_service.stelle_schreiben_bereit(schreiben, user)
```
  neues `korrespondenz/services/portal_anbindung_service.py`: Protokoll PORTAL/'abgelegt', stelle_bereit(quelle='einzelschreiben', post_kostenfrei=ist_letzte_mahnstufe(...)), Postkopie bei kopie_kanal=='post' oder kostenfrei via epost_service.verzeichnis_fuer_schreiben (EINZEL_<id>) + schreibe_pdf + Protokoll EPOST/'erfolgreich'.
- Letzte Mahnstufe (E8): Portal + kostenfreie Postkopie; CSV kostenfrei=ja, kosten_cent=0.
- Schreiben vor Zustimmung mit kanal='brief' geht als Brief (bewusst).

### 4.3 Versammlung (einladung_service.py)
- _hat_portalzugang (Z.99-111) → portal_moeglich(person).
- versandplan (347-412): portal_verfuegbar = PORTAL_ZUSTELLUNG_AKTIV, Hinweis passend.
- versende_einladungen Portal-Zweig (595-602): persoenlich=_email_pdf, dokument=_lege_persoenliche_einladung_ab, stelle_bereit(quelle='versammlung', ev, objekt); nach EVVersandprotokoll.create (658-663) ev_versandprotokoll verknüpfen; Postkopie über bestehenden E-Post-Zweig (epost_verzeichnis, _schreibe_epost, epost_zeilen → versand.csv) + zweite EVVersandprotokoll(kanal='epost'); ergebnis['postkopien'] nicht in gesamt.
- Benachrichtigung über portal.mail_service; Gate mailversand_aktiv gilt nicht. pruefe_ladungsfrist informativ.

## 5. Seiten, Blatt, Porto
seiten = pymupdf.open(stream=bytes, filetype='pdf').page_count; Bytes über beleg_service.dokument_pfad(dokument). blatt = ceil(seiten/2) bei PORTAL_POST_DRUCK_DOPPELSEITIG sonst seiten; doppelseitig speichern. Nur bei Postkopie: porto_stufe (Stichtag localdate), seitenpreis_cent, kosten_cent = porto + seiten*seitenpreis (0 bei kostenfrei). Ohne Stufe: NULL, CSV „Porto fehlt“, höchstens eine offene Aufgabe „Porto-Staffel fehlt“ je Objekt. Nie schätzen.

## 6. Benachrichtigung, Erinnerung, Aufgaben
- mail_service._sende (Z.108-121) += `anhaenge: list[tuple[name, bytes, mime]] | None = None` → mail.attach.
- versende_neues_dokument(zustellung, mit_anhang), versende_erinnerung(zustellung); Vorlagen templates/email/portal_neues_dokument.{txt,html}, portal_erinnerung.{txt,html} (Titel, Datum, Link; kein Inhalt). Empfänger zugang_service.person_email(person).
- portal/tasks.py: benachrichtige_zustellung(id) (select_for_update, Abbruch wenn benachrichtigt/zurückgezogen; Fehler inkl. VersandNichtKonfiguriert → benachrichtigung_fehler + einmal Aufgabe); erinnere_ungeoeffnete() (benachrichtigt ≤ now−N, nicht abgerufen, nicht erinnert, nicht zurückgezogen, zustellung_gueltig; je Zeile eigene Transaktion select_for_update(skip_locked)). Muster vorgaenge/tasks.py:19.
- Beat: 'portal-erinnerung-taeglich-08uhr': task 'portal.erinnere_ungeoeffnete', crontab(hour=8, minute=0).
- Aufgaben: buchhaltung.FrontofficeAufgabe (models.py:1792-1849), objekt Pflicht, erstellt_von = Systembenutzer nach `epostbox/services/uebertragung_service.py:292-318` (_system_user). Objekt aus zustellung.objekt sonst erstes aus aktive_evs; ohne Objekt nur Log. Verwaltungs-Aktion „Benachrichtigung erneut senden“.

## 7. Builder-Pakete (jedes mit Schalter aus allein grün)
- **P2a Backend Einwilligung:** 1.1 + portal 0004, buchhaltung models + 0064, einwilligung_text.py, einwilligung_service.py, auth.py, views_einwilligung.py, urls.py, views.py (MagicLink-Feld, einwilligung_frei am Abmelden), serializers, views_verwaltung.py (Status + Action einwilligungen), admin.py, settings.py. Endpunkte GET/POST portal/einwilligung/, PATCH portal/meine-daten/zustellung/, POST portal/meine-daten/zustellung/widerrufen/. Tests Spec 1–8, Schalter aus, Verwaltung darf nicht erteilen.
- **P2b Frontend Einwilligung:** PortalWillkommen.tsx + Route, PortalAnmelden.tsx, api/portal.ts (403 → /portal/willkommen), MeineDaten.tsx, PortalZugangKarte.tsx. HALT-B.
- **P3a Backend Postfach:** 1.2–1.4 + 0005, zustellweg_service, postfach_service, mail_service Anhänge + Vorlagen, tasks + Beat, GET portal/dokumente/, GET portal/dokumente/<uuid>/datei/?art=ansicht|download (Abruf atomar, F(), 404 fremd/zurückgezogen). Verwaltung: zustellungen (Filter, zurueckziehen, benachrichtigung-wiederholen, bereitstellen), porto-staffel (list/create/destroy unbenutzt, kopieren). Tests 9–12, 14a, Idempotenz.
- **P3b Frontend Postfach:** Reiter Dokumente, Verwaltungsliste, Porto-Staffel-Seite. HALT-C.
- **P4a Backend Korrespondenz:** zuerst Charakterisierungstests (eigener Commit), dann zustell_service, kanal_service, schreiben_service (2 Zeilen), portal_anbindung_service. Tests 12, 13, 15, Override-Rückfall, epost_paket, epostbox.
- **P4b Backend Versammlung:** einladung_service. Tests versandplan byte-gleich, Portal-Zweig, Postkopie, Bevollmächtigter.
- **P4c Backend CSV & Werbe-Export:** postkopie_csv.py, Endpunkt portal-verwaltung/postkopien/csv/?serienlauf=|ev=|monat=YYYY-MM; WerbeExport + 0006, werbe_export_service.py, werbe-export/ + gesamtliste/. Tests 14, 14b, 14c.
- **P4d Frontend Zustellung:** Spalten in Versandübersichten, CSV-Knöpfe, Postkopien Einzelschreiben, Werbe-Export. HALT-D.

## 8. Entscheidungsfragen HALT-A
F1 Demme-Haken „per E-Mail“ (O7) – Empfehlung ja.
F2 Papierkopien alle über E-Post (epostbox) inkl. letzter Mahnstufe für Portal-Nutzer (nicht mehr Druckstapel) – Empfehlung ja; Rückfrage EPOSTBOX_AKTIV auf Prod.
F3 Einseitig/doppelseitig (O3d) – Empfehlung einseitig.
F4 Eigentümer mit Bevollmächtigtem müssen auch zustimmen, Zusatztext – Empfehlung ja.
F5 Verwaltung darf nur Widerruf/Zusatzkopie eintragen, nie Zustimmung – Empfehlung ja.

## 9. Risiken
1 Rechtstexte fehlen (Platzhalter-Version `entwurf`). 2 Einschalten Einwilligung sperrt Bestandsnutzer. 3 Einschalten Zustellung: Porto-Staffel, SMTP; epostbox löst echte Briefe aus. 4 Altes Übergangs-Routing bleibt bei Schalter aus. 5 Magic Link ggf. an Bevollmächtigten (zugang_service.py:77-85). 6 Förmliche Zustellungen nur über Brief-Override. 7 Fehler in stelle_bereit → Rollback, Papier statt Portal. 8 Merge-Konflikte klein. 9 Sperrprüfung eine Abfrage je Request. 10 Postkosten als Snapshot.

## 10. Nachtrag Bevollmächtigten-Zugang (E18/E19)

Gilt verbindlich: E18 (Typ 500 hat eigenen Zugang mit allen Rechten für alle vertretenen Eigentümer, inkl. Bank/SEPA), E19 (Eigentümer mit Bevollmächtigtem wird nicht eingeladen, eigener Zugang ruht), E21. Ersetzt K4-Satz „Portal nur Typ 100“ und Risiko 5. Fundstellen: Stand Worktree 983b1d5 + P2a-Zwischenstand.

### 10.1 Kernkonzept „für wen handelt dieser Zugang“
`zugang.person` = **handelnde Person** (Login, Einwilligung, eigene Kontaktdaten). Datenzugriff läuft nur noch über die **vertretenen Eigentümer**. Neu in `portal/services/zugang_service.py`:
```python
def ist_bevollmaechtigter(zugang) -> bool          # zugang.person.person_typ == '500'
def vertretene_eigentuemer(zugang) -> list[Person]
    # Typ 100: [person] (leer, wenn ruht); Typ 500: person.vertretene_personen.filter(person_typ='100').order_by('nachname','vorname')
def ruht_grund(zugang) -> str | None
    # Typ 100 mit zustellungsbevollmaechtigter_id → 'bevollmaechtigter'; Typ 500 ohne vertretene → 'keine_vertretenen'; sonst None
def eigentuemer_auswahl(zugang, wert) -> list[Person]      # wert None/'' → alle; sonst genau einer; fremd/ungültige UUID → Http404
def eigentuemer_einzeln(zugang, wert) -> Person            # Pflicht bei >1 (400 'Bitte wählen Sie einen Eigentümer.'), bei 1 implizit; fremd → 404
```
- Auswahl wird **nur gegen die serverseitige Liste** aufgelöst (Muster `sepa_mandat_service._finde_bereich` Z.344-350); Docstring-Regel in `auth.py:8-10`, `views.py:13-14` entsprechend umformulieren („Client wählt nur innerhalb der aus der Sitzung abgeleiteten Liste“). 404 statt 403.
- Parameter: GET `?eigentuemer=<uuid>`, POST/PATCH Body `eigentuemer_id`. Typ 100: optional, nur eigene ID zulässig.
- `auth.py` cacht `request.portal_vertretene` (eine Abfrage je Request).
- Neuer Endpunkt `GET portal/kontext/` → `{rolle: 'eigentuemer'|'bevollmaechtigter', name, vertretene: [{id, name, personennummer}]}`. `MagicLinkEinloesenView` (views.py:123-129) liefert zusätzlich `rolle`.

**Umzustellende Stellen** (heute `zugang.person` für Datenzugriff):
| Stelle | Umstellung |
|---|---|
| `views.py:150` MeineEinheiten | `meine_einheiten(eigentuemer_auswahl(...))` |
| `views.py:154-173` `_meine_daten_dict` | bleibt für Eigen-Daten; IBAN/Mandat-Felder nur bei Typ 100; Eigentümerdaten → `eigentuemer_daten_dict(person)` (§10.2) |
| `views.py:188-190` Kontakt PATCH | unverändert = eigene Kontaktdaten (zugang.person) |
| `views.py:205-207` Bankverbindung | `aktualisiere_bankverbindung(zugang, eigentuemer_einzeln(...), daten)` |
| `views.py:248` E-Mail-Änderung, `stammdaten_service.py:249,274` | bleibt: Login-Adresse des Zugangs |
| `views.py:307` SEPA-Status | `status_fuer(zugang, eigentuemer_einzeln(...))` |
| `views.py:327-333` SEPA anfordern | + `eigentuemer` (aus `eigentuemer_id`) |
| `views_konto.py:51` Saldo | `vertrag__person__in=auswahl`; Ergebnis + `eigentuemer_id/_name` (serializers_konto) |
| `views_konto.py:109` Fälligkeiten | `eigentumsverhaeltnis__person__in=auswahl`; + `eigentuemer_name` |
| `views_vorgaenge.py:70,123,144` | `portal_sichtbare_vorgaenge(auswahl bzw. alle vertretenen)` |
| `views_vorgaenge.py:75-108` Anlage | Eigentümer = vertretene Person mit aktivem EV an `einheit_id`; mehrere → `eigentuemer_id` Pflicht; `person=eigentuemer`. Bei Typ 500 Beschreibung/Antwort mit Vorspann „Eingereicht über das Portal von {name} (Zustellungsbevollmächtigter)“ (keine Modelländerung) |
| `vorgaenge/services/vorgang_service.py:342-396` | `portal_sichtbare_vorgaenge`/`portal_aktive_einheit` akzeptieren Person oder Liste (`person__in`) |
| `einheiten_service.py:72-106` | `meine_einheiten(personen: list)`; Einheit-Eintrag + `eigentuemer: [{id,name}]` (Miteigentümer, die beide vertreten sind, nicht doppelt); `aktive_evs(person)` Z.53 bleibt je Person |
| `stammdaten_service.py:116-118` | `aktualisiere_kontakt(zugang, daten, person=None)` (None → zugang.person) |
| `stammdaten_service.py:191-205` | `aktualisiere_bankverbindung(zugang, person, daten)` |
| `stammdaten_service.py:92-102` `protokolliere` | + `zugang=None` → neues Feld `PersonStammdatenAenderung.zugang` (FK null, PROTECT) = wer geändert hat |
| `sepa_mandat_service.py:288-298, 353-428, 469-477, 600-607` | §10.7 |
| `einwilligung_service.py:183-199` (P2a) | Aufgaben je Objekt über `aktive_evs` **aller vertretenen** Eigentümer; Text nennt Bevollmächtigten + Eigentümer |
| `auth.py:95` `PortalNutzer.person` | bleibt handelnde Person |
| `serializers.py:134-151` Verwaltung | + `rolle`, `ruht_grund`, `vertretene` |

**Oberfläche** (`frontend/src/pages/portal/*`): `PortalLayout.tsx` lädt `kontext`; bei `vertretene.length > 1` Auswahl „Eigentümer: Alle | A | B“ in der Kopfzeile (React-Context + `sessionStorage`), Kopfzeile „Zustellungsbevollmächtigter für …“. Alle Listen-Abfragen in `api/portal.ts` bekommen `eigentuemer?` und queryKey-Anteil; Listen zeigen bei Rolle Bevollmächtigter eine Eigentümer-Spalte/-Badge. Schreibaktionen (SEPA-Knopf Z.76, Bank, Vorgang anlegen) verlangen einen konkreten Eigentümer: bei „Alle“ fragt der Dialog zuerst danach.

### 10.2 Meine Daten
- **Eigen-Daten des Zugangs** (`GET/PATCH portal/meine-daten/`, `POST …/email/`): Name, Anschrift, Telefon, Login-E-Mail der handelnden Person. Beim Bevollmächtigten ist das zugleich die Zustellanschrift für alle Vertretenen (E-Post nimmt `zustell_adressat()`) – gewollt. Felder `iban/bic/hat_aktives_mandat/mandatsreferenz` nur bei Typ 100, sonst leer; + `rolle`, `vertretene`.
- **Daten des Eigentümers** (neu, uniform für beide Rollen): `GET portal/eigentuemer/<uuid>/` → Name, Personennummer, Anschrift, Telefon, IBAN, Mandat; `PATCH portal/eigentuemer/<uuid>/` → Anschrift/Telefon (E18 „alles“). Die E-Mail des Eigentümers wird im Portal nicht geändert (sie ist keine Login-Adresse mehr). Bank weiter über `PATCH portal/meine-daten/bankverbindung/` mit `eigentuemer_id`, SEPA über §10.7. Jede Änderung: `PersonStammdatenAenderung(person=Eigentümer, zugang=handelnder Zugang, quelle='Portal-Bevollmächtigter')` (neue Konstante, quelle ist CharField ohne choices).
- `MeineDaten.tsx`: Block „Meine Kontaktdaten“ + je vertretenem Eigentümer eine Karte (Anschrift, Bank, Mandat).

### 10.3 Einladen, Ruhen, Aufwachen
`views_verwaltung.einladen` (Z.62-97):
- zulässig: Typ 100 **ohne** Bevollmächtigten, Typ 500 mit ≥1 vertretenem Typ-100.
- Typ 100 mit Bevollmächtigtem → 400 „Für diese Person ist {Name} als Zustellungsbevollmächtigter eingetragen. Bitte laden Sie den Bevollmächtigten ein.“ (E19). Typ 500 ohne Vertretene → 400.
- Empfänger = `person_email(person)` (statt `zustell_email`, Z.75). Zusätzlich 400, wenn die Adresse bereits Login-Adresse eines anderen aktiven, nicht ruhenden Zugangs ist (§10.4).
- `PERSON_TYP_EIGENTUEMER` (Z.31) → `PORTAL_PERSON_TYPEN = ('100', '500')`.

**Ruhen statt Löschen:** `ruht_grund(zugang)` wird live berechnet, kein Feld, keine Migration, keine Signale. Wirkung:
- `PortalZugang.status` (models.py:78-84) liefert `'ruht'` vor `eingeladen/aktiv` (nach `gesperrt`).
- `auth.py:61` nach der aktiv-Prüfung: `if zugang_service.ruht_grund(zugang): raise AuthenticationFailed(...)` → laufende Sitzungen wirken sofort nicht mehr.
- `zugang_service._pruefe_gueltig` (Z.253) wirft `ZugangGesperrt` bei Ruhen (Einladung, Magic Link, SEPA-Token, E-Mail-Bestätigung).
- `finde_zugang_per_email` überspringt ruhende Zugänge.
- Einwilligungen, Zustellungen, Anträge bleiben unverändert erhalten.
- Folge für das alte Routing: `zustell_service._hat_portalzugang` (Z.53-59) prüft `status == 'aktiv'` → ruhende fallen automatisch raus.

**Aufwachen** nach Entfernen des Bevollmächtigten: Eigentümer-Zugang ist automatisch wieder nutzbar; seine alte (nicht widerrufene) Zustimmung gilt weiter (R8-Logik unverändert). Der Zugang des Ex-Bevollmächtigten verliert sofort die Sicht auf diesen Eigentümer; ohne weitere Vertretene ruht er (`keine_vertretenen`). Offene SEPA-Anträge scheitern bei der Bestätigung (§10.7). Die Verwaltung sieht beides in `PortalZugangKarte`.

`PortalZugangKarte.tsx` / `PersonDetail.tsx:132-133`: Karte auch für Typ 500 (Liste der Vertretenen). Für Typ 100 mit Bevollmächtigtem: Hinweis „Portal läuft über {Name} (Status)“, kein Einladen-Knopf; besteht ein eigener Zugang: Badge „Ruht (Bevollmächtigter eingetragen)“.

### 10.4 Magic Link / E-Mail-Suche
- `finde_zugang_per_email` (Z.88-119): Treffer **nur** über `person_email(zugang.person)`; den Abgleich über `zustell_email` (Z.116) streichen. Das war der alte Umweg, mit dem der Bevollmächtigte in den Eigentümer-Zugang kam. Mit E19 wäre er gefährlich: Eine Adresse würde auf mehrere Zugänge passen. Gefiltert wird `aktiv=True` und nicht ruhend. **Genau ein Treffer → Zugang; mehrere → None + `logger.error`** (neutrale Antwort bleibt, kein Orakel).
- `MagicLinkAnfordernView` (views.py:86-88): Versand an `person_email(zugang.person)`.
- Eindeutigkeit wird beim Einladen (§10.3) und bei der E-Mail-Änderung (`stammdaten_service.py:253-257`, schon vorhanden) erzwungen. Gleiche Adresse bei Eigentümer und seinem Bevollmächtigten ist unkritisch: Der Eigentümer-Zugang ruht.
- `zustell_email` bleibt nur für Altaufrufer; im Portal danach keine Verwendung mehr.
- **Vor dem Deploy auf Prod prüfen** (Management-Command `portal_pruefe_zugaenge`, nur lesend): (a) Zugänge von Typ-100-Personen mit Bevollmächtigtem, die ab dem Deploy ruhen; (b) doppelte Login-Adressen unter aktiven Zugängen, die ab dem Deploy keinen Magic Link mehr bekommen.

### 10.5 Zustellung (Änderungen an §1.3, §4, §6, P4c)
- `zustellweg_service.portal_moeglich(zusteller)`: `person_typ in ('100','500')` ∧ Zugang `status=='aktiv'` (schließt Ruhen ein) ∧ `zustellung_gueltig(zugang)` ∧ `person_email(zusteller)`. Aufrufer übergeben bereits den Zusteller: `schreiben_service.py:511`, `zustell_service.py:68`, `einladung_service.py:360-362`.
- `postfach_service.stelle_bereit(empfaenger, dokument, …)`: `person = empfaenger` (Eigentümer), `zugang = empfaenger.zustell_adressat().portal_zugang`, `einwilligung`/`kopie_kanal` aus diesem Zugang. Aufrufer übergeben `schreiben.empfaenger` bzw. `teilnehmer.person`, **nie** den Zusteller.
- §1.3 UniqueConstraint → `(zugang, person, dokument)` mit Bedingung „aktiv“. Sonst scheitert ein gemeinsames Dokument zweier vom selben Bevollmächtigten vertretener Miteigentümer.
- §4.1–4.3: sonst unverändert. Postkopie und kostenfreie letzte Mahnstufe gehen an die Anschrift des Zustellers (wie heute `_zustelle_epost` Z.173).
- **Dokumente-Liste/Abruf:** `PortalZustellung.filter(person__in=vertretene_eigentuemer(zugang), zurueckgezogen_am__isnull=True)` + optional `?eigentuemer=`. Entscheidend ist die heutige Vertretung, nicht der Zugang zum Zeitpunkt der Zustellung. Ein Ex-Bevollmächtigter sieht nichts mehr, ein aufgewachter Eigentümer sieht auch, was an den Bevollmächtigten ging. `PortalDokumentAbruf.zugang` = tatsächlich öffnender Zugang.
- **Benachrichtigung/Erinnerung** (§6): Empfänger `person_email(zustellung.zugang.person)` (nicht `person`). Text bei `person != zugang.person`: „Neues Dokument für {Eigentümer}“. Aufgaben-Objekt-Fallback über `aktive_evs(zustellung.person)`. `erinnere_ungeoeffnete` prüft `zustellung_gueltig(zustellung.zugang)` und Status `'aktiv'`.
- **CSV** (P4c): Spalten `eigentuemer_nr`, `eigentuemer_name`, `zu_haenden` (Name des Bevollmächtigten, wenn `zugang.person != person`), Anschrift = Zusteller. Kosten laufen auf den Eigentümer (E14).
- **Altes Routing bei Schalter aus:** `zustell_service._hat_portalzugang` bekommt die Wache `person.person_typ == '100'`. Sonst würde ein eingeladener Bevollmächtigter mit Schalter aus in die Übergangs-Ablage geroutet. Geht in P2c (1 Zeile + Test), P4a baut darauf auf.

### 10.6 Einwilligungen
- Gehören zum Zugang: `PortalEinwilligung.person = zugang.person` (Bevollmächtigter), so schon in P2a (`einwilligung_service.py:80`). Die Portal-Zustimmung des Bevollmächtigten trägt die Zustellung für **alle** von ihm Vertretenen. Zusatzkopie gilt je Zugang, also für alle Vertretenen gleich.
- Die Werbe-Haken betreffen den Bevollmächtigten selbst; WerbeExport führt ihn mit seiner Adresse.
- Zum E16-Nachweis passt das: Der Login geht nur per Link an seine eigene Adresse (§10.4), Session/IP/Text werden gespeichert.
- `einwilligung_text.py`: **Variante für Bevollmächtigte** (eigene `text_version`, z. B. `…-bev`). Pflichttext: „… für mich und die von mir vertretenen Eigentümer {Namen} …“. `GET portal/einwilligung/` liefert Rolle + Namen der Vertretenen. Ein Eigentümer mit Bevollmächtigtem stimmt nicht selbst zu (er hat keinen Zugang).

### 10.7 SEPA-Mandat
- `status_fuer(zugang, eigentuemer)` / `stosse_mandat_an(zugang, eigentuemer, …)`: `_ermittle_lage(eigentuemer)`, `erzeuge_mandatsreferenz(eigentuemer)` (`PORTAL-{PNR Eigentümer}-nnn`), `antrag.person = eigentuemer`, `antrag.zugang = handelnder Zugang`.
- `_hinderungsgrund` (Z.167-169): E-Mail-Prüfung auf `person_email(zugang.person)`, also die Adresse, an die der Link geht.
- **Mandatslink und Bestätigungsmail** gehen an `empfaenger_email = person_email(zugang.person)` (Z.419) = Bevollmächtigter. Der Docstring `mail_service.py:169-170` ist damit überholt.
- **Kontoinhaber-Name** bleibt der Eigentümer (Z.391). Neu im Mandatstext (Vorlage `email/sepa_mandat_text.txt`, `MANDATSTEXT_VERSION` → `SEPA-CORE-PORTAL-2`): „Erteilt durch {Bevollmächtigter} als Bevollmächtigter des Kontoinhabers“, nur wenn `zugang.person != person`. Die Erklärung auf `PortalSepaMandatBestaetigen.tsx` lautet dann: „Ich bin Inhaber des Kontos oder vom Kontoinhaber zur Erteilung dieses Mandats bevollmächtigt.“ `vorschau()` liefert dafür `durch_bevollmaechtigten`, `bevollmaechtigter_name`.
- **Pflichtfix** `_pruefe_zustand` (Z.476) und `_bestaetige_in_transaktion` (Z.607): Statt `antrag.person_id != token.zugang.person.id` gilt jetzt `antrag.person in vertretene_eigentuemer(token.zugang)`, sonst `_ZustandsKonflikt`. `_wende_an(antrag, antrag.person, …)`. Ohne den Fix scheitert jede Bestätigung durch einen Bevollmächtigten.
- `uniq_offene_sepa_anfrage_je_zugang` bleibt: Je Zugang gibt es eine offene Anfrage, eine neue verwirft die alte, auch für einen anderen Eigentümer. Die Oberfläche weist darauf hin.
- Audit: `PersonStammdatenAenderung` (iban, sepa_mandat) mit `zugang`.
- **Risiken:** (1) Eine Zustellungsvollmacht ist keine Kontovollmacht. Erteilt ein Nicht-Kontoinhaber ein Mandat, gilt die Lastschrift als nicht autorisiert, und die Bank kann sie noch bis 13 Monate zurückbuchen. (2) Missbrauch durch einen Ex-Bevollmächtigten ist nur bis zur Austragung möglich (danach greift der Fix oben). (3) Der Eigentümer erfährt nichts von der Änderung (F6). Gegenmaßnahme in jedem Fall: Bei Bank-/SEPA-Änderung durch einen Bevollmächtigten eine FrontofficeAufgabe „Bankdaten durch Bevollmächtigten geändert“ je Objekt anlegen.

### 10.8 Builder-Paket P2c (Backend) + P2d (Frontend)
Reihenfolge: **P2a → P2c → P2d (HALT-B2) → P3a…** P2c setzt den gemergten Stand von P2a voraus (auth.py, views.py, views_verwaltung.py, einwilligung_service.py, models.py, Migration 0004). P3a/P4a–c übernehmen §10.5. Migrationsnummern verschieben sich: **P2c = portal 0005_stammdaten_aenderung_zugang**, P3a → 0006_postfach, P4c → 0007_werbeexport.
- **P2c Dateien:** `portal/services/zugang_service.py` (10.1, 10.3, 10.4), `auth.py` (Ruhen, Cache), `models.py` (status 'ruht', `PersonStammdatenAenderung.zugang`) + 0005, `views.py`, neue `views_eigentuemer.py` (kontext, eigentuemer/<uuid>/), `urls.py`, `views_konto.py`, `views_vorgaenge.py`, `serializers*.py`, `services/einheiten_service.py`, `stammdaten_service.py`, `sepa_mandat_service.py`, `sepa_mandat_text.py` + Vorlagen `email/sepa_mandat_text.txt`, `portal_sepa_mandat*.{txt,html}`, `mail_service.py` (Kontext), `einwilligung_service.py`, `einwilligung_text.py` (Variante), `views_verwaltung.py`, neues Command `portal_pruefe_zugaenge`, `vorgaenge/services/vorgang_service.py` (Liste), `korrespondenz/services/zustell_service.py` (Wache, 1 Zeile).
- **P2c Tests** (`portal/tests/test_bevollmaechtigter.py`, Basis `tests/basis.py`): vertretene (100 → [self]; 500 → nur Typ 100; 500 ohne Vertretene ruht) · Isolation: 500 sieht A+B in Einheiten/Saldo/Fälligkeiten/Vorgängen, nicht C; `?eigentuemer=C` → 404; Typ 100 mit fremder ID → 404 · Ruhen: Bevollmächtigten eintragen → bestehende Sitzung 401, kein Magic Link, Status 'ruht'; austragen → wieder nutzbar · Einladen: 500 ok, 500 ohne Vertretene 400, 100 mit Bevollmächtigtem 400, doppelte Adresse 400 · E-Mail-Suche: Adresse des Bevollmächtigten → sein Zugang; mehrdeutig → None · Bank: 500 ändert IBAN von A → Audit person=A, zugang=500, B unverändert; ohne `eigentuemer_id` bei 2 Vertretenen → 400 · SEPA: Anfordern für A → Referenz mit PNR A, Mail an 500; Bestätigen klappt; nach Austragen zwischen Anfordern und Bestätigen → verworfen · Vorgang für Einheit von A → person=A, Vorspann · Einwilligung: Zeile person=500, Text-Variante; Widerruf erzeugt Aufgaben für Objekte von A und B · altes Routing mit Schalter aus: 500 mit aktivem Zugang → nicht portal · Bestandstests Typ 100 bleiben grün.
- **P2d Dateien:** `api/portal.ts`, `PortalLayout.tsx` (+Context, Auswahl), `MeineEinheiten.tsx`, `KontoReiter.tsx`, `VorgaengeReiter.tsx`, `MeineDaten.tsx`, `SepaMandatDialog.tsx`, `PortalSepaMandatBestaetigen.tsx`, P2b-`PortalWillkommen.tsx` (Variante), `PortalZugangKarte.tsx`, `PersonDetail.tsx`. Tests: Auswahl nur bei >1, queryKeys je Eigentümer, SEPA bei „Alle“ fragt nach dem Eigentümer, Karte für Typ 500 und Hinweis „Ruht“.

### 10.9 Freigabe durch Patrik nötig
1. Mandatstext `SEPA-CORE-PORTAL-2` und die Erklärung „Inhaber oder bevollmächtigt“ (Rechtstext).
2. Einwilligungstext-Variante für Bevollmächtigte + Ergänzung der Datenschutzhinweise (Bevollmächtigter sieht Konto/Saldo).
3. Ausgabe von `portal_pruefe_zugaenge` auf Prod **vor** dem Deploy (ruhende Zugänge, doppelte Login-Adressen).

### 10.10 Offene Fragen
- **F6** Soll der Eigentümer eine kurze Info-Mail bekommen, wenn sein Bevollmächtigter Bankverbindung oder SEPA-Mandat ändert (nur wenn er eine eigene E-Mail-Adresse hat)? *Empfehlung: ja*, als Schutz vor Missbrauch. Er braucht dafür keinen Portal-Zugang.
- **F7** Wird der Bevollmächtigte ausgetragen: Soll der frühere eigene Zugang des Eigentümers automatisch wieder gehen, mit seiner alten Zustimmung? *Empfehlung: ja* (so geplant). Alternative: Die Verwaltung muss ihn neu einladen.

### 10.11 Nutzerentscheidungen zu F6/F7 (2026-12-21) — überschreiben §10.3 „Aufwachen“ und §10.7 Info-Mail

- **F6 = Nein:** Der Eigentümer bekommt **keine** Info-Mail, wenn sein Bevollmächtigter Bank/SEPA ändert. Die Frontoffice-Aufgabe bei jeder Bank-/SEPA-Änderung durch einen Bevollmächtigten bleibt (§10.7).
- **F7 = Nein, neu einladen:** Nach dem Austragen des Bevollmächtigten wacht ein früherer Eigentümer-Zugang **nicht** automatisch auf; die Verwaltung muss ihn neu einladen.
  Umsetzung (ersetzt „Aufwachen“ in §10.3):
  - Neues Feld `PortalZugang.ruht_seit` (DateTime null) in der P2c-Migration `portal 0005_…` (zusammen mit `PersonStammdatenAenderung.zugang`).
  - `ruht_grund(zugang)`: `'bevollmaechtigter'`, wenn die Person aktuell einen Bevollmächtigten hat; sonst `'neu_einladen'`, wenn `ruht_seit` gesetzt ist; sonst `'keine_vertretenen'` für Typ 500 ohne Vertretene; sonst `None`.
  - `ruht_seit` wird gesetzt (nur wenn leer): (a) per `post_save`-Signal auf `personen.Person` (registriert in `portal/apps.py` `ready()`), sobald `zustellungsbevollmaechtigter_id` gesetzt ist und die Person einen `portal_zugang` hat; (b) zusätzlich defensiv, wenn `ruht_grund` bei Auth/Token-Prüfung `'bevollmaechtigter'` ergibt.
  - `zugang_service.lade_ein` setzt `ruht_seit = None` (neue Einladung = Aufwachen). `lade_ein` lehnt weiter ab, solange ein Bevollmächtigter eingetragen ist (E19).
  - Die alte Zustimmung bleibt gespeichert; ob sie nach Neu-Einladung weiter gilt, folgt der normalen R8-Logik (Textversion).
  - Tests: Bevollmächtigter eintragen → Eigentümer-Zugang ruht; austragen → ruht weiter (`neu_einladen`), Magic Link wird nicht verschickt; Neu-Einladung → nutzbar.
