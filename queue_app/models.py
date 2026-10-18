
from django.conf import settings
from django.db import models
from django.utils import timezone


# =====================================================
# HOSPITAL
# Organization is retained internally for compatibility
# with your existing database and views.
# =====================================================

class Organization(models.Model):
    name = models.CharField(max_length=150)
    address = models.CharField(max_length=250, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Hospital"
        verbose_name_plural = "Hospitals"


class HospitalStaffAccount(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="hospital_staff_account",
    )
    hospital = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="staff_accounts",
    )
    phone = models.CharField(max_length=20, blank=True)
    is_approved = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["hospital__name", "user__email"]

    def __str__(self):
        return f"{self.user.get_full_name()} - {self.hospital.name}"


# =====================================================
# DEPARTMENT
# =====================================================

class Department(models.Model):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="departments",
    )
    name = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.organization.name} - {self.name}"


# =====================================================
# DOCTORS AND HOSPITAL STAFF
# =====================================================

class StaffMember(models.Model):
    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name="staff_members",
    )
    name = models.CharField(max_length=150)
    role = models.CharField(max_length=100, default="Doctor")
    specialization = models.CharField(max_length=150, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.name} - {self.role}"


# =====================================================
# HOSPITAL SERVICES
# =====================================================

class Service(models.Model):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="services",
        null=True,
        blank=True,
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name="services",
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    average_service_time = models.PositiveIntegerField(
        help_text="Average service time in minutes",
        default=15,
    )
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


# =====================================================
# PATIENT
# Keep custom session-based authentication compatible.
# =====================================================

class Customer(models.Model):
    name = models.CharField(max_length=100)
    email = models.EmailField(unique=True)
    phone = models.CharField(max_length=15)
    password = models.CharField(max_length=128)

    def __str__(self):
        return f"{self.name} ({self.email})"


# =====================================================
# HOSPITAL COUNTER
# =====================================================

class Counter(models.Model):
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="counters",
        null=True,
        blank=True,
    )
    name = models.CharField(max_length=100)
    counter_number = models.PositiveIntegerField()
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "counter_number"],
                name="unique_counter_number_per_organization",
            )
        ]
        ordering = ["counter_number"]

    def __str__(self):
        if self.organization:
            return (
                f"{self.organization.name} - "
                f"Counter {self.counter_number}: {self.name}"
            )
        return f"Counter {self.counter_number}: {self.name}"


# =====================================================
# PATIENT QUEUE
# =====================================================

class Queue(models.Model):
    STATUS_CHOICES = [
        ("waiting", "Waiting"),
        ("serving", "Serving"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
        ("skipped", "Skipped"),
    ]

    token_number = models.PositiveIntegerField()

    customer = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="queue_entries",
    )
    service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name="queue_entries",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="queue_entries",
    )
    staff_member = models.ForeignKey(
        StaffMember,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="queue_entries",
    )
    counter = models.ForeignKey(
        Counter,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="queue_entries",
    )
    booking = models.OneToOneField(
        "DoctorBooking",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="queue_entry",
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="waiting",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Token {self.token_number}"


# =====================================================
# DOCTOR APPOINTMENTS
# =====================================================

class DoctorBooking(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("accepted", "Accepted"),
        ("rejected", "Rejected"),
        ("completed", "Completed"),
        ("cancelled", "Cancelled"),
    ]

    patient = models.ForeignKey(
        Customer,
        on_delete=models.CASCADE,
        related_name="doctor_bookings",
    )
    hospital = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="doctor_bookings",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.CASCADE,
        related_name="doctor_bookings",
    )
    doctor = models.ForeignKey(
        StaffMember,
        on_delete=models.PROTECT,
        related_name="doctor_bookings",
    )
    service = models.ForeignKey(
        Service,
        on_delete=models.PROTECT,
        related_name="doctor_bookings",
    )

    appointment_date = models.DateField()
    appointment_time = models.TimeField()

    consultation_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=0,
    )

    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default="pending",
    )

    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["appointment_date", "appointment_time"]

    def __str__(self):
        return (
            f"Booking #{self.pk}: {self.patient.name} - "
            f"{self.doctor.name}"
        )


# =====================================================
# APPOINTMENT PAYMENT AND RECEIPT RECORDS
# This model stores records; it does not process real
# payments through a payment gateway.
# =====================================================

class BookingPayment(models.Model):
    PAYMENT_METHOD_CHOICES = [
        ("upi", "UPI"),
        ("card", "Debit / Credit Card"),
        ("netbanking", "Netbanking"),
        ("wallet", "Wallet"),
        ("cash", "Cash"),
        ("other", "Other Online Payment"),
    ]

    PAYMENT_STATUS_CHOICES = [
        ("pending", "Pending"),
        ("paid", "Paid"),
        ("failed", "Failed"),
        ("refunded", "Refunded"),
    ]

    booking = models.ForeignKey(
        DoctorBooking,
        on_delete=models.CASCADE,
        related_name="payments",
    )

    receipt_number = models.CharField(
        max_length=30,
        unique=True,
        blank=True,
    )

    amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
    )

    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHOD_CHOICES,
    )

    status = models.CharField(
        max_length=20,
        choices=PAYMENT_STATUS_CHOICES,
        default="pending",
    )

    transaction_reference = models.CharField(
        max_length=100,
        blank=True,
    )
    gateway_order_id = models.CharField(
        max_length=100,
        blank=True,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    def save(self, *args, **kwargs):
        if self.status == "paid" and self.paid_at is None:
            self.paid_at = timezone.now()

        update_fields = kwargs.get("update_fields")
        if update_fields is not None and self.status == "paid":
            kwargs["update_fields"] = set(update_fields) | {"paid_at"}

        super().save(*args, **kwargs)

        if self.status == "paid" and not self.receipt_number:
            self.receipt_number = f"SQ-{self.pk:06d}"
            super().save(update_fields=["receipt_number"])

    def __str__(self):
        return (
            f"{self.receipt_number or 'Receipt pending'} - "
            f"{self.booking.patient.name}"
        )
