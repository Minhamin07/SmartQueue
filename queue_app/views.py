

from functools import wraps
from decimal import Decimal
import json
import uuid

from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout as auth_logout
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Max, Q, Sum
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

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
from .payment_gateway import (
    PaymentGatewayError,
    capture_payment,
    create_order,
    fetch_payment,
    verify_payment_signature,
    verify_webhook_signature,
)
from .booking_workflow import accept_booking_request

BOOKING_FEE = Decimal("100.00")
User = get_user_model()



def get_customer(request):
    customer_id = request.session.get("customer_id")

    if not customer_id:
        return None

    try:
        return Customer.objects.get(id=customer_id)
    except Customer.DoesNotExist:
        request.session.pop("customer_id", None)
        return None


def customer_login_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        customer = get_customer(request)

        if not customer:
            messages.warning(
                request,
                "Please log in to continue."
            )
            return redirect("login")

        request.customer = customer
        return view_func(request, *args, **kwargs)

    return wrapper


def hospital_staff_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("hospital_staff_login")

        try:
            staff_account = request.user.hospital_staff_account
        except HospitalStaffAccount.DoesNotExist:
            return redirect("hospital_staff_login")

        if (
            not staff_account.is_approved
            or not request.user.is_active
            or not staff_account.hospital.is_active
        ):
            auth_logout(request)
            messages.error(request, "Your hospital staff access is not active.")
            return redirect("hospital_staff_login")

        request.hospital_staff = staff_account
        return view_func(request, *args, **kwargs)

    return wrapper



def landing(request):
    customer = get_customer(request)

    return render(
        request,
        "queue_app/landing.html",
        {
            "customer": customer,
            "is_logged_in": customer is not None,
        },
    )



@customer_login_required
def home(request):
    customer = request.customer

    organizations = Organization.objects.filter(
        is_active=True
    ).order_by("name")

    # Get all tokens belonging to this patient,
    # including tokens booked on previous days.
    my_queues = Queue.objects.filter(
        customer=customer,
    ).select_related(
        "service",
        "department",
        "staff_member",
        "counter",
    ).order_by("-created_at")

    # Keep the latest active token for the tracking section.
    latest_queue = my_queues.filter(
        status__in=["waiting", "serving"],
    ).first()

    latest_queue_people_ahead = 0
    latest_queue_estimated_wait = 0

    if latest_queue:
        tracking_data = get_queue_tracking_data(latest_queue)
        latest_queue_people_ahead = tracking_data["people_ahead"]
        latest_queue_estimated_wait = tracking_data["estimated_wait"]

    context = {
        "customer": customer,
        "organizations": organizations,
        "my_queues": my_queues,
        "latest_queue": latest_queue,
        "latest_queue_people_ahead": latest_queue_people_ahead,
        "latest_queue_estimated_wait": latest_queue_estimated_wait,
    }

    return render(
        request,
        "queue_app/home.html",
        context,
    )


def register(request):
    if get_customer(request):
        return redirect("home")

    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        email = request.POST.get("email", "").strip().lower()
        phone = request.POST.get("phone", "").strip()
        password = request.POST.get("password", "")
        confirm_password = request.POST.get(
            "confirm_password", ""
        )

        if not all([name, email, phone, password, confirm_password]):
            messages.error(
                request,
                "Please fill in all fields."
            )

        elif password != confirm_password:
            messages.error(
                request,
                "Passwords do not match."
            )

        elif len(password) < 8:
            messages.error(
                request,
                "Password must contain at least 8 characters."
            )

        elif Customer.objects.filter(email__iexact=email).exists():
            messages.error(
                request,
                "An account with this email already exists."
            )

        else:
            Customer.objects.create(
                name=name,
                email=email,
                phone=phone,
                password=make_password(password),
            )

            messages.success(
                request,
                "Registration successful. Please log in."
            )

            return redirect("login")

    return render(
        request,
        "queue_app/register.html",
    )


