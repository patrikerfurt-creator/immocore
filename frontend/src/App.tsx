import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { Layout } from './components/Layout'
import { ProtectedRoute } from './components/ProtectedRoute'
import { Login } from './pages/Login'
import { Dashboard } from './pages/Dashboard'
import { ObjekteListe } from './pages/objekte/ObjekteListe'
import { ObjektDetail } from './pages/objekte/ObjektDetail'
import { PersonenListe } from './pages/personen/PersonenListe'
import { PersonNeu } from './pages/personen/PersonNeu'
import { PersonDetail } from './pages/personen/PersonDetail'
import { PersonenImport } from './pages/personen/PersonenImport'
import { EinheitenPage } from './pages/einheiten/EinheitenPage'
import { VertragsmanagementPage } from './pages/vertragsmanagement/VertragsmanagementPage'
import { Buchungsjournal } from './pages/buchhaltung/Buchungsjournal'
import { BankImport } from './pages/buchhaltung/BankImport'
import { Sollstellungen } from './pages/buchhaltung/Sollstellungen'
import { Mietlauf } from './pages/buchhaltung/Mietlauf'
import { MieterOffenePosten } from './pages/buchhaltung/MieterOffenePosten'
import { MietMahnwesen } from './pages/buchhaltung/MietMahnwesen'
import { UStVoranmeldung } from './pages/buchhaltung/UStVoranmeldung'
import { MietKautionen } from './pages/buchhaltung/MietKautionen'
import { MietAutobuchung } from './pages/buchhaltung/MietAutobuchung'
import { VorsteuerAufteilung } from './pages/buchhaltung/VorsteuerAufteilung'
import { Basiszinssaetze } from './pages/buchhaltung/Basiszinssaetze'
import { AutoPipeline } from './pages/buchhaltung/AutoPipeline'
import { AutoPipelineProtokollDetail } from './pages/buchhaltung/AutoPipelineProtokollDetail'
import { EBanking } from './pages/buchhaltung/EBanking'
import { BankMatchRulesPage } from './pages/buchhaltung/BankMatchRulesPage'
import { Debitoren } from './pages/buchhaltung/Debitoren'
import { Kontoauszug } from './pages/buchhaltung/Kontoauszug'
import { Dialogbuchhaltung } from './pages/buchhaltung/Dialogbuchhaltung'
import { RechnungenListe } from './pages/rechnungen/RechnungenListe'
import { KreditorenListe } from './pages/rechnungen/KreditorenListe'
import PrueffallDetail from './pages/rechnungen/PrueffallDetail'
import MatchRegeln from './pages/rechnungen/MatchRegeln'
import FrontofficeInbox from './pages/rechnungen/FrontofficeInbox'
import BuchhaltungsInbox from './pages/rechnungen/BuchhaltungsInbox'
import RechnungErfassen from './pages/rechnungen/RechnungErfassen'
import RechnungsFreigabe from './pages/rechnungen/RechnungsFreigabe'
import KreditorDubletten from './pages/rechnungen/KreditorDubletten'
import { ProzessWizard } from './pages/prozesse/ProzessWizard'
import { DokumenteListe } from './pages/dokumente/DokumenteListe'
import { VorgaengeListe } from './pages/vorgaenge/VorgaengeListe'
import { VorgangDetail } from './pages/vorgaenge/VorgangDetail'
import { VorgangTypenAdmin } from './pages/vorgaenge/VorgangTypenAdmin'
import MailPosteingang from './pages/vorgaenge/MailPosteingang'
import { KorrVorlagenListe } from './pages/korrespondenz/KorrVorlagenListe'
import { KorrVorlageDetail } from './pages/korrespondenz/KorrVorlageDetail'
import { VorlagenEditorPage } from './pages/korrespondenz/VorlagenEditorPage'
import { BriefbogenVerwaltung } from './pages/korrespondenz/BriefbogenVerwaltung'
import { PostausgangPage } from './pages/korrespondenz/schreiben/PostausgangPage'
import { SchreibenPruefungPage } from './pages/korrespondenz/schreiben/SchreibenPruefungPage'
import { DruckstapelPage } from './pages/korrespondenz/schreiben/DruckstapelPage'
import { PostkopienEinzelschreibenPage } from './pages/korrespondenz/PostkopienEinzelschreibenPage'
import { WerbeEinwilligungenPage } from './pages/korrespondenz/WerbeEinwilligungenPage'
import { SerienbriefAssistentPage } from './pages/korrespondenz/serienbrief/SerienbriefAssistentPage'
import Hausakte from './pages/dokumente/Hausakte'
import Wohnungsakte from './pages/dokumente/Wohnungsakte'
import Eigentuemerakte from './pages/dokumente/Eigentuemerakte'
import Kreditorenakte from './pages/dokumente/Kreditorenakte'
import { AbrechnungsartenPage } from './pages/stammdaten/AbrechnungsartenPage'
import { VerteilerschluesselPage } from './pages/stammdaten/VerteilerschluesselPage'
import { KontenplanPage } from './pages/stammdaten/KontenplanPage'
import { VersammlungsortePage } from './pages/kataloge/VersammlungsortePage'
import { Einstellungen } from './pages/Einstellungen'
import { MassenimportWEG } from './pages/massenimport/MassenimportWEG'
import { Lastschrift } from './pages/zahlungsverkehr/Lastschrift'
import { MieterLastschrift } from './pages/zahlungsverkehr/MieterLastschrift'
import { Zahlungen } from './pages/zahlungsverkehr/Zahlungen'
import { MitarbeiterPage } from './pages/mitarbeiter/MitarbeiterPage'
import VorlagenListe from './pages/buchhaltung/wkz/VorlagenListe'
import VorlageDetail from './pages/buchhaltung/wkz/VorlageDetail'
import VorlageWizard from './pages/buchhaltung/wkz/VorlageWizard'
import OPDetail from './pages/buchhaltung/wkz/OPDetail'
import Forecast from './pages/buchhaltung/wkz/Forecast'
import { WirtschaftsplanListe } from './pages/abrechnung-wp/wirtschaftsplan/WirtschaftsplanListe'
import { WirtschaftsplanDetail } from './pages/abrechnung-wp/wirtschaftsplan/WirtschaftsplanDetail'
import { WirtschaftsplanWizard } from './pages/abrechnung-wp/wirtschaftsplan/WirtschaftsplanWizard'
import { SonderumlageListe } from './pages/abrechnung-wp/sonderumlage/SonderumlageListe'
import { SonderumlageWizard } from './pages/abrechnung-wp/sonderumlage/SonderumlageWizard'
import { SonderumlageDetail } from './pages/abrechnung-wp/sonderumlage/SonderumlageDetail'
import { BKMieterSeite } from './pages/abrechnung-wp/bk-mieter/BKMieterSeite'
import { BKAbrechnungDetail } from './pages/abrechnung-wp/bk-mieter/BKAbrechnungDetail'
import { JahresabrechnungListe } from './pages/abrechnung-wp/jahresabrechnung/JahresabrechnungListe'
import { JahresabrechnungWizard } from './pages/abrechnung-wp/jahresabrechnung/JahresabrechnungWizard'
import { HandwerkerauftraegeListe } from './pages/handwerker/HandwerkerauftraegeListe'
import { HandwerkerauftragDetail } from './pages/handwerker/HandwerkerauftragDetail'
import { GewerkeAdmin } from './pages/handwerker/GewerkeAdmin'
import { VersammlungenListe } from './pages/versammlungen/VersammlungenListe'
import { VersammlungDetail } from './pages/versammlungen/VersammlungDetail'
import { BeschlussSammlung } from './pages/versammlungen/BeschlussSammlung'
import { PortalLayout } from './pages/portal/PortalLayout'
import { PortalLogin } from './pages/portal/PortalLogin'
import { PortalAnmelden } from './pages/portal/PortalAnmelden'
import { PortalEmailBestaetigen } from './pages/portal/PortalEmailBestaetigen'
import { PortalSepaMandatBestaetigen } from './pages/portal/PortalSepaMandatBestaetigen'
import { PortalWillkommen } from './pages/portal/PortalWillkommen'
import { PortalDatenschutz } from './pages/portal/PortalDatenschutz'
import { MeineEinheiten } from './pages/portal/MeineEinheiten'
import { MeineDaten } from './pages/portal/MeineDaten'
import { PortalDokumenteSeite } from './pages/portal/DokumenteListe'
import { PortoStaffelPage } from './pages/stammdaten/PortoStaffelPage'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: 1,
      staleTime: 30_000,
    },
  },
})

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />

          {/* Eigentümer-Portal (Spec 1a) — eigener Zweig mit eigener
              Anmeldung. Steht VOR den internen Routen, damit der
              Catch-all der Layout-Route ihn nicht verschluckt. */}
          <Route path="/portal/login" element={<PortalLogin />} />
          <Route path="/portal/anmelden/:token" element={<PortalAnmelden />} />
          <Route path="/portal/email-bestaetigen/:token" element={<PortalEmailBestaetigen />} />
          <Route path="/portal/sepa-mandat/bestaetigen/:token" element={<PortalSepaMandatBestaetigen />} />
          <Route path="/portal/datenschutz" element={<PortalDatenschutz />} />
          <Route path="/portal/willkommen" element={<PortalWillkommen />} />
          <Route path="/portal" element={<PortalLayout />}>
            <Route index element={<Navigate to="/portal/einheiten" replace />} />
            <Route path="einheiten" element={<MeineEinheiten />} />
            <Route path="daten" element={<MeineDaten />} />
            <Route path="dokumente" element={<PortalDokumenteSeite />} />
          </Route>

          <Route
            element={
              <ProtectedRoute>
                <Layout />
              </ProtectedRoute>
            }
          >
            <Route index element={<Dashboard />} />
            <Route path="objekte" element={<ObjekteListe />} />
            <Route path="objekte/:id" element={<ObjektDetail />} />
            <Route path="personen" element={<PersonenListe />} />
            <Route path="personen/neu" element={<PersonNeu />} />
            <Route path="personen/import" element={<PersonenImport />} />
            <Route path="personen/:id" element={<PersonDetail />} />
            <Route path="einheiten" element={<EinheitenPage />} />
            <Route path="vertragsmanagement" element={<VertragsmanagementPage />} />
            <Route path="stammdaten/abrechnungsarten" element={<AbrechnungsartenPage />} />
            <Route path="stammdaten/verteilerschluessel" element={<VerteilerschluesselPage />} />
            <Route path="stammdaten/kontenplan" element={<KontenplanPage />} />
            <Route path="stammdaten/porto-staffel" element={<PortoStaffelPage />} />
            <Route path="kataloge/versammlungsorte" element={<VersammlungsortePage />} />
            <Route path="buchhaltung" element={<Buchungsjournal />} />
            <Route path="buchhaltung/bankimport" element={<BankImport />} />
            <Route path="buchhaltung/debitoren" element={<Debitoren />} />
            <Route path="buchhaltung/kontoauszug" element={<Kontoauszug />} />
            <Route path="buchhaltung/sollstellungen" element={<Sollstellungen />} />
            <Route path="buchhaltung/mietlauf" element={<Mietlauf />} />
            <Route path="buchhaltung/mieter-offene-posten" element={<MieterOffenePosten />} />
            <Route path="buchhaltung/mahnwesen-mieter" element={<MietMahnwesen />} />
            <Route path="buchhaltung/ust-voranmeldung" element={<UStVoranmeldung />} />
            <Route path="buchhaltung/mietkautionen" element={<MietKautionen />} />
            <Route path="buchhaltung/auto-buchung-mieter" element={<MietAutobuchung />} />
            <Route path="buchhaltung/vorsteuer-aufteilung" element={<VorsteuerAufteilung />} />
            <Route path="buchhaltung/basiszinssaetze" element={<Basiszinssaetze />} />
            <Route path="buchhaltung/auto-pipeline" element={<AutoPipeline />} />
            <Route path="buchhaltung/auto-pipeline/protokoll/:id" element={<AutoPipelineProtokollDetail />} />
            <Route path="buchhaltung/ebanking" element={<EBanking />} />
            <Route path="buchhaltung/ebanking/regeln" element={<BankMatchRulesPage />} />
            <Route path="buchhaltung/dialog" element={<Dialogbuchhaltung />} />
            <Route path="rechnungen" element={<RechnungenListe />} />
            <Route path="rechnungen/inbox" element={<BuchhaltungsInbox />} />
            <Route path="rechnungen/freigabe" element={<RechnungsFreigabe />} />
            <Route path="rechnungen/erfassen" element={<RechnungErfassen />} />
            <Route path="rechnungen/erfassen/:id" element={<RechnungErfassen />} />
            <Route path="rechnungen/:id/prueffall" element={<PrueffallDetail />} />
            <Route path="rechnungen/frontoffice" element={<FrontofficeInbox />} />
            <Route path="rechnungen/kreditor-pruefung" element={<KreditorDubletten />} />
            <Route path="kreditoren" element={<KreditorenListe />} />
            <Route path="admin/rechnungen/match-regeln" element={<MatchRegeln />} />
            <Route path="prozesse" element={<ProzessWizard />} />
            <Route path="dokumente" element={<DokumenteListe />} />
            <Route path="dokumente/hausakte" element={<Hausakte />} />
            <Route path="dokumente/wohnungsakte" element={<Wohnungsakte />} />
            <Route path="dokumente/eigentuemerakte" element={<Eigentuemerakte />} />
            <Route path="dokumente/kreditorenakte" element={<Kreditorenakte />} />
            <Route path="vorgaenge" element={<VorgaengeListe />} />
            <Route path="vorgaenge/posteingang" element={<MailPosteingang />} />
            <Route path="vorgaenge/:id" element={<VorgangDetail />} />
            <Route path="admin/vorgang-typen" element={<VorgangTypenAdmin />} />
            <Route path="korrespondenz/vorlagen" element={<KorrVorlagenListe />} />
            <Route path="korrespondenz/vorlagen/:id" element={<KorrVorlageDetail />} />
            <Route path="korrespondenz/vorlagen/:id/versionen/:versionId" element={<VorlagenEditorPage />} />
            <Route path="korrespondenz/briefboegen" element={<BriefbogenVerwaltung />} />
            <Route path="korrespondenz/postausgang" element={<PostausgangPage />} />
            <Route path="korrespondenz/postausgang/:id" element={<SchreibenPruefungPage />} />
            <Route path="korrespondenz/druckstapel" element={<DruckstapelPage />} />
            <Route path="korrespondenz/postkopien" element={<PostkopienEinzelschreibenPage />} />
            <Route path="korrespondenz/werbe-einwilligungen" element={<WerbeEinwilligungenPage />} />
            <Route path="korrespondenz/serienbrief" element={<SerienbriefAssistentPage />} />
            <Route path="handwerker/auftraege" element={<HandwerkerauftraegeListe />} />
            <Route path="handwerker/auftraege/:id" element={<HandwerkerauftragDetail />} />
            <Route path="versammlungen" element={<VersammlungenListe />} />
            <Route path="versammlungen/beschluesse" element={<BeschlussSammlung />} />
            <Route path="versammlungen/:id" element={<VersammlungDetail />} />
            <Route path="admin/gewerke" element={<GewerkeAdmin />} />
            <Route path="massenimport/weg" element={<MassenimportWEG />} />
            <Route path="zahlungsverkehr/lastschrift" element={<Lastschrift />} />
            <Route path="zahlungsverkehr/mieter-lastschrift" element={<MieterLastschrift />} />
            <Route path="zahlungsverkehr/zahlungen" element={<Zahlungen />} />
            <Route path="buchhaltung/wkz-vorlagen" element={<VorlagenListe />} />
            <Route path="buchhaltung/wkz-vorlagen/neu" element={<VorlageWizard />} />
            <Route path="buchhaltung/wkz-vorlagen/:id" element={<VorlageDetail />} />
            <Route path="buchhaltung/wkz-ops/:id" element={<OPDetail />} />
            <Route path="buchhaltung/wkz-forecast" element={<Forecast />} />
            <Route path="mitarbeiter" element={<MitarbeiterPage />} />
            <Route path="einstellungen" element={<Einstellungen />} />
            <Route path="abrechnung-wp/wirtschaftsplan" element={<WirtschaftsplanListe />} />
            <Route path="abrechnung-wp/wirtschaftsplan/wizard" element={<WirtschaftsplanWizard />} />
            <Route path="abrechnung-wp/wirtschaftsplan/:id" element={<WirtschaftsplanDetail />} />
            <Route path="abrechnung-wp/sonderumlage" element={<SonderumlageListe />} />
            <Route path="abrechnung-wp/sonderumlage/wizard" element={<SonderumlageWizard />} />
            <Route path="abrechnung-wp/sonderumlage/:id" element={<SonderumlageDetail />} />
            <Route path="abrechnung-wp/bk-mieter" element={<BKMieterSeite />} />
            <Route path="abrechnung-wp/bk-mieter/:id" element={<BKAbrechnungDetail />} />
            <Route path="abrechnung-wp/jahresabrechnung" element={<JahresabrechnungListe />} />
            <Route path="abrechnung-wp/jahresabrechnung/wizard" element={<JahresabrechnungWizard />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
