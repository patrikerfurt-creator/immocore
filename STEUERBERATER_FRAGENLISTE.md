# Fragenliste an den Steuerberater – Modul Mietbuchhaltung (ZH/SEV)

Stand: 2026-12-17 · Quelle: Design-Dokumente und Spec `MODUL_MIETBUCHHALTUNG.md` (§ 7.15–7.18). Reine Zusammenstellung, keine Steuerberatung.
Paragrafen sind „soweit bekannt“ aus den Design-Dokumenten übernommen und vom Steuerberater zu verifizieren. Die Original-Kürzel stehen in Klammern, weil sich einige überschneiden (die Kürzel S1–S4 gibt es in 5a und 5c mit verschiedener Bedeutung).

**Zur Einordnung:** Alles unten ist **gebaut, aber nicht prod-fest**. Die Antworten blockieren das Einschalten bzw. die Produktivnutzung, nicht die Entwicklung. Die Flags `VORSTEUER_ANTEILIG_AKTIV` (Standard aus), `MIET_SALDOVORTRAG_UST_AKTIV` (Standard aus) und `MIET_MAHNWESEN_AKTIV` (Standard aus) halten den jeweiligen Teil geschlossen. „Default im System“ beschreibt, was heute gebaut ist, falls die Frage unbeantwortet bleibt.

Begriffe: **Ist-Versteuerung** = USt entsteht erst, wenn der Mieter zahlt (§ 20 UStG). **Soll-Versteuerung** = USt entsteht mit der Leistung (Monat der Miete). **Kz** = Kennzahl der Umsatzsteuer-Voranmeldung (UStVA). **ZH/SEV** = Zinshaus/Sondereigentumsverwaltung.

---

## Teil A – USt-Voranmeldung Mieter (Phase 5a)

**Q1 · Guthaben und Vorauszahlungen (J2)** – § 13 Abs. 1 Nr. 1a/1b UStG
*Bedarf:* Zahlt ein Mieter mehr als fällig oder vor Leistungsbeginn, entsteht dann die USt schon bei Zahlungseingang, oder erst, wenn das Guthaben mit einer Miete verrechnet wird? Ist das eine „Vorauszahlung“ oder bei Doppelzahlung/Irrtum kein Entgelt? Bei Soll-Versteuerung: USt erst im Monat des Zahlungseingangs, wenn der Mieter vor Beginn des Leistungsmonats zahlt (§ 13 Abs. 1 Nr. 1a Satz 4)? Rückzahlung eines Guthabens (§ 17 Abs. 2 Nr. 2)? Falls ja: in welcher Form führen wir das Abgrenzungskonto (Konto X)?
*Default im System:* USt erst bei Verrechnung; Guthaben steuerlich ohne USt. Die Voranmeldungs-Auswertung zeigt einen Hinweisblock „rechnerische USt auf Vorauszahlungen“ außerhalb der Kennzahlen. Umbau (Option D: Monatsend-Abgrenzung in der Voranmeldung) **nicht gebaut**.

**Q2 · Kz 48 und Saldovortrag-Altbestand (5a-S1)** – § 4 Nr. 12 UStG
*Bedarf:* Zahlt ein Mieter einen steuerfreien Altbestand (Saldovortrag aus dem Altsystem) im Zahlungsmonat, wandert der Betrag nach unserer Logik in Kz 48 (steuerfreie Umsätze ohne Vorsteuerabzug). Ist das richtig, obwohl der Umsatz wirtschaftlich in einem früheren Jahr lag?
*Default:* Buchung mit Schlüssel „steuerfrei § 4 Nr. 12“ zum Zahlungsdatum, in Kz 48 enthalten; eigene Zeile „davon Saldovortrag“.

**Q3 · Kz 48 und Objekte ohne Steuer desselben Unternehmers (5a-S6)**
*Bedarf:* Gehören steuerfreie Mieten aus Objekten „ohne Steuer“ desselben Eigentümers/Unternehmers ebenfalls in Kz 48 der Voranmeldung?
*Default:* Die Auswertung ist je Objekt und nur ein Beitrag zur UStVA des Unternehmers; Objekte ohne Steuer fließen nicht ein. Es gibt kein Modell „Steuerpflichtiger“ (mehrere Objekte eines Unternehmers werden nicht automatisch zusammengeführt, nur als Summe auswählbar).

**Q4 · Storno einer Miet-Sollstellung (5a-S2)** – § 17 UStG
*Bedarf:* Wird eine bereits angemeldete Sollstellung storniert (Soll-Versteuerung), mindert sich die USt dann im Zeitraum des Storno oder im ursprünglichen Zeitraum (mit Berichtigung)?
*Default:* Im aktuellen Zeitraum (Stornodatum = später aus Originaldatum und heute). Ein bereits verbuchter Zeitraum ist hart gesperrt (siehe Q10).

**Q5 · Rücklastschrift bei Ist-Versteuerung (5a-S3)** – § 17 Abs. 1 UStG
*Bedarf:* Zahlt der Mieter per Lastschrift und die Bank bucht zurück: Minderung der USt in welchem Zeitraum – Datum der Rücklastschrift oder Zeitraum der ursprünglichen Zahlung?
*Default:* Zum Rücklastschrift-Datum (kann zurückdatiert sein; fällt das in einen verbuchten Zeitraum, wird die Buchung hart abgelehnt).

**Q6 · Zeitpunkt der USt bei Lastschrift (5a-S4, J10)** – § 20 / § 13 UStG
*Bedarf:* Bei Ist-Versteuerung und SEPA-Lastschrift: gilt als Zahlungszeitpunkt das Fälligkeitsdatum (Einzug) oder das tatsächliche Gutschriftdatum?
*Default:* Fälligkeitsdatum des Einzugs.

