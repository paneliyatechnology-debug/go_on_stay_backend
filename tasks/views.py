from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import generics, permissions, status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from core.pagination import StandardPageNumberPagination
from hotels.models import Hotel
from .models import Task
from .permissions import IsHotelOwnerOnly
from .serializers import TaskSerializer

_ALLOWED_ORDERINGS = {
    'created_at', '-created_at',
    'updated_at', '-updated_at',
    'due_date', '-due_date',
    'priority', '-priority',
    'status', '-status',
    'id', '-id',
}


def _get_owned_task(request, pk):
    """Fetch task by PK and strictly enforce owner isolation (404 if absent, 403 if foreign)."""
    task = Task.objects.select_related('hotel', 'owner').filter(pk=pk).first()
    if not task:
        raise NotFound("Task not found.")
    if task.owner_id != request.user.id:
        raise PermissionDenied("You do not have permission to access or modify another owner's task.")
    return task


def _apply_task_filters(queryset, params):
    """Apply database-level filters for hotel, status, priority, category, title search, and overdue."""
    hotel_param = params.get('hotel') or params.get('hotel_id')
    if hotel_param not in (None, '', 'all', 'ALL'):
        if str(hotel_param).isdigit():
            queryset = queryset.filter(hotel_id=int(hotel_param))
        else:
            return queryset.none()

    status_param = params.get('status')
    if status_param and str(status_param).upper() != 'ALL':
        statuses = [s.strip().upper() for s in str(status_param).split(',') if s.strip()]
        if statuses:
            queryset = queryset.filter(status__in=statuses)

    priority_param = params.get('priority')
    if priority_param and str(priority_param).upper() != 'ALL':
        priorities = [p.strip().upper() for p in str(priority_param).split(',') if p.strip()]
        if priorities:
            queryset = queryset.filter(priority__in=priorities)

    category_param = params.get('category')
    if category_param and str(category_param).upper() != 'ALL':
        queryset = queryset.filter(category__iexact=str(category_param).strip())

    search_param = (params.get('search') or params.get('q') or '').strip()
    if search_param:
        queryset = queryset.filter(title__icontains=search_param)

    overdue_param = str(params.get('overdue') or params.get('is_overdue') or '').strip().lower()
    if overdue_param in ('true', '1', 'yes'):
        queryset = queryset.filter(
            due_date__isnull=False,
            due_date__lt=timezone.now(),
            status__in=[Task.STATUS_PENDING, Task.STATUS_IN_PROGRESS],
        )
    elif overdue_param in ('false', '0', 'no'):
        now = timezone.now()
        queryset = queryset.filter(
            Q(due_date__isnull=True)
            | Q(due_date__gte=now)
            | Q(status__in=[Task.STATUS_COMPLETED, Task.STATUS_VERIFIED])
        )

    return queryset


class TaskListCreateView(generics.ListCreateAPIView):
    """
    GET  /api/tasks/  -> Paginated list of authenticated Hotel Owner's tasks with ORM filters.
    POST /api/tasks/  -> Create a new PENDING task for the authenticated Hotel Owner.
    """

    serializer_class = TaskSerializer
    permission_classes = [permissions.IsAuthenticated, IsHotelOwnerOnly]
    pagination_class = StandardPageNumberPagination

    def get_queryset(self):
        qs = Task.objects.filter(owner=self.request.user).select_related('hotel', 'owner')
        qs = _apply_task_filters(qs, self.request.query_params)

        ordering = (self.request.query_params.get('ordering') or '').strip()
        if ordering in _ALLOWED_ORDERINGS:
            return qs.order_by(ordering, '-id')
        return qs.order_by('-created_at', '-id')


class TaskDetailView(generics.RetrieveUpdateDestroyAPIView):
    """
    GET    /api/tasks/{id}/ -> Retrieve single owned task.
    PATCH  /api/tasks/{id}/ -> Update owned task details.
    DELETE /api/tasks/{id}/ -> Delete owned task.
    """

    serializer_class = TaskSerializer
    permission_classes = [permissions.IsAuthenticated, IsHotelOwnerOnly]

    def get_object(self):
        return _get_owned_task(self.request, self.kwargs.get('pk'))


