"""
Opaque Media & Private Document Serving Views.

Enforces:
- Authentication (`401 Unauthorized` for unauthenticated requests to private resources).
- Role, ownership, hotel, booking, and department authorization (`403 Forbidden` for unauthorized requests).
- Path traversal protection strictly confined within MEDIA_ROOT.
- Public/private media separation: approved hotel/room photos remain accessible publicly without
  exposing internal storage directories, original private filenames, or internal hosts/ports.
- Zero open proxy capability (never resolves arbitrary paths, filenames, keys, or URLs from client input).
"""

import os
from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import redirect
from django.utils._os import safe_join
from django.views.static import serve as django_static_serve
from rest_framework import permissions, status
from rest_framework.exceptions import NotAuthenticated, PermissionDenied, NotFound
from rest_framework.views import APIView

from core.authentication import FlexibleJWTAuthentication
from core.url_helpers import (
    RESOURCE_BOOKING_INVOICE,
    RESOURCE_HOTEL_DOCUMENT,
    RESOURCE_HOTEL_IMAGE,
    RESOURCE_ROOM_IMAGE,
    RESOURCE_TICKET_ATTACHMENT,
    RESOURCE_TICKET_MESSAGE_ATTACHMENT,
    RESOURCE_USER_AVATAR,
    decode_opaque_resource_id,
    is_safe_public_url,
)
from staff.models import Department
from staff.permissions import check_staff_permission, is_platform_admin


SAFE_CONTENT_TYPES = {
    '.jpg': ('image/jpeg', 'inline'),
    '.jpeg': ('image/jpeg', 'inline'),
    '.png': ('image/png', 'inline'),
    '.webp': ('image/webp', 'inline'),
    '.gif': ('image/gif', 'inline'),
    '.pdf': ('application/pdf', 'inline'),
}

PRIVATE_MEDIA_PREFIXES = (
    'hotels/documents/',
    'users/avatars/',
    'support_tickets/',
)


def _is_verification_staff(user) -> bool:
    if not (user and user.is_authenticated):
        return False
    if str(getattr(user, 'role', '')).upper() != 'STAFF':
        return False
    profile = getattr(user, 'staff_profile', None)
    if not (profile and profile.is_active_account):
        return False
    dept_code = profile.department.code if profile.department else ''
    if Department.normalize_code(dept_code) == Department.CODE_HOTEL_VERIFICATION:
        return True
    return bool(
        check_staff_permission(user, 'VERIFY_HOTEL') or
        check_staff_permission(user, 'REVIEW_DOCUMENTS') or
        check_staff_permission(user, 'VIEW_HOTELS')
    )


def _is_support_staff(user) -> bool:
    if not (user and user.is_authenticated):
        return False
    if str(getattr(user, 'role', '')).upper() != 'STAFF':
        return False
    profile = getattr(user, 'staff_profile', None)
    if not (profile and profile.is_active_account):
        return False
    dept_code = profile.department.code if profile.department else ''
    if Department.normalize_code(dept_code) == Department.CODE_CUSTOMER_SUPPORT:
        return True
    return bool(
        check_staff_permission(user, 'VIEW_TICKETS') or
        check_staff_permission(user, 'MANAGE_SUPPORT') or
        check_staff_permission(user, 'RESPOND_TICKET')
    )


def _serve_field_file(field_file, fallback_basename: str, is_public: bool = False):
    if not field_file:
        raise NotFound("Requested media resource was not found.")

    raw_name = str(field_file).strip()
    if raw_name.lower().startswith(('http://', 'https://')):
        if is_safe_public_url(raw_name):
            return redirect(raw_name)
        raise NotFound("Requested media resource was not found.")

    # Resolve stored relative file name strictly inside MEDIA_ROOT
    rel_path = getattr(field_file, 'name', '') or raw_name
    rel_path = rel_path.lstrip('/')
    if rel_path.startswith('media/'):
        rel_path = rel_path[len('media/'):]

    media_root = os.path.realpath(settings.MEDIA_ROOT)
    try:
        abs_path = safe_join(media_root, rel_path)
    except Exception:
        raise NotFound("Requested media resource was not found.")

    abs_real = os.path.realpath(abs_path)
    if not (abs_real == media_root or abs_real.startswith(media_root + os.sep)):
        raise NotFound("Requested media resource was not found.")

    if not os.path.isfile(abs_real):
        raise NotFound("Media file is no longer available on storage.")

    ext = os.path.splitext(abs_real)[1].lower()
    content_type, disp_mode = SAFE_CONTENT_TYPES.get(ext, ('application/octet-stream', 'attachment'))
    safe_filename = f"{fallback_basename}{ext or '.bin'}"

    response = FileResponse(open(abs_real, 'rb'), content_type=content_type)
    response['Content-Disposition'] = f'{disp_mode}; filename="{safe_filename}"'
    response['X-Content-Type-Options'] = 'nosniff'
    if is_public:
        response['Cache-Control'] = 'public, max-age=604800'
    else:
        response['Cache-Control'] = 'private, no-store, max-age=0'
        response['Pragma'] = 'no-cache'
    return response