**Q7 · Nebenforderungen (Mahngebühren, Verzugszinsen, Rücklastschriftgebühr) (5a-S5, M15)**
*Bedarf:* Sind diese nicht steuerbar (Schadensersatz/Zinsen), oder teilen sie das Schicksal der Hauptleistung (USt)? Wann entsteht ein Ertrag (bei Soll sofort, bei Ist erst bei Zahlung)?
*Default:* „nicht steuerbar“, keine USt, nicht in den Kennzahlen; Buchungszeitpunkt folgt der Versteuerungsmethode des Objekts.

**Q8 · Zuflussjahr bei der Einkommensteuer (Anlage V / EÜR)** – § 11 EStG
*Bedarf:* Für den übernommenen Altbestand (Saldovortrag) und für Guthaben: In welchem Jahr gilt der Betrag beim Vermieter als zugeflossen? Muss das System etwas dazu führen?
*Default:* Keine Behandlung; Buchung folgt Zahlung/Sollstellung wie sonst.

**Q9 · Rundung und Rundungskonto (5a-E6)**
*Bedarf:* Das UStVA-Formular rechnet in ganzen Euro, wir buchen auf den Cent. Wie wollen Sie Differenzen zwischen gebuchter USt und tatsächlicher Zahlung ans Finanzamt behandeln: auf ein Rundungskonto, bis zu welcher Grenze?
*Default:* Verrechnung nach gebuchten Cent-Werten, **keine** automatische Rundungsbuchung, kein Rundungskonto.

**Q10 · Nachmeldungen und berichtigte Anmeldung (Kz 10)** – § 18 UStG
*Bedarf:* Wenn nach Abgabe noch Buchungen im Zeitraum anfallen: Berichtigte Anmeldung (Kz 10) oder Nachmeldung im nächsten Zeitraum? Ab welcher Größe ist die Nachmeldung im Folgezeitraum üblich/zulässig?
*Default:* **Harte Sperre**: In einen verbuchten Voranmeldungszeitraum wird nichts Steuerrelevantes mehr gebucht. Weg: Voranmeldung stornieren → nachbuchen → neu verbuchen (als Berichtigung Kz 10).

**Q11 · Abgleich mit dem UStVA-Formular des Anmeldejahres**
*Bedarf:* Prüfung, dass unsere Kennzahlen-Nummern (81, 86, 35/36, 48, 66, 83, 10) und die Rundungsregeln (BMG auf volle Euro abrunden) zum Formular des jeweiligen Jahres passen; Kz 39 (Dauerfristverlängerung/Sondervorauszahlung) wird nur als Hinweis angezeigt.
*Default:* Kennzahlen nach unserem Stand implementiert, **nicht** gegen das aktuelle Formular geprüft; kein ELSTER-Export (Ausgabe: Auswertung, CSV, Druckansicht).

---

## Teil B – Vorsteuer auf Eingangsrechnungen (Phase 5b)

**Q12 · Zeitpunkt des Vorsteuerabzugs (5b-F1)** – § 15 Abs. 1 UStG
*Bedarf:* Vorsteuer wird bei Freigabe der Rechnung gebucht (Datum = Rechnungsdatum bzw. gewähltes Freigabedatum). Passt das, auch wenn die Rechnung später eingeht als ihr Datum? Gilt die Ist-Versteuerung nur für die Umsatzseite, der Vorsteuerabzug also unabhängig von der Zahlung?
*Default:* Abzug im Zeitraum der Freigabebuchung, kein automatisches Verschieben.

**Q13 · Gemischte Objekte: konservativer Abzug und Leerstand (5b-F4)** – § 15 Abs. 4 UStG
*Bedarf:* Ist es zulässig, Gemeinkosten in gemischt genutzten Objekten zunächst **ohne** Vorsteuerabzug zu buchen und später zu berichtigen? Wie ist Leerstand zu behandeln? (Vertiefung siehe Q21–Q33.)
*Default:* Nur bei direkter Zuordnung zu einer steuerpflichtig vermieteten Einheit voller Abzug; Gemeinkosten in gemischten Objekten ohne Abzug („nicht“) mit Hinweis; Leerstand zählt wie steuerfrei.

**Q14 · Skonto (5b-F5)** – § 17 Abs. 1 UStG
*Bedarf:* Die Vorsteuer wird bei Zahlung mit Skonto automatisch im Zahlungszeitraum gekürzt. Korrekt?
*Default:* Ja, automatisch; Skonto wird in Netto und USt geteilt.

**Q15 · Abschlags-/Anzahlungsrechnungen (5b-F6)** – § 15 Abs. 1 Nr. 1 Satz 3 UStG
*Bedarf:* Vorsteuer aus Anzahlungen: ab wann abziehbar (Zahlung vorausgesetzt)? Wir buchen sie heute schon bei Freigabe.
*Default:* Nur Warnung bei Handwerkeraufträgen ohne Schlussrechnung; sonst kein Unterschied.

**Q16 · Uneinbringlichkeit / Ausbuchung von Eingangsrechnungen (5b-F8q)** – § 17 Abs. 2 Nr. 1 UStG
*Bedarf:* Wie ist vorzugehen, wenn eine Eingangsrechnung nie bezahlt wird (Ausbuchung des Postens, Vortrag im Jahresabschluss) – Vorsteuer berichtigen?
*Default:* Ausbuchen und Kreditor-Vortrag sind für Rechnungen mit Vorsteuer **gesperrt**.

**Q17 · Beginn/Wechsel der USt-Pflicht eines Objekts (5b-F10)** – § 15a UStG
*Bedarf:* Was passiert mit der Vorsteuer, wenn ein Objekt in die USt-Pflicht wechselt oder sie verlässt (Berichtigung über 5/10 Jahre)?
*Default:* Kein Nachziehen; der Stand wird bei Freigabe festgehalten. Wechsel von „steuerpflichtig“ auf „nicht“ nur Warnung, wenn Vorsteuerbuchungen existieren.

