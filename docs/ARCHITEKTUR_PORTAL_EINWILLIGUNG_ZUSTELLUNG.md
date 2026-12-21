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
