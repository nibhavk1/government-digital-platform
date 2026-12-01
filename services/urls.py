from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="home"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("demo-switch/<str:username>/", views.demo_switch_user, name="demo_switch_user"),
    path("services/", views.citizen_portal, name="citizen_portal"),
    path("services/<slug:code>/apply/", views.apply_for_service, name="apply_for_service"),
    path("applications/<uuid:app_id>/", views.application_detail, name="application_detail"),
    path(
        "applications/<uuid:app_id>/orchestrate/",
        views.orchestrate_application_view,
        name="orchestrate_application",
    ),
    path(
        "applications/<uuid:app_id>/review/",
        views.officer_review_application,
        name="officer_review_application",
    ),
]