**Q18 · Kleinbetragsrechnung bis 250 € (5b-F13)** – § 33 UStDV (soweit bekannt)
*Bedarf:* Bei Rechnungen bis 250 € brutto steht die USt nicht separat; das System schlägt sie rechnerisch vor. Ist das als Belegbasis ausreichend?
*Default:* Vorschlag USt = brutto − brutto/(1+Satz) in der Erfassungsmaske, vom Nutzer zu bestätigen.

**Q19 · Altrechnungen nacherfassen (5b-F16)**
*Bedarf:* Sollen vor dem Start erfasste Eingangsrechnungen nachträglich mit Vorsteuer gebucht werden, und wie (Zeitraum, Berichtigung)?
*Default:* Kein Nachziehen; eine manuelle Funktion „Vorsteuer nacherfassen“ ist **nicht gebaut** (nur auf Ihre Anweisung).

**Q20 · WKZ-Buchungen und Direktaufwand ohne Rechnung (5b-F14)**
*Bedarf:* Aufwand, der über die WKZ-Buchung oder direkt vom Bankkonto auf ein Kostenkonto gebucht wird (ohne Eingangsrechnung im System): Wie wird die Vorsteuer dazu erfasst?
*Default:* Keine Vorsteuer; nur Hinweis in der Voranmeldung („Vorsteuer evtl. nicht erfasst“).

---

## Teil C – Vorsteuer-Aufteilung gemischt genutzter Objekte (Phase 5c)

Hintergrund: Bei Häusern mit steuerfreien Wohnungen und steuerpflichtigen Gewerbeeinheiten ist die Vorsteuer aus Gemeinkosten (Dach, Hausreinigung, Allgemeinstrom, Verwaltung) nur anteilig abziehbar (§ 15 Abs. 4 UStG). Das System rechnet bei Freigabe mit einer **vorläufigen Quote** und gleicht am Jahresende mit der **Endquote** aus. Gesperrt hinter dem Flag `VORSTEUER_ANTEILIG_AKTIV` (Standard aus; Prod-Verhalten = Quote 0 %, also kein Abzug auf Gemeinkosten).

**Q21 · Aufteilungsschlüssel (5c-A1)**
*Bedarf:* Nach welchem Schlüssel wird aufgeteilt – Fläche (steuerpflichtige / Gesamtfläche) oder Umsatz? Ist der Flächenschlüssel hier sachgerecht (Rechtsprechung EuGH „Rey“ zu verifizieren)?
*Default:* Fläche × Tage, Leerstand nur im Nenner; manueller Schlüssel mit Begründung (mind. 20 Zeichen) möglich.

**Q22 · Direkte vs. gemeinsame Zuordnung, Gebäudeteile (5c-A2)**
*Bedarf:* Welche Kosten sind direkt einer Einheit zuordenbar (voller bzw. kein Abzug) und welche gemeinsam? Wie bei Kosten für Gebäudeteile (Dach über Gewerbe, Aufzug)?
*Default:* Kostenverursacher gesetzt → direkt; sonst „Gemeinkosten“ → anteilig.

**Q23 · Flächenmaß (5c-A3)**
*Bedarf:* Wohnfläche oder Nutzfläche, Behandlung von Stellplätzen, Kellern, Nebenflächen?
*Default:* Fläche aus dem Verteilerschlüssel „Fläche“ des Objekts (zeitlos).

**Q24 · Leerstand und Verwendungsabsicht (5c-A4)** – § 15 Abs. 1, § 9 UStG
*Bedarf:* Wie wird eine leerstehende Einheit zugeordnet (Absicht zur steuerpflichtigen Vermietung, Nachweise)?
*Default:* Leerstand zählt konservativ wie steuerfrei (nur im Nenner).

**Q25 · Großmaßnahmen und § 15a (5c-A5)** – § 15a UStG, § 44 UStDV
*Bedarf:* Wie sind Anschaffungs-/Herstellungskosten und größere Sanierungen (Berichtigung über Jahre) zu behandeln?
*Default:* Außerhalb von 5c; nur Hinweis.

**Q26 · Vorläufige Quote und Endberichtigung (5c-A6)**
*Bedarf:* Ist es zulässig, unterjährig mit einer vorläufigen Quote zu arbeiten und erst am Jahresende zur Endquote zu berichtigen?
*Default:* Ja (vorläufig bei Freigabe, Jahresausgleich zum 31.12.).

**Q27 · Quote bei Skonto, Gutschrift und Storno (5c-A7)** – § 17 UStG
*Bedarf:* Welche Quote gilt bei Skonto/Gutschrift/Storno: die des Ursprungsjahres oder die des Korrekturjahres? (Das System arbeitet **inkonsistent**: Skonto mit der Quote des Ursprungsjahres, Gutschrift mit der Quote des Gutschriftjahres – bitte entscheiden.)
*Default:* wie in Klammern beschrieben.

**Q28 · Ort der Endberichtigung (5c-A8)**
*Bedarf:* Gehört die Berichtigung in die Dezember-/Q4-Voranmeldung, in die Jahreserklärung oder in das Folgejahr? (Praktisch: Die Dezember-/Q4-Anmeldung ist am 10.1. meist schon abgegeben.)
*Default:* Buchungen zum 31.12.; Weg über Voranmeldung stornieren → Ausgleich buchen → Voranmeldung als Berichtigung.

**Q29 · Bagatellgrenze (5c-A9)** – § 15 Abs. 4 UStG
*Bedarf:* Gibt es eine Bagatellregel (z. B. 5 %), ab der voll abgezogen oder gar nicht abgezogen wird? (Rechtsgrundlage vom Architekten nicht verifiziert.)
*Default:* Keine Bagatellgrenze.

**Q30 · Teiloption (5c-A10)** – § 9 Abs. 2 UStG
*Bedarf:* Wie wirkt die Option zur Steuerpflicht für einzelne Einheiten/Mieter auf die Aufteilung?
*Default:* Steuerpflichtig = Vertrag mit USt-Option am Mietvertrag.

