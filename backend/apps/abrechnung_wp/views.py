import logging
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.objekte.models import Wirtschaftsjahr
from .models import Sonderumlage, Wirtschaftsplan, WirtschaftsplanPosition
from .serializers import (
    SonderumlageDetailSerializer,
    SonderumlageListSerializer,
    WirtschaftsplanDetailSerializer,
    WirtschaftsplanListSerializer,
    WirtschaftsplanPositionSerializer,
)
from .services.wirtschaftsplan_service import (
    berechne_verteilung,
    commite_beschluss,
    erstelle_wirtschaftsplan,
    freigabe_trotz_diff,
    korrekturbeschluss_anlegen,
    loesche_position,
    setze_position_betrag,
    vorschau_hausgeld,
    _aktiver_vs_code,
    _validiere_konto_whitelist,
)

from .services.sonderumlage_lastschrift_service import erzeuge_bankdatei, offene_faelligkeiten
from .services.sonderumlage_service import (
    binde_beschluss, erhebe, erstelle_entwurf, erzeuge_anschreiben, simuliere, storniere,
)

logger = logging.getLogger(__name__)


class WirtschaftsplanViewSet(viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated]
    queryset = Wirtschaftsplan.objects.all()

    def get_serializer_class(self):
        if self.action in ('retrieve', 'konten_konfigurieren'):
            return WirtschaftsplanDetailSerializer
        return WirtschaftsplanListSerializer

    def get_queryset(self):
        qs = Wirtschaftsplan.objects.select_related(
            'wirtschaftsjahr', 'wirtschaftsjahr__objekt', 'erstellt_von',
        )
        objekt_id = self.request.query_params.get('objekt')
        if objekt_id:
            qs = qs.filter(wirtschaftsjahr__objekt_id=objekt_id)
        jahr = self.request.query_params.get('jahr')
        if jahr:
            qs = qs.filter(wirtschaftsjahr__jahr=jahr)
        return qs.order_by('-wirtschaftsjahr__jahr', 'status')

    def create(self, request, *args, **kwargs):
        wj_id = request.data.get('wirtschaftsjahr_id')
        wirkung_ab = request.data.get('wirkung_ab')
        if not wj_id or not wirkung_ab:
            return Response(
                {'detail': 'wirtschaftsjahr_id und wirkung_ab sind Pflichtfelder.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            wj = Wirtschaftsjahr.objects.get(id=wj_id)
        except Wirtschaftsjahr.DoesNotExist:
            return Response({'detail': 'Wirtschaftsjahr nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)

        try:
            from datetime import date
            wirkung_ab_date = date.fromisoformat(wirkung_ab)
            wp = erstelle_wirtschaftsplan(wj, wirkung_ab_date, request.user)
        except (ValidationError, ValueError) as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(WirtschaftsplanDetailSerializer(wp).data, status=status.HTTP_201_CREATED)

    def retrieve(self, request, *args, **kwargs):
        wp = self.get_object()
        return Response(
            WirtschaftsplanDetailSerializer(
                wp,
                context={'request': request},
            ).data
        )

    @action(detail=True, methods=['get'], url_path='konten')
    def konten(self, request, pk=None):
        """Gibt alle WP-fähigen Konten für den WP zurück (Whitelist Kap. 4.1)."""
        wp = self.get_object()
        wj = wp.wirtschaftsjahr

        from apps.konten.models import Konto, KontoVerteilerSchluessel

        # Vorjahres-WP für VS 140–145 Defaultwerte
        VERBRAUCH_VS = {'140', '141', '142', '143', '144', '145'}
        vorjahr_wp = (
            Wirtschaftsplan.objects
            .filter(wirtschaftsjahr__objekt=wj.objekt, wirtschaftsjahr__jahr=wj.jahr - 1)
            .exclude(status='aufgehoben')
            .order_by('-erstellt_am')
            .prefetch_related('positionen__konto')
            .first()
        )
        vorjahr_betraege: dict = {}
        if vorjahr_wp:
            for pos in vorjahr_wp.positionen.all():
                vorjahr_betraege[pos.konto.kontonummer] = str(pos.betrag)

        konten_qs = Konto.objects.filter(
            wirtschaftsjahr=wj,
            kontoart__in=['standard', 'summierung'],
            aktiv=True,
        ).order_by('kontonummer')

        result = []
        for k in konten_qs:
            try:
                nr = int(k.kontonummer)
            except ValueError:
                continue
            if not ((50000 <= nr <= 55999) or (57000 <= nr <= 57999)):
                continue

            vs_code = _aktiver_vs_code(k)
            hat_vs = vs_code is not None

            # Bereits vorhandene Position für dieses Konto?
            position = wp.positionen.filter(konto=k).first()

            vorjahr_betrag = None
            if vs_code in VERBRAUCH_VS and k.kontonummer in vorjahr_betraege:
                vorjahr_betrag = vorjahr_betraege[k.kontonummer]

            result.append({
                'id': str(k.id),
                'kontonummer': k.kontonummer,
                'kontoname': k.kontoname,
                'kontoart': k.kontoart,
                'abrechnungsart': k.abrechnungsart,
                'vs_code': vs_code,
                'hat_vs': hat_vs,
                'position_id': str(position.id) if position else None,
                'betrag': str(position.betrag) if position else '0.00',
                'verteilung_validiert': position.verteilung_validiert if position else False,
                'verteilung_freigegeben_trotz_diff': position.verteilung_freigegeben_trotz_diff if position else False,
                'vorjahr_betrag': vorjahr_betrag,
            })

        return Response(result)

    @action(detail=True, methods=['post'], url_path='positionen')
    def positionen_upsert(self, request, pk=None):
        """Upsert einer Position (betrag) + Neuberechnung der Verteilung."""
        wp = self.get_object()
        konto_id = request.data.get('konto_id')
        betrag_raw = request.data.get('betrag')
        if not konto_id or betrag_raw is None:
            return Response({'detail': 'konto_id und betrag erforderlich.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            from apps.konten.models import Konto
            konto = Konto.objects.get(id=konto_id)
            betrag = Decimal(str(betrag_raw))
            position = setze_position_betrag(wp, konto, betrag, request.user)
        except Konto.DoesNotExist:
            return Response({'detail': 'Konto nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        except (ValidationError, ValueError) as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(WirtschaftsplanPositionSerializer(position).data)

    @action(detail=True, methods=['delete'], url_path='positionen/(?P<konto_id>[^/.]+)')
    def positionen_loeschen(self, request, pk=None, konto_id=None):
        """Löscht eine Position."""
        wp = self.get_object()
        try:
            position = WirtschaftsplanPosition.objects.get(wirtschaftsplan=wp, konto_id=konto_id)
            loesche_position(wp, position)
        except WirtschaftsplanPosition.DoesNotExist:
            return Response({'detail': 'Position nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        except ValidationError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=['post'], url_path='freigabe-trotz-diff')
    def freigabe_trotz_diff(self, request, pk=None):
        """Markiert eine Position trotz Rundungsdifferenz als freigegeben."""
        wp = self.get_object()
        konto_id = request.data.get('konto_id')
        if not konto_id:
            return Response({'detail': 'konto_id erforderlich.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            position = WirtschaftsplanPosition.objects.get(wirtschaftsplan=wp, konto_id=konto_id)
            freigabe_trotz_diff(position)
        except WirtschaftsplanPosition.DoesNotExist:
            return Response({'detail': 'Position nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        return Response({'ok': True})

    @action(detail=True, methods=['get'], url_path='vorschau-hausgeld')
    def vorschau_hausgeld(self, request, pk=None):
        """Schritt 4: Vorschau der Hausgeld-Sollanteile je EV."""
        wp = self.get_object()
        try:
            result = vorschau_hausgeld(wp)
        except Exception as e:
            logger.exception('Fehler bei vorschau_hausgeld: %s', e)
            return Response({'detail': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        return Response({'vorschau': result})

    @action(detail=True, methods=['post'], url_path='beschluss')
    def beschluss(self, request, pk=None):
        """Schritt 5: Beschluss durchführen (atomar)."""
        wp = self.get_object()
        beschluss_datum = request.data.get('beschluss_datum')
        top = request.data.get('top', '')
        bemerkung = request.data.get('bemerkung', '')

        if not beschluss_datum:
            return Response({'detail': 'beschluss_datum ist Pflicht.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            from datetime import date
            bd = date.fromisoformat(beschluss_datum)
            stats = commite_beschluss(wp, bd, top, bemerkung, request.user)
            wp.refresh_from_db()
        except ValidationError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception('Fehler bei commite_beschluss: %s', e)
            return Response({'detail': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response({
            'wp': WirtschaftsplanDetailSerializer(wp).data,
            'stats': stats,
        })

    @action(detail=True, methods=['post'], url_path='korrekturbeschluss')
    def korrekturbeschluss(self, request, pk=None):
        """Legt einen neuen WP-Entwurf als Korrekturbeschluss an."""
        wp = self.get_object()
        try:
            neu = korrekturbeschluss_anlegen(wp, request.user)
        except ValidationError as e:
            return Response({'detail': str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(WirtschaftsplanDetailSerializer(neu).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='pdf/gesamt')
    def pdf_gesamt(self, request, pk=None):
        """Gesamtwirtschaftsplan als PDF."""
        wp = self.get_object()
        try:
            from .services.wp_pdf_service import render_gesamt_pdf
            pdf_bytes = render_gesamt_pdf(wp)
        except Exception as e:
            logger.exception('Fehler bei render_gesamt_pdf: %s', e)
            return Response({'detail': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        fname = f"WP_{wp.wirtschaftsjahr.objekt.objektnummer}_{wp.wirtschaftsjahr.jahr}.pdf"
        response = HttpResponse(pdf_bytes, content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="{fname}"'
        return response

    @action(detail=True, methods=['get'], url_path='pdf/einzeln')
    def pdf_einzeln(self, request, pk=None):
        """Einzelwirtschaftsplan als PDF (einheit_id=...) oder ZIP (bulk=1)."""
        wp = self.get_object()
        einheit_id = request.query_params.get('einheit_id')
        bulk = request.query_params.get('bulk', '0') == '1'
        try:
            from .services.wp_pdf_service import render_einzel_pdf, render_einzel_bulk_zip
            from apps.objekte.models import Einheit
            if bulk:
                data = render_einzel_bulk_zip(wp)
                fname = (
                    f"Einzelwirtschaftsplaene_"
                    f"{wp.wirtschaftsjahr.objekt.objektnummer}_"
                    f"{wp.wirtschaftsjahr.jahr}.zip"
                )
                response = HttpResponse(data, content_type='application/zip')
                response['Content-Disposition'] = f'attachment; filename="{fname}"'
                return response
            if not einheit_id:
                return Response(
                    {'detail': 'einheit_id oder bulk=1 erforderlich.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            einheit = Einheit.objects.get(id=einheit_id)
            data = render_einzel_pdf(wp, einheit)
            fname = (
                f"EWP_{wp.wirtschaftsjahr.objekt.objektnummer}_"
                f"{einheit.einheit_nr}_{wp.wirtschaftsjahr.jahr}.pdf"
            )
            response = HttpResponse(data, content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="{fname}"'
            return response
        except Einheit.DoesNotExist:
            return Response({'detail': 'Einheit nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.exception('Fehler bei render_einzel_pdf: %s', e)
            return Response({'detail': str(e)}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)


class SonderumlageViewSet(viewsets.ModelViewSet):
    """Sonderumlage erheben — dünne API-Schicht, Logik in den Sonderumlage-Services."""
    permission_classes = [IsAuthenticated]
    queryset = Sonderumlage.objects.all()

    def get_serializer_class(self):
        if self.action == 'retrieve':
            return SonderumlageDetailSerializer
        return SonderumlageListSerializer

    def get_queryset(self):
        qs = Sonderumlage.objects.select_related(
            'objekt', 'wirtschaftsjahr', 'verteilerschluessel', 'beschluss',
        ).prefetch_related('raten', 'anteile__eigentumsverhaeltnis__person', 'serienlaeufe')
        objekt_id = self.request.query_params.get('objekt')
        if objekt_id:
            qs = qs.filter(objekt_id=objekt_id)
        return qs.order_by('-erstellt_am')

    # --- Helfer (reine Request-Aufbereitung, keine Geschäftslogik) ----------
    @staticmethod
    def _bad(e):
        msg = '; '.join(e.messages) if hasattr(e, 'messages') else str(e)
        return Response({'detail': msg}, status=status.HTTP_400_BAD_REQUEST)

    @staticmethod
    def _parse_raten(raw):
        from datetime import date
        if not isinstance(raw, list):
            raise ValueError('raten muss eine Liste sein.')
        try:
            return [
                {
                    'nr': int(r['nr']),
                    'faellig_am': date.fromisoformat(str(r['faellig_am'])),
                    'anteil_prozent': Decimal(str(r['anteil_prozent'])),
                }
                for r in raw
            ]
        except (KeyError, TypeError, ArithmeticError, ValueError):
            raise ValueError('Ungültige Raten (nr, faellig_am, anteil_prozent erforderlich).')

    def _eingaben(self, data):
        """Löst Objekt/VS/WJ auf und parst Betrag + Raten. Wirft ValueError/DoesNotExist."""
        from apps.objekte.models import Objekt, Verteilerschluessel
        try:
            betrag = Decimal(str(data.get('betrag_gesamt')))
        except ArithmeticError:
            raise ValueError('betrag_gesamt ist ungültig.')
        if not data.get('betrag_gesamt'):
            raise ValueError('betrag_gesamt ist Pflicht.')
        objekt = Objekt.objects.get(id=data.get('objekt_id'))
        vs = Verteilerschluessel.objects.get(id=data.get('verteilerschluessel_id'))
        wj = Wirtschaftsjahr.objects.get(id=data.get('wirtschaftsjahr_id'))
        return objekt, betrag, vs, wj, self._parse_raten(data.get('raten'))

    def _detail(self, su, http_status=status.HTTP_200_OK):
        su = self.get_queryset().get(pk=su.pk)
        return Response(SonderumlageDetailSerializer(su, context={'request': self.request}).data,
                        status=http_status)

    # --- CRUD ---------------------------------------------------------------
    def create(self, request, *args, **kwargs):
        from django.core.exceptions import ObjectDoesNotExist
        data = request.data
        if not all(data.get(k) for k in ('objekt_id', 'verteilerschluessel_id', 'wirtschaftsjahr_id')):
            return Response(
                {'detail': 'objekt_id, verteilerschluessel_id und wirtschaftsjahr_id sind Pflichtfelder.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            objekt, betrag, vs, wj, raten = self._eingaben(data)
            su = erstelle_entwurf(objekt, data.get('bezeichnung'), betrag, vs, wj, raten, request.user)
        except ObjectDoesNotExist:
            return Response({'detail': 'Objekt, Verteilerschlüssel oder Wirtschaftsjahr nicht gefunden.'},
                            status=status.HTTP_404_NOT_FOUND)
        except (ValidationError, ValueError) as e:
            return self._bad(e)
        return self._detail(su, status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        return Response({'detail': 'Sonderumlagen sind nicht änderbar; bitte stornieren und neu anlegen.'},
                        status=status.HTTP_405_METHOD_NOT_ALLOWED)

    def destroy(self, request, *args, **kwargs):
        return Response({'detail': 'Sonderumlagen werden nicht gelöscht; bitte stornieren.'},
                        status=status.HTTP_405_METHOD_NOT_ALLOWED)

    # --- Actions --------------------------------------------------------------
    @action(detail=False, methods=['post'], url_path='simulieren')
    def simulieren(self, request):
        from django.core.exceptions import ObjectDoesNotExist
        try:
            objekt, betrag, vs, wj, raten = self._eingaben(request.data)
            sim = simuliere(objekt, betrag, vs, wj, raten)
        except ObjectDoesNotExist:
            return Response({'detail': 'Objekt, Verteilerschlüssel oder Wirtschaftsjahr nicht gefunden.'},
                            status=status.HTTP_404_NOT_FOUND)
        except (ValidationError, ValueError) as e:
            return self._bad(e)
        return Response({
            'anteile': [
                {
                    'ev_id': str(a['ev_id']), 'einheit_nr': a['einheit_nr'],
                    'vs_wert': str(a['vs_wert']), 'betrag_anteil': str(a['betrag_anteil']),
                }
                for a in sim['anteile']
            ],
            'summe': str(sim['summe']),
            'summe_gesamt': str(sim['summe_gesamt']),
            'ohne_ev': [
                {
                    'einheit_id': str(o['einheit_id']), 'einheit_nr': o['einheit_nr'],
                    'betrag_anteil': str(o['betrag_anteil']),
                }
                for o in sim['ohne_ev']
            ],
            'raten': [
                {'nr': r['nr'], 'faellig_am': r['faellig_am'].isoformat(),
                 'anteil_prozent': str(r['anteil_prozent'])}
                for r in sim['raten']
            ],
        })

    @action(detail=True, methods=['post'], url_path='anschreiben')
    def anschreiben(self, request, pk=None):
        from apps.korrespondenz.models import VorlagenVersion
        su = self.get_object()
        version_id = request.data.get('version_id')
        if not version_id:
            return Response({'detail': 'version_id ist Pflicht.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            version = VorlagenVersion.objects.get(id=version_id)
        except (VorlagenVersion.DoesNotExist, ValueError, ValidationError):
            return Response({'detail': 'Vorlagenversion nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        try:
            lauf = erzeuge_anschreiben(su, version, request.user, request.data.get('empfaenger_filter'))
        except ValidationError as e:
            return self._bad(e)
        return Response({'serienlauf_id': str(lauf.id), 'status': lauf.status},
                        status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='beschluss')
    def beschluss(self, request, pk=None):
        from datetime import date
        from apps.versammlung.models import Beschluss
        su = self.get_object()
        beschluss_id = request.data.get('beschluss_id')
        datum_raw = request.data.get('beschluss_datum')
        top = request.data.get('beschluss_top') or None
        try:
            beschluss_obj = Beschluss.objects.get(id=beschluss_id) if beschluss_id else None
            datum = date.fromisoformat(str(datum_raw)) if datum_raw else None
            su = binde_beschluss(su, beschluss=beschluss_obj, beschluss_datum=datum, beschluss_top=top)
        except Beschluss.DoesNotExist:
            return Response({'detail': 'Beschluss nicht gefunden.'}, status=status.HTTP_404_NOT_FOUND)
        except (ValidationError, ValueError) as e:
            return self._bad(e)
        return self._detail(su)

    @action(detail=True, methods=['post'], url_path='erheben')
    def erheben(self, request, pk=None):
        su = self.get_object()
        try:
            su = erhebe(su, request.user)
        except ValidationError as e:
            return self._bad(e)
        return self._detail(su)

    @action(detail=True, methods=['get'], url_path='faelligkeiten')
    def faelligkeiten(self, request, pk=None):
        su = self.get_object()
        return Response([
            {'faellig_am': f['faellig_am'].isoformat(), 'bankdatei_erzeugt': f['bankdatei_erzeugt']}
            for f in offene_faelligkeiten(su)
        ])

    @action(detail=True, methods=['post'], url_path='bankdatei')
    def bankdatei(self, request, pk=None):
        from datetime import date
        su = self.get_object()
        try:
            faellig_am = date.fromisoformat(str(request.data.get('faellig_am')))
            res = erzeuge_bankdatei(su, faellig_am, request.user)
        except (ValidationError, ValueError) as e:
            return self._bad(e)
        xml = res['xml']
        if isinstance(xml, bytes):
            xml = xml.decode('utf-8')
        nr = su.objekt.objektnummer or su.objekt.kurzbezeichnung or str(su.objekt_id)
        return Response({
            'lauf_id': str(res['lauf'].id),
            'dateiname': f'SEPA_Sonderumlage_{nr}_{faellig_am.isoformat()}.xml',
            'xml': xml,
            'ohne_mandat': res['ohne_mandat'],
            'anzahl_positionen': res['anzahl_positionen'],
        })

    @action(detail=True, methods=['post'], url_path='stornieren')
    def stornieren(self, request, pk=None):
        su = self.get_object()
        try:
            su = storniere(su, request.data.get('grund'), request.user)
        except ValidationError as e:
            return self._bad(e)
        return self._detail(su)
