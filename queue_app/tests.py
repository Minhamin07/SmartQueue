
from datetime import date, time
import base64
from decimal import Decimal
import hashlib
import hmac
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.hashers import make_password
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import (
    Organization,
    Department,
    StaffMember,
    Service,
    Customer,
    Counter,
    Queue,
    DoctorBooking,
    BookingPayment,
    HospitalStaffAccount,
)
from .booking_workflow import accept_booking_request
from .payment_gateway import PaymentGatewayError, create_order

User = get_user_model()


class HospitalModelTests(TestCase):
    """Tests for the hospital management models."""

    def setUp(self):
        self.hospital = Organization.objects.create(
            name="City Care Hospital",
            address="Kochi, Kerala",
            is_active=True,
        )

        self.department = Department.objects.create(
            organization=self.hospital,
            name="Cardiology",
            description="Heart care department",
            is_active=True,
        )

        self.doctor = StaffMember.objects.create(
            department=self.department,
            name="Dr. Anjali",
            role="Doctor",
            specialization="Cardiology",
            is_active=True,
        )

        self.service = Service.objects.create(
            organization=self.hospital,
            department=self.department,
            name="Doctor Consultation",
            description="General consultation",
            average_service_time=15,
            is_active=True,
        )

        self.patient = Customer.objects.create(
            name="Test Patient",
            email="patient@example.com",
            phone="9876543210",
            password="test_password_hash",
        )

        self.counter = Counter.objects.create(
            organization=self.hospital,
            name="Consultation Counter",
            counter_number=1,
            is_active=True,
        )

    def test_hospital_creation(self):
        self.assertEqual(
            self.hospital.name,
            "City Care Hospital",
        )
        self.assertTrue(self.hospital.is_active)

    def test_department_belongs_to_hospital(self):
        self.assertEqual(
            self.department.organization,
            self.hospital,
        )
        self.assertEqual(self.department.name, "Cardiology")

    def test_doctor_belongs_to_department(self):
        self.assertEqual(
            self.doctor.department,
            self.department,
        )
        self.assertEqual(self.doctor.role, "Doctor")

    def test_service_belongs_to_department(self):
        self.assertEqual(
            self.service.department,
            self.department,
        )
        self.assertEqual(
            self.service.average_service_time,
            15,
        )

    def test_patient_creation(self):
        self.assertEqual(
            self.patient.email,
            "patient@example.com",
        )

    def test_counter_creation(self):
        self.assertEqual(self.counter.counter_number, 1)
        self.assertTrue(self.counter.is_active)

    def test_queue_token_creation(self):
        queue_entry = Queue.objects.create(
            token_number=1,
            customer=self.patient,
            service=self.service,
            department=self.department,
            staff_member=self.doctor,
            counter=self.counter,
            status="waiting",
        )

        self.assertEqual(queue_entry.token_number, 1)
        self.assertEqual(queue_entry.status, "waiting")
        self.assertEqual(queue_entry.customer, self.patient)

    def test_doctor_booking_creation(self):
        booking = DoctorBooking.objects.create(
            patient=self.patient,
            hospital=self.hospital,
            department=self.department,
            doctor=self.doctor,
            service=self.service,
            appointment_date=date.today(),
            appointment_time=time(10, 30),
            consultation_fee=Decimal("500.00"),
            status="pending",
        )

        self.assertEqual(booking.patient, self.patient)
        self.assertEqual(booking.doctor, self.doctor)
        self.assertEqual(booking.status, "pending")
        self.assertEqual(
            booking.consultation_fee,
            Decimal("500.00"),
        )

    def test_booking_payment_creation(self):
        booking = DoctorBooking.objects.create(
            patient=self.patient,
            hospital=self.hospital,
            department=self.department,
            doctor=self.doctor,
            service=self.service,
            appointment_date=date.today(),
            appointment_time=time(11, 0),
            consultation_fee=Decimal("500.00"),
        )

        payment = BookingPayment.objects.create(
            booking=booking,
            amount=Decimal("500.00"),
            payment_method="upi",
            status="paid",
        )

        payment.refresh_from_db()

        self.assertEqual(payment.booking, booking)
        self.assertEqual(payment.status, "paid")
        self.assertEqual(payment.amount, Decimal("500.00"))
        self.assertTrue(payment.receipt_number)
        self.assertIsNotNone(payment.paid_at)

    def test_queue_status_can_be_updated(self):
        queue_entry = Queue.objects.create(
            token_number=2,
            customer=self.patient,
            service=self.service,
            department=self.department,
            status="waiting",
        )

        queue_entry.status = "serving"
        queue_entry.save()

        queue_entry.refresh_from_db()

        self.assertEqual(queue_entry.status, "serving")

    def test_hospital_string_representation(self):
        self.assertEqual(
            str(self.hospital),
            "City Care Hospital",
        )

    def test_doctor_string_representation(self):
        self.assertEqual(
            str(self.doctor),
            "Dr. Anjali - Doctor",
        )