def _execute_workflow_transition(request, pk, action_fn, success_message):
    task = _get_owned_task(request, pk)
    try:
        action_fn(task)
    except DjangoValidationError as exc:
        msg = exc.message if hasattr(exc, 'message') else str(exc)
        return Response(
            {
                "error": msg,
                "code": "INVALID_STATUS_TRANSITION",
                "current_status": task.status,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    serializer = TaskSerializer(task, context={'request': request})
    data = dict(serializer.data)
    data['message'] = success_message
    return Response(data, status=status.HTTP_200_OK)


class TaskStartView(APIView):
    """POST /api/tasks/{id}/start/ -> Transition PENDING -> IN_PROGRESS."""

    permission_classes = [permissions.IsAuthenticated, IsHotelOwnerOnly]

    def post(self, request, pk):
        return _execute_workflow_transition(
            request,
            pk,
            lambda task: task.start(),
            "Task started and moved to IN_PROGRESS.",
        )


class TaskCompleteView(APIView):
    """POST /api/tasks/{id}/complete/ -> Transition IN_PROGRESS -> COMPLETED."""

    permission_classes = [permissions.IsAuthenticated, IsHotelOwnerOnly]

    def post(self, request, pk):
        return _execute_workflow_transition(
            request,
            pk,
            lambda task: task.complete(),
            "Task marked as COMPLETED and ready for verification.",
        )


class TaskVerifyView(APIView):
    """POST /api/tasks/{id}/verify/ -> Transition COMPLETED -> VERIFIED."""

    permission_classes = [permissions.IsAuthenticated, IsHotelOwnerOnly]

    def post(self, request, pk):
        return _execute_workflow_transition(
            request,
            pk,
            lambda task: task.verify(),
            "Task verified and finalized.",
        )


class TaskRejectView(APIView):
    """POST /api/tasks/{id}/reject/ -> Reject verification (COMPLETED -> IN_PROGRESS)."""

    permission_classes = [permissions.IsAuthenticated, IsHotelOwnerOnly]

    def post(self, request, pk):
        reason = request.data.get('reason') or request.data.get('rejection_reason') or ''
        return _execute_workflow_transition(
            request,
            pk,
            lambda task: task.reject(reason=reason),
            "Task verification rejected and returned to IN_PROGRESS.",
        )


class TaskStatsView(APIView):
    """
    GET /api/tasks/stats/
    Database-aggregated task dashboard statistics strictly scoped to the logged-in Hotel Owner.
    """

    permission_classes = [permissions.IsAuthenticated, IsHotelOwnerOnly]

    def get(self, request):
        now = timezone.now()
        qs = Task.objects.filter(owner=request.user)

        hotel_param = request.query_params.get('hotel') or request.query_params.get('hotel_id')
        if hotel_param not in (None, '', 'all', 'ALL'):
            if str(hotel_param).isdigit():
                hotel_id = int(hotel_param)
                hotel = Hotel.objects.filter(pk=hotel_id, is_deleted=False).first()
                if hotel and hotel.owner_id != request.user.id:
                    raise PermissionDenied("You do not have permission to view stats for another owner's hotel.")
                qs = qs.filter(hotel_id=hotel_id)
            else:
                qs = qs.none()

        agg = qs.aggregate(
            total_tasks=Count('id'),
            pending_tasks=Count('id', filter=Q(status=Task.STATUS_PENDING)),
            in_progress_tasks=Count('id', filter=Q(status=Task.STATUS_IN_PROGRESS)),
            completed_tasks=Count('id', filter=Q(status=Task.STATUS_COMPLETED)),
            verified_tasks=Count('id', filter=Q(status=Task.STATUS_VERIFIED)),
            overdue_tasks=Count(
                'id',
                filter=Q(
                    due_date__isnull=False,
                    due_date__lt=now,
                    status__in=[Task.STATUS_PENDING, Task.STATUS_IN_PROGRESS],
                ),
            ),
        )

        return Response(
            {
                "total_tasks": agg['total_tasks'],
                "pending_tasks": agg['pending_tasks'],
                "in_progress_tasks": agg['in_progress_tasks'],
                "completed_tasks": agg['completed_tasks'],
                "verified_tasks": agg['verified_tasks'],
                "overdue_tasks": agg['overdue_tasks'],
                "total": agg['total_tasks'],
                "pending": agg['pending_tasks'],
                "in_progress": agg['in_progress_tasks'],
                "completed": agg['completed_tasks'],
                "verified": agg['verified_tasks'],
                "overdue": agg['overdue_tasks'],
            },
            status=status.HTTP_200_OK,
        )
