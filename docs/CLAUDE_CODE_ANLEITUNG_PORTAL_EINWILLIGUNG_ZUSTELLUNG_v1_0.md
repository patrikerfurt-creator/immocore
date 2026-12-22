# Claude-Code-Anleitung — Portal: Erstanmeldung mit Einwilligungen, Zustellung über das Portal, Abruf-Nachweis (v1.0)

> **Anwendung:** In eine **Fable-5**-Claude-Code-Session einfügen. Fable ist
> ausschließlich **Orchestrator und Qualitätsprüfer** und schreibt **keinen
> Produktivcode selbst**. Jede konkrete Arbeit geht über das Agent-Tool an
> `immo-explorer` (lesend), `immo-builder` (Umsetzung) oder `immo-architect`
> (Urteilsfragen).
>
> Muster: `CLAUDE_CODE_ANLEITUNG_PORTAL_SEPA_MANDAT_v1_0.md`.
>
> **Stand:** 2026-12-21 · **Status:** Spezifikationsentwurf, nichts gebaut.
> Fachliche Vorgaben vom Nutzer: Gespräche 2026-12-04 und 2026-12-21;
> Entscheidungen zu den offenen Punkten O1–O10 am 2026-12-21 eingearbeitet;
> HALT-A (Architektur) am 2026-12-21 entschieden (§2.3). Architektur-Entwurf:
> `docs/ARCHITEKTUR_PORTAL_EINWILLIGUNG_ZUSTELLUNG.md`.
> Pfade relativ zum Repo-Root.

---

## 0. Ist-Befund (erhoben 2026-12-21, Branch `deploy/mietbuchhaltung-dev`)

**Kernaussage: Es gibt heute weder einen Einwilligungs-Schritt noch eine
Portal-Dokumentenansicht. Eine „Zustellung über das Portal“ ist nur eine
Ablage in der Eigentümerakte, die der Eigentümer nicht sehen kann.**

| Befund | Fundstelle |
|---|---|
| Portal-Login ist **passwortlos** (Einladungslink 72 h, Magic Link 15 min, Session 12 h). Kein Django-User für Eigentümer. | `backend/apps/portal/models.py:31-35`, `PortalZugang` Z. 38, `PortalToken` Z. 87, `PortalSession` Z. 149 |
| Der Klick auf den Einladungslink meldet **sofort** an und setzt `erstaktivierung_am`. Es gibt keinen Zwischenschritt. Das Frontend bekommt `erstanmeldung: true`, nutzt es aber nur zur Anzeige. | `backend/apps/portal/services/zugang_service.py:297-330` (`melde_an`), `frontend/src/pages/portal/PortalAnmelden.tsx`, `frontend/src/api/portal.ts:101` |
| Einladen dürfen nur Mitarbeiter, nur Personen `person_typ = '100'` (Eigentümer). Keine Selbstregistrierung. | `backend/apps/portal/views_verwaltung.py:55-97` (Action `einladen`) |
| **Keine** Felder/Modelle für Portal-Zustellung, Werbung oder Datenschutz-Einwilligungen. Einzige Zustimmung: `Person.zustellweg` + `zustellweg_zustimmung_am`, nur für die E-Mail-Zustellung. | `backend/apps/personen/models.py:223-230`; Nutzung `backend/apps/korrespondenz/services/kanal_service.py:50-58` |
| Vorbild für versionierte Texte mit Nachweis: SEPA-Mandat (`mandatstext`, `mandatstext_version`, IP, User-Agent, Bestätigungszeitpunkt). | `backend/apps/portal/models.py:222-305`, `backend/apps/portal/services/sepa_mandat_text.py` |
| Vorbild für einen unveränderlichen Änderungsnachweis: `PersonStammdatenAenderung` (eine Zeile je Änderung). | `backend/apps/portal/models.py:186-219` |
| **Serienbriefe:** `zustell_service.automatischer_kanal` wählt `portal`, sobald der Zugang `aktiv` ist; eine Zustimmung wird nicht geprüft. `_zustelle_portal` ist ausdrücklich eine Übergangslösung: Protokollstatus `abgelegt`, zusätzlich „E-Mail-Brücke“, falls eine Adresse da ist. | `backend/apps/korrespondenz/services/zustell_service.py:52-72, 188-206` |
| `SchreibenVersandprotokoll.STATUS_CHOICES` = `erfolgreich`, `abgelegt`, `uebersprungen`, `fehlgeschlagen`. Kein „bereitgestellt“, kein „abgerufen“. | `backend/apps/korrespondenz/models.py:499-550` |
| **Einzelschreiben** (z. B. Mahnungen) laufen über `kanal_service.kanal_aufloesen`: nur `brief`/`email`; Portal kommt dort nicht vor. Die letzte Mahnstufe geht immer zusätzlich als Brief. | `backend/apps/korrespondenz/services/kanal_service.py:72-115` |
| **Einladungen zur Eigentümerversammlung:** Der Kanal `portal` ist vorbereitet, aber abgeschaltet (`_hat_portalzugang` gibt immer `False` zurück), weil das Portal keinen Dokumentenbereich hat. Eigenes Protokoll `EVVersandprotokoll`. | `backend/apps/versammlung/services/einladung_service.py:99-112, 347-411`; `backend/apps/versammlung/models.py:848` |
| Der Reiter „Dokumente“ im Portal ist ein Platzhalter. Es gibt keinen Portal-Endpunkt für Dokumente. | `docs/portal_bestandsaufnahme.md` (Punkt 1, Nachtrag); `frontend/src/pages/portal/MeineEinheiten.tsx:20, 29-33` |
| Portal-Mails gehen über einen eigenen SMTP-Weg (`noreply@immospace.cloud`). | `backend/apps/portal/services/mail_service.py:40-122` |
| Letzte Migrationen: portal `0003`, korrespondenz `0010`, versammlung `0015`, personen `0035`. | jeweilige `migrations/` |

