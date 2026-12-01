import re
from datetime import datetime, time
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied

from hotels.models import Hotel
from .models import Task

_SCRIPT_STYLE_RE = re.compile(r'<(script|style)\b[^>]*>.*?</\1>', re.IGNORECASE | re.DOTALL)


def _strip_dangerous_tags(value):
    if value is None:
        return ''
    return _SCRIPT_STYLE_RE.sub('', str(value)).strip()


class FlexibleDueDateField(serializers.DateTimeField):
    """Accepts null, YYYY-MM-DD dates (normalized to 23:59:59), or ISO-8601 datetimes."""

    def to_internal_value(self, value):
        if value in (None, ''):
            return None
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return None
            # Date-only string (e.g. '2026-12-05') -> end of that day in active TZ
            if len(stripped) == 10 and 'T' not in stripped and ' ' not in stripped:
                parsed_d = parse_date(stripped)
                if parsed_d is not None:
                    naive_dt = datetime.combine(parsed_d, time(23, 59, 59))
                    return timezone.make_aware(naive_dt, timezone.get_current_timezone())
            parsed_dt = parse_datetime(stripped)
            if parsed_dt is not None:
                if timezone.is_naive(parsed_dt):
                    return timezone.make_aware(parsed_dt, timezone.get_current_timezone())
                return parsed_dt
        return super().to_internal_value(value)


class TaskSerializer(serializers.ModelSerializer):
    hotel = serializers.PrimaryKeyRelatedField(
        queryset=Hotel.objects.filter(is_deleted=False),
        required=False,
        allow_null=True,
    )
    hotel_name = serializers.CharField(source='hotel.name', read_only=True, default=None)
    owner_name = serializers.SerializerMethodField()
    due_date = FlexibleDueDateField(required=False, allow_null=True)
    is_overdue = serializers.BooleanField(read_only=True)

    class Meta:
        model = Task
        fields = [
            'id',
            'owner',
            'owner_name',
            'hotel',
            'hotel_name',
            'title',
            'description',
            'category',
            'priority',
            'status',
            'is_overdue',
            'rejection_reason',
            'due_date',
            'start_date',
            'completed_at',
            'verified_at',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'owner',
            'owner_name',
            'hotel_name',
            'is_overdue',
            'rejection_reason',
            'start_date',
            'completed_at',
            'verified_at',
            'created_at',
            'updated_at',
        ]

    def get_owner_name(self, obj):
        owner = getattr(obj, 'owner', None)
        if not owner:
            return ''
        full_name = f"{getattr(owner, 'first_name', '')} {getattr(owner, 'last_name', '')}".strip()
        return full_name or getattr(owner, 'username', '')

    def to_internal_value(self, data):
        mutable = data.copy() if hasattr(data, 'copy') else dict(data)
        if 'hotel' not in mutable and 'hotel_id' in mutable:
            mutable['hotel'] = mutable.get('hotel_id')
        if mutable.get('hotel') == '':
            mutable['hotel'] = None
        if 'priority' in mutable and isinstance(mutable['priority'], str):
            mutable['priority'] = mutable['priority'].strip().upper()
        if 'status' in mutable and isinstance(mutable['status'], str):
            mutable['status'] = mutable['status'].strip().upper()

        # Validate hotel ownership explicitly before PK field resolves 400 vs 403
        raw_hotel = mutable.get('hotel')
        request = self.context.get('request')
        if raw_hotel is not None and request and request.user and request.user.is_authenticated:
            hotel_obj = Hotel.objects.filter(pk=raw_hotel, is_deleted=False).first() if str(raw_hotel).isdigit() else None
            if hotel_obj and hotel_obj.owner_id != request.user.id:
                raise PermissionDenied("You do not have permission to assign tasks to another owner's hotel.")

        return super().to_internal_value(mutable)

    def validate_title(self, value):
        cleaned = _strip_dangerous_tags(value)
        if not cleaned:
            raise serializers.ValidationError("Task title cannot be empty.")
        return cleaned

    def validate_description(self, value):
        return _strip_dangerous_tags(value)

    def validate_category(self, value):
        cleaned = _strip_dangerous_tags(value)
        if not cleaned:
            return Task.CATEGORY_GENERAL
        upper = cleaned.upper().replace(' ', '_')
        valid_codes = {choice[0] for choice in Task.CATEGORY_CHOICES}
        return upper if upper in valid_codes else cleaned[:60]

    def validate_hotel(self, hotel):
        if hotel is None:
            return None
        request = self.context.get('request')
        if request and request.user and hotel.owner_id != request.user.id:
            raise PermissionDenied("You do not own the selected hotel.")
        return hotel

    def create(self, validated_data):
        request = self.context.get('request')
        # Never trust status or owner from client on creation
        validated_data['status'] = Task.STATUS_PENDING
        validated_data['owner'] = request.user
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if instance.status == Task.STATUS_VERIFIED:
            raise serializers.ValidationError(
                {"status": "Verified tasks are finalized and cannot be modified."}
            )

        requested_status = validated_data.pop('status', None)
        rejection_reason = ''
        if self.initial_data and isinstance(self.initial_data, dict):
            rejection_reason = self.initial_data.get('rejection_reason') or self.initial_data.get('reason') or ''

        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()

        if requested_status and requested_status != instance.status:
            try:
                if requested_status == Task.STATUS_IN_PROGRESS and instance.status == Task.STATUS_PENDING:
                    instance.start()
                elif requested_status == Task.STATUS_COMPLETED and instance.status == Task.STATUS_IN_PROGRESS:
                    instance.complete()
                elif requested_status == Task.STATUS_VERIFIED and instance.status == Task.STATUS_COMPLETED:
                    instance.verify()
                elif requested_status == Task.STATUS_IN_PROGRESS and instance.status == Task.STATUS_COMPLETED:
                    instance.reject(reason=rejection_reason)
                else:
                    raise serializers.ValidationError({
                        "status": f"Invalid status transition from '{instance.status}' to '{requested_status}'."
                    })
            except DjangoValidationError as exc:
                raise serializers.ValidationError({"status": str(exc.message if hasattr(exc, 'message') else exc)})

        return instance