def login_view(request):
    if get_customer(request):
        return redirect("home")

    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")

        customer = Customer.objects.filter(
            email__iexact=email
        ).first()

        if customer and check_password(password, customer.password):
            request.session.cycle_key()
            request.session["customer_id"] = customer.id

            messages.success(
                request,
                f"Welcome, {customer.name}!"
            )

            return redirect("home")

        # Support an older account if its password was stored
        # as plain text before password hashing was introduced.
        elif customer and customer.password == password:
            customer.password = make_password(password)
            customer.save(update_fields=["password"])

            request.session.cycle_key()
            request.session["customer_id"] = customer.id

            messages.success(
                request,
                f"Welcome, {customer.name}!"
            )

            return redirect("home")

        else:
            messages.error(
                request,
                "Invalid email or password."
            )

    return render(
        request,
        "queue_app/login.html",
    )


def hospital_staff_register(request):
    hospitals = Organization.objects.filter(is_active=True).order_by("name")

    if request.method == "POST":
        name = request.POST.get("name", "").strip()
        email = request.POST.get("email", "").strip().lower()
        phone = request.POST.get("phone", "").strip()
        password = request.POST.get("password", "")
        confirm_password = request.POST.get("confirm_password", "")
        hospital = Organization.objects.filter(
            id=request.POST.get("hospital_id"),
            is_active=True,
        ).first()

        error = None
        if not all([name, email, password, confirm_password, hospital]):
            error = "Complete all required fields and choose your hospital."
        elif password != confirm_password:
            error = "Passwords do not match."
        elif User.objects.filter(username__iexact=email).exists():
            error = "An account with this email already exists."
        else:
            try:
                validate_password(password)
            except ValidationError as validation_error:
                error = " ".join(validation_error.messages)

        if error:
            return render(
                request,
                "queue_app/hospital_staff_register.html",
                {"hospitals": hospitals, "error": error},
                status=400,
            )

        with transaction.atomic():
            user = User.objects.create_user(
                username=email,
                email=email,
                password=password,
                first_name=name,
                is_active=False,
            )
            HospitalStaffAccount.objects.create(
                user=user,
                hospital=hospital,
                phone=phone,
            )

        messages.success(
            request,
            "Registration received. An administrator must approve your hospital access before you can log in.",
        )
        return redirect("hospital_staff_login")

    return render(
        request,
        "queue_app/hospital_staff_register.html",
        {"hospitals": hospitals},
    )


def hospital_staff_login(request):
    if request.method == "POST":
        email = request.POST.get("email", "").strip().lower()
        password = request.POST.get("password", "")
        user = User.objects.filter(username__iexact=email).first()
        staff_account = None
        if user:
            staff_account = HospitalStaffAccount.objects.filter(
                user=user,
            ).select_related("hospital").first()

        if staff_account and not staff_account.is_approved:
            messages.warning(
                request,
                "Your registration is waiting for administrator approval.",
            )
        else:
            authenticated_user = authenticate(
                request,
                username=email,
                password=password,
            )
            if (
                authenticated_user
                and staff_account
                and staff_account.hospital.is_active
            ):
                login(request, authenticated_user)
                return redirect("hospital_staff_dashboard")
            messages.error(request, "Invalid hospital staff email or password.")

    return render(request, "queue_app/hospital_staff_login.html")


def hospital_staff_logout(request):
    auth_logout(request)
    return redirect("hospital_staff_login")


def logout_view(request):
    request.session.pop("customer_id", None)

    messages.success(
        request,
        "You have been logged out successfully."
    )

    return redirect("landing")


@customer_login_required
def hospitals(request):
    organizations = Organization.objects.filter(
        is_active=True,
    ).order_by("name")

    context = {
        "customer": request.customer,
        "organizations": organizations,
    }

    return render(
        request,
        "queue_app/organizations.html",
        context,
    )


@customer_login_required
def organization(request, organization_id):
    selected_organization = get_object_or_404(
        Organization,
        id=organization_id,
        is_active=True,
    )

    departments = Department.objects.filter(
        organization=selected_organization,
        is_active=True,
    ).order_by("name")

    context = {
        "customer": request.customer,
        "organization": selected_organization,
        "departments": departments,
    }

    return render(
        request,
        "queue_app/department.html",
        context,
    )


@customer_login_required
def department_list(request, organization_id):
    return organization(request, organization_id)


@customer_login_required
def organization_services(request, organization_id):
    return redirect("organization", organization_id=organization_id)


@customer_login_required
def department_services(request, department_id):
    return redirect("department_staff", department_id=department_id)


@customer_login_required
def service_staff(request, department_id, service_id):
    return redirect("department_staff", department_id=department_id)