---

## 1. Ziel & Scope

Ein Eigentümer, der eine Portal-Einladung annimmt, legt **beim ersten Login**
fest, wie er Unterlagen erhält:

1. **Zustimmung zur Zustellung über das Portal (Pflicht).** Schreiben der
   Verwaltung werden im Portal bereitgestellt; über jedes neue Dokument wird
   er per E-Mail benachrichtigt. Ohne diese Zustimmung gibt es keinen Zugang.
2. **Zusätzliche Kopie (Auswahl, Vorgabe „nur Portal“):**
   nur Portal · zusätzlich als PDF per E-Mail · zusätzlich per Post
   (kostenpflichtig: Porto zzgl. 0,30 € je Seite).
3. **Werbung und Informationen (freiwillig, zwei getrennte Haken).**

Außerdem sieht die Verwaltung je Dokument, **ob und wann** der Eigentümer es im
Portal geöffnet hat; nach 3 Tagen ohne Öffnen geht eine Erinnerung raus.

**Im Scope:** Einwilligungs-Schritt, Speicherung mit Nachweis, Einstellungen in
„Meine Daten“ (inkl. Widerruf), Dokumente-Reiter im Portal, Abruf-Protokoll,
Status „bereitgestellt → benachrichtigt → abgerufen“, Erinnerung, Anbindung von
Serienbriefen, Einzelschreiben und Einladungen zur Eigentümerversammlung,
CSV je Brieflauf mit Seiten je Eigentümer.

**Nicht im Scope:** Zugangsfiktion („gilt als zugestellt“, siehe E6), Versand
von Werbemails, Rechnungsstellung der Postkosten (nur CSV), Mieter-Portal,
Portal-Zugang für Zustellungsbevollmächtigte.

---

## 2. Fachliche Regeln (verbindlich)

### 2.1 Vom Nutzer entschieden

| Nr. | Regel |
|---|---|
| E1 | Die Zustellung über das Portal ist die **Grundlage**. **Ohne diese Zustimmung gibt es keinen Portal-Zugang** (O2). |
| E2 | Zusätzlich zur Portal-Zustellung wählt der Eigentümer genau eine Option: **nur Portal** · **zusätzlich PDF per E-Mail** · **zusätzlich per Post**. Er kann sie **jederzeit nachträglich** in „Meine Daten“ ändern, z. B. auf „zusätzlich per E-Mail“ (O4). |
| E3 | Die Kopie per Post kostet **Porto zzgl. 0,30 € je Seite**. (Nutzer schrieb „0,30 cent“; verstanden als 0,30 €.) |
| E4 | Zwei getrennte, freiwillige, **nicht vorausgewählte** Haken: |
|    | **Demme Immobilien Verwaltung GmbH:** „Ich möchte Informationen rund um das Thema Wohnungseigentum per E-Mail erhalten.“ (O7/F1) |
|    | **Maurer Immobilien Service:** „Ich möchte Verkaufsangebote von Immobilien per Mail erhalten.“ |
| E5 | Die Verwaltung sieht je Dokument, ob es im Portal **aufgerufen** wurde (erstes und letztes Öffnen, Anzahl). |
| E6 | **Keine Zugangsfiktion** (O1). Das System behauptet nie, ein Dokument „gilt als zugestellt“. Es hält nur fest: bereitgestellt, benachrichtigt, abgerufen. Kein Fristhinweis auf der Seite. |
| E7 | Der Eigentümer kann die Portal-Zustellung **selbst widerrufen** (O4). Wegen E1 endet damit sein Portal-Zugang; die Zustellung läuft danach wieder per E-Mail (nur mit E-Mail-Zustimmung) oder Post. |
| E8 | **Letzte Mahnstufe** geht auch bei Portal-Zustellung zusätzlich per Post, **kostenlos** für den Eigentümer, weil Mahngebühren anfallen (O5). Sie zählt nicht zu den kostenpflichtigen Postkopien. |
| E9 | **Für jeden Brieflauf eine CSV mit den Seiten je Eigentümer** (O3). Grundlage für die Abrechnung der Postkopien; das System stellt keine Rechnung. |
| E10 | Die Portal-Zustellung gilt für **alle** Schreiben der Verwaltung (O9). |
| E11 | Wurde ein Dokument **3 Tage** nach der Benachrichtigung nicht geöffnet, bekommt der Eigentümer **eine Erinnerungsmail**; die Verwaltung sieht die Liste (O10). |
| E12 | Das **Porto rechnet das System aus** (O3a), nach einer pflegbaren Porto-Staffel (§4.6). |
| E13 | Postkopien von **Einzelschreiben** (ohne Lauf) kommen in eine **Monats-CSV** (O3b). |
| E14 | Die Weitergabe der Postkosten an den Eigentümer ist nach dem Verwaltervertrag **zulässig** (O3c). |
| E15 | Die Werbe-Einwilligungen für **Maurer Immobilien Service** werden **von Hand** an Maurer Immobilien Service / Patrik Maurer übermittelt; die Angebote verschickt Maurer Immobilien Service selbst (O6). Das System liefert dafür nur eine Export-Liste und protokolliert jeden Export. |
| E16 | **Keine Bestätigungsmail (Double-Opt-In)** für die Werbe-Haken (O8). Als Nachweis dient, dass der Eigentümer im Portal angemeldet war: Der Login geht nur über einen Link an seine E-Mail-Adresse. Gespeichert werden dazu Session, Zeitpunkt, IP und Text. |

