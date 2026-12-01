from exchange.models import CitizenProfile


def govbridge_context(request):
    """Expose the current CitizenProfile and quick-switch demo personas across templates."""
    current_profile = None
    if request.user.is_authenticated:
        current_profile = getattr(request.user, "citizen_profile", None)

    quick_personas = CitizenProfile.objects.select_related("user", "agency").all()[:5]
    return {
        "current_profile": current_profile,
        "quick_personas": quick_personas,
    }