@customer_login_required
def department_staff(request, department_id):
    selected_department = get_object_or_404(
        Department,
        id=department_id,
        is_active=True,
    )

    staff_members = StaffMember.objects.filter(
        department=selected_department,
        is_active=True,
    ).order_by("name")

    context = {
        "customer": request.customer,
        "organization": selected_department.organization,
        "department": selected_department,
        "staff_members": staff_members,
    }

    return render(
        request,
        "queue_app/staff.html",
        context,
    )


@customer_login_required
def staff_services(request, staff_id):
    selected_staff = get_object_or_404(
        StaffMember,
        id=staff_id,
        is_active=True,
    )
    return redirect(
        "department_staff",
        department_id=selected_staff.department_id,
    )


def get_or_create_queue_service(department):
    service = Service.objects.filter(
        organization=department.organization,
        department=department,
        is_active=True,
    ).order_by("id").first()
    if service is None:
        service = Service.objects.create(
            organization=department.organization,
            department=department,
            name="General Queue",
            description="Automatically assigned queue category",
            average_service_time=15,
        )
    return service


def booking_payment_context(payment, error=None):
    booking = payment.booking
    return {
        "customer": booking.patient,
        "department": booking.department,
        "staff": booking.doctor,
        "booking_fee": payment.amount,
        "payment": payment,
        "razorpay_key_id": settings.RAZORPAY_KEY_ID,
        "gateway_order_id": payment.gateway_order_id,
        "amount_paise": int(payment.amount * 100),
        "test_mode": settings.RAZORPAY_TEST_MODE,
        "error": error,
    }


def render_booking_status(request, booking):
    payment = booking.payments.filter(status__in=["paid", "refunded"]).order_by(
        "-created_at"
    ).first()
    queue_entry = Queue.objects.filter(booking=booking).first()
    return render(
        request,
        "queue_app/booking_pending.html",
        {
            "customer": request.customer,
            "booking": booking,
            "payment": payment,
            "queue": queue_entry,
        },
    )


def create_booking_record(customer, department, staff):
    service = get_or_create_queue_service(department)
    now = timezone.localtime()
    return DoctorBooking.objects.create(
        patient=customer,
        hospital=department.organization,
        department=department,
        doctor=staff,
        service=service,
        appointment_date=now.date(),
        appointment_time=now.time().replace(microsecond=0),
        consultation_fee=BOOKING_FEE,
        status="pending",
    )


@customer_login_required
@require_POST
def booking_fee(request):
    selected_department = get_object_or_404(
        Department,
        id=request.POST.get("department_id"),
        is_active=True,
    )
    selected_staff = get_object_or_404(
        StaffMember,
        id=request.POST.get("staff_id"),
        department=selected_department,
        is_active=True,
    )

    if not settings.RAZORPAY_ENABLED:
        if settings.DEMO_PAYMENTS_ENABLED:
            return render(
                request,
                "queue_app/booking_payment.html",
                {
                    "customer": request.customer,
                    "department": selected_department,
                    "staff": selected_staff,
                    "booking_fee": BOOKING_FEE,
                    "demo_mode": True,
                },
            )

        return render(
            request,
            "queue_app/booking_payment.html",
            {
                "customer": request.customer,
                "department": selected_department,
                "staff": selected_staff,
                "booking_fee": BOOKING_FEE,
                "gateway_error": "Online payment is not enabled.",
            },
            status=503,
        )

    if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
        return render(
            request,
            "queue_app/booking_payment.html",
            {
                "customer": request.customer,
                "department": selected_department,
                "staff": selected_staff,
                "booking_fee": BOOKING_FEE,
                "test_mode": settings.RAZORPAY_TEST_MODE,
                "gateway_error": (
                    "Razorpay Test Mode is not configured. Set "
                    "RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET to your "
                    "Test Mode credentials from the Razorpay Dashboard."
                ),
            },
            status=503,
        )

    if (
        settings.RAZORPAY_TEST_MODE
        and not settings.RAZORPAY_KEY_ID.startswith("rzp_test_")
    ):
        return render(
            request,
            "queue_app/booking_payment.html",
            {
                "customer": request.customer,
                "department": selected_department,
                "staff": selected_staff,
                "booking_fee": BOOKING_FEE,
                "test_mode": settings.RAZORPAY_TEST_MODE,
                "gateway_error": (
                    "Local checkout only accepts Razorpay Test Mode keys. "
                    "Use a Key ID starting with rzp_test_."
                ),
            },
            status=503,
        )

    try:
        with transaction.atomic():
            booking = create_booking_record(
                request.customer,
                selected_department,
                selected_staff,
            )
            gateway_order = create_order({
                "amount": int(BOOKING_FEE * 100),
                "currency": "INR",
                "receipt": f"SQ-BOOKING-{booking.pk}",
                "notes": {
                    "booking_id": str(booking.pk),
                    "patient_id": str(request.customer.pk),
                },
            })
            if (
                not gateway_order.get("id")
                or gateway_order.get("amount") != int(BOOKING_FEE * 100)
                or gateway_order.get("currency") != "INR"
            ):
                raise PaymentGatewayError("Razorpay returned an invalid order.")

            payment = BookingPayment.objects.create(
                booking=booking,
                amount=BOOKING_FEE,
                payment_method="upi",
                status="pending",
                gateway_order_id=gateway_order["id"],
            )
    except PaymentGatewayError as error:
        return render(
            request,
            "queue_app/booking_payment.html",
            {
                "customer": request.customer,
                "department": selected_department,
                "staff": selected_staff,
                "booking_fee": BOOKING_FEE,
                "test_mode": settings.RAZORPAY_TEST_MODE,
                "gateway_error": (
                    f"Razorpay Test Mode error: {error}"
                    if settings.RAZORPAY_TEST_MODE
                    else "Could not start online payment. Please try again."
                ),
            },
            status=503,
        )

    return render(
        request,
        "queue_app/booking_payment.html",
        booking_payment_context(payment),
    )