### 2.2 Regeln aus dem Entwurf (gelten, bis der Nutzer anders entscheidet)

| Nr. | Regel |
|---|---|
| R1 | Die beiden Werbe-Haken sind **unabhängig** von der Portal-Zustimmung (Kopplungsverbot). Wer sie nicht setzt, nutzt das Portal ganz normal. |
| R2 | Das **Öffnen** ist ein Nachweis, der festgehalten wird; Datum und Uhrzeit von Bereitstellung, Benachrichtigung und Abruf sind in der Verwaltung sichtbar. |
| R3 | Schlägt die Benachrichtigungsmail fehl, wird das vermerkt und eine Aufgabe für die Verwaltung angelegt. Keine Erinnerung ohne erfolgreiche erste Benachrichtigung. |
| R4 | Gerichtliche und förmliche Zustellungen laufen weiter per Post und werden nie über das Portal geroutet. |
| R5 | Jede Zustimmung und jede Änderung wird als **neue Zeile** gespeichert: Art, Wert, Textversion, vollständiger Text, Zeitpunkt, IP, User-Agent, Quelle. Nichts wird überschrieben oder gelöscht. |
| R6 | Werbe-Zustimmungen werden **sofort beim Speichern** wirksam; **keine Bestätigungsmail** (Nutzerentscheidung 2026-12-21, E16). Widerruf jederzeit in „Meine Daten“. |
| R7 | Ein bereitgestelltes Dokument wird **nie gelöscht**. Ein falsch bereitgestelltes Dokument kann zurückgezogen werden (Zeitstempel + Grund); es bleibt in der Verwaltung sichtbar. |
| R8 | Ändert sich der Zustimmungstext (neue Version), muss der Eigentümer beim nächsten Login erneut zustimmen. Bis dahin gilt die alte Zustimmung weiter für die Zustellung. |
| R9 | Bestandsnutzer, die das Portal schon nutzen, sehen den Einwilligungs-Schritt beim nächsten Login (sie haben noch keine Zustimmung). Bis sie zustimmen, ist das Portal für sie gesperrt und sie werden nicht über das Portal beliefert. |
| R10 | Hat der Eigentümer einen Zustellungsbevollmächtigten, geht die Zustellung an den Bevollmächtigten (wie heute, `Person.zustell_adressat()`), und zwar **über dessen Portal-Zugang**, wenn er zugestimmt hat (E18). |

### 2.3 HALT-A-Entscheidungen (2026-12-21)

| Nr. | Regel |
|---|---|
| E17 | **Alle Papierkopien über E-Post** (automatischer E-Post-Versand, auf Prod eingeschaltet): kostenpflichtige Postkopie und die kostenfreie letzte Mahnstufe für Portal-Nutzer. Diese Schreiben kommen nicht mehr in den Druckstapel (F2). |
| E18 | **Zustellungsbevollmächtigte (Typ 500) bekommen einen eigenen Portal-Zugang** (Einladungsmail) **mit allen Rechten wie der Eigentümer**: sehen Einheiten, Konto und Dokumente aller vertretenen Eigentümer, stellen Vorgänge ein, stimmen der Zustellung zu, ändern auch **Bankverbindung und SEPA-Mandat** des vertretenen Eigentümers. Hinweis: Eine Zustellungsvollmacht deckt Bank-/SEPA-Änderungen rechtlich nicht automatisch ab; der Nutzer hat das bewusst so entschieden. |
| E19 | Hat ein Eigentümer einen Zustellungsbevollmächtigten, wird **nur der Bevollmächtigte** eingeladen; der Eigentümer selbst bekommt solange keinen eigenen Zugang. |
| E20 | Postkopien werden **einseitig** gerechnet (Blatt = Seiten); per Einstellung `PORTAL_POST_DRUCK_DOPPELSEITIG` umstellbar (F3). |
| E21 | Die Verwaltung darf für einen Nutzer nur einen **Widerruf** und die **Art der Zusatzkopie** eintragen, **nie eine Zustimmung** (F5). |
| E22 | Technisch (Architektur K1/K2): keine Modelländerung an Korrespondenz/Versammlung; kein neuer Protokollstatus `bereitgestellt` – Bereitgestellt/Benachrichtigt/Abgerufen kommt allein aus `PortalZustellung` (ersetzt §4.4). |

---

## 3. Seite bei der ersten Anmeldung (verbindlicher Aufbau)

Route `/portal/willkommen`. Der Entwurf wurde dem Nutzer am 2026-12-21 gezeigt;
gegenüber dem Entwurf entfallen wegen E6 der Satz zur Zugangsfiktion und der
Fristhinweis. Aufbau von oben nach unten:

1. **Kopf:** „Willkommen im Eigentümer-Portal, {Anrede Name}“. Darunter: „Bevor
   Sie das Portal nutzen, legen Sie bitte fest, wie Sie Ihre Unterlagen
   erhalten. Sie können das später jederzeit unter „Meine Daten“ ändern.“
