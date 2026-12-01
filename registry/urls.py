from django.urls import path

from . import views

urlpatterns = [
    path("", views.interop_console, name="interop_console"),
    path("agencies/<slug:code>/health/", views.toggle_agency_health, name="toggle_agency_health"),
]