@customer_login_required
@require_POST
def confirm_portfolio_demo_payment(request):
    if (
        not settings.DEMO_PAYMENTS_ENABLED
        or settings.RAZORPAY_ENABLED
    ):
        return HttpResponseBadRequest(
            "Portfolio demo payments are currently unavailable."
        )

    selected_department = get_object_or_404(
        Department,
        id=request.POST.get("department_id"),
        is_active=True,
    )
    selected_staff = get_object_or_404(
        StaffMember,
        id=request.POST.get("staff_id"),
        department=selected_department,
        is_active=True,
    )

    with transaction.atomic():
        booking = create_booking_record(
            request.customer,
            selected_department,
            selected_staff,
        )
        payment = BookingPayment.objects.create(
            booking=booking,
            amount=BOOKING_FEE,
            payment_method="other",
            status="paid",
            transaction_reference=f"DEMO-{uuid.uuid4().hex[:12].upper()}",
        )

    return render_booking_status(request, booking)


@customer_login_required
def booking_status(request, booking_id):
    booking = get_object_or_404(
        DoctorBooking.objects.select_related(
            "patient",
            "hospital",
            "department",
            "doctor",
        ),
        id=booking_id,
        patient=request.customer,
    )
    return render_booking_status(request, booking)


@customer_login_required
@require_POST
def verify_booking_payment(request, payment_id):
    payment = get_object_or_404(
        BookingPayment.objects.select_related(
            "booking",
            "booking__patient",
            "booking__department",
            "booking__doctor",
            "booking__service",
        ),
        id=payment_id,
        booking__patient=request.customer,
    )
    order_id = request.POST.get("razorpay_order_id", "")
    gateway_payment_id = request.POST.get("razorpay_payment_id", "")
    signature = request.POST.get("razorpay_signature", "")

    if (
        order_id != payment.gateway_order_id
        or not verify_payment_signature(
            payment.gateway_order_id,
            gateway_payment_id,
            signature,
        )
    ):
        return render(
            request,
            "queue_app/booking_payment.html",
            booking_payment_context(payment, "Payment verification failed."),
            status=400,
        )

    if payment.status == "paid":
        return render_booking_status(request, payment.booking)

    try:
        gateway_payment = fetch_payment(gateway_payment_id)
        if (
            gateway_payment.get("order_id") != payment.gateway_order_id
            or gateway_payment.get("amount") != int(payment.amount * 100)
            or gateway_payment.get("currency") != "INR"
        ):
            return render(
                request,
                "queue_app/booking_payment.html",
                booking_payment_context(payment, "Payment details did not match this booking."),
                status=400,
            )

        if gateway_payment.get("status") == "authorized":
            capture_payment(gateway_payment_id, int(payment.amount * 100))
            gateway_payment = fetch_payment(gateway_payment_id)
        if gateway_payment.get("status") != "captured":
            return render(
                request,
                "queue_app/booking_payment.html",
                booking_payment_context(
                    payment,
                    "Payment is not captured yet. No token or receipt has been issued.",
                ),
                status=202,
            )

        payment = finalize_paid_booking(payment.pk, gateway_payment)
    except PaymentGatewayError:
        return render(
            request,
            "queue_app/booking_payment.html",
            booking_payment_context(
                payment,
                "Could not verify payment status. No token has been issued.",
            ),
            status=502,
        )

    messages.success(
        request,
        "Payment confirmed. Your request is waiting for hospital approval.",
    )
    return render_booking_status(request, payment.booking)


