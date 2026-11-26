def role(request):
    """Makes `role` available in every template (used to build the menu)."""
    if request.user.is_authenticated:
        g = request.user.groups.first()
        return {"role": g.name if g else ""}
    return {"role": ""}