**Q31 · Nachholung der „nicht“-Rechnungen aus 5b (5c-A11)**
*Bedarf:* Rechnungen, die in 5b konservativ ohne Abzug gebucht wurden: Dürfen/sollen sie nachträglich anteilig abgezogen werden?
*Default:* Kein Nachziehen.

**Q32 · Abrunden (5c-A12)**
*Bedarf:* Der abziehbare Anteil wird je Position auf den Cent **abgerundet** (zugunsten des Fiskus); bei Skonto aufgerundet, bei Gutschrift jetzt ebenfalls abgerundet. Ist das akzeptabel oder soll kaufmännisch gerundet werden?
*Default:* Wie beschrieben.

**Q33 · Quote bei Nachläufer-Skonto (5c-A13)**
*Bedarf:* Wird Skonto erst im Folgejahr gezogen, bleibt die Quote des Ursprungsjahres maßgeblich, die Korrektur fällt aber erst im Ausgleich des Zahlungsjahres an. Zulässig?
*Default:* Wie beschrieben.

**Q34 · Berichtigung und Abflussprinzip (5c-S1)** – § 21 EStG
*Bedarf:* Wirkt sich die Jahresberichtigung der Vorsteuer auf die Überschussrechnung (Anlage V) im Abflussjahr aus? Wie ist sie dort zu erfassen?
*Default:* Keine Behandlung.

**Q35 · Leistung im Jahr J, Rechnungseingang in J+1 (5c-S2)**
*Bedarf:* Welche Quote gilt, wenn die Leistung in J erbracht, die Rechnung aber erst in J+1 gebucht wird?
*Default:* Quote des Buchungsjahres.

**Q36 · Umlagefähigkeit des nicht abziehbaren Anteils (5c-S3)**
*Bedarf:* Darf der nicht abziehbare Vorsteueranteil gegenüber steuerfreien Mietern als Betriebskosten umgelegt werden? Wie wird er nach der Betriebskostenabrechnung ausgeglichen? (Relevant für Phase 6.)
*Default:* Bleibt im Aufwand; nicht in die Abrechnung verdrahtet (Phase 6).

**Q37 · Nullausgleich als Nachweis (5c-S4)** – § 22 UStG
*Bedarf:* Wenn der Jahresausgleich rechnerisch 0 ergibt, ist ein dokumentierter „Nullausgleich“ als Nachweis erforderlich?
*Default:* Ein Nullausgleich erzeugt keine Buchung; wie der Nachweis dokumentiert werden soll, ist genau die offene Frage.

---

## Teil D – Saldovortrag Mieter, steuerpflichtige Verträge (Stufe 4f-5)

Hintergrund: Beim Wechsel vom Altsystem wird der offene Saldo eines Mieters als **Saldovortrag** übernommen (Altforderung aus bereits erbrachten Leistungen, kein neuer Umsatz). Für steuerpflichtige Verträge hinter dem Schalter `MIET_SALDOVORTRAG_UST_AKTIV` (Standard aus).

**Q38 · Ist-Objekt: USt bei Zahlung (4f-5-SB1)** – § 13 Abs. 1 Nr. 1b, § 20 UStG
*Bedarf:* Wird ein Vortrag bei einem Ist-Objekt gebucht, gibt es zunächst keine USt-Buchung; die USt entsteht, wenn der Mieter zahlt, im Zahlungsmonat, anteilig, mit dem Satz, der zum Zeitpunkt der Leistung galt (nicht dem heutigen). Korrekt?
*Default:* Genau so (Satz je Vortrag vom Anwender gewählt, Pflichtbestätigung).

**Q39 · Soll-Objekt: keine erneute USt (4f-5-SB2)** – § 17 Abs. 2 Nr. 1 UStG
*Bedarf:* Bei einem Soll-Objekt wurde die USt im Altsystem schon angemeldet; im Vortrag wird nur der Brutto-Saldo übernommen, die USt-Konten bleiben unberührt. Ist das richtig? Wie ist zu verfahren, wenn die Forderung später uneinbringlich wird (USt-Berichtigung)? *(Letzteres ist im System nicht gebaut.)*
*Default:* Brutto auf Verrechnungskonto 90080, 1776 unberührt, keine Kennzahl.

**Q40 · Zeile „davon Saldovortrag“ in Kz 81/86 (4f-5-S7)**
*Bedarf:* In der Voranmeldung weisen wir den Anteil der USt aus Saldovortrag-Zahlungen als „davon“-Zeile innerhalb Kz 81/86 aus (Information, kein eigener Betrag). Ist die Darstellung sinnvoll und die Zuordnung der Bemessungsgrundlage richtig?
*Default:* Zeile je Steuersatz, nur sichtbar, wenn Vorträge existieren; Beträge sind in Kz 81/86 enthalten.

**Q41 · Guthaben als Vortrag (4f-5-SB4)** – siehe Q1 (J2)
*Bedarf:* Ein Guthaben des Mieters als Vortrag bei steuerpflichtigem Vertrag (Vorauszahlung): Wie ist die USt zu behandeln?
*Default:* **Gesperrt** (nicht anlegbar).

**Q42 · Mischsätze 16/5 % im Jahr 2020 (4f-5-SB5)**
*Bedarf:* Vorträge über Leistungszeiträume mit zwei verschiedenen Steuersätzen (z. B. Mietforderungen 2020 mit 16 %/5 % und 19 %/7 %): Wie aufteilen?
*Default:* Genau **ein** Satz je Vortrag; Mischsätze sind gesperrt. Zusätzlich gilt: höchstens ein aktiver Vortrag je Vertrag, man kann das Problem also nicht über zwei Vorträge umgehen.

