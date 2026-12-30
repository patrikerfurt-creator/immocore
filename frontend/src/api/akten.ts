import client from './client'

/**
 * Akten: Haus-, Wohnungs- und Eigentümerakte.
 *
 * Die Akte kommt als FLACHE Liste von Registergruppen, jede mit `ebene` —
 * die Reihenfolge ist im Backend bereits als Baum gelegt (Unterregister
 * direkt hinter ihrem Elternregister). Die Oberfläche muss nur einrücken,
 * nicht selbst sortieren oder verschachteln.
 */

export interface AktenDokument {
  id: string
  /** Originalname der Datei — bleibt unangetastet (Bruecke zum Archiv). */
  dateiname: string
  /** Sprechender Name, falls gesetzt. */
  titel: string
  /** Was angezeigt wird: titel, sonst aus der Rechnung abgeleitet, sonst dateiname. */
  anzeigename: string
  dokument_typ: string
  kategorie: string
  beschreibung: string
  dokument_datum: string | null
  hochgeladen_am: string
  version: number
  ist_mail: boolean
  /** Über welchen Weg das Dokument in dieser Akte landet: "Einheit W01",
   *  "Vorgang V-26-00038", "Rechnungsbeleg", "Mail-Import", "Objekt". */
  herkunft: string
  /** Jahr für die Gliederung im Register: fachliches Datum, sonst Ablagedatum. */
  jahr: number | null
  /** Wer das Register gesetzt hat ('' = vor Einführung erfasst). */
  register_quelle: '' | 'hand' | 'regel' | 'ki' | 'system'
  /** "WE01 Wirtschaftsplan …" — gebraucht in der Gruppe "In anderer Akte einsortiert". */
  register_bezeichnung: string
}

/** 'ohne_register' = Arbeitsliste; 'andere_akte' = abgelegt, aber unter einem
 *  Register einer anderen Akte (z.B. Einzelabrechnungen in der Hausakte). */
export type GruppenArt = 'register' | 'ohne_register' | 'andere_akte'

export interface RegisterGruppe {
  /** null bei den Sammelgruppen ("Ohne Register", "In anderer Akte einsortiert"). */
  register_id: string | null
  art: GruppenArt
  code: string
  bezeichnung: string
  pfad: string
  ebene: number
  objektspezifisch: boolean
  anzahl: number
  hinweis: string
  dokumente: AktenDokument[]
}

/** Die register-gegliederten Akten. Die Kreditorenakte gehört bewusst NICHT
 *  dazu — sie hat keine Register, sondern gruppiert nach Objekt (s.u.). */
export type Aktenart = 'haus' | 'wohnung' | 'eigentuemer'

export interface Akte {
  titel: string
  aktenart: Aktenart
  anzahl_dokumente: number
  register: RegisterGruppe[]
  objekt?: string
  einheit?: string
  person?: string
}

/** Eine Objektgruppe der Kreditorenakte: alle Belege des Kreditors, die zu
 *  diesem Objekt gehören. */
export interface ObjektGruppe {
  /** null bei der Sammelgruppe "Ohne Objekt". */
  objekt_id: string | null
  objektnummer: string
  bezeichnung: string
  anzahl: number
  dokumente: AktenDokument[]
}

export interface Kreditorenakte {
  titel: string
  kreditor: string
  anzahl_dokumente: number
  objekte: ObjektGruppe[]
}

export interface Registervorschlag {
  /** null, wenn nichts Sicheres gefunden wurde — dann steht der Grund in begruendung/fehler. */
  register_id: string | null
  code: string
  bezeichnung: string
  /** Woher der Vorschlag stammt (siehe register_vorschlag_service). */
  quelle: 'kreditor' | 'ablageregel' | 'dokumenttyp' | 'ki' | 'keine'
  konfidenz: number | null
  begruendung: string
  fehler: string
}

