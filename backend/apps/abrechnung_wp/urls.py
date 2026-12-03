from django.urls import path
from rest_framework.routers import DefaultRouter
from .views import SonderumlageViewSet, WirtschaftsplanViewSet

router = DefaultRouter()
router.register(r'wirtschaftsplaene', WirtschaftsplanViewSet, basename='wirtschaftsplaene')
router.register(r'sonderumlagen', SonderumlageViewSet, basename='sonderumlagen')

urlpatterns = router.urls
