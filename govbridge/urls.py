from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("services.urls")),
    path("interoperability/", include("registry.urls")),
    path("exchange/", include("exchange.urls")),
    path("api/", include("api.urls")),
]
