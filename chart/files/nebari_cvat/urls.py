# CVAT's URL conf (cvat.urls) unchanged, plus the API password page.
# Selected by ROOT_URLCONF in settings.py.
from cvat.urls import urlpatterns as _cvat_urlpatterns
from django.urls import path

from . import views

urlpatterns = [
    path("api/nebari/api-password", views.api_password, name="nebari-api-password"),
    *_cvat_urlpatterns,
]