**Q43 · Sonderfälle der Altdaten (4f-5-SB6)**
*Bedarf:* Wie ist vorzugehen, wenn (a) ein Ist-Objekt bereits USt aus dem Altbestand angemeldet hat, (b) das Objekt die Versteuerungsart gewechselt hat, (c) die Option erst später ausgeübt wurde (Altzeitraum ohne Option)?
*Default:* Nicht abbildbar. Der Anwender muss per Pflichtbestätigung erklären, dass die Behandlung stimmt; Abgleich der Summen gegen Altsystem und letzte Voranmeldung vor dem Einschalten wird empfohlen.

---

## Anhang – Weitere offene Punkte (nicht in der Anfrage, nur zur Info)

Aus dem Mahnwesen (Stufe 4d, hinter `MIET_MAHNWESEN_AKTIV`; in der Spec mit „*“ gekennzeichnet, Abschnitt Mahnwesen Mieter):
- **M2\*** Verzugszinsen: Zinsertragskonto 49800 – Einkunftsart (V+V oder Kapitalvermögen)?
- **M15\*** Nebenforderungen (siehe Q7).
- **M1\*, M4\*, M6\*** Tilgungsreihenfolge, Mahngebühr, Zinssatz-Schuldnertyp (§ 367, § 288 BGB): **Rechtsanwalt**, nicht Steuerberater.
- Rücklastschrift (4f-2): USt-Minderung im Zeitraum des Rücklastschrift-Datums (siehe Q5); **C8** Verzugszinsen nach Rücklastschrift rückwirkend: Anwalt.

---

## Teil E – Mietkaution (Stufe 4f-8, Steuerberater)

Hintergrund: Die Mietkaution (Konto 1650 „Erhaltene Mietkautionen (Treuhand)“) wird als Durchlaufposten/Verbindlichkeit geführt, nicht als Erlös. Eingang, Zinsen und Rückzahlung sind im System ohne USt. Gesperrt hinter dem Schalter `MIET_KAUTION_AKTIV` (Standard aus); die Verrechnung gegen steuerpflichtige Mieten zusätzlich hinter `MIET_KAUTION_VERRECHNUNG_UST_AKTIV` (Standard aus).

**Q44 · Kaution bei Eingang nicht steuerbar? (Kaution-SB1)** – §§ 1, 10 UStG (Sicherheitsleistung ist kein Entgelt; zu verifizieren)
*Bedarf:* Ist die vom Mieter gezahlte Kaution bei Eingang umsatzsteuerlich ohne Bedeutung (keine USt, kein Eintrag in der Voranmeldung), und gilt das auch bei Gewerbemietverträgen mit Option zur USt (§ 9 UStG)?
*Default im System:* Ja. Eingang, Zinsgutschrift und Rückzahlung werden ohne Steuerschlüssel und ohne USt gebucht (Soll Bank / Haben 1650).

**Q45 · Verrechnung der Kaution mit steuerpflichtiger Miete (Kaution-SB2)** – § 13 Abs. 1 Nr. 1b, § 20 UStG
*Bedarf (besonders wichtig):* Wenn nach Vertragsende (oder bei einem Einbehalt) die Kaution mit einer offenen **steuerpflichtigen** Miete verrechnet wird, gilt die Verrechnung als Zahlung des Mieters? Bei **Ist-Versteuerung** hieße das: Die USt auf diese Miete entsteht erst im Monat der Verrechnung und gehört in die Voranmeldung dieses Monats. Bei **Soll-Versteuerung** wäre die USt bereits mit der Miete entstanden und die Verrechnung steuerlich neutral. Stimmt das? Und bei **steuerfreien** Mieten: Gehört der verrechnete Betrag im Verrechnungsmonat in Kz 48?
*Default im System:* Behandlung wie eine Mieterzahlung zum Verrechnungsdatum (Ist: USt im Verrechnungsmonat; Soll: keine neue USt; steuerfrei: Schlüssel „§ 4 Nr. 12“, Kz 48). Für **steuerpflichtige** Verträge ist die Verrechnung **gesperrt**, bis diese Frage beantwortet ist.

**Q46 · Einbehalt für Schadensersatz (Kaution-SB3)** – § 1 Abs. 1 Nr. 1 UStG (Schadensersatz ohne Leistungsaustausch, zu verifizieren)
*Bedarf:* Wird ein Teil der Kaution wegen Schäden an der Mietsache einbehalten, ist das nicht steuerbarer Schadensersatz? Auf welches Ertragskonto soll das gebucht werden?
*Default im System:* In 4f-8 **nicht gebaut**. Einbehalte sind nur gegen vorhandene Mietforderungen möglich (siehe Q45).

**Q47 · Kautionszinsen beim Vermieter (Kaution-SB4)** – § 20 EStG
*Bedarf:* Bestätigung, dass die Zinsen auf die Kaution dem Mieter zustehen, beim Vermieter keinen Ertrag darstellen und deshalb nicht in Anlage V/EÜR erscheinen.
*Default im System:* Zinsen erhöhen den Kautionsbestand (Haben 1650) und sind kein Ertrag des Vermieters.

**Q48 · Netto- oder Bruttozins, Kapitalertragsteuer (Kaution-SB5)** – §§ 43 ff. EStG (soweit bekannt)
*Bedarf:* Bei einem Sammel-Treuhandkonto: Wird dem Mieter der Netto- oder der Bruttozins gutgeschrieben, und wer erhält die Steuerbescheinigung?
*Default im System:* Gebucht wird der von der Bank gutgeschriebene Nettobetrag; Kapitalertragsteuer und Solidaritätszuschlag nur als Info-Feld, ohne Buchung.

