from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone


class Task(models.Model):
    """
    Database-backed 3-stage operational task exclusively owned and managed by a Hotel Owner.
    Workflow: PENDING -> IN_PROGRESS -> COMPLETED -> VERIFIED (or REJECTED back to IN_PROGRESS).
    """

    PRIORITY_LOW = 'LOW'
    PRIORITY_MEDIUM = 'MEDIUM'
    PRIORITY_HIGH = 'HIGH'
    PRIORITY_URGENT = 'URGENT'

    PRIORITY_CHOICES = (
        (PRIORITY_LOW, 'Low'),
        (PRIORITY_MEDIUM, 'Medium'),
        (PRIORITY_HIGH, 'High'),
        (PRIORITY_URGENT, 'Urgent'),
    )

    STATUS_PENDING = 'PENDING'
    STATUS_IN_PROGRESS = 'IN_PROGRESS'
    STATUS_COMPLETED = 'COMPLETED'
    STATUS_VERIFIED = 'VERIFIED'

    STATUS_CHOICES = (
        (STATUS_PENDING, 'Pending'),
        (STATUS_IN_PROGRESS, 'In Progress'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_VERIFIED, 'Verified'),
    )

    CATEGORY_HOUSEKEEPING = 'HOUSEKEEPING'
    CATEGORY_MAINTENANCE = 'MAINTENANCE'
    CATEGORY_INSPECTION = 'INSPECTION'
    CATEGORY_FRONT_DESK = 'FRONT_DESK'
    CATEGORY_INVENTORY = 'INVENTORY'
    CATEGORY_SAFETY = 'SAFETY'
    CATEGORY_GUEST_REQUEST = 'GUEST_REQUEST'
    CATEGORY_GENERAL = 'GENERAL'
    CATEGORY_OTHER = 'OTHER'

    CATEGORY_CHOICES = (
        (CATEGORY_HOUSEKEEPING, 'Housekeeping'),
        (CATEGORY_MAINTENANCE, 'Maintenance'),
        (CATEGORY_INSPECTION, 'Inspection'),
        (CATEGORY_FRONT_DESK, 'Front Desk'),
        (CATEGORY_INVENTORY, 'Inventory'),
        (CATEGORY_SAFETY, 'Safety & Compliance'),
        (CATEGORY_GUEST_REQUEST, 'Guest Request'),
        (CATEGORY_GENERAL, 'General'),
        (CATEGORY_OTHER, 'Other'),
    )

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='owner_tasks',
        db_index=True,
    )
    hotel = models.ForeignKey(
        'hotels.Hotel',
        on_delete=models.CASCADE,
        related_name='tasks',
        null=True,
        blank=True,
        db_index=True,
    )
    title = models.CharField(max_length=255, db_index=True)
    description = models.TextField(blank=True, default='')
    category = models.CharField(max_length=60, default=CATEGORY_GENERAL, db_index=True)
    priority = models.CharField(
        max_length=20,
        choices=PRIORITY_CHOICES,
        default=PRIORITY_MEDIUM,
        db_index=True,
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    due_date = models.DateTimeField(null=True, blank=True, db_index=True)
    start_date = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(fields=['owner', 'status'], name='idx_task_owner_status'),
            models.Index(fields=['owner', 'hotel'], name='idx_task_owner_hotel'),
            models.Index(fields=['owner', 'due_date'], name='idx_task_owner_due'),
            models.Index(fields=['owner', 'priority'], name='idx_task_owner_priority'),
        ]

    def __str__(self):
        return f"Task #{self.id}: {self.title} ({self.status})"

    @property
    def is_overdue(self):
        """Returns True when an unfinished task has passed its due date."""
        if not self.due_date:
            return False
        if self.status in (self.STATUS_COMPLETED, self.STATUS_VERIFIED):
            return False
        return self.due_date < timezone.now()

    def clean(self):
        if self.hotel and self.owner_id and self.hotel.owner_id != self.owner_id:
            raise ValidationError("Selected hotel does not belong to the task owner.")
        if self.hotel and getattr(self.hotel, 'is_deleted', False):
            raise ValidationError("Cannot link task to a deleted hotel.")

    def start(self):
        """Stage 2A: Start a PENDING task -> IN_PROGRESS."""
        if self.status != self.STATUS_PENDING:
            raise ValidationError(
                f"Cannot start task from '{self.status}' state. Only PENDING tasks can be started."
            )
        self.status = self.STATUS_IN_PROGRESS
        self.start_date = timezone.now()
        self.save(update_fields=['status', 'start_date', 'updated_at'])

    def complete(self):
        """Stage 2B: Complete an IN_PROGRESS task -> COMPLETED."""
        if self.status != self.STATUS_IN_PROGRESS:
            raise ValidationError(
                f"Cannot complete task from '{self.status}' state. Only IN_PROGRESS tasks can be completed."
            )
        self.status = self.STATUS_COMPLETED
        self.completed_at = timezone.now()
        self.save(update_fields=['status', 'completed_at', 'updated_at'])

    def verify(self):
        """Stage 3A: Verify a COMPLETED task -> VERIFIED."""
        if self.status != self.STATUS_COMPLETED:
            raise ValidationError(
                f"Cannot verify task from '{self.status}' state. Only COMPLETED tasks can be verified."
            )
        self.status = self.STATUS_VERIFIED
        self.verified_at = timezone.now()
        self.rejection_reason = ''
        self.save(update_fields=['status', 'verified_at', 'rejection_reason', 'updated_at'])

    def reject(self, reason=''):
        """Stage 3B: Reject verification of a COMPLETED task -> IN_PROGRESS."""
        if self.status != self.STATUS_COMPLETED:
            raise ValidationError(
                f"Cannot reject verification from '{self.status}' state. Only COMPLETED tasks can be returned to IN_PROGRESS."
            )
        self.status = self.STATUS_IN_PROGRESS
        self.completed_at = None
        self.rejection_reason = str(reason or '').strip()
        self.save(update_fields=['status', 'completed_at', 'rejection_reason', 'updated_at'])