2. **Zustellung über das Portal** (Kennzeichen „Pflicht“), ein Haken:
   „Ich stimme der Zustellung über das Portal zu“. Erläuterung:
   „Einladungen zur Eigentümerversammlung, Protokolle, Abrechnungen, Mahnungen
   und andere Schreiben der Verwaltung werden mir im Portal bereitgestellt.
   Über jedes neue Dokument werde ich per E-Mail benachrichtigt. Gerichtliche
   und förmliche Zustellungen erfolgen weiterhin per Post.“ Links:
   Nutzungsbedingungen, Datenschutzhinweise.
3. **Zusätzliche Kopie Ihrer Dokumente** (Auswahl, Vorgabe „Nur im Portal“):
   - Nur im Portal — kostenlos — „Sie erhalten nur die Benachrichtigung per
     E-Mail, das Dokument öffnen Sie im Portal.“
   - Zusätzlich als PDF per E-Mail — kostenlos — „Das Dokument wird der
     Benachrichtigung als Anhang beigefügt.“
   - Zusätzlich per Post — kostenpflichtig — „Porto zzgl. 0,30 € je Seite.
     Beispiel: Einladung mit 6 Seiten = Porto + 1,80 €. Die Kosten werden Ihnen
     gesondert berechnet.“
4. **Informationen und Angebote** (Kennzeichen „freiwillig“): die zwei Haken aus
   E4. Darunter: „Sie können die Einwilligung jederzeit unter „Meine Daten“
   widerrufen. Ohne Haken nutzen Sie das Portal ganz
   normal.“
5. **Knopf** „Speichern und Portal öffnen“. Ohne Pflicht-Haken: Hinweis direkt
   am Haken („Ohne Zustimmung zur Zustellung über das Portal können Sie das
   Portal nicht nutzen.“), nichts wird gespeichert.
6. **Abmelden** (Link, E1): meldet ab, speichert nichts. Der Zugang bleibt
   gesperrt, bis zugestimmt wird; die Verwaltung sieht „Zustimmung fehlt“.

Alle Texte (Abschnitte 2–4) stehen versioniert im Backend
(`backend/apps/portal/services/einwilligung_text.py`, Muster
`sepa_mandat_text.py`) und werden vom Frontend geladen, nicht im Frontend
festgeschrieben. So ist der gespeicherte Text genau der angezeigte.

Barrierefreiheit (BFSG): echte `<label>`, Tastaturbedienung, Fehlermeldung mit
`aria-describedby`, ausreichende Kontraste.

---

## 4. Datenmodell (Richtung; endgültige Feldnamen in HALT-A)

### 4.1 `portal.PortalEinwilligung` (neu, nur anhängen)

| Feld | Typ | Bemerkung |
|---|---|---|
| `id` | UUID | |
| `zugang` | FK `PortalZugang`, PROTECT | |
| `person` | FK `personen.Person`, PROTECT | Kopie für Auswertungen |
| `art` | Char | `portal_zustellung` · `zusatzkopie` · `werbung_demme` · `werbung_maurer` |
| `wert` | Char | `erteilt` / `widerrufen`; bei `zusatzkopie`: `keine` / `email` / `post` |
| `text_version` | Char | z. B. `2027-01-v1` |
| `text` | Text | vollständiger angezeigter Text |
| `quelle` | Char | `erstanmeldung` · `meine_daten` · `verwaltung` |
| `zeitpunkt` | DateTime | |
| `ip`, `user_agent`, `forwarded_for_roh` | | wie beim SEPA-Mandat (`portal/services/request_info.py`) |
| `portal_session_id` | UUID null | |
| `erfasst_von` | FK Mitarbeiter null | nur Quelle `verwaltung` |

Schutz wie bei `PersonStammdatenAenderung`: kein Update/Delete im Admin und im
Code (`save` lehnt Änderungen bestehender Zeilen ab). Der **aktuelle Stand** je
Art ist die jüngste wirksame Zeile; Zugriff nur über
`einwilligung_service.aktueller_stand(zugang)`.

`portal_session_id` ist bei Quelle `erstanmeldung`/`meine_daten` Pflicht (Nachweis E16).

### 4.2 `portal.PortalZustellung` (neu) — ein Dokument im Portal-Postfach

Ein gemeinsames Modell für Serienbriefe, Einzelschreiben und
Versammlungseinladungen, damit Dokumente-Reiter, Abruf-Nachweis, Erinnerung und
CSV nur einmal gebaut werden.