def finalize_paid_booking(payment_id, gateway_payment):
    with transaction.atomic():
        payment = BookingPayment.objects.select_for_update().select_related(
            "booking",
            "booking__patient",
            "booking__department",
            "booking__doctor",
            "booking__service",
        ).get(pk=payment_id)
        if payment.status == "paid":
            return payment

        if (
            gateway_payment.get("status") != "captured"
            or gateway_payment.get("order_id") != payment.gateway_order_id
            or gateway_payment.get("amount") != int(payment.amount * 100)
            or gateway_payment.get("currency") != "INR"
        ):
            raise PaymentGatewayError("Payment is not captured for this booking.")

        gateway_method = gateway_payment.get("method", "other")
        valid_methods = dict(BookingPayment.PAYMENT_METHOD_CHOICES)
        payment.status = "paid"
        payment.payment_method = (
            gateway_method if gateway_method in valid_methods else "other"
        )
        payment.transaction_reference = gateway_payment.get("id", "")
        payment.save(update_fields=[
            "status",
            "payment_method",
            "transaction_reference",
        ])

    return payment


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    signature = request.headers.get("X-Razorpay-Signature", "")
    if not verify_webhook_signature(request.body, signature):
        return HttpResponseBadRequest("Invalid webhook signature.")

    try:
        event = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return HttpResponseBadRequest("Invalid webhook payload.")

    if event.get("event") != "payment.captured":
        return HttpResponse(status=200)

    payment_data = (
        event.get("payload", {})
        .get("payment", {})
        .get("entity", {})
    )
    order_id = payment_data.get("order_id")
    payment = BookingPayment.objects.filter(
        gateway_order_id=order_id,
    ).first()
    if payment is None:
        return HttpResponse(status=200)

    try:
        finalize_paid_booking(payment.pk, payment_data)
    except PaymentGatewayError:
        return HttpResponse(status=500)
    return HttpResponse(status=200)


@customer_login_required
def department_counters(request, department_id, service_id=None):
    selected_department = get_object_or_404(
        Department,
        id=department_id,
        is_active=True,
    )

    selected_service = None

    if service_id is not None:
        selected_service = get_object_or_404(
            Service,
            id=service_id,
            department=selected_department,
            organization=selected_department.organization,
            is_active=True,
        )

    counters = Counter.objects.filter(
        organization=selected_department.organization,
        is_active=True,
    ).order_by("counter_number")

    context = {
        "customer": request.customer,
        "organization": selected_department.organization,
        "department": selected_department,
        "service": selected_service,
        "counters": counters,
    }

    return render(
        request,
        "queue_app/counters.html",
        context,
    )


@customer_login_required
@require_POST
def generate_token(request):
    department_id = request.POST.get("department_id")
    messages.warning(
        request,
        "A token is issued only after the hospital approves your paid request.",
    )
    if department_id and Department.objects.filter(
        id=department_id,
        is_active=True,
    ).exists():
        return redirect("department_staff", department_id=department_id)
    return redirect("home")


