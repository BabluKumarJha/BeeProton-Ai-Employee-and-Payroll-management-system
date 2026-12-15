"""
URL configuration - BeeProton PeopleDesk.

* The Django admin lives at ADMIN_URL from .env (default "admin/") -
  use a hard-to-guess path in production.
* Static files are served by WhiteNoise (see settings.MIDDLEWARE).
* Uploaded files (private_uploads/) are never served over HTTP.
"""
from django.conf import settings
from django.contrib import admin
from django.urls import include, path

from app import branding  # noqa: E402

admin.site.site_header = f"{branding.PRODUCT_NAME} admin console"
admin.site.site_title = f"{branding.PRODUCT_NAME} admin"
admin.site.index_title = branding.PRODUCT_FULL_NAME

urlpatterns = [
    path(settings.ADMIN_URL, admin.site.urls),
    path("", include("app.urls")),
]
