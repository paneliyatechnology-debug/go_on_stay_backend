from rest_framework import permissions


class IsHotelOwnerOnly(permissions.BasePermission):
    """
    Restricts access exclusively to authenticated Hotel Owners.
    Customers, platform staff, and hotel staff are strictly denied.
    """

    message = "Only authenticated Hotel Owners can access Task Management."

    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        if not (user and user.is_authenticated):
            return False
        role = str(getattr(user, 'role', '')).upper()
        return role in ('HOTEL_OWNER', 'HOST', 'OWNER')

    def has_object_permission(self, request, view, obj):
        if not self.has_permission(request, view):
            return False
        return getattr(obj, 'owner_id', None) == request.user.id