| Feld | Typ | Bemerkung |
|---|---|---|
| `id` | UUID | |
| `zugang`, `person` | FK | Empfänger |
| `einheit` | FK null | für die Zuordnung im Reiter und in der CSV |
| `dokument` | FK `dokumente.Dokument`, PROTECT | das revisionssichere PDF |
| `titel`, `kategorie` | Char | Anzeige im Reiter |
| `schreiben` | FK `korrespondenz.Schreiben` null | Quelle |
| `serienlauf` | FK `korrespondenz.Serienlauf` null | für die CSV je Lauf |
| `ev_versandprotokoll` | FK `versammlung.EVVersandprotokoll` null | Quelle |
| `einwilligung` | FK `PortalEinwilligung`, PROTECT | Zustimmung, die zum Zeitpunkt galt |
| `bereitgestellt_am` | DateTime | |
| `benachrichtigt_am` | DateTime null | Mail erfolgreich übergeben |
| `benachrichtigung_fehler` | Text | |
| `erinnert_am` | DateTime null | E11, höchstens einmal |
| `zuerst_abgerufen_am`, `zuletzt_abgerufen_am` | DateTime null | |
| `abruf_anzahl` | Int | |
| `kopie_kanal` | Char | `keine` / `email` / `post` (Snapshot der Einstellung) |
| `kopie_status` | Char | `offen` / `erledigt` / `fehlgeschlagen` / `nicht_noetig` |
| `post_kostenfrei` | Bool | E8: letzte Mahnstufe |
| `seiten` | Int null | für die CSV |
| `blatt` | Int null | aus `seiten` (einseitiger Druck: Blatt = Seiten; doppelseitig: aufgerundet Seiten/2 — HALT-A) |
| `porto_stufe` | FK `PortoStaffel` null, PROTECT | angewandte Stufe |
| `porto_cent`, `seitenpreis_cent`, `kosten_cent` | Int null | Snapshot beim Erzeugen; `kosten_cent` = Porto + Seiten × Seitenpreis; bei `post_kostenfrei` 0 |
| `zurueckgezogen_am`, `zurueckgezogen_grund`, `zurueckgezogen_von` | | R7 |

### 4.3 `portal.PortalDokumentAbruf` (neu, nur anhängen)

`zustellung` FK, `zugang` FK, `portal_session_id`, `zeitpunkt`, `art`
(`ansicht` / `download`), `ip`, `user_agent`. Eine Zeile je Öffnen.

### 4.4 Änderungen an Bestehendem

- `SchreibenVersandprotokoll.STATUS_CHOICES` += `bereitgestellt`;
  neues Feld `portal_zustellung` (FK null). `abgelegt` bleibt für Altdaten.
- `EVVersandprotokoll`: Feld `portal_zustellung` (FK null).
- **Keine** Änderung an `Person.zustellweg`: die Portal-Zustimmung ersetzt die
  E-Mail-Zustimmung nicht und umgekehrt.
- Widerruf der Portal-Zustellung (E7) setzt `PortalZugang.aktiv` **nicht** auf
  gesperrt (das bleibt die Sperre durch die Verwaltung), sondern der Zugang
  scheitert an der fehlenden Zustimmung (§5.1). Laufende Sessions werden beim
  Widerruf gelöscht.

### 4.5 Einstellungen (`backend/config/settings.py`, Muster `MIET_*_AKTIV`)

| Name | Vorgabe | Wirkung |
|---|---|---|
| `PORTAL_EINWILLIGUNG_AKTIV` | aus | Einwilligungs-Schritt + Sperre des Portals ohne Zustimmung |
| `PORTAL_ZUSTELLUNG_AKTIV` | aus | Portal als Zustellweg (Serienbriefe, Einzelschreiben, Versammlung) |
| `PORTAL_ERINNERUNG_NACH_TAGEN` | 3 | E11 |
| `PORTAL_POST_SEITENPREIS_CENT` | 30 | E3, Spalte in der CSV |

Migrationen: portal `0004` (+ ggf. `0005`), korrespondenz `0011`,
versammlung `0016`. Alle neuen Felder nullable oder mit Vorgabe; keine
Datenmigration nötig.

### 4.6 `portal.PortoStaffel` (neu, in der Verwaltung pflegbar)

Damit Portoerhöhungen ohne Deployment eingepflegt werden können.

| Feld | Typ | Bemerkung |
|---|---|---|
| `bezeichnung` | Char | z. B. Standardbrief, Kompaktbrief, Großbrief, Maxibrief |
| `bis_blatt` | Int | höchste Blattzahl dieser Stufe (inkl. Umschlag-Annahme) |
| `preis_cent` | Int | |
| `gueltig_ab` | Date | Preisänderungen = neue Zeilen, alte bleiben |

Regel: Es gilt die Stufe mit der kleinsten `bis_blatt` ≥ Blattzahl, die am
Versandtag gültig ist. Gibt es keine passende Stufe (zu viele Blätter oder
keine Staffel gepflegt), wird **kein** Porto geraten: Feld leer, Kennzeichen
„Porto fehlt“ in der CSV und eine Aufgabe für die Verwaltung.
**Die aktuellen Portopreise und die Blattgrenzen je Stufe trägt die Verwaltung
vor dem Einschalten ein**; die Spec legt bewusst keine Preise fest.

### 4.7 `portal.WerbeExport` (neu, nur anhängen)

Protokoll jedes Exports für Maurer Immobilien Service (E15): `zeitpunkt`,
`erstellt_von`, `firma` (`maurer`; `demme` vorbereitet), `anzahl_neu`,
`anzahl_widerrufen`, `einwilligungen` (M2M auf `PortalEinwilligung`).

---

## 5. Backend — zu bauen

### 5.1 Einwilligung

- `portal/services/einwilligung_text.py`: versionierte Texte (Abschnitt 3).
- `portal/services/einwilligung_service.py`: `aktueller_stand`,
  `zustellung_gueltig(zugang)` (Art `portal_zustellung` = `erteilt`),
  `speichere_erstanmeldung(...)` (atomar: alle Zeilen),
  `aendere_zusatzkopie`, `zustellung_widerrufen` (E7: Zeile `widerrufen`,
  Sessions löschen, Mail an die Verwaltung), `werbung_erteilen` (Zeile, sofort
  wirksam), `werbung_widerrufen`, `einwilligung_erforderlich(zugang)` (keine gültige
  Zustimmung oder veraltete Textversion, R8).