class OpaqueResourceDownloadView(APIView):
    """
    GET /api/resources/<resource_id>/
    Serves authorized private files and public hotel/room photos via opaque UUID identifiers.
    Never exposes raw storage paths, backend ports, or original private filenames.
    """
    authentication_classes = [FlexibleJWTAuthentication]
    permission_classes = [permissions.AllowAny]

    def get(self, request, resource_id):
        # Reject open-proxy parameters explicitly
        for forbidden_param in ('url', 'path', 'file', 'key', 'src', 'target'):
            if forbidden_param in request.query_params:
                return HttpResponse(
                    '{"error": "Arbitrary file path parameters are not permitted."}',
                    content_type='application/json',
                    status=status.HTTP_400_BAD_REQUEST,
                )

        decoded = decode_opaque_resource_id(resource_id)
        if not decoded:
            if not (request.user and request.user.is_authenticated):
                raise NotAuthenticated("Authentication credentials were not provided or resource is invalid.")
            raise NotFound("Requested resource was not found.")

        res_type, obj_id = decoded
        user = request.user

        # ------------------------------------------------------------------
        # PUBLIC / SEMI-PUBLIC HOTEL & ROOM IMAGES
        # ------------------------------------------------------------------
        if res_type == RESOURCE_HOTEL_IMAGE:
            from hotels.models import HotelImage
            img = HotelImage.objects.select_related('hotel', 'hotel__owner').filter(id=obj_id).first()
            if not img or img.hotel.is_deleted:
                raise NotFound("Hotel image not found.")
            is_public_hotel = (
                (img.hotel.is_approved or img.hotel.status == 'APPROVED')
                and img.hotel.owner
                and not img.hotel.owner.is_blocked
                and img.hotel.owner.is_active
            )
            if not is_public_hotel:
                if not (user and user.is_authenticated):
                    raise NotAuthenticated("Authentication required for non-public property image.")
                if not (is_platform_admin(user) or img.hotel.owner_id == user.id or _is_verification_staff(user)):
                    raise PermissionDenied("You do not have permission to view this property image.")
            return _serve_field_file(img.image, "hotel_photo", is_public=is_public_hotel)

        if res_type == RESOURCE_ROOM_IMAGE:
            from rooms.models import RoomImage
            img = RoomImage.objects.select_related('room__hotel', 'room__hotel__owner').filter(id=obj_id).first()
            if not img or img.room.hotel.is_deleted:
                raise NotFound("Room image not found.")
            hotel = img.room.hotel
            is_public_hotel = (
                (hotel.is_approved or hotel.status == 'APPROVED')
                and hotel.owner
                and not hotel.owner.is_blocked
                and hotel.owner.is_active
            )
            if not is_public_hotel:
                if not (user and user.is_authenticated):
                    raise NotAuthenticated("Authentication required for non-public room image.")
                if not (is_platform_admin(user) or hotel.owner_id == user.id or _is_verification_staff(user)):
                    raise PermissionDenied("You do not have permission to view this room image.")
            return _serve_field_file(img.image, "room_photo", is_public=is_public_hotel)

        # ------------------------------------------------------------------
        # PRIVATE MEDIA (STRICT 401 AUTHENTICATION + 403 AUTHORIZATION)
        # ------------------------------------------------------------------
        if not (user and user.is_authenticated):
            raise NotAuthenticated("Authentication credentials were not provided.")

        if res_type == RESOURCE_USER_AVATAR:
            from django.contrib.auth import get_user_model
            from hotels.models import HotelStaff
            User = get_user_model()
            target_user = User.objects.filter(id=obj_id).first()
            if not target_user or not target_user.avatar:
                raise NotFound("Avatar not found.")
            is_authorized = (
                target_user.id == user.id
                or is_platform_admin(user)
                or HotelStaff.objects.filter(user=target_user, hotel__owner=user).exists()
            )
            if not is_authorized:
                raise PermissionDenied("You do not have permission to access this user's avatar.")
            return _serve_field_file(target_user.avatar, "profile_avatar", is_public=False)

        if res_type == RESOURCE_HOTEL_DOCUMENT:
            from hotels.models import HotelVerificationDocument
            doc = HotelVerificationDocument.objects.select_related('hotel', 'hotel__owner').filter(id=obj_id).first()
            if not doc:
                raise NotFound("Verification document not found.")
            is_authorized = (
                is_platform_admin(user)
                or doc.hotel.owner_id == user.id
                or _is_verification_staff(user)
            )
            if not is_authorized:
                raise PermissionDenied("You do not have permission to access this hotel verification document.")
            if doc.document_file:
                return _serve_field_file(doc.document_file, "verification_document", is_public=False)
            if doc.document_url and is_safe_public_url(doc.document_url):
                return redirect(doc.document_url)
            raise NotFound("Document file not found.")

        if res_type == RESOURCE_TICKET_ATTACHMENT:
            from payments.models import SupportTicket
            ticket = SupportTicket.objects.select_related('user', 'hotel', 'assigned_agent').filter(id=obj_id).first()
            if not ticket:
                raise NotFound("Support ticket attachment not found.")
            is_authorized = (
                is_platform_admin(user)
                or ticket.user_id == user.id
                or ticket.assigned_agent_id == user.id
                or (ticket.hotel and ticket.hotel.owner_id == user.id)
                or _is_support_staff(user)
            )
            if not is_authorized:
                raise PermissionDenied("You do not have permission to access this support ticket attachment.")
            if ticket.attachment:
                return _serve_field_file(ticket.attachment, "support_attachment", is_public=False)
            if ticket.attachment_url and is_safe_public_url(ticket.attachment_url):
                return redirect(ticket.attachment_url)
            raise NotFound("Attachment file not found.")

        if res_type == RESOURCE_TICKET_MESSAGE_ATTACHMENT:
            from payments.models import TicketMessage
            msg = TicketMessage.objects.select_related(
                'ticket', 'ticket__user', 'ticket__hotel', 'ticket__assigned_agent', 'sender'
            ).filter(id=obj_id).first()
            if not msg:
                raise NotFound("Message attachment not found.")
            ticket = msg.ticket
            is_authorized = (
                is_platform_admin(user)
                or msg.sender_id == user.id
                or ticket.user_id == user.id
                or ticket.assigned_agent_id == user.id
                or (ticket.hotel and ticket.hotel.owner_id == user.id)
                or _is_support_staff(user)
            )
            if not is_authorized:
                raise PermissionDenied("You do not have permission to access this message attachment.")
            if msg.attachment:
                return _serve_field_file(msg.attachment, "ticket_message_attachment", is_public=False)
            if msg.attachment_url and is_safe_public_url(msg.attachment_url):
                return redirect(msg.attachment_url)
            raise NotFound("Attachment file not found.")

        if res_type == RESOURCE_BOOKING_INVOICE:
            from bookings.views import BookingInvoiceDownloadView
            return BookingInvoiceDownloadView().get(request, str(obj_id))

        raise NotFound("Requested resource was not found.")


def safe_dev_media_serve(request, path):
    """
    Development media handler that strictly blocks direct unauthenticated access to private
    subdirectories (documents, user avatars, support ticket attachments) even when DEBUG=True.
    Public hotel/room photos remain servable for local development compatibility.
    """
    norm_path = str(path or '').lstrip('/').replace('\\', '/')
    for private_prefix in PRIVATE_MEDIA_PREFIXES:
        if norm_path.startswith(private_prefix):
            return HttpResponseForbidden(
                '{"error": "Direct access to private media storage paths is forbidden. Use authorized resource URLs."}',
                content_type='application/json'
            )
    if not settings.DEBUG:
        from django.http import Http404
        raise Http404("Direct media serving is disabled when DEBUG is False.")
    resp = django_static_serve(request, path, document_root=settings.MEDIA_ROOT)
    resp['X-Content-Type-Options'] = 'nosniff'
    return resp
