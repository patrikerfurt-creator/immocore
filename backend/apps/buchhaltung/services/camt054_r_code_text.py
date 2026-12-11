"""Klartext zu Rückgabegründen (R-Codes) einer camt.054 — ausschließlich zur ANZEIGE (Stufe 4f-1c).

Keine Gebührenempfehlung, keine Ableitung eines Buchungsgrundes: die fachliche Bewertung des Codes
bleibt einer späteren Stufe (4f-2) mit rechtlicher Prüfung vorbehalten.
"""

R_CODE_TEXTE = {
    'AC01': 'Kontonummer/IBAN fehlerhaft',
    'AC04': 'Konto aufgelöst',
    'AC06': 'Konto gesperrt',
    'AG01': 'Lastschrift auf diesem Konto nicht zulässig',
    'AM04': 'Guthaben auf dem Konto nicht ausreichend',
    'AM05': 'Doppelte Einreichung der Lastschrift',
    'BE05': 'Identifikation des Zahlungsempfängers nicht erkannt',
    'FF05': 'Falscher Lastschrifttyp',
    'MD01': 'Kein gültiges Mandat vorhanden',
    'MD06': 'Erstattungswunsch des Zahlers',
    'MD07': 'Zahler verstorben',
    'MS02': 'Grund vom Zahler nicht angegeben',
    'MS03': 'Grund vom Zahlungsdienstleister nicht angegeben',
    'NARR': 'Siehe Zusatzinformation',
    'RR01': 'Kontoidentifikation oder Zahlerangaben fehlen (regulatorisch)',
    'RR02': 'Name oder Adresse des Zahlers fehlt (regulatorisch)',
    'RR03': 'Name oder Adresse des Zahlungsempfängers fehlt (regulatorisch)',
    'RR04': 'Regulatorischer Grund',
    'SL01': 'Rückgabe auf Veranlassung der Bank (besondere Dienstleistung)',
}


def r_code_text(r_code) -> str:
    """Klartext zum Code (Groß-/Kleinschreibung egal); leer, wenn der Code unbekannt ist."""
    return R_CODE_TEXTE.get(str(r_code or '').strip().upper(), '')