- Endpunkte (Portal-Auth):
  - `GET  /api/v1/portal/einwilligung/` → Texte, aktueller Stand, `erforderlich`
  - `POST /api/v1/portal/einwilligung/` → Erstanmeldung speichern
  - `PATCH /api/v1/portal/meine-daten/zustellung/` → Zusatzkopie, Werbung
  - `POST /api/v1/portal/meine-daten/zustellung/widerrufen/` → E7 (mit
    Bestätigungsdialog im Frontend: „Damit endet Ihr Zugang zum Portal.“)
- **Sperre im Backend:** Ist `PORTAL_EINWILLIGUNG_AKTIV` an und
  `einwilligung_erforderlich`, antworten alle Portal-Endpunkte außer
  Einwilligung und Abmelden mit **403**
  `{"code": "einwilligung_erforderlich"}`. Die Sperre gehört in die
  Permission (`portal/auth.py:102`, `IstPortalNutzer`), nicht nur ins Frontend.
  Nach einem Widerruf (E7) kann der Eigentümer sich per Magic Link anmelden und
  landet wieder auf der Willkommen-Seite; eine neue Zustimmung öffnet den
  Zugang wieder.
- `MagicLinkEinloesenView` liefert zusätzlich `einwilligung_erforderlich`.
- Verwaltungsseite: Status „Zustimmung fehlt“ / „widerrufen am …“ am
  Portal-Zugang.

### 5.2 Portal-Postfach, Abruf, Erinnerung, CSV

- `portal/services/postfach_service.py`: `stelle_bereit(person, dokument, *,
  titel, kategorie, einheit, schreiben=None, serienlauf=None,
  ev_versandprotokoll=None, post_kostenfrei=False)` → legt `PortalZustellung`
  an, ermittelt `seiten`, verschickt die Benachrichtigung (mit PDF-Anhang bei
  Kopie `email`), setzt `benachrichtigt_am` bei Erfolg, legt bei Kopie `post`
  (oder `post_kostenfrei`) den E-Post-Auftrag an (Wiederverwendung
  `korrespondenz/services/epost_service.py`). Mailfehler → R3.
- **Erinnerung (E11):** täglicher Celery-Beat-Task: alle nicht zurückgezogenen
  Zustellungen mit `benachrichtigt_am` ≤ jetzt − 3 Tage, ohne Abruf, ohne
  `erinnert_am` → eine Erinnerungsmail, `erinnert_am` setzen. Idempotent.
- **CSV je Brieflauf (E9):** Verwaltungs-Endpunkt je Serienlauf und je
  Versammlungsversand; Zeilen = Postkopien dieses Laufs. Spalten: Eigentümer,
  Anschrift, Objekt, Einheit, Dokument/Titel, **Seiten**, Seitenpreis,
  Seitenbetrag (Seiten × 0,30 €), Blatt, Portostufe, **Porto** (E12),
  Gesamt, kostenfrei (ja/nein, E8), Hinweis („Porto fehlt“). Summenzeile je
  Eigentümer. Format wie die übrigen CSV-Exporte (Semikolon, UTF-8 mit BOM).
- **Monats-CSV für Einzelschreiben (E13):** gleiche Spalten, alle
  Postkopien aus Einzelschreiben eines Kalendermonats; Auswahl Monat in der
  Verwaltung.
- **Werbe-Export (E15):** Verwaltungs-Endpunkt „Export für Maurer Immobilien
  Service“: CSV mit allen **erteilten** Maurer-Einwilligungen seit dem letzten
  Export (Name, E-Mail, erteilt am, Textversion) **und** allen
  seitdem **widerrufenen** (Spalte „Status: widerrufen – bitte löschen“). Jeder
  Export wird in `WerbeExport` protokolliert. Zusätzlich jederzeit eine
  Gesamtliste des aktuellen Stands.
- Endpunkte (Portal-Auth):
  - `GET /api/v1/portal/dokumente/` (Filter Einheit, ungelesen)
  - `GET /api/v1/portal/dokumente/<id>/datei/` → liefert das PDF und schreibt
    `PortalDokumentAbruf` + aktualisiert die Zähler (in einer Transaktion).
    Nur eigene, nicht zurückgezogene Dokumente.
- Verwaltung (Mitarbeiter-JWT): Liste je Person/Schreiben/Versammlung mit
  Status, Rückzug mit Pflichtgrund, Liste „nicht abgerufen“ (mit Erinnerungs-
  datum), CSV je Lauf.
- Mailvorlagen `email/portal_neues_dokument` und
  `email/portal_erinnerung` über `portal/services/mail_service.py`. **Kein
  Dokumentinhalt im Mailtext**, nur Titel, Datum und Link zum Portal (außer
  dem PDF-Anhang bei Kopie `email`).

### 5.3 Anbindung der Zustellwege (nur mit `PORTAL_ZUSTELLUNG_AKTIV`)

- `zustell_service.automatischer_kanal`: `portal` nur, wenn Zugang `aktiv`
  **und** `zustellung_gueltig`. Sonst wie heute E-Mail/E-Post.
