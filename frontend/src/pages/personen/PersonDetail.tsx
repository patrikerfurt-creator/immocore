import { useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { personenApi } from '../../api/personen'
import { mietvertraegeApi } from '../../api/mietvertraege'
import { formatEuro } from '../mietvertraege/mietvertragFormular'
import { PersonForm } from './PersonForm'
import { Button } from '../../components/ui/Button'
import { PortalZugangKarte } from './PortalZugangKarte'
import { PortalPostfachKarte } from './PortalPostfachKarte'
import { ZustellbevollmaechtigterKarte } from './ZustellbevollmaechtigterKarte'
import { SchreibenErstellenButton } from '../korrespondenz/schreiben/SchreibenErstellenDialog'

export function PersonDetail() {
  const { id } = useParams<{ id: string }>()
  const navigate = useNavigate()
  const [editMode, setEditMode] = useState(false)

  const { data: person, isLoading } = useQuery({
    queryKey: ['person', id],
    queryFn: () => personenApi.get(id!),
    enabled: !!id,
  })

  const { data: evs } = useQuery({
    queryKey: ['eigentumsverhaeltnisse', id],
    queryFn: () => personenApi.eigentumsverhaeltnisse({ person: id! }),
    enabled: !!id,
  })

  const { data: mietvertraege } = useQuery({
    queryKey: ['mietvertraege', { mieter: id }],
    queryFn: () => mietvertraegeApi.list({ mieter: id! }),
    enabled: !!id,
  })

  if (isLoading) return <p className="text-gray-400">Laden…</p>
  if (!person) return <p className="text-gray-400">Person nicht gefunden.</p>

  return (
    <div className="space-y-8">
      <div className="flex items-center justify-between">
        <div>
          <button
            onClick={() => navigate('/personen')}
            className="text-sm text-gray-500 hover:text-gray-700 mb-1 flex items-center gap-1"
          >
            ← Zurück
          </button>
          <h1 className="text-2xl font-bold text-gray-900">{person.name}</h1>
          <p className="text-sm text-gray-500 mt-0.5">
            {(person as unknown as Record<string, string>).personennummer || ''}
          </p>
        </div>
        <div className="flex items-center gap-2">
          {!editMode && (
            <SchreibenErstellenButton person={{ id: person.id, name: person.name }} />
          )}
          <Button
            variant={editMode ? 'secondary' : 'primary'}
            onClick={() => setEditMode(v => !v)}
          >
            {editMode ? 'Abbrechen' : 'Bearbeiten'}
          </Button>
        </div>
      </div>

      {person.zustellungsbevollmaechtigter && (
        <div className="rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900">
          <span className="font-semibold">Zustellung an Bevollmächtigten:</span>{' '}
          {person.zustellungsbevollmaechtigter_name || 'Bevollmächtigter'} — alle Schreiben
          und Mails gehen an diese Person, nicht an {person.name}.
        </div>
      )}

      {editMode ? (
        <PersonForm person={person} />
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
          {/* Stammdaten */}
          <div className="rounded-lg border border-gray-200 p-5 space-y-3">
            <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wide">Stammdaten</h2>
            <dl className="space-y-2 text-sm">
              <div className="flex justify-between">
                <dt className="text-gray-500">Anrede</dt>
                <dd className="text-gray-800">{(person as unknown as Record<string, string>).anrede || '–'}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-gray-500">Typ</dt>
                <dd className="text-gray-800">{person.person_typ}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-gray-500">E-Mail</dt>
                <dd className="text-gray-800">{person.email || '–'}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-gray-500">Telefon</dt>
                <dd className="text-gray-800">{person.telefon || '–'}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-gray-500">Straße</dt>
                <dd className="text-gray-800 text-right">
                  {[
                    (person as unknown as Record<string, string>).strasse,
                    (person as unknown as Record<string, string>).hausnummer,
                  ].filter(Boolean).join(' ') || '–'}
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-gray-500">PLZ / Ort</dt>
                <dd className="text-gray-800 text-right">
                  {[
                    (person as unknown as Record<string, string>).plz,
                    (person as unknown as Record<string, string>).ort,
                  ].filter(Boolean).join(' ') || '–'}
                </dd>
              </div>
            </dl>
          </div>

          {/* IBANs */}
          <div className="rounded-lg border border-gray-200 p-5 space-y-3">
            <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wide">IBANs</h2>
            {person.ibans && person.ibans.length > 0 ? (
              <ul className="space-y-1.5">
                {person.ibans.map((iban, i) => (
                  <li key={i} className="font-mono text-sm text-gray-800 bg-gray-50 rounded px-3 py-1.5">
                    {iban}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm text-gray-400">Keine IBAN hinterlegt.</p>
            )}
          </div>

          {/* Portal-Zugang — nur für Eigentümer (100) und Zustellungsbevollmächtigte (500),
              siehe Spec 1a Kap. 3.1. Cast wie an den übrigen Stellen dieser
              Datei: der Typ `PersonTyp` in src/types nennt noch Klartext-
              Werte, das Backend liefert die Codes '100'…'400'. */}
          {['100', '500'].includes((person as unknown as Record<string, string>).person_typ)
            && id && (
            <PortalZugangKarte
              personId={id}
              personTyp={(person as unknown as Record<string, string>).person_typ}
              bevollmaechtigterName={person.zustellungsbevollmaechtigter
                ? person.zustellungsbevollmaechtigter_name || 'Bevollmächtigter'
                : null}
            />
          )}
          {['100', '500'].includes((person as unknown as Record<string, string>).person_typ)
            && id && <PortalPostfachKarte personId={id} />}

          {/* Zustellungsbevollmächtigter — nur für Eigentümer/Mieter (100/200).
              Eine Typ-500-Person selbst bekommt keinen eigenen Bevollmächtigten. */}
          {['100', '200'].includes((person as unknown as Record<string, string>).person_typ)
            && id && (
            <ZustellbevollmaechtigterKarte
              personId={id}
              aktuellId={person.zustellungsbevollmaechtigter}
              aktuellName={person.zustellungsbevollmaechtigter_name}
            />
          )}

          {/* Mietverträge (nur lesend; nur sichtbar, wenn die Person welche hat) */}
          {mietvertraege && mietvertraege.length > 0 && (
            <div className="md:col-span-2 rounded-lg border border-gray-200 p-5 space-y-3">
              <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wide">
                Mietverträge
              </h2>
              <table className="w-full text-sm">
                <thead className="border-b border-gray-100">
                  <tr>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Objekt / Einheit</th>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Vertragsnummer</th>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Beginn</th>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Ende</th>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Status</th>
                    <th className="text-right py-2 font-medium text-gray-600">Kaltmiete</th>
                  </tr>
                </thead>
                <tbody>
                  {mietvertraege.map(mv => (
                    <tr key={mv.id} className="border-b border-gray-50">
                      <td className="py-2 pr-4 text-gray-800">
                        {mv.objekt_bezeichnung}
                        {mv.objekt_nummer ? (
                          <span className="text-gray-400"> ({mv.objekt_nummer})</span>
                        ) : null}
                        <span className="text-gray-600"> · Einheit {mv.einheit_nr}</span>
                      </td>
                      <td className="py-2 pr-4 font-mono text-gray-700">{mv.vertragsnummer || '–'}</td>
                      <td className="py-2 pr-4 text-gray-600">{mv.beginn}</td>
                      <td className="py-2 pr-4 text-gray-600">{mv.ende || '–'}</td>
                      <td className="py-2 pr-4 text-gray-600">
                        {{ aktiv: 'aktiv', gekuendigt: 'gekündigt', beendet: 'beendet' }[mv.status]}
                      </td>
                      <td className="py-2 text-right text-gray-800">{formatEuro(mv.kaltmiete)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* Verknüpfte Objekte */}
          <div className="md:col-span-2 rounded-lg border border-gray-200 p-5 space-y-3">
            <h2 className="text-sm font-semibold text-gray-700 uppercase tracking-wide">
              Verknüpfte Einheiten
            </h2>
            {evs && evs.length > 0 ? (
              <table className="w-full text-sm">
                <thead className="border-b border-gray-100">
                  <tr>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Objekt</th>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Einheit</th>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Beginn</th>
                    <th className="text-left py-2 pr-4 font-medium text-gray-600">Ende</th>
                    <th className="text-left py-2 font-medium text-gray-600">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {evs.map(ev => (
                    <tr key={ev.id} className="border-b border-gray-50">
                      <td className="py-2 pr-4 text-gray-800">
                        {ev.objekt_bezeichnung}
                        {ev.objekt_nummer ? (
                          <span className="text-gray-400"> ({ev.objekt_nummer})</span>
                        ) : null}
                      </td>
                      <td className="py-2 pr-4 text-gray-800">{ev.einheit_nr}</td>
                      <td className="py-2 pr-4 text-gray-600">{ev.beginn}</td>
                      <td className="py-2 pr-4 text-gray-600">{ev.ende || '–'}</td>
                      <td className="py-2">
                        {ev.ist_aktiv ? (
                          <span className="inline-flex px-2 py-0.5 rounded-full text-xs font-medium bg-green-100 text-green-700">aktiv</span>
                        ) : (
                          <span className="inline-flex px-2 py-0.5 rounded-full text-xs font-medium bg-gray-100 text-gray-500">beendet</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="text-sm text-gray-400">Keine Eigentumsverknüpfungen vorhanden.</p>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