def get_queue_tracking_data(queue_entry):
    today = timezone.localdate()

    today_queues = Queue.objects.filter(
        created_at__date=today,
    )

    if queue_entry.staff_member_id:
        queue_scope = today_queues.filter(
            department_id=queue_entry.department_id,
            staff_member_id=queue_entry.staff_member_id,
        )
    elif queue_entry.counter_id:
        queue_scope = today_queues.filter(
            department_id=queue_entry.department_id,
            counter_id=queue_entry.counter_id,
        )
    elif queue_entry.department_id:
        queue_scope = today_queues.filter(
            department_id=queue_entry.department_id,
        )
    else:
        queue_scope = today_queues.filter(
            service_id=queue_entry.service_id,
        )

    queue_position = Q(created_at__lt=queue_entry.created_at) | Q(
        created_at=queue_entry.created_at,
        id__lt=queue_entry.id,
    )

    queue_status_counts = queue_scope.aggregate(
        waiting=Count("id", filter=Q(status="waiting")),
        serving=Count("id", filter=Q(status="serving")),
        completed=Count("id", filter=Q(status="completed")),
        cancelled=Count("id", filter=Q(status="cancelled")),
        skipped=Count("id", filter=Q(status="skipped")),
    )
    earlier_active_queues = queue_scope.filter(
        queue_position,
        status__in=["waiting", "serving"],
    )
    people_ahead = (
        max(queue_entry.token_number - 1, 0)
        if queue_entry.status == "waiting"
        else 0
    )
    estimated_wait = (
        earlier_active_queues.aggregate(
            total=Sum("service__average_service_time"),
        )["total"]
        or 0
    ) if queue_entry.status == "waiting" else 0
    current_token = queue_scope.filter(
        status="serving",
    ).order_by("created_at", "id").values_list(
        "token_number",
        flat=True,
    ).first()

    return {
        "people_ahead": people_ahead,
        "current_token": current_token,
        "estimated_wait": estimated_wait,
        "queue_status_data": {
            "labels": ["Waiting", "Serving", "Completed", "Cancelled", "Skipped"],
            "values": [
                queue_status_counts["waiting"],
                queue_status_counts["serving"],
                queue_status_counts["completed"],
                queue_status_counts["cancelled"],
                queue_status_counts["skipped"],
            ],
        },
    }


@customer_login_required
def track_queue(request, queue_id):
    queue_entry = get_object_or_404(
        Queue.objects.select_related(
            "service",
            "department",
            "staff_member",
            "counter",
        ),
        id=queue_id,
        customer=request.customer,
    )

    tracking_data = get_queue_tracking_data(queue_entry)

    context = {
        "customer": request.customer,
        "queue": queue_entry,
        **tracking_data,
    }

    return render(
        request,
        "queue_app/track_queue.html",
        context,
    )


@customer_login_required
def track_queue_status(request, queue_id):
    queue_entry = get_object_or_404(
        Queue.objects.select_related("service"),
        id=queue_id,
        customer=request.customer,
    )
    tracking_data = get_queue_tracking_data(queue_entry)

    return JsonResponse({
        "status": queue_entry.status,
        "updated_at": timezone.localtime().isoformat(),
        **tracking_data,
    })


@customer_login_required
def queue_status(request):
    today = timezone.localdate()

    queues = Queue.objects.filter(
        status__in=["waiting", "serving"],
        created_at__date=today,
    ).select_related(
        "service",
    ).order_by("created_at")

    data = [
        {
            "token_number": queue.token_number,
            "service": queue.service.name,
            "status": queue.status,
        }
        for queue in queues
    ]

    return JsonResponse({
        "queues": data,
    })


@customer_login_required
def queue_management(request):
    selected_status = request.GET.get("status", "").strip()

    queues = Queue.objects.select_related(
        "customer",
        "service",
        "department",
        "staff_member",
        "counter",
    ).order_by("created_at")

    valid_statuses = {
        "waiting",
        "serving",
        "completed",
        "cancelled",
        "skipped",
    }

    if selected_status in valid_statuses:
        queues = queues.filter(status=selected_status)

    context = {
        "customer": request.customer,
        "queues": queues,
        "selected_status": selected_status,
    }

    return render(
        request,
        "queue_app/queue_management.html",
        context,
    )


@customer_login_required
@require_POST
def serve_queue(request, queue_id):
    queue_entry = get_object_or_404(
        Queue,
        id=queue_id,
    )

    if queue_entry.status != "waiting":
        messages.warning(
            request,
            "Only waiting tokens can be called."
        )
    else:
        queue_entry.status = "serving"
        queue_entry.save(update_fields=["status"])

        messages.success(
            request,
            f"Token {queue_entry.token_number} is now being served."
        )

    return redirect("queue_management")