- `zustell_service._zustelle_portal`: ruft `postfach_service.stelle_bereit`,
  Protokollstatus `bereitgestellt`; die „E-Mail-Brücke“ entfällt (ersetzt durch
  die Zusatzkopie).
- **Einzelschreiben** (`kanal_service.kanal_aufloesen` und der Versandweg in
  `schreiben_service`): neuer vorrangiger Zweig `portal`. Letzte Mahnstufe:
  Portal + Post mit `post_kostenfrei=True` (E8). Den genauen Versandweg der
  Einzelschreiben erhebt Phase 0.
- **Versammlung:** `einladung_service._hat_portalzugang` prüft echt
  (Zugang aktiv + gültige Zustimmung); `portal_verfuegbar` folgt dem Schalter.
  Der Portal-Zweig in `versende_einladungen` ruft `stelle_bereit`.
  `pruefe_ladungsfrist` bleibt informativ und zeigt für Portal-Empfänger das
  Bereitstellungsdatum an; das System rechnet keinen Zugangszeitpunkt aus (E6).

---

## 6. Frontend — zu bauen

- `frontend/src/pages/portal/PortalWillkommen.tsx` (Abschnitt 3) + Route.
- `PortalAnmelden.tsx`: nach `verify/` bei `einwilligung_erforderlich` →
  `/portal/willkommen`, sonst wie bisher.
- `PortalLayout.tsx` / `api/portal.ts`: 403 `einwilligung_erforderlich` →
  Weiterleitung `/portal/willkommen`.
- `MeineDaten.tsx`: Abschnitt „Zustellung und Benachrichtigungen“: erteilte
  Zustimmung mit Datum und Text ansehen, Zusatzkopie jederzeit ändern (E2),
  Portal-Zustellung widerrufen mit Warnung (E7), Werbung erteilen/widerrufen.
- `MeineEinheiten.tsx`: Reiter „Dokumente“ mit Liste, Markierung „neu“,
  Öffnen/Herunterladen (Blob-Download mit `Authorization: Portal`-Header).
- Verwaltung: Person/Portal-Zugang → Einwilligungsverlauf und Status;
  Versandübersicht von Serienlauf, Schreiben und Versammlung → Spalten
  Bereitgestellt / Benachrichtigt / Erinnert / Abgerufen; Knopf „CSV Postkopien“
  je Lauf; Seite „Postkopien Einzelschreiben“ mit Monatsauswahl und CSV;
  Pflege der Porto-Staffel; Knopf „Export für Maurer Immobilien Service“ mit
  Liste der bisherigen Exporte.

---

## 7. Orchestrierungs-Modell

Wie `CLAUDE_CODE_ANLEITUNG_PORTAL_SEPA_MANDAT_v1_0.md` §7: Fable plant, prüft
und gibt frei; `immo-explorer` erhebt, `immo-builder` baut, `immo-architect`
entscheidet Urteilsfragen. Je Phase: Volllauf der Tests, Commit, kurzer
Bericht. HALT-Punkte warten auf den Nutzer.

---

## 8. Phasenplan mit HALT-Punkten

### Phase 0 — Ist-Verifikation (`immo-explorer`)
Befunde aus §0 bestätigen; zusätzlich erheben: Versandweg der Einzelschreiben
(Druckstapel/Mail), wo Mahnungen erzeugt und versandt werden und woran die
letzte Mahnstufe erkannt wird, welche Bibliothek die Seitenzahl eines PDFs
liefert, vorhandene CSV-Exporte als Formatvorbild, Celery-Beat-Konfiguration,
Rechte der Verwaltungs-Endpunkte.

### Phase 1 — Architektur (`immo-architect`) — **HALT-A**
Feldnamen, Modellschnitt (ein `PortalZustellung` für alle Quellen),
Sperrlogik inkl. Widerruf, Migrationsplan, Empfehlungen zu den Restpunkten aus
§10. Nutzer entscheidet.

### Phase 2 — Einwilligung (Backend + Frontend), Schalter `PORTAL_EINWILLIGUNG_AKTIV`
Modelle 4.1, Texte, Service, Endpunkte, Sperre, Willkommen-Seite,
Meine Daten mit Widerruf und Zusatzkopie.
**HALT-B:** Sichtprüfung auf Dev (:3001).

### Phase 3 — Dokumente-Reiter, Abruf-Nachweis, Erinnerung
Modelle 4.2/4.3, `stelle_bereit` (zunächst nur manuell aus der Verwaltung
auslösbar), Reiter, Download mit Protokoll, Erinnerungs-Task,
Verwaltungsansicht. **HALT-C:** Sichtprüfung.

### Phase 4 — Zustellung, Schalter `PORTAL_ZUSTELLUNG_AKTIV`
Anbindung Serienbriefe, Einzelschreiben, Versammlung (§5.3); Postkopien mit
Porto-Staffel; CSV je Lauf und Monats-CSV; Werbe-Export. **HALT-D:** Sichtprüfung und Freigabe zum Einschalten durch den
Nutzer.

### Phase 5 — Abnahme
`immo-explorer` liest gegen diese Spec; Liste „bis Code fertig“ und „bis
produktiv“.

---

## 9. Tests (Minimum)

1. Erstlogin ohne Zustimmung: alle Portal-Endpunkte außer Einwilligung/Abmelden
   → 403 `einwilligung_erforderlich`.
2. Speichern ohne Pflicht-Haken → 400, keine Zeile gespeichert.
3. Speichern mit Pflicht-Haken und Kopie `post` → je Art eine Zeile mit Text,
   Version, IP, User-Agent; Portal danach freigegeben.
