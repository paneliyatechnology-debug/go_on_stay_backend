from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from django.test import TestCase

from hotels.models import Hotel
from staff.models import Department, StaffProfile
from tasks.models import Task

User = get_user_model()


class HotelOwnerTaskManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner_a = User.objects.create_user(
            username='task_owner_a',
            email='task_ownera@goonstay.com',
            password='OwnerPassword123!',
            first_name='Aarav',
            last_name='Mehta',
            role=User.ROLE_HOTEL_OWNER,
        )
        cls.owner_b = User.objects.create_user(
            username='task_owner_b',
            email='task_ownerb@goonstay.com',
            password='OwnerPassword123!',
            first_name='Kabir',
            last_name='Shah',
            role=User.ROLE_HOTEL_OWNER,
        )
        cls.customer = User.objects.create_user(
            username='task_customer',
            email='task_cust@goonstay.com',
            password='CustomerPassword123!',
            role=User.ROLE_CUSTOMER,
        )
        cls.hotel_staff = User.objects.create_user(
            username='task_hotel_staff',
            email='task_hstaff@goonstay.com',
            password='StaffPassword123!',
            role=User.ROLE_HOTEL_STAFF,
        )
        cls.dept, _ = Department.objects.get_or_create(
            code=Department.CODE_RESERVATION,
            defaults={'name': 'Reservation', 'is_active': True},
        )
        cls.staff_user = User.objects.create_user(
            username='task_platform_staff',
            email='task_pstaff@goonstay.com',
            password='StaffPassword123!',
            role=User.ROLE_STAFF,
            is_staff=True,
        )
        StaffProfile.objects.create(
            user=cls.staff_user,
            employee_id='GOS-TASK-901',
            login_id='task.staff901',
            department=cls.dept,
            status=StaffProfile.STATUS_ACTIVE,
            must_change_password=False,
        )

        cls.hotel_a1 = Hotel.objects.create(
            owner=cls.owner_a,
            name='Aarav Grand Hotel',
            city='Mumbai',
            state='Maharashtra',
            address='Marine Drive 10',
            status=Hotel.STATUS_APPROVED,
            is_approved=True,
        )
        cls.hotel_a2 = Hotel.objects.create(
            owner=cls.owner_a,
            name='Aarav Lake View',
            city='Udaipur',
            state='Rajasthan',
            address='Pichola Shore 5',
            status=Hotel.STATUS_APPROVED,
            is_approved=True,
        )
        cls.hotel_b1 = Hotel.objects.create(
            owner=cls.owner_b,
            name='Kabir Boutique Stay',
            city='Goa',
            state='Goa',
            address='Baga Beach Road 4',
            status=Hotel.STATUS_APPROVED,
            is_approved=True,
        )

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def test_unauthenticated_and_non_owner_roles_rejected(self):
        # Unauthenticated -> 401
        self.assertEqual(self.client.get('/api/tasks/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.post('/api/tasks/', {'title': 'T1'}, format='json').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get('/api/tasks/stats/').status_code, status.HTTP_401_UNAUTHORIZED)

        # Customer, Staff, Hotel Staff -> 403 Forbidden (No staff/housekeeping login allowed)
        for non_owner in (self.customer, self.staff_user, self.hotel_staff):
            self.client.force_authenticate(user=non_owner)
            self.assertEqual(self.client.get('/api/tasks/').status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(self.client.post('/api/tasks/', {'title': 'T1'}, format='json').status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(self.client.get('/api/tasks/stats/').status_code, status.HTTP_403_FORBIDDEN)

    def test_create_task_validates_ownership_and_ignores_spoofing(self):
        self.client.force_authenticate(user=self.owner_a)

        # Valid create with spoofed owner & status -> strictly uses request.user & PENDING
        res = self.client.post('/api/tasks/', {
            'owner': self.owner_b.id,
            'status': Task.STATUS_VERIFIED,
            'hotel': self.hotel_a1.id,
            'title': 'Inspect VIP Suite 201',
            'description': 'Check AC cooling and mini-bar restock',
            'category': 'housekeeping',
            'priority': 'high',
            'due_date': '2026-12-20',
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data['owner'], self.owner_a.id)
        self.assertEqual(res.data['hotel'], self.hotel_a1.id)
        self.assertEqual(res.data['hotel_name'], self.hotel_a1.name)
        self.assertEqual(res.data['status'], Task.STATUS_PENDING)
        self.assertEqual(res.data['priority'], Task.PRIORITY_HIGH)
        self.assertEqual(res.data['category'], Task.CATEGORY_HOUSEKEEPING)

        # Assigning another owner's hotel -> 403 Forbidden
        res_foreign_hotel = self.client.post('/api/tasks/', {
            'hotel': self.hotel_b1.id,
            'title': 'Unauthorized Hotel Task',
        }, format='json')
        self.assertEqual(res_foreign_hotel.status_code, status.HTTP_403_FORBIDDEN)

        # Blank title -> 400 Bad Request
        res_blank = self.client.post('/api/tasks/', {'title': '   '}, format='json')
        self.assertEqual(res_blank.status_code, status.HTTP_400_BAD_REQUEST)

    def test_two_owners_strict_isolation_and_missing_id(self):
        task_a = Task.objects.create(owner=self.owner_a, hotel=self.hotel_a1, title='Owner A Private Task')
        task_b = Task.objects.create(owner=self.owner_b, hotel=self.hotel_b1, title='Owner B Private Task')

        self.client.force_authenticate(user=self.owner_a)
        res_list = self.client.get('/api/tasks/')
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        returned_ids = [t['id'] for t in res_list.data['results']]
        self.assertIn(task_a.id, returned_ids)
        self.assertNotIn(task_b.id, returned_ids)

        # Owner A cannot retrieve, patch, transition, or delete Owner B's task -> 403
        self.assertEqual(self.client.get(f'/api/tasks/{task_b.id}/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.patch(f'/api/tasks/{task_b.id}/', {'title': 'Hacked'}, format='json').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.client.delete(f'/api/tasks/{task_b.id}/').status_code, status.HTTP_403_FORBIDDEN)
        for action in ('start', 'complete', 'verify', 'reject'):
            self.assertEqual(self.client.post(f'/api/tasks/{task_b.id}/{action}/').status_code, status.HTTP_403_FORBIDDEN)

        # Owner A querying stats for Owner B's hotel -> 403
        self.assertEqual(self.client.get(f'/api/tasks/stats/?hotel={self.hotel_b1.id}').status_code, status.HTTP_403_FORBIDDEN)

        # Non-existent ID -> 404 Not Found
        self.assertEqual(self.client.get('/api/tasks/999999/').status_code, status.HTTP_404_NOT_FOUND)

    def test_three_stage_workflow_transitions_and_reject_cycle(self):
        self.client.force_authenticate(user=self.owner_a)
        create_res = self.client.post('/api/tasks/', {
            'hotel': self.hotel_a1.id,
            'title': 'Deep Clean Banquet Hall',
            'category': 'MAINTENANCE',
            'priority': 'URGENT',
        }, format='json')
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)
        task_id = create_res.data['id']

        # Stage 2A: PENDING -> IN_PROGRESS
        start_res = self.client.post(f'/api/tasks/{task_id}/start/')
        self.assertEqual(start_res.status_code, status.HTTP_200_OK)
        self.assertEqual(start_res.data['status'], Task.STATUS_IN_PROGRESS)
        self.assertIsNotNone(start_res.data['start_date'])

        # Stage 2B: IN_PROGRESS -> COMPLETED
        comp_res = self.client.post(f'/api/tasks/{task_id}/complete/')
        self.assertEqual(comp_res.status_code, status.HTTP_200_OK)
        self.assertEqual(comp_res.data['status'], Task.STATUS_COMPLETED)
        self.assertIsNotNone(comp_res.data['completed_at'])

        # Stage 3B: COMPLETED -> Reject back to IN_PROGRESS
        rej_res = self.client.post(f'/api/tasks/{task_id}/reject/', {'reason': 'Floor spots still visible'}, format='json')
        self.assertEqual(rej_res.status_code, status.HTTP_200_OK)
        self.assertEqual(rej_res.data['status'], Task.STATUS_IN_PROGRESS)
        self.assertIsNone(rej_res.data['completed_at'])
        self.assertEqual(rej_res.data['rejection_reason'], 'Floor spots still visible')

        # Re-complete then verify (Stage 3A: COMPLETED -> VERIFIED)
        self.assertEqual(self.client.post(f'/api/tasks/{task_id}/complete/').status_code, status.HTTP_200_OK)
        ver_res = self.client.post(f'/api/tasks/{task_id}/verify/')
        self.assertEqual(ver_res.status_code, status.HTTP_200_OK)
        self.assertEqual(ver_res.data['status'], Task.STATUS_VERIFIED)
        self.assertIsNotNone(ver_res.data['verified_at'])
        self.assertEqual(ver_res.data['rejection_reason'], '')

        # Verified task cannot be edited via PATCH
        patch_verified = self.client.patch(f'/api/tasks/{task_id}/', {'title': 'Edited After Verify'}, format='json')
        self.assertEqual(patch_verified.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_status_transitions_rejected(self):
        self.client.force_authenticate(user=self.owner_a)
        task = Task.objects.create(owner=self.owner_a, hotel=self.hotel_a1, title='Lobby Sanitization')

        # PENDING cannot jump to complete/verify/reject or PATCH to VERIFIED
        for action in ('complete', 'verify', 'reject'):
            res = self.client.post(f'/api/tasks/{task.id}/{action}/')
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            self.client.patch(f'/api/tasks/{task.id}/', {'status': Task.STATUS_VERIFIED}, format='json').status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        # IN_PROGRESS cannot start, verify, or reject
        task.start()
        for action in ('start', 'verify', 'reject'):
            self.assertEqual(self.client.post(f'/api/tasks/{task.id}/{action}/').status_code, status.HTTP_400_BAD_REQUEST)

        # COMPLETED cannot start or complete again
        task.complete()
        for action in ('start', 'complete'):
            self.assertEqual(self.client.post(f'/api/tasks/{task.id}/{action}/').status_code, status.HTTP_400_BAD_REQUEST)

        # VERIFIED cannot do any transition
        task.verify()
        for action in ('start', 'complete', 'verify', 'reject'):
            self.assertEqual(self.client.post(f'/api/tasks/{task.id}/{action}/').status_code, status.HTTP_400_BAD_REQUEST)

    def test_stats_filtering_search_and_pagination(self):
        now = timezone.now()
        Task.objects.create(
            owner=self.owner_a, hotel=self.hotel_a1, title='Clean Room 101 AC',
            category=Task.CATEGORY_MAINTENANCE, priority=Task.PRIORITY_URGENT,
            status=Task.STATUS_PENDING, due_date=now - timedelta(days=1),
        )
        Task.objects.create(
            owner=self.owner_a, hotel=self.hotel_a1, title='Pool Chlorine Check',
            category=Task.CATEGORY_SAFETY, priority=Task.PRIORITY_HIGH,
            status=Task.STATUS_IN_PROGRESS, due_date=now - timedelta(hours=3),
        )
        Task.objects.create(
            owner=self.owner_a, hotel=self.hotel_a2, title='Restock Towels Floor 2',
            category=Task.CATEGORY_HOUSEKEEPING, priority=Task.PRIORITY_MEDIUM,
            status=Task.STATUS_COMPLETED, due_date=now - timedelta(days=2),
        )
        Task.objects.create(
            owner=self.owner_a, hotel=self.hotel_a2, title='Fire Extinguisher Audit',
            category=Task.CATEGORY_SAFETY, priority=Task.PRIORITY_LOW,
            status=Task.STATUS_VERIFIED, due_date=now + timedelta(days=3),
        )
        # Foreign owner's task must NOT affect Owner A's stats
        Task.objects.create(
            owner=self.owner_b, hotel=self.hotel_b1, title='Owner B Hidden Task',
            status=Task.STATUS_PENDING, due_date=now - timedelta(days=5),
        )

        self.client.force_authenticate(user=self.owner_a)

        # 1. Dashboard Stats
        stats_res = self.client.get('/api/tasks/stats/')
        self.assertEqual(stats_res.status_code, status.HTTP_200_OK)
        self.assertEqual(stats_res.data['total_tasks'], 4)
        self.assertEqual(stats_res.data['pending_tasks'], 1)
        self.assertEqual(stats_res.data['in_progress_tasks'], 1)
        self.assertEqual(stats_res.data['completed_tasks'], 1)
        self.assertEqual(stats_res.data['verified_tasks'], 1)
        self.assertEqual(stats_res.data['overdue_tasks'], 2)  # COMPLETED/VERIFIED not counted as overdue

        # 2. Filters: hotel, status, priority, category, search, overdue
        self.assertEqual(self.client.get(f'/api/tasks/?hotel={self.hotel_a1.id}').data['count'], 2)
        self.assertEqual(self.client.get('/api/tasks/?status=COMPLETED').data['count'], 1)
        self.assertEqual(self.client.get('/api/tasks/?priority=URGENT').data['count'], 1)
        self.assertEqual(self.client.get('/api/tasks/?category=SAFETY').data['count'], 2)
        self.assertEqual(self.client.get('/api/tasks/?search=Chlorine').data['count'], 1)
        self.assertEqual(self.client.get('/api/tasks/?overdue=true').data['count'], 2)

        # 3. Server-side pagination
        page1 = self.client.get('/api/tasks/?page=1&page_size=2')
        self.assertEqual(page1.status_code, status.HTTP_200_OK)
        self.assertEqual(page1.data['count'], 4)
        self.assertEqual(len(page1.data['results']), 2)
        self.assertIsNotNone(page1.data['next'])
        self.assertIsNone(page1.data['previous'])

        page2 = self.client.get('/api/tasks/?page=2&page_size=2')
        self.assertEqual(page2.status_code, status.HTTP_200_OK)
        self.assertEqual(len(page2.data['results']), 2)
        self.assertIsNone(page2.data['next'])
        self.assertIsNotNone(page2.data['previous'])

    def test_tasks_persist_after_logout_and_relogin_via_jwt(self):
        login_res = self.client.post('/api/auth/login/', {
            'username': 'task_owner_a',
            'password': 'OwnerPassword123!',
        }, format='json')
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        token1 = login_res.data['access']

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token1}')
        created = self.client.post('/api/tasks/', {
            'hotel': self.hotel_a1.id,
            'title': 'Persistent DB Task',
            'priority': 'HIGH',
        }, format='json')
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        task_id = created.data['id']

        # Clear credentials (simulate logout) & re-authenticate in fresh session
        self.client.credentials()
        self.assertEqual(self.client.get(f'/api/tasks/{task_id}/').status_code, status.HTTP_401_UNAUTHORIZED)

        relogin_res = self.client.post('/api/auth/login/', {
            'username': 'task_owner_a',
            'password': 'OwnerPassword123!',
        }, format='json')
        self.assertEqual(relogin_res.status_code, status.HTTP_200_OK)
        token2 = relogin_res.data['access']

        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token2}')
        fetched = self.client.get(f'/api/tasks/{task_id}/')
        self.assertEqual(fetched.status_code, status.HTTP_200_OK)
        self.assertEqual(fetched.data['title'], 'Persistent DB Task')

        # Owner can update and delete their own task
        updated = self.client.patch(f'/api/tasks/{task_id}/', {'title': 'Updated Persistent DB Task'}, format='json')
        self.assertEqual(updated.status_code, status.HTTP_200_OK)
        self.assertEqual(updated.data['title'], 'Updated Persistent DB Task')

        deleted = self.client.delete(f'/api/tasks/{task_id}/')
        self.assertEqual(deleted.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(self.client.get(f'/api/tasks/{task_id}/').status_code, status.HTTP_404_NOT_FOUND)