**Q49 · Nachweis zum Jahresabschluss (Kaution-SB6)**
*Bedarf:* Reicht eine Kautionsliste zum Stichtag (je Mietvertrag: Soll, Bestand, Zinsen, Anlageart) mit Abstimmung zum Konto 1650 als Nachweis für Treuhandkonto und Jahresabschluss? Das System führt keinen Jahresvortrag auf Sachkonten, der Bestand ergibt sich aus der Summe über alle Wirtschaftsjahre.
*Default im System:* Kautionsliste mit CSV; Abstimmung „Hauptbuch 1650 über alle Jahre = Nebenbuch“ (Fehler bei Abweichung, aber ohne Sperre).

**Q50 · Gegenkonto für die Übernahme von Altkautionen (Kaution-SB7)**
*Bedarf:* Beim Start werden bestehende Kautionen aus dem Altsystem als Eröffnungsbestand übernommen. Ist das Saldenvortragskonto 90000 das richtige Gegenkonto?
*Default im System:* Soll 90000 / Haben 1650, je Vertrag mit Vorschau und Pflichtbestätigung.

---

## Teil F — Rechtsanwalt (Kaution)

Diese Fragen gehören **nicht** zum Steuerberater. Alle rechtlichen Aussagen sind Annahmen der Entwicklung, keine Rechtsberatung. **RA1 und RA2 blockieren das Einschalten** von `MIET_KAUTION_AKTIV`.

**RA1 · Höhe und Raten der Kaution** – § 551 Abs. 1, 2 BGB (soweit bekannt)
*Bedarf:* Gilt bei Wohnraum die Obergrenze von drei Nettokaltmieten (ohne Betriebskostenvorauszahlung, bei Staffel die Anfangsmiete) und die Zahlung in bis zu drei gleichen Monatsraten? Gilt bei Gewerbe keine Grenze?
*Default im System:* Nur Warnung (nicht blockierend) bei Wohnraum: mehr als drei Nettokaltmieten, mehr als drei oder ungleiche Raten, erste Rate vor Mietbeginn. Bei Gewerbe keine Warnung.

**RA2 · Verwertung im laufenden Mietverhältnis**
*Bedarf:* Darf die Kaution im laufenden Mietverhältnis nur wegen unstreitiger oder rechtskräftig festgestellter Forderungen verwertet werden?
*Default im System:* Verrechnung nur in der Phase „Abrechnung“ (nach Vertragsende, per Nutzeraktion) und nur gegen vorhandene offene Mietposten.

**RA3 · Abrechnungs- und Prüffrist nach Vertragsende**
*Bedarf:* Welche Frist gilt für die Rückgabe/Abrechnung der Kaution, und ist ein Teil-Einbehalt bis zur Betriebskostenabrechnung zulässig?
*Default im System:* Keine Frist hinterlegt; Teilrückzahlung und Rest in der Phase „Abrechnung“ sind manuell möglich.

**RA4 · Zinsverteilung beim Sammel-Treuhandkonto** – § 551 Abs. 3 BGB (soweit bekannt)
*Bedarf:* Ist die Verteilung der Zinsen eines Sammelkontos anteilig nach Tagesbestand je Mieter zulässig?
*Default im System:* Verteilung pro rata nach Bestand × Tagen, Restcent an den größten Rest, mit Vorschau.

**RA5 · Wiederauffüllung nach Verwertung**
*Bedarf:* Wie ist der Anspruch auf Auffüllung der Kaution nach einer Verwertung während des Mietverhältnisses zu behandeln?
*Default im System:* Nicht modelliert.

**RA6 · Eigentümer- oder Verwalterwechsel** – § 566a BGB (soweit bekannt)
*Bedarf:* Was gilt für die Kaution beim Eigentümer- oder Verwalterwechsel (Übergang auf den Erwerber, Haftung)?
*Default im System:* Nicht modelliert; Warnung im Design vermerkt.

**RA7 · Anlage- und Trennungsgebot bei Gewerbe**
*Bedarf:* Gilt die getrennte, verzinsliche Anlage der Kaution bei Gewerbemietverträgen nur, wenn sie vereinbart ist?
*Default im System:* Hinweis „Barkaution ohne Anlagekonto“ nur bei Wohnraum.

**RA8 · Kautionsverzug als Kündigungsgrund** – § 569 Abs. 2a BGB (soweit bekannt)
*Bedarf:* Welchen Hinweistext soll das System bei Verzug mit der Kaution anzeigen, und gilt die Regel auch für Raten?
*Default im System:* Raten sind nicht mahnbar, nur eine Rückstandsanzeige; kein Kündigungshinweis.

## Teil G – Betriebskostenabrechnung Mieter (Phase 6, Steuerberater)

**Q51 · Zeitpunkt der USt auf die BK-Nachzahlung (Soll-Versteuerung)** – § 13 Abs. 1 Nr. 1a UStG (soweit bekannt)
*Bedarf:* Entsteht die USt im Zeitraum des Abrechnungsdatums oder im Leistungszeitraum (mit Berichtigung)?
*Default im System:* Zeitraum des Abrechnungsdatums. Sperrt den USt-Schalter.

**Q52 · Erstattung (Guthaben) aus der BK-Abrechnung** – § 17 Abs. 1 UStG (soweit bekannt)
*Bedarf:* Minderung der USt im Zeitraum der Abrechnung oder (bei Ist-Versteuerung) erst bei Auszahlung/Verrechnung?
*Default im System:* Abrechnungsdatum bei beiden Methoden. Sperrt den USt-Schalter.

**Q53 · USt-Berechnung auf die Differenz**
*Bedarf:* USt direkt auf die Netto-Differenz (Kosten − Vorauszahlungen) statt Gesamt-USt minus Vorauszahlungs-USt; Rundung je Abrechnung zulässig?
*Default im System:* Direkt auf die Differenz, kaufmännisch gerundet.

**Q54 · Steuersatzänderung innerhalb des Abrechnungszeitraums** – §§ 13, 27 UStG (soweit bekannt)
*Default im System:* Vertragssatz (Snapshot), keine Aufteilung.