4. Zusatzkopie nachträglich auf `email` ändern → neue Zeile; nächste
   Zustellung mit PDF-Anhang.
5. Widerruf der Portal-Zustellung → Sessions gelöscht, Endpunkte 403, Routing
   nie mehr `portal`; neue Zustimmung öffnet den Zugang wieder.
6. Werbe-Haken: sofort wirksam, mit Session, IP und Text gespeichert; es geht
   keine Mail raus; Widerruf erzeugt neue Zeile, alte bleibt.
7. Neue Textversion → Sperre beim nächsten Login; alte Zustimmung bleibt für die
   Zustellung gültig, bis neu zugestimmt ist.
8. `PortalEinwilligung` und `PortalDokumentAbruf` lassen sich nicht ändern oder
   löschen.
9. `stelle_bereit` mit Mailfehler → Fehler vermerkt, Aufgabe angelegt, keine
   Erinnerung.
10. Erinnerung: nach 3 Tagen ohne Abruf genau eine Mail; mit Abruf oder
    zurückgezogen keine; zweiter Task-Lauf schickt nichts erneut.
11. Abruf schreibt Protokoll und Zähler; fremdes oder zurückgezogenes Dokument
    → 404.
12. Kopie `email` → PDF im Anhang; Kopie `post` → E-Post-Auftrag + Seiten.
13. Letzte Mahnstufe bei Portal-Empfänger → zusätzlich Post, `post_kostenfrei`,
    in der CSV als kostenfrei.
14. CSV je Lauf: nur Postkopien des Laufs, Seiten je Eigentümer, Summenzeile.
14a. Porto: richtige Stufe nach Blattzahl und Gültigkeitsdatum; Preisänderung
     wirkt nur auf neue Postkopien; ohne passende Stufe „Porto fehlt“ + Aufgabe,
     nie ein geschätzter Wert.
14b. Monats-CSV enthält nur Einzelschreiben des Monats.
14c. Werbe-Export: nur erteilte (nicht widerrufene) Maurer-Einwilligungen, Widerrufe seit dem
     letzten Export enthalten, jeder Export protokolliert, Demme-Einwilligungen
     nie im Maurer-Export.
15. Routing: ohne gültige Zustimmung nie `portal`; mit Zustellungsbevollmächtigtem
    nie `portal` des Eigentümers.
16. Schalter aus → Verhalten byte-gleich zu heute (Charakterisierungstests für
    `automatischer_kanal`, `kanal_aufloesen`, `versandplan` der Versammlung).

---

## 10. Entscheidungen und Restpunkte

### 10.1 Entschieden am 2026-12-21

| Nr. | Frage | Entscheidung |
|---|---|---|
| O1 | Zugangsfiktion | Ganz raus (E6) |
| O2 | Eigentümer stimmt nicht zu | Kein Zugang (E1) |
| O3 | Postkosten | CSV je Brieflauf mit Seiten je Eigentümer (E9) |
| O4 | Selbst widerrufen / ändern | Ja; Zusatzkopie, z. B. per Mail, jederzeit nachträglich einstellbar (E2, E7) |
| O5 | Letzte Mahnstufe per Post | Ja, kostenlos wegen Mahngebühren (E8) |
| O9 | Für alle Schreiben | Ja (E10) |
| O10 | Erinnerung | Ja, wenn nach 3 Tagen nicht geöffnet (E11) |
| O3a | Porto | System rechnet aus (E12, §4.6) |
| O3b | CSV für Einzelschreiben | Monats-CSV (E13) |
| O3c | Verwaltervertrag erlaubt Weitergabe der Postkosten | Ja (E14) |
| O8 | Bestätigungsmail für Werbung | Entfällt (E16) |
| O6 | Weg zu Maurer Immobilien Service | Übermittlung von Hand, Angebote kommen von Maurer Immobilien Service / Patrik Maurer (E15) |

### 10.2 Noch offen

| Nr. | Frage | Vorschlag | Wer |
|---|---|---|---|
| O6a | Datenschutzhinweise: Maurer Immobilien Service muss dort als Empfänger der Daten (bei Einwilligung) genannt sein; Maurer braucht eigene Hinweise für seine Werbung. | Texte vor Einschalten erstellen bzw. prüfen lassen | Nutzer, Datenschutz |

---

## 11. Rollout-Hinweise

- Pipeline wie immer: Dev (.51:3001) → Test (.51:3000) → Prod (.50), Prod
  zuletzt und nur nach Merge.
- Beide Schalter auf Prod zunächst **aus**. Reihenfolge des Einschaltens:
  `PORTAL_EINWILLIGUNG_AKTIV` → `PORTAL_ZUSTELLUNG_AKTIV`.
- **Achtung beim Einschalten von `PORTAL_EINWILLIGUNG_AKTIV`:** Alle
  Bestandsnutzer sind bis zur Zustimmung gesperrt (R9). Vorher eine kurze
  Info-Mail an die Bestandsnutzer erwägen.
- Vor dem Einschalten von `PORTAL_ZUSTELLUNG_AKTIV`: **Porto-Staffel mit
  aktuellen Preisen pflegen** (§4.6) und SMTP für
  `noreply@immospace.cloud` prüfen; ohne Benachrichtigung erfährt der
  Eigentümer nichts von neuen Dokumenten.
