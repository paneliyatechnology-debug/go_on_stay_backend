from django.urls import path
from .views import (
    TaskCompleteView,
    TaskDetailView,
    TaskListCreateView,
    TaskRejectView,
    TaskStartView,
    TaskStatsView,
    TaskVerifyView,
)

urlpatterns = [
    path('', TaskListCreateView.as_view(), name='task-list-create'),
    path('stats/', TaskStatsView.as_view(), name='task-stats'),
    path('statistics/', TaskStatsView.as_view(), name='task-statistics'),
    path('<int:pk>/', TaskDetailView.as_view(), name='task-detail'),
    path('<int:pk>/start/', TaskStartView.as_view(), name='task-start'),
    path('<int:pk>/complete/', TaskCompleteView.as_view(), name='task-complete'),
    path('<int:pk>/verify/', TaskVerifyView.as_view(), name='task-verify'),
    path('<int:pk>/reject/', TaskRejectView.as_view(), name='task-reject'),
]