**Q55 · Nebenleistung oder eigene Leistung?** – § 4 Nr. 12 UStG (soweit bekannt)
*Bedarf:* Teilen Heizung, Wasser und Strom das Schicksal der Miete (steuerfrei bzw. 19 %), oder sind es eigene Leistungen (z. B. Wasser 7 %)?
*Default im System:* Nebenleistung, ein Satz. Sperrt den USt-Schalter.

**Q56 · Mietergruppen-Ansatz** (Bezug Q36)
*Bedarf:* Steuerpflichtige Mieter netto, steuerfreie Mieter brutto inkl. Beleg-USt. Ist das zulässig? Was gilt beim Ausgleich mit der nicht abziehbaren Vorsteuer und beim Leerstand?
*Default im System:* Wie beschrieben. Sperrt beide Schalter in gemischten Objekten.

**Q57 · Kostenbuchungen ohne Beleg-USt (Journal, Wartungskosten)**
*Default im System:* netto = brutto, USt 0, Warnung bei Objekten mit steuerpflichtigen Verträgen.

**Q58 · Zuflussjahr der Nachzahlung/Erstattung (Anlage V/EÜR)** – § 11 EStG (soweit bekannt)
*Default im System:* Keine Behandlung; Buchung folgt Abrechnung bzw. Zahlung.

**Q59 · Steuerfreie Nachzahlungen**
*Bedarf:* Gehören sie im Zeitraum der Abrechnung/Zahlung in Kz 48? Ist das separate Erlöskonto 41610 sinnvoll?
*Default im System:* Ja.

**Q60 · Pflichtangaben auf der Abrechnung** – §§ 14, 14c UStG (soweit bekannt)
*Bedarf:* Ist die Abrechnung bei optierenden Mietern eine Rechnung (Steuernummer, Nummer, Leistungszeitraum)? Risiko bei versehentlichem USt-Ausweis gegenüber steuerfreien Mietern?
*Default im System:* USt-Ausweis nur bei steuerpflichtigen Verträgen. Sperrt den USt-Schalter.

**Q61 · Vorauszahlungen aus dem Altsystem im Übergangsjahr**
*Bedarf:* Die USt wurde dort bereits angemeldet – ist der Abzug netto + USt korrekt?
*Default im System:* Manuelle Erfassung mit Begründung.

**Q62 · Korrekturabrechnung**
*Default im System:* Differenz im Zeitraum der Korrektur (wie Q4).

**S8 · USt-Entstehung der Soll-Nachzahlung im Voranmeldungszeitraum** – § 13 Abs. 1 Nr. 1a UStG (soweit bekannt)
*Bedarf:* Entsteht die USt der BK-Nachzahlung im Zeitraum des Abrechnungsdatums D (System) oder im Leistungszeitraum (Berichtigung)? (Vertiefung zu Q51.)
*Default im System:* Zeitraum von D. In der Voranmeldung als offene Frage ausgewiesen.

**S9 · Erstattung bei Ist-Versteuerung** – § 17 UStG (soweit bekannt) (Vertiefung zu Q52)
*Bedarf:* Wird die USt der BK-Erstattung bei Ist-Versteuerung schon zu D gemindert oder erst bei Auszahlung/Verrechnung? Hat eine Korrektur-Gutschrift bei offener Vorversions-Nachzahlung Auswirkungen?
*Default im System:* Minderung zu D. Hindernis, wenn bei Ist-Versteuerung eine Korrektur-Gutschrift mit offener Nachzahlung der Vorversion entstünde. Sperrt den USt-Schalter.

**S10 · Darstellung der steuerpflichtigen Mieterabrechnung (K2)**
*Bedarf:* Genügt Tabelle netto/USt/brutto mit Rundungsausgleichszeile, oder ist eine Endrechnung nach § 14 Abs. 5 S. 2 UStG (Absetzen der Vorauszahlungen samt Steuer) in dieser Form zwingend?
*Default im System:* Tabelle mit Rundungsausgleich. Sperrt den USt-Schalter.

**S11 · Rechnungsnummer** – § 14 Abs. 4 Nr. 4 UStG (soweit bekannt)
*Default im System:* `BK{Jahr}-{Vertragsnr}-{lfd. Abrechnungsnr.}-V{Version}`, eindeutig auch nach Storno.

**S12 · Leistender Unternehmer und Steuernummer** bei ZH (GbR/Gesellschaft) und SEV (Eigentümer).
*Default im System:* Angaben je Objekt (`vermieter_name/_anschrift/_steuernummer/_ust_idnr`), nur für steuerpflichtige PDFs Pflicht.

**S13 · Erstattung als Berichtigungsbeleg** – § 17 UStG, § 31 Abs. 5 UStDV (soweit bekannt)
*Bedarf:* Genügt die Abrechnung bei einer Erstattung, oder ist ein eigener Beleg nötig? (Das Wort „Gutschrift“ wird nie als Dokumentbezeichnung verwendet.)

**S14 · Leistungszeitpunkt/-zeitraum** der BK-Abrechnung: Nutzungszeitraum des Mieters oder Abrechnungszeitraum?
*Default im System:* Abrechnungszeitraum; abweichender Nutzungszeitraum wird zusätzlich genannt.

**S15 · Auszahlung von Überzahlungen auf steuerpflichtigen Verträgen (Guthaben-Auszahlung)** – § 13 Abs. 1 Nr. 1a S. 4, § 17 Abs. 2 Nr. 2 UStG (soweit bekannt)
*Bedarf:* War das Guthaben eine Anzahlung mit USt-Entstehung bei Vereinnahmung (J2)? Ist bei Rückzahlung zu berichtigen?
*Default im System:* Keine USt-Buchung bei der Auszahlung; Auszahlung solcher Überzahlungen nur mit Schalter `MIET_GUTHABEN_AUSZAHLUNG_UST_AKTIV`.

