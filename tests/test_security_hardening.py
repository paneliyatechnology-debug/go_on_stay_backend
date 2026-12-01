import logging
import os
import shutil
import tempfile
import uuid
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from bookings.models import Booking
from config.settings import SensitiveDataLogFilter
from core.url_helpers import decode_opaque_resource_id
from hotels.models import (
    Hotel,
    HotelImage,
    HotelStaff,
    HotelVerificationDocument,
)
from payments.models import AuditLog, SupportTicket, TicketMessage
from rooms.models import Room, RoomImage
from staff.models import Department, StaffPermission, StaffProfile

User = get_user_model()
TEMP_MEDIA_ROOT = tempfile.mkdtemp(prefix="goonstay_sec_media_")


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
class SecurityHardeningTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        if os.path.exists(TEMP_MEDIA_ROOT):
            shutil.rmtree(TEMP_MEDIA_ROOT, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser(
            username='sec_admin',
            email='sec_admin@goonstay.com',
            password='AdminPassword123!',
            role=User.ROLE_ADMIN,
        )
        cls.owner_a = User.objects.create_user(
            username='sec_owner_a',
            email='ownera_private@example.com',
            phone_number='+919876500001',
            password='OwnerPassword123!',
            role=User.ROLE_HOTEL_OWNER,
        )
        cls.owner_b = User.objects.create_user(
            username='sec_owner_b',
            email='ownerb_private@example.com',
            phone_number='+919876500002',
            password='OwnerPassword123!',
            role=User.ROLE_HOTEL_OWNER,
        )
        cls.customer_a = User.objects.create_user(
            username='sec_cust_a',
            email='custa_private@example.com',
            phone_number='+919876500003',
            password='CustomerPassword123!',
            role=User.ROLE_CUSTOMER,
        )
        cls.customer_b = User.objects.create_user(
            username='sec_cust_b',
            email='custb_private@example.com',
            phone_number='+919876500004',
            password='CustomerPassword123!',
            role=User.ROLE_CUSTOMER,
        )

        # Staff across departments
        cls.dept_ver, _ = Department.objects.get_or_create(
            code=Department.CODE_HOTEL_VERIFICATION,
            defaults={'name': 'Hotel Verification', 'is_active': True},
        )
        cls.dept_cs, _ = Department.objects.get_or_create(
            code=Department.CODE_CUSTOMER_SUPPORT,
            defaults={'name': 'Customer Support', 'is_active': True},
        )
        cls.dept_res, _ = Department.objects.get_or_create(
            code=Department.CODE_RESERVATION,
            defaults={'name': 'Reservation', 'is_active': True},
        )
        perm_ver, _ = StaffPermission.objects.get_or_create(
            code='VERIFY_HOTEL',
            defaults={'name': 'Verify Hotel', 'department': cls.dept_ver, 'action': 'UPDATE'},
        )
        perm_cs, _ = StaffPermission.objects.get_or_create(
            code='MANAGE_SUPPORT',
            defaults={'name': 'Manage Support', 'department': cls.dept_cs, 'action': 'UPDATE'},
        )
        perm_res, _ = StaffPermission.objects.get_or_create(
            code='VIEW_BOOKINGS',
            defaults={'name': 'View Bookings', 'department': cls.dept_res, 'action': 'READ'},
        )

        cls.ver_staff_user = User.objects.create_user(
            username='sec_ver_staff',
            email='verstaff@goonstay.com',
            password='StaffPassword123!',
            role=User.ROLE_STAFF,
            is_staff=True,
        )
        cls.ver_profile = StaffProfile.objects.create(
            user=cls.ver_staff_user,
            employee_id='GOS-EMP-901',
            login_id='ver.sec901',
            department=cls.dept_ver,
            status=StaffProfile.STATUS_ACTIVE,
            must_change_password=False,
        )
        cls.ver_profile.permissions.add(perm_ver)

        cls.cs_staff_user = User.objects.create_user(
            username='sec_cs_staff',
            email='csstaff@goonstay.com',
            password='StaffPassword123!',
            role=User.ROLE_STAFF,
            is_staff=True,
        )
        cls.cs_profile = StaffProfile.objects.create(
            user=cls.cs_staff_user,
            employee_id='GOS-EMP-902',
            login_id='cs.sec902',
            department=cls.dept_cs,
            status=StaffProfile.STATUS_ACTIVE,
            must_change_password=False,
        )
        cls.cs_profile.permissions.add(perm_cs)

        cls.res_staff_user = User.objects.create_user(
            username='sec_res_staff',
            email='resstaff@goonstay.com',
            password='StaffPassword123!',
            role=User.ROLE_STAFF,
            is_staff=True,
        )
        cls.res_profile = StaffProfile.objects.create(
            user=cls.res_staff_user,
            employee_id='GOS-EMP-903',
            login_id='res.sec903',
            department=cls.dept_res,
            status=StaffProfile.STATUS_ACTIVE,
            must_change_password=False,
        )
        cls.res_profile.permissions.add(perm_res)

        # Hotel staff scoped strictly to Hotel B
        cls.hotel_staff_b = User.objects.create_user(
            username='sec_hstaff_b',
            email='hstaffb@goonstay.com',
            password='StaffPassword123!',
            role=User.ROLE_HOTEL_STAFF,
        )

        # Sample image & PDF bytes
        cls.png_bytes = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4'
        cls.pdf_bytes = b'%PDF-1.4\n1 0 obj\n<<\n/Type /Catalog\n>>\nendobj\n%%EOF'

        # Existing avatar saved directly with an original filename on disk
        cls.customer_a.avatar = SimpleUploadedFile("my_private_passport_selfie.png", cls.png_bytes, content_type="image/png")
        cls.customer_a.save()

        # Approved Hotel A & Unapproved Hotel B
        cls.hotel_a = Hotel.objects.create(
            owner=cls.owner_a,
            name='Alpha Palace Hotel',
            city='Mumbai',
            state='Maharashtra',
            address='Marine Drive Road',
            status=Hotel.STATUS_APPROVED,
            is_approved=True,
        )
        cls.hotel_b = Hotel.objects.create(
            owner=cls.owner_b,
            name='Beta Hidden Resort',
            city='Goa',
            state='Goa',
            address='Calangute Lane',
            status=Hotel.STATUS_SUBMITTED,
            is_approved=False,
        )
        HotelStaff.objects.create(hotel=cls.hotel_b, user=cls.hotel_staff_b)

        cls.hotel_a_img = HotelImage.objects.create(
            hotel=cls.hotel_a,
            image=SimpleUploadedFile("front_view_secret_name.png", cls.png_bytes, content_type="image/png"),
            is_primary=True,
        )
        cls.hotel_b_img = HotelImage.objects.create(
            hotel=cls.hotel_b,
            image=SimpleUploadedFile("pending_hotel.png", cls.png_bytes, content_type="image/png"),
            is_primary=True,
        )
        cls.room_a = Room.objects.create(
            hotel=cls.hotel_a,
            title='Royal Suite',
            room_type='SUITE',
            price_per_night=Decimal('5000.00'),
            total_rooms=5,
            room_numbers='101, 102, 103, 104, 105',
        )
        cls.room_a_img = RoomImage.objects.create(
            room=cls.room_a,
            image=SimpleUploadedFile("room_photo_original.png", cls.png_bytes, content_type="image/png"),
            is_primary=True,
        )

        # Private KYC doc for Hotel A
        cls.doc_a = HotelVerificationDocument.objects.create(
            hotel=cls.hotel_a,
            document_type=HotelVerificationDocument.DOC_TAX_GST,
            document_file=SimpleUploadedFile("aadhaar_vikram_private.pdf", cls.pdf_bytes, content_type="application/pdf"),
            status=HotelVerificationDocument.STATUS_PENDING,
        )

        # Paid booking for Customer A at Hotel A
        today = timezone.now().date()
        cls.booking_a = Booking.objects.create(
            booking_id='BMR-SEC-1001',
            customer=cls.customer_a,
            hotel=cls.hotel_a,
            room=cls.room_a,
            check_in=today + timedelta(days=1),
            check_out=today + timedelta(days=3),
            number_of_rooms=1,
            price_per_night=Decimal('5000.00'),
            number_of_nights=2,
            subtotal=Decimal('10000.00'),
            taxes=Decimal('1800.00'),
            total_amount=Decimal('11800.00'),
            room_number='101',
            payment_status=Booking.PAYMENT_PAID,
            booking_status=Booking.STATUS_CONFIRMED,
            guest_name='Cust A',
            guest_email=cls.customer_a.email,
            guest_phone='9876500003',
        )

        # Support ticket & message with private attachments
        cls.ticket_a = SupportTicket.objects.create(
            user=cls.customer_a,
            booking=cls.booking_a,
            hotel=cls.hotel_a,
            subject='Invoice Issue',
            description='Need bill',
            attachment=SimpleUploadedFile("bank_statement_cust_a.pdf", cls.pdf_bytes, content_type="application/pdf"),
        )
        cls.ticket_msg_a = TicketMessage.objects.create(
            ticket=cls.ticket_a,
            sender=cls.customer_a,
            message='Please see screenshot',
            attachment=SimpleUploadedFile("payment_screenshot_private.png", cls.png_bytes, content_type="image/png"),
        )

    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def _assert_no_infra_or_raw_media_leak(self, url_value, forbidden_names=()):
        self.assertIsNotNone(url_value)
        s = str(url_value)
        for bad in ('localhost', '127.0.0.1', '192.168.', ':8000', ':5173', '/media/'):
            self.assertNotIn(bad, s, f"URL leaked '{bad}': {s}")
        for name in forbidden_names:
            self.assertNotIn(name, s, f"URL leaked original filename '{name}': {s}")
        self.assertTrue(s.startswith('/api/resources/'), f"Expected opaque relative URL, got: {s}")
        opaque_part = s.rstrip('/').split('/')[-1]
        # Verify opaque token is valid UUID format
        parsed_uuid = uuid.UUID(opaque_part)
        self.assertEqual(str(parsed_uuid), opaque_part)
        return s

    # 1. Avatar private resource: 401 -> 403 -> 200 & no raw path/filename
    def test_private_avatar_opaque_url_and_access_control(self):
        self.client.force_authenticate(user=self.customer_a)
        res = self.client.get('/api/users/me/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        avatar_url = self._assert_no_infra_or_raw_media_leak(
            res.data['avatar'], forbidden_names=('my_private_passport_selfie',)
        )

        # Unauthenticated -> 401
        self.client.logout()
        self.assertEqual(self.client.get(avatar_url).status_code, status.HTTP_401_UNAUTHORIZED)

        # Other customer -> 403
        self.client.force_authenticate(user=self.customer_b)
        self.assertEqual(self.client.get(avatar_url).status_code, status.HTTP_403_FORBIDDEN)

        # Self -> 200 with safe generic Content-Disposition & nosniff
        self.client.force_authenticate(user=self.customer_a)
        dl = self.client.get(avatar_url)
        self.assertEqual(dl.status_code, status.HTTP_200_OK)
        self.assertEqual(dl['X-Content-Type-Options'], 'nosniff')
        self.assertNotIn('my_private_passport_selfie', dl['Content-Disposition'])
        list(dl.streaming_content)
        dl.close()

        # Admin -> 200
        self.client.force_authenticate(user=self.admin)
        dl_admin = self.client.get(avatar_url)
        self.assertEqual(dl_admin.status_code, status.HTTP_200_OK)
        list(dl_admin.streaming_content)
        dl_admin.close()

    # 2. Hotel verification documents: opaque URL, hidden from public, 401/403/200 enforced
    def test_hotel_verification_document_privacy_and_authz(self):
        # Owner gets opaque document URL
        self.client.force_authenticate(user=self.owner_a)
        res_owner = self.client.get(f'/api/hotels/{self.hotel_a.id}/')
        self.assertEqual(res_owner.status_code, status.HTTP_200_OK)
        docs = res_owner.data['verification_documents']
        self.assertEqual(len(docs), 1)
        doc_url = self._assert_no_infra_or_raw_media_leak(
            docs[0]['document_url'], forbidden_names=('aadhaar_vikram_private',)
        )
        self._assert_no_infra_or_raw_media_leak(
            docs[0]['document_file'], forbidden_names=('aadhaar_vikram_private',)
        )
        self.assertEqual(res_owner.data['owner_email'], self.owner_a.email)

        # Unauthenticated public call hides owner PII & KYC docs
        self.client.logout()
        res_pub = self.client.get(f'/api/hotels/{self.hotel_a.id}/')
        self.assertEqual(res_pub.status_code, status.HTTP_200_OK)
        self.assertIsNone(res_pub.data['owner_email'])
        self.assertIsNone(res_pub.data['owner_phone'])
        self.assertEqual(res_pub.data['verification_documents'], [])

        # Customer viewing their booking also does not get hotel owner PII / KYC docs
        self.client.force_authenticate(user=self.customer_a)
        res_bk = self.client.get(f'/api/bookings/{self.booking_a.id}/')
        self.assertEqual(res_bk.status_code, status.HTTP_200_OK)
        self.assertIsNone(res_bk.data['hotel_details']['owner_email'])
        self.assertEqual(res_bk.data['hotel_details']['verification_documents'], [])

        # Document download checks: Unauthenticated -> 401
        self.client.logout()
        self.assertEqual(self.client.get(doc_url).status_code, status.HTTP_401_UNAUTHORIZED)

        # Customer -> 403, Other owner -> 403, Reservation Staff -> 403, Customer Support Staff -> 403
        for unauthorized in (self.customer_a, self.owner_b, self.res_staff_user, self.cs_staff_user):
            self.client.force_authenticate(user=unauthorized)
            self.assertEqual(self.client.get(doc_url).status_code, status.HTTP_403_FORBIDDEN)

        # Authorized: Owner A, Verification Staff, Admin -> 200
        for authorized in (self.owner_a, self.ver_staff_user, self.admin):
            self.client.force_authenticate(user=authorized)
            dl = self.client.get(doc_url)
            self.assertEqual(dl.status_code, status.HTTP_200_OK)
            self.assertNotIn('aadhaar_vikram_private', dl['Content-Disposition'])
            list(dl.streaming_content)
            dl.close()

    # 3. Support Ticket & Ticket Message attachments: 401 -> 403 -> 200
    def test_support_ticket_attachments_opaque_and_authorized(self):
        self.client.force_authenticate(user=self.customer_a)
        res = self.client.get(f'/api/payments/support-tickets/{self.ticket_a.id}/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        t_att_url = self._assert_no_infra_or_raw_media_leak(
            res.data['attachment_url'], forbidden_names=('bank_statement_cust_a',)
        )
        m_att_url = self._assert_no_infra_or_raw_media_leak(
            res.data['messages'][0]['attachment_url'], forbidden_names=('payment_screenshot_private',)
        )

        # Unauthenticated -> 401
        self.client.logout()
        self.assertEqual(self.client.get(t_att_url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.get(m_att_url).status_code, status.HTTP_401_UNAUTHORIZED)

        # Unauthorized: Customer B, Owner B, Hotel Verification Staff -> 403
        for unauthorized in (self.customer_b, self.owner_b, self.ver_staff_user):
            self.client.force_authenticate(user=unauthorized)
            self.assertEqual(self.client.get(t_att_url).status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(self.client.get(m_att_url).status_code, status.HTTP_403_FORBIDDEN)

        # Authorized: Customer A, Owner A, CS Staff, Admin -> 200
        for authorized in (self.customer_a, self.owner_a, self.cs_staff_user, self.admin):
            self.client.force_authenticate(user=authorized)
            dl1 = self.client.get(t_att_url)
            self.assertEqual(dl1.status_code, status.HTTP_200_OK)
            list(dl1.streaming_content)
            dl1.close()

            dl2 = self.client.get(m_att_url)
            self.assertEqual(dl2.status_code, status.HTTP_200_OK)
            list(dl2.streaming_content)
            dl2.close()

    # 4. Booking Invoice hotel-staff isolation
    def test_booking_invoice_hotel_staff_isolation(self):
        # Unauthenticated -> 401
        self.client.logout()
        self.assertEqual(
            self.client.get(f'/api/bookings/{self.booking_a.id}/invoice/').status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

        # Hotel B staff MUST receive 403 on Hotel A's booking invoice
        self.client.force_authenticate(user=self.hotel_staff_b)
        self.assertEqual(
            self.client.get(f'/api/bookings/{self.booking_a.id}/invoice/').status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Customer B MUST receive 403
        self.client.force_authenticate(user=self.customer_b)
        self.assertEqual(
            self.client.get(f'/api/bookings/{self.booking_a.id}/invoice/').status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Customer A / Owner A / Reservation Staff -> 200
        for authorized in (self.customer_a, self.owner_a, self.res_staff_user):
            self.client.force_authenticate(user=authorized)
            res = self.client.get(f'/api/bookings/{self.booking_a.id}/invoice/')
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            self.assertEqual(res['Content-Type'], 'application/pdf')

    # 5. Public vs Private photo separation & direct /media/ blocking
    def test_public_hotel_room_images_work_and_private_media_blocked(self):
        # Public hotel list returns opaque image URLs with NO localhost/port/raw /media/
        self.client.logout()
        res_list = self.client.get('/api/hotels/')
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        hotel_item = res_list.data['results'][0]
        pub_hotel_img_url = self._assert_no_infra_or_raw_media_leak(
            hotel_item['primary_image'], forbidden_names=('front_view_secret_name',)
        )

        # Public approved hotel photo -> 200 without auth
        res_img = self.client.get(pub_hotel_img_url)
        self.assertEqual(res_img.status_code, status.HTTP_200_OK)
        list(res_img.streaming_content)
        res_img.close()

        # Unapproved Hotel B photo -> 401 unauth, 403 other user, 200 owner/ver_staff
        self.client.force_authenticate(user=self.owner_b)
        res_b = self.client.get(f'/api/hotels/{self.hotel_b.id}/')
        unapproved_img_url = self._assert_no_infra_or_raw_media_leak(res_b.data['primary_image'])

        self.client.logout()
        self.assertEqual(self.client.get(unapproved_img_url).status_code, status.HTTP_401_UNAUTHORIZED)
        self.client.force_authenticate(user=self.customer_a)
        self.assertEqual(self.client.get(unapproved_img_url).status_code, status.HTTP_403_FORBIDDEN)
        self.client.force_authenticate(user=self.ver_staff_user)
        dl_unapp = self.client.get(unapproved_img_url)
        self.assertEqual(dl_unapp.status_code, status.HTTP_200_OK)
        list(dl_unapp.streaming_content)
        dl_unapp.close()

        # Direct /media/ paths to private storage folders are forbidden in DEBUG=True too
        with override_settings(DEBUG=True):
            for priv_path in (
                f'/media/{self.doc_a.document_file.name}',
                f'/media/{self.customer_a.avatar.name}',
                f'/media/{self.ticket_a.attachment.name}',
            ):
                self.client.logout()
                resp = self.client.get(priv_path)
                self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

        # Reject open proxy attempts & forged UUIDs
        self.client.force_authenticate(user=self.admin)
        self.assertEqual(
            self.client.get(f'{pub_hotel_img_url}?path=/etc/passwd').status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        self.assertEqual(
            self.client.get(f'/api/resources/{uuid.uuid4()}/').status_code,
            status.HTTP_404_NOT_FOUND,
        )

    # 6. Host Subscription unauthenticated impersonation closed
    def test_host_subscription_no_unauthenticated_impersonation(self):
        self.client.logout()
        # Query param / header spoofing must be ignored
        res = self.client.get(
            f'/api/payments/host-subscriptions/?username={self.owner_a.username}',
            HTTP_X_USERNAME=self.owner_a.username,
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIsNone(res.data['user'])
        self.assertEqual(res.data['history'], [])
        self.assertEqual(res.data['scheduled_subscriptions'], [])

        # Private history & payment endpoints require authentication -> 401
        self.assertEqual(
            self.client.get('/api/payments/host-subscriptions/history/').status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self.client.post('/api/payments/create-host-subscription-order/', {'plan_id': 'GOLD'}).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
        self.assertEqual(
            self.client.post('/api/payments/verify-host-subscription/', {'razorpay_order_id': 'o', 'razorpay_payment_id': 'p', 'razorpay_signature': 's'}).status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    # 7. Upload filename randomization, magic-byte validation, & audit log
    def test_upload_validation_and_uuid_filename_sanitization(self):
        self.client.force_authenticate(user=self.owner_a)
        # Spoofed executable disguised as PNG rejected
        fake_png = SimpleUploadedFile("malware.png", b"MZ\x90\x00not_a_png", content_type="image/png")
        res_bad = self.client.post(f'/api/hotels/{self.hotel_a.id}/upload-image/', {'image': fake_png}, format='multipart')
        self.assertEqual(res_bad.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid upload stores randomized UUID filename on disk (never original filename)
        good_doc = SimpleUploadedFile("Sensitive_Owner_PAN_Card.pdf", self.pdf_bytes, content_type="application/pdf")
        res_ok = self.client.post(
            f'/api/hotels/{self.hotel_a.id}/documents/',
            {'document_type': HotelVerificationDocument.DOC_IDENTITY_PROOF, 'document_file': good_doc},
            format='multipart',
        )
        self.assertEqual(res_ok.status_code, status.HTTP_201_CREATED)
        saved_doc = HotelVerificationDocument.objects.get(id=res_ok.data['id'])
        self.assertNotIn('Sensitive_Owner_PAN_Card', saved_doc.document_file.name)
        self._assert_no_infra_or_raw_media_leak(res_ok.data['document_url'])

    # 8. Forgot password no unmasked email disclosure & Log Filter redacts OTP/Tokens
    def test_forgot_password_masking_and_log_filter(self):
        with patch("users.views.send_otp_email", return_value=True):
            res = self.client.post('/api/auth/forgot-password/', {'identifier': self.customer_a.username}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertNotIn('email', res.data)
        self.assertNotIn('username', res.data)
        self.assertIn('masked_email', res.data)
        self.assertNotIn(self.customer_a.email, str(res.data))

        filt = SensitiveDataLogFilter()
        rec = logging.LogRecord(
            name='sec', level=logging.INFO, pathname='', lineno=0,
            msg='Auth debug otp=123456 access_token=eyJabc api_key=rzp_secret',
            args=(), exc_info=None,
        )
        filt.filter(rec)
        self.assertNotIn('123456', rec.msg)
        self.assertNotIn('eyJabc', rec.msg)
        self.assertNotIn('rzp_secret', rec.msg)

    # 9. Admin role change creates AuditLog
    def test_admin_role_change_audit_log(self):
        self.client.force_authenticate(user=self.admin)
        res = self.client.post(f'/api/users/{self.customer_b.id}/change-role/', {'role': User.ROLE_HOTEL_OWNER}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(AuditLog.objects.filter(action='CHANGE_USER_ROLE', entity_id=str(self.customer_b.id)).exists())