@customer_login_required
@require_POST
def complete_queue(request, queue_id):
    queue_entry = get_object_or_404(
        Queue,
        id=queue_id,
    )

    if queue_entry.status != "serving":
        messages.warning(
            request,
            "Only a token currently being served can be completed."
        )
    else:
        queue_entry.status = "completed"
        queue_entry.save(update_fields=["status"])

        messages.success(
            request,
            f"Token {queue_entry.token_number} has been completed."
        )

    return redirect("queue_management")


@customer_login_required
@require_POST
def skip_queue(request, queue_id):
    queue_entry = get_object_or_404(
        Queue,
        id=queue_id,
    )

    if queue_entry.status not in ["waiting", "serving"]:
        messages.warning(
            request,
            "This token cannot be skipped."
        )
    else:
        queue_entry.status = "skipped"
        queue_entry.save(update_fields=["status"])

        messages.success(
            request,
            f"Token {queue_entry.token_number} has been skipped."
        )

    return redirect("queue_management")


@customer_login_required
def staff_dashboard(request):
    today = timezone.localdate()

    today_queues = Queue.objects.filter(
        created_at__date=today,
    ).select_related(
        "customer",
        "service",
        "department",
        "staff_member",
        "counter",
    )

    total_queues = today_queues.count()

    waiting_queues = today_queues.filter(
        status="waiting"
    ).order_by("created_at")

    serving_queues = today_queues.filter(
        status="serving"
    ).order_by("created_at")
    serving_queue = serving_queues.first()

    completed_count = today_queues.filter(
        status="completed"
    ).count()

    context = {
        "customer": request.customer,
        "total_queues": total_queues,
        "waiting_count": waiting_queues.count(),
        "serving_count": serving_queues.count(),
        "completed_count": completed_count,
        "waiting_queues": waiting_queues,
        "serving_queue": serving_queue,
        "serving_queues": serving_queues,
    }

    return render(
        request,
        "queue_app/staff_dashboard.html",
        context,
    )


@customer_login_required
@require_POST
def call_next(request):
    today = timezone.localdate()

    with transaction.atomic():
        next_queue = (
            Queue.objects.select_for_update()
            .filter(
                status="waiting",
                created_at__date=today,
            )
            .order_by("created_at")
            .first()
        )

        if next_queue:
            next_queue.status = "serving"
            next_queue.save(update_fields=["status"])

            token_number = next_queue.token_number
        else:
            token_number = None

    if token_number is not None:
        messages.success(
            request,
            f"Token {token_number} has been called."
        )
    else:
        messages.info(
            request,
            "There are no waiting tokens."
        )

    return redirect("staff_dashboard")


@hospital_staff_required
def hospital_staff_dashboard(request):
    staff_account = request.hospital_staff
    hospital = staff_account.hospital
    pending_bookings = DoctorBooking.objects.filter(
        hospital=hospital,
        status="pending",
        payments__status="paid",
        payments__receipt_number__gt="",
    ).select_related(
        "patient",
        "department",
        "doctor",
    ).prefetch_related("payments").distinct().order_by("created_at")
    booking_requests = []
    for booking in pending_bookings:
        payment = next(
            (item for item in booking.payments.all() if item.status == "paid"),
            None,
        )
        if payment:
            booking_requests.append({"booking": booking, "payment": payment})
    today = timezone.localdate()
    queues = Queue.objects.filter(
        department__organization=hospital,
        created_at__date=today,
    ).select_related(
        "customer",
        "department",
        "staff_member",
        "booking",
    ).order_by("created_at")

    return render(
        request,
        "queue_app/hospital_staff_dashboard.html",
        {
            "staff_account": staff_account,
            "hospital": hospital,
            "booking_requests": booking_requests,
            "queues": queues,
        },
    )


@hospital_staff_required
@require_POST
def hospital_staff_accept_booking(request, booking_id):
    booking = get_object_or_404(
        DoctorBooking,
        id=booking_id,
        hospital=request.hospital_staff.hospital,
    )
    queue_entry = accept_booking_request(booking.pk)
    if queue_entry:
        messages.success(
            request,
            f"Request accepted. Token #{queue_entry.token_number} was issued.",
        )
    else:
        messages.error(
            request,
            "This request cannot be accepted until a payment receipt is recorded.",
        )
    return redirect("hospital_staff_dashboard")