class HospitalFlowTests(TestCase):
    def setUp(self):
        self.customer = Customer.objects.create(
            name="Test Patient",
            email="hospital-flow@example.com",
            phone="9876543210",
            password="test_password_hash",
        )
        session = self.client.session
        session["customer_id"] = self.customer.id
        session.save()

    @override_settings(
        RAZORPAY_KEY_ID=" rzp_test_example ",
        RAZORPAY_KEY_SECRET=" test_secret ",
    )
    def test_order_request_uses_trimmed_basic_auth_credentials(self):
        with patch("queue_app.payment_gateway.urlopen") as mock_urlopen:
            response = mock_urlopen.return_value.__enter__.return_value
            response.read.return_value = b'{"id":"order_test"}'

            order = create_order({"amount": 10000, "currency": "INR"})

        request = mock_urlopen.call_args.args[0]
        encoded_credentials = base64.b64encode(
            b"rzp_test_example:test_secret"
        ).decode("ascii")
        self.assertEqual(
            request.get_header("Authorization"),
            f"Basic {encoded_credentials}",
        )
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(order["id"], "order_test")

    def test_hospital_staff_registration_requires_admin_approval(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        password = "SmartQueue-Test-Only-123!"

        response = self.client.post(
            reverse("hospital_staff_register"),
            {
                "name": "Hospital Reception",
                "email": "reception@citycare.test",
                "phone": "9876543210",
                "hospital_id": hospital.id,
                "password": password,
                "confirm_password": password,
            },
            follow=True,
        )

        user = User.objects.get(username="reception@citycare.test")
        staff_account = HospitalStaffAccount.objects.get(user=user)
        self.assertEqual(response.redirect_chain[-1][0], reverse("hospital_staff_login"))
        self.assertFalse(user.is_active)
        self.assertFalse(staff_account.is_approved)

        login_response = self.client.post(
            reverse("hospital_staff_login"),
            {"email": user.email, "password": password},
        )
        self.assertContains(login_response, "waiting for administrator approval")

        administrator = User.objects.create_superuser(
            username="site-admin",
            email="site-admin@example.test",
            password="AdminSecure!738Kelp",
        )
        self.client.force_login(administrator)
        admin_response = self.client.post(
            reverse("admin:queue_app_hospitalstaffaccount_changelist"),
            {
                "action": "approve_staff_accounts",
                "_selected_action": [str(staff_account.pk)],
            },
        )
        self.assertEqual(admin_response.status_code, 302)

        user.refresh_from_db()
        staff_account.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(staff_account.is_approved)

        dashboard_response = self.client.post(
            reverse("hospital_staff_login"),
            {"email": user.email, "password": password},
            follow=True,
        )
        self.assertContains(dashboard_response, hospital.name)
        self.assertContains(dashboard_response, "Hospital operations")

    def test_hospital_staff_only_sees_and_accepts_own_hospital_requests(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        other_hospital = Organization.objects.create(name="Other Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        other_department = Department.objects.create(
            organization=other_hospital,
            name="Neurology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )
        other_doctor = StaffMember.objects.create(
            department=other_department,
            name="Dr. Other",
            role="Doctor",
        )
        service = Service.objects.create(
            organization=hospital,
            department=department,
            name="General Queue",
        )
        other_service = Service.objects.create(
            organization=other_hospital,
            department=other_department,
            name="General Queue",
        )
        local_booking = DoctorBooking.objects.create(
            patient=self.customer,
            hospital=hospital,
            department=department,
            doctor=doctor,
            service=service,
            appointment_date=date.today(),
            appointment_time=time(10, 0),
            consultation_fee=Decimal("100.00"),
        )
        other_patient = Customer.objects.create(
            name="Other Patient",
            email="other-patient@example.test",
            phone="9000000000",
            password=make_password("patient-secure-password"),
        )
        other_booking = DoctorBooking.objects.create(
            patient=other_patient,
            hospital=other_hospital,
            department=other_department,
            doctor=other_doctor,
            service=other_service,
            appointment_date=date.today(),
            appointment_time=time(11, 0),
            consultation_fee=Decimal("100.00"),
        )
        BookingPayment.objects.create(
            booking=local_booking,
            amount=Decimal("100.00"),
            payment_method="upi",
            status="paid",
        )
        BookingPayment.objects.create(
            booking=other_booking,
            amount=Decimal("100.00"),
            payment_method="upi",
            status="paid",
        )
        staff_user = User.objects.create_user(
            username="staff@citycare.test",
            email="staff@citycare.test",
            password="StaffSecure!92Harbor",
            is_active=True,
        )
        HospitalStaffAccount.objects.create(
            user=staff_user,
            hospital=hospital,
            is_approved=True,
        )
        self.client.force_login(staff_user)

        dashboard_response = self.client.get(
            reverse("hospital_staff_dashboard")
        )
        self.assertContains(dashboard_response, self.customer.name)
        self.assertNotContains(dashboard_response, other_patient.name)

        accept_response = self.client.post(
            reverse(
                "hospital_staff_accept_booking",
                args=[local_booking.id],
            ),
            follow=True,
        )
        local_booking.refresh_from_db()
        self.assertEqual(local_booking.status, "accepted")
        self.assertEqual(Queue.objects.filter(booking=local_booking).count(), 1)
        self.assertContains(accept_response, "Token #")

        cross_hospital_response = self.client.post(
            reverse(
                "hospital_staff_accept_booking",
                args=[other_booking.id],
            )
        )
        self.assertEqual(cross_hospital_response.status_code, 404)

    def test_home_offers_hospitals_only(self):
        response = self.client.get(reverse("home"))

        self.assertContains(response, "Choose a Hospital")
        self.assertContains(response, reverse("hospitals"))
        self.assertNotContains(response, "Banks")
        self.assertNotContains(response, "Colleges")
        self.assertNotContains(response, "Service Centers")

    def test_hospitals_page_lists_active_hospitals(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        Organization.objects.create(
            name="Inactive Hospital",
            is_active=False,
        )

        response = self.client.get(reverse("hospitals"))

        self.assertContains(response, hospital.name)
        self.assertNotContains(response, "Inactive Hospital")
        self.assertContains(response, "Choose a Hospital")

    def test_register_redirects_to_login(self):
        session = self.client.session
        session.clear()
        session.save()

        response = self.client.post(
            reverse("register"),
            {
                "name": "New Patient",
                "email": "newpatient@example.com",
                "phone": "9876543211",
                "password": "strongpass123",
                "confirm_password": "strongpass123",
            },
            follow=True,
        )

        self.assertRedirects(response, reverse("login"))
        self.assertContains(response, "Welcome Back!")

    def test_login_redirects_to_home(self):
        session = self.client.session
        session.clear()
        session.save()

        Customer.objects.create(
            name="Logged In Patient",
            email="loginpatient@example.com",
            phone="9876543212",
            password=make_password("testpass123"),
        )

        response = self.client.post(
            reverse("login"),
            {
                "email": "loginpatient@example.com",
                "password": "testpass123",
            },
            follow=True,
        )

        self.assertRedirects(response, reverse("home"))

    def test_department_flow_skips_service_selection(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )

        response = self.client.get(
            reverse("department_services", args=[department.id]),
            follow=True,
        )

        self.assertContains(response, "Select a Doctor")
        self.assertNotContains(response, "View Services")
        self.assertNotContains(response, "Select a Service")

    @override_settings(
        RAZORPAY_ENABLED=True,
        RAZORPAY_TEST_MODE=True,
        RAZORPAY_KEY_ID="rzp_test_key",
        RAZORPAY_KEY_SECRET="test_secret",
        RAZORPAY_WEBHOOK_SECRET="webhook_secret",
    )
    def test_captured_gateway_payment_generates_token_and_receipt(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        with patch(
            "queue_app.views.create_order",
            return_value={
                "id": "order_test_123",
                "amount": 10000,
                "currency": "INR",
            },
        ):
            payment_page = self.client.post(
                reverse("booking_fee"),
                {
                    "department_id": department.id,
                    "staff_id": doctor.id,
                },
            )

        self.assertEqual(payment_page.status_code, 200)
        self.assertContains(payment_page, "Booking Fee")
        self.assertContains(payment_page, "100.00")
        self.assertContains(payment_page, "Razorpay")
        self.assertContains(payment_page, "UPI")
        self.assertContains(payment_page, "TEST MODE")
        self.assertContains(
            payment_page,
            "checkout.razorpay.com/v1/checkout.js",
        )
        self.assertNotContains(payment_page, "Simulate demo payment")
        self.assertFalse(Queue.objects.filter(customer=self.customer).exists())

        booking = DoctorBooking.objects.get(patient=self.customer)
        payment = BookingPayment.objects.get(booking=booking)
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.gateway_order_id, "order_test_123")
        self.assertEqual(payment.receipt_number, "")

        payment_id = "pay_test_123"
        signature = hmac.new(
            b"test_secret",
            b"order_test_123|pay_test_123",
            hashlib.sha256,
        ).hexdigest()
        with patch(
            "queue_app.views.fetch_payment",
            return_value={
                "id": payment_id,
                "order_id": "order_test_123",
                "amount": 10000,
                "currency": "INR",
                "status": "captured",
                "method": "upi",
            },
        ):
            response = self.client.post(
                reverse("verify_booking_payment", args=[payment.id]),
                {
                    "razorpay_order_id": "order_test_123",
                    "razorpay_payment_id": payment_id,
                    "razorpay_signature": signature,
                },
                follow=True,
            )

        booking.refresh_from_db()
        payment.refresh_from_db()
        booking.refresh_from_db()
        self.assertEqual(booking.status, "pending")
        self.assertFalse(Queue.objects.filter(customer=self.customer).exists())
        self.assertEqual(payment.status, "paid")
        self.assertTrue(payment.receipt_number)
        self.assertContains(response, "Waiting for hospital approval")

        queue_entry = accept_booking_request(booking.pk)
        booking.refresh_from_db()
        self.assertEqual(booking.status, "accepted")
        self.assertEqual(queue_entry.department, department)
        self.assertEqual(queue_entry.staff_member, doctor)
        self.assertEqual(queue_entry.service.name, "General Queue")
        self.assertEqual(queue_entry.booking, booking)
        self.assertEqual(payment.status, "paid")
        self.assertEqual(payment.amount, Decimal("100.00"))
        self.assertEqual(payment.payment_method, "upi")
        self.assertEqual(payment.transaction_reference, payment_id)
        self.assertTrue(payment.receipt_number)
        self.assertContains(response, payment.receipt_number)

    @override_settings(
        DEBUG=True,
        DEMO_PAYMENTS_ENABLED=True,
        RAZORPAY_ENABLED=False,
        RAZORPAY_TEST_MODE=True,
        RAZORPAY_KEY_ID="rzp_test_stale_key",
        RAZORPAY_KEY_SECRET="stale_secret",
    )
    def test_missing_razorpay_credentials_offers_labeled_portfolio_demo(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        with patch("queue_app.views.create_order") as create_order_mock:
            response = self.client.post(
                reverse("booking_fee"),
                {"department_id": department.id, "staff_id": doctor.id},
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Booking fee")
        self.assertNotContains(response, "Portfolio demo")
        self.assertNotContains(response, "NO REAL PAYMENT")
        self.assertContains(response, "Continue")
        self.assertContains(
            response,
            "Demo checkout · no payment will be processed.",
        )
        self.assertNotContains(response, "checkout.razorpay.com/v1/checkout.js")
        self.assertFalse(DoctorBooking.objects.filter(patient=self.customer).exists())
        self.assertFalse(BookingPayment.objects.exists())

        response = self.client.post(
            reverse("confirm_portfolio_demo_payment"),
            {"department_id": department.id, "staff_id": doctor.id},
            follow=True,
        )

        booking = DoctorBooking.objects.get(patient=self.customer)
        payment = BookingPayment.objects.get(booking=booking)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(booking.status, "pending")
        self.assertEqual(payment.status, "paid")
        self.assertTrue(payment.transaction_reference.startswith("DEMO-"))
        self.assertTrue(payment.receipt_number)
        self.assertContains(response, "Demo payment only. No money was collected.")
        self.assertFalse(Queue.objects.filter(booking=booking).exists())
        create_order_mock.assert_not_called()

    @override_settings(
        DEBUG=False,
        DEMO_PAYMENTS_ENABLED=True,
        RAZORPAY_ENABLED=False,
        RAZORPAY_TEST_MODE=True,
        RAZORPAY_KEY_ID="",
        RAZORPAY_KEY_SECRET="",
    )
    def test_portfolio_demo_payment_works_outside_debug_and_creates_receipt(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        payment_page = self.client.post(
            reverse("booking_fee"),
            {"department_id": department.id, "staff_id": doctor.id},
        )
        self.assertEqual(payment_page.status_code, 200)
        self.assertContains(payment_page, "Demo checkout")
        self.assertNotContains(
            payment_page,
            "checkout.razorpay.com/v1/checkout.js",
        )

        response = self.client.post(
            reverse("confirm_portfolio_demo_payment"),
            {"department_id": department.id, "staff_id": doctor.id},
            follow=True,
        )

        booking = DoctorBooking.objects.get(patient=self.customer)
        payment = BookingPayment.objects.get(booking=booking)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payment.status, "paid")
        self.assertTrue(payment.receipt_number)
        self.assertTrue(payment.transaction_reference.startswith("DEMO-"))
        self.assertContains(response, payment.receipt_number)
        self.assertFalse(Queue.objects.filter(booking=booking).exists())

    @override_settings(
        RAZORPAY_ENABLED=True,
        RAZORPAY_TEST_MODE=True,
        RAZORPAY_KEY_ID="rzp_live_key",
        RAZORPAY_KEY_SECRET="test_secret",
    )
    def test_local_checkout_rejects_live_razorpay_key(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        with patch("queue_app.views.create_order") as create_order_mock:
            response = self.client.post(
                reverse("booking_fee"),
                {"department_id": department.id, "staff_id": doctor.id},
            )

        self.assertEqual(response.status_code, 503)
        self.assertContains(
            response,
            "only accepts Razorpay Test Mode keys",
            status_code=503,
        )
        create_order_mock.assert_not_called()
        self.assertFalse(DoctorBooking.objects.filter(patient=self.customer).exists())

    @override_settings(
        RAZORPAY_ENABLED=True,
        RAZORPAY_TEST_MODE=True,
        RAZORPAY_KEY_ID="rzp_test_key",
        RAZORPAY_KEY_SECRET="test_secret",
    )
    def test_test_mode_shows_safe_razorpay_order_error(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        with patch(
            "queue_app.views.create_order",
            side_effect=PaymentGatewayError("Razorpay returned HTTP 401."),
        ):
            response = self.client.post(
                reverse("booking_fee"),
                {"department_id": department.id, "staff_id": doctor.id},
            )

        self.assertEqual(response.status_code, 503)
        self.assertContains(
            response,
            "Razorpay Test Mode error: Razorpay returned HTTP 401.",
            status_code=503,
        )
        self.assertFalse(DoctorBooking.objects.filter(patient=self.customer).exists())

    @override_settings(
        RAZORPAY_ENABLED=True,
        RAZORPAY_TEST_MODE=True,
        RAZORPAY_KEY_ID="rzp_test_key",
        RAZORPAY_KEY_SECRET="test_secret",
        RAZORPAY_WEBHOOK_SECRET="webhook_secret",
    )
    def test_unverified_payment_does_not_create_token_or_receipt(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        with patch(
            "queue_app.views.create_order",
            return_value={"id": "order_test_456", "amount": 10000, "currency": "INR"},
        ):
            self.client.post(
                reverse("booking_fee"),
                {"department_id": department.id, "staff_id": doctor.id},
            )

        booking = DoctorBooking.objects.get(patient=self.customer)
        payment = BookingPayment.objects.get(booking=booking)
        response = self.client.post(
            reverse("verify_booking_payment", args=[payment.id]),
            {
                "razorpay_order_id": "order_test_456",
                "razorpay_payment_id": "pay_forged",
                "razorpay_signature": "invalid-signature",
            },
        )

        payment.refresh_from_db()
        self.assertEqual(response.status_code, 400)
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.receipt_number, "")
        self.assertFalse(Queue.objects.exists())

    @override_settings(
        RAZORPAY_ENABLED=True,
        RAZORPAY_TEST_MODE=True,
        RAZORPAY_KEY_ID="rzp_test_key",
        RAZORPAY_KEY_SECRET="test_secret",
        RAZORPAY_WEBHOOK_SECRET="webhook_secret",
    )
    def test_authorized_but_uncaptured_payment_does_not_create_token(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        with patch(
            "queue_app.views.create_order",
            return_value={"id": "order_test_789", "amount": 10000, "currency": "INR"},
        ):
            self.client.post(
                reverse("booking_fee"),
                {"department_id": department.id, "staff_id": doctor.id},
            )

        booking = DoctorBooking.objects.get(patient=self.customer)
        payment = BookingPayment.objects.get(booking=booking)
        payment_id = "pay_authorized"
        signature = hmac.new(
            b"test_secret",
            b"order_test_789|pay_authorized",
            hashlib.sha256,
        ).hexdigest()
        with patch(
            "queue_app.views.fetch_payment",
            return_value={
                "id": payment_id,
                "order_id": "order_test_789",
                "amount": 10000,
                "currency": "INR",
                "status": "authorized",
                "method": "upi",
            },
        ), patch(
            "queue_app.views.capture_payment",
            return_value={"status": "authorized"},
        ):
            response = self.client.post(
                reverse("verify_booking_payment", args=[payment.id]),
                {
                    "razorpay_order_id": "order_test_789",
                    "razorpay_payment_id": payment_id,
                    "razorpay_signature": signature,
                },
            )

        payment.refresh_from_db()
        self.assertEqual(response.status_code, 202)
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.receipt_number, "")
        self.assertFalse(Queue.objects.exists())

    def test_hospital_flow_skips_service_selection(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        Department.objects.create(
            organization=hospital,
            name="Emergency",
        )

        response = self.client.get(
            reverse("organization_services", args=[hospital.id])
        )

        self.assertRedirects(response, reverse("organization", args=[hospital.id]))

    def test_generate_token_rejects_unpaid_doctor_request(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        response = self.client.post(
            reverse("generate_token"),
            {
                "department_id": department.id,
                "staff_id": doctor.id,
            },
            follow=True,
        )

        self.assertFalse(Queue.objects.filter(customer=self.customer).exists())
        self.assertRedirects(
            response,
            reverse("department_staff", args=[department.id]),
        )

    def test_legacy_token_endpoint_cannot_bypass_hospital_approval(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )

        response = self.client.post(
            reverse("generate_token"),
            {"department_id": department.id},
            follow=True,
        )

        self.assertFalse(Queue.objects.filter(customer=self.customer).exists())
        self.assertRedirects(
            response,
            reverse("department_staff", args=[department.id]),
        )

    @override_settings(
        RAZORPAY_ENABLED=True,
        RAZORPAY_TEST_MODE=True,
        RAZORPAY_KEY_ID="rzp_test_key",
        RAZORPAY_KEY_SECRET="test_secret",
        RAZORPAY_WEBHOOK_SECRET="webhook_secret",
    )
    def test_captured_payment_webhook_issues_only_one_token(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Anjali",
            role="Doctor",
        )

        with patch(
            "queue_app.views.create_order",
            return_value={"id": "order_webhook_1", "amount": 10000, "currency": "INR"},
        ):
            self.client.post(
                reverse("booking_fee"),
                {"department_id": department.id, "staff_id": doctor.id},
            )

        payment = BookingPayment.objects.get(booking__patient=self.customer)
        payload = json.dumps({
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_webhook_1",
                        "order_id": "order_webhook_1",
                        "amount": 10000,
                        "currency": "INR",
                        "status": "captured",
                        "method": "upi",
                    },
                },
            },
        })
        signature = hmac.new(
            b"webhook_secret",
            payload.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

        for _ in range(2):
            response = self.client.post(
                reverse("razorpay_webhook"),
                data=payload,
                content_type="application/json",
                HTTP_X_RAZORPAY_SIGNATURE=signature,
            )

        payment.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payment.status, "paid")
        self.assertTrue(payment.receipt_number)
        self.assertEqual(payment.booking.status, "pending")
        self.assertFalse(Queue.objects.filter(booking=payment.booking).exists())
        queue_entry = accept_booking_request(payment.booking_id)
        self.assertEqual(queue_entry.booking_id, payment.booking_id)
        self.assertEqual(Queue.objects.filter(booking=payment.booking).count(), 1)

    def test_queue_tracking_position_uses_token_number(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        service = Service.objects.create(
            organization=hospital,
            department=department,
            name="Consultation",
            average_service_time=10,
        )
        longer_service = Service.objects.create(
            organization=hospital,
            department=department,
            name="Specialist Consultation",
            average_service_time=20,
        )
        unrelated_service = Service.objects.create(
            organization=hospital,
            department=department,
            name="Other Doctor Consultation",
            average_service_time=40,
        )
        doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Queue",
            role="Doctor",
        )
        other_doctor = StaffMember.objects.create(
            department=department,
            name="Dr. Other",
            role="Doctor",
        )

        Queue.objects.create(
            token_number=1,
            customer=self.customer,
            service=unrelated_service,
            department=department,
            staff_member=other_doctor,
            status="serving",
        )
        Queue.objects.create(
            token_number=10,
            customer=self.customer,
            service=service,
            department=department,
            staff_member=doctor,
            status="serving",
        )
        Queue.objects.create(
            token_number=11,
            customer=self.customer,
            service=longer_service,
            department=department,
            staff_member=doctor,
            status="waiting",
        )
        target = Queue.objects.create(
            token_number=19,
            customer=self.customer,
            service=service,
            department=department,
            staff_member=doctor,
            status="waiting",
        )

        response = self.client.get(
            reverse("track_queue", args=[target.id])
        )

        self.assertEqual(response.context["people_ahead"], 18)
        self.assertEqual(response.context["estimated_wait"], 30)
        self.assertEqual(response.context["current_token"], 10)

        status_response = self.client.get(
            reverse("track_queue_status", args=[target.id])
        )
        self.assertEqual(status_response.json()["people_ahead"], 18)

    def test_staff_dashboard_shows_currently_served_token(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        service = Service.objects.create(
            organization=hospital,
            department=department,
            name="Consultation",
        )
        patient = Customer.objects.create(
            name="Waiting Patient",
            email="waiting@example.com",
            phone="9876543333",
            password=make_password("pass12345"),
        )
        current = Queue.objects.create(
            token_number=1,
            customer=patient,
            service=service,
            department=department,
            status="serving",
        )

        response = self.client.get(reverse("staff_dashboard"))

        self.assertContains(response, "Current Token")
        self.assertContains(response, str(current.token_number))

    def test_call_next_calls_selected_waiting_queue(self):
        hospital = Organization.objects.create(name="City Care Hospital")
        department = Department.objects.create(
            organization=hospital,
            name="Cardiology",
        )
        service = Service.objects.create(
            organization=hospital,
            department=department,
            name="Consultation",
        )
        first = Customer.objects.create(
            name="First Patient",
            email="first@example.com",
            phone="9876543334",
            password=make_password("pass12345"),
        )
        second = Customer.objects.create(
            name="Second Patient",
            email="second@example.com",
            phone="9876543335",
            password=make_password("pass12345"),
        )
        first_queue = Queue.objects.create(
            token_number=1,
            customer=first,
            service=service,
            department=department,
            status="waiting",
        )
        Queue.objects.create(
            token_number=2,
            customer=second,
            service=service,
            department=department,
            status="waiting",
        )

        response = self.client.post(
            reverse("call_next"),
            {"queue_id": first_queue.id},
            follow=True,
        )

        first_queue.refresh_from_db()
        self.assertEqual(first_queue.status, "serving")
        self.assertRedirects(response, reverse("staff_dashboard"))