/** Ein Register-Eintrag aus der Stammdatenliste (für Auswahl-Dropdowns, z.B.
 *  das Standardregister eines Kreditors). */
export interface AktenregisterEintrag {
  id: string
  code: string
  bezeichnung: string
  aktenart: string
  /** null = gemeinsame Gliederung (gilt für alle Objekte). */
  objekt: string | null
  aktiv: boolean
}

export interface UnterregisterEingabe {
  code: string
  bezeichnung: string
  aktenart: string
  eltern: string
  objekt: string
  sortierung?: number
  hinweis?: string
}

export const aktenApi = {
  hausakte: (objektId: string): Promise<Akte> =>
    client.get('/akten/hausakte/', { params: { objekt: objektId } })
      .then(r => r.data),

  wohnungsakte: (einheitId: string): Promise<Akte> =>
    client.get('/akten/wohnungsakte/', { params: { einheit: einheitId } })
      .then(r => r.data),

  eigentuemerakte: (personId: string, nurAktuelle = false): Promise<Akte> =>
    client.get('/akten/eigentuemerakte/', {
      params: { person: personId, ...(nurAktuelle ? { nur_aktuelle: 1 } : {}) },
    }).then(r => r.data),

  /** Belege eines Kreditors, nach Objekt gruppiert (read-only). */
  kreditorenakte: (kreditorId: string): Promise<Kreditorenakte> =>
    client.get('/akten/kreditorenakte/', { params: { kreditor: kreditorId } })
      .then(r => r.data),

  /** Listet Register einer Aktenart (für Auswahl-Dropdowns). Ohne Objektfilter
   *  kommen alle zurück; der Aufrufer filtert bei Bedarf auf `objekt === null`
   *  (die gemeinsame Gliederung). */
  registerListe: (aktenart: Aktenart = 'haus'): Promise<AktenregisterEintrag[]> =>
    client.get('/aktenregister/', { params: { aktenart } }).then(r => r.data),

  /** Alle Register der gemeinsamen Gliederung und aller Objekte — für den
   *  Registerfilter der Dokumentliste (akten-übergreifend). */
  alleRegister: (): Promise<AktenregisterEintrag[]> =>
    client.get('/aktenregister/').then(r => r.data),

  /** Legt eine objektspezifische Untergliederung an ("05/A Hebeanlage"). */
  unterregisterAnlegen: (eingabe: UnterregisterEingabe) =>
    client.post('/aktenregister/', eingabe).then(r => r.data),

  unterregisterLoeschen: (id: string) =>
    client.delete(`/aktenregister/${id}/`),

  /** Setzt das Register eines Dokuments; null nimmt es wieder heraus. */
  einsortieren: (dokumentId: string, registerId: string | null) =>
    client.post(`/dokumente/${dokumentId}/einsortieren/`, { register: registerId })
      .then(r => r.data),

  /** Mehrere Dokumente auf einmal einsortieren (alles oder nichts). */
  sammelEinsortieren: (dokumentIds: string[], registerId: string | null): Promise<{ anzahl: number }> =>
    client.post('/dokumente/einsortieren-sammel/', { dokumente: dokumentIds, register: registerId })
      .then(r => r.data),

  /** Schlägt ein Register vor, ohne es zu setzen. Lazy aufrufen (die
   *  KI-Stufe kostet) — gedacht für den Moment des Einsortierens. `objektId`
   *  ist nur in den objektbezogenen Akten (haus/wohnung) gesetzt; die
   *  Eigentümerakte ruft ohne Objekt auf, was der Endpoint unterstützt. */
  registervorschlag: (
    dokumentId: string,
    opts: { aktenart: Aktenart; objektId?: string },
  ): Promise<Registervorschlag> =>
    client.get(`/dokumente/${dokumentId}/registervorschlag/`, {
      params: { aktenart: opts.aktenart, ...(opts.objektId ? { objekt: opts.objektId } : {}) },
    }).then(r => r.data),
}