**S16 · Ausbuchung verjährter Mieterguthaben** (Ertrag? USt?) – nicht gebaut.

## Teil H – Rechtsanwalt (Betriebskostenabrechnung Mieter)

**RA9 · Abrechnungsfrist** – § 556 Abs. 3 BGB (soweit bekannt)
*Bedarf:* Zugang, Nachweis, „nicht zu vertreten“; Gewerbe (keine Ausschlussfrist, soweit bekannt).
*Default im System:* Wohnraum-Nachzahlung nach 12 Monaten gesperrt, Ausnahme nur Superuser mit Begründung; Gewerbe nur Warnung. Sperrt den Abrechnungs-Schalter.

**RA10 · Formelle Mindestangaben**
*Bedarf:* Gesamtkosten, Schlüsselerläuterung, Anteil, Vorauszahlungen, Darstellung des Vorwegabzugs; Textform/E-Mail.
*Default im System:* PDF mit diesen Angaben. Sperrt den Abrechnungs-Schalter.

**RA11 · Soll- oder Ist-Vorauszahlungen**
*Bedarf:* Was gilt für offene Vorauszahlungen nach Abrechnungsreife?
*Default im System:* Abgezogen werden die gestellten Vorauszahlungen; offene bleiben eigene offene Posten. Sperrt den Abrechnungs-Schalter.

**RA12 · Abflussprinzip**
*Bedarf:* Ist es zulässig? Sind Heizkosten nach dem Leistungsprinzip abzurechnen (HeizkostenV)?
*Default im System:* Kosten nach Zahlungsdatum, Heizkosten nach Verbrauchsjahr. Sperrt den Abrechnungs-Schalter.

**RA13 · Umlagefähigkeit**
*Bedarf:* Genügt der Verweis auf die BetrKV? Nr. 17 „sonstige“; Kabel-TV seit 7/2024; Rauchwarnmelder; Verwaltung/Instandhaltung bei Gewerbe.
*Default im System:* Wohnraum „alle nach BetrKV“, Gewerbe nur angehakte Arten.

**RA14 · Leerstand und Schlüssel**
*Bedarf:* Mindestbelegung beim Personenschlüssel; Schlüsseländerung (§ 556a Abs. 2 BGB).
*Default im System:* Leerstand zahlt der Vermieter, leere Wohnung zählt mit 1 Person.

**RA15 · Vorwegabzug Gewerbe**
*Bedarf:* Wann ist er Pflicht?
*Default im System:* Eigener Schlüssel oder manuelle Aufteilung mit Begründung.

**RA16 · Fälligkeit und Verrechnung**
*Bedarf:* Fälligkeit von Nachzahlung/Guthaben, Prüffrist, Verrechnung mit künftiger Miete, Kautionseinbehalt bis zur Abrechnung (Bezug RA3).
*Default im System:* Nachzahlung 30 Tage nach Versand; Guthaben nur auf Klick verrechnen oder auszahlen.

**RA17 · HeizkostenV / CO2KostAufG**
*Bedarf:* Verantwortung bei externer Abrechnung; Kürzungsrecht (§ 12 HeizkostenV).
*Default im System:* Nur externe Beträge je Mieter.

**RA18 · Belegeinsicht**
*Bedarf:* Ort, Kopien gegen Kostenerstattung, digitale Einsicht.
*Default im System:* Belegliste und PDF.

**RA19 · Mieterwechsel ohne Zwischenablesung**
*Bedarf:* Abrechnung an den Vormieter.
*Default im System:* Hindernis, keine Gradtagszahlen.

**RA20 · Zugangsnachweis der BK-Abrechnung** (E-Mail, einfacher Brief): Ist ein pauschaler Zugangsvorschlag (E-Mail = Versandtag, Brief = +4 Tage; bei Versand spät am Fristtag evtl. Folgetag) vertretbar?
*Default im System:* Zugang wird nie automatisch gesetzt, nur auf Klick/mit Nachweis. Sperrt den Abrechnungs-Schalter.

**RA21 · Fälligkeit „N Tage nach Zugang“** als Prüffrist im Dokument (statt festem Datum).

**RA22 · Offene Vorauszahlungen nach Abrechnungsreife** beim Soll-Ansatz (Bezug RA11).

**RA23 · Mindestangaben/Belegeinsicht**: Genügen Schlüsselerläuterung und Belegliste? Ort der Einsicht (§ 259 BGB).

**RA24 · Textvarianten für Gewerbe**; **RA25 · Datenschutz der Belegliste**; **RA26 · Zustellung an ehemalige Mieter ohne bekannte Anschrift**; **RA27 · Einwendungsfrist-Hinweis** (§ 556 Abs. 3 S. 5 BGB) Pflicht oder freiwillig.
*Alle festen PDF-/Vorlagentexte sind Platzhalter bis zur Anwaltsfreigabe.*

**RA28 · Guthaben-Auszahlung: Aufrechnung und Fälligkeit** (§§ 387 ff. BGB): Darf vor Auszahlung mit eigenen Forderungen aufgerechnet bzw. gegen künftige Mieten verrechnet werden? Wann ist das Guthaben fällig?
*Default im System:* Auszahlung nur nach Bestätigung bei offenen Posten, keine automatische Verrechnung.

**RA29 · Verjährung/Altguthaben** (§§ 195, 199 BGB); **RA30 · Pfändung, Insolvenz des Mieters, Abtretung**; **RA31 · mehrere Mieter** (§ 428 BGB), Erben, ehemaliger Mieter ohne Kontoverbindung (Hinterlegung); **RA32 · Nachweis der Kontoverbindung** (schriftliche Angabe, Datenschutz).

**RA33 · Auszahlung vom Kautionskonto**: Darf Mietguthaben überhaupt aus Treuhand-/Kautionsgeld gezahlt werden? *Default im System:* nein (§ 551 Abs. 3 BGB, Trennung).
