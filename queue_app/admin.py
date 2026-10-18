from django.contrib import admin
from django.contrib import messages
from .models import (
    Organization, Department, StaffMember,
    Service, Customer, Counter, Queue, DoctorBooking,
    BookingPayment, HospitalStaffAccount,
)
from .booking_workflow import accept_booking_request


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ("name", "address", "is_active")
    list_filter = ("is_active",)
    search_fields = ("name", "address")


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "is_active")
    list_filter = ("organization", "is_active")
    search_fields = ("name", "organization__name")


@admin.register(StaffMember)
class StaffMemberAdmin(admin.ModelAdmin):
    list_display = ("name", "department", "role", "is_active")
    list_filter = ("department", "is_active")
    search_fields = ("name", "specialization")


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    list_display = (
        "name", "organization", "department",
        "average_service_time", "is_active"
    )
    list_filter = ("organization", "department", "is_active")
    search_fields = ("name",)


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "phone")
    search_fields = ("name", "email")


@admin.register(Counter)
class CounterAdmin(admin.ModelAdmin):
    list_display = ("name", "counter_number", "organization", "is_active")
    list_filter = ("organization", "is_active")
    search_fields = ("name", "organization__name")


@admin.register(Queue)
class QueueAdmin(admin.ModelAdmin):
    list_display = (
        "token_number", "customer", "booking", "service", "department",
        "staff_member", "counter", "status", "created_at"
    )
    list_filter = ("status", "service", "department")
    search_fields = ("customer__name", "service__name")


@admin.register(DoctorBooking)
class DoctorBookingAdmin(admin.ModelAdmin):
    list_display = (
        "id", "patient", "hospital", "department", "doctor",
        "consultation_fee", "status", "created_at",
    )
    list_filter = ("status", "hospital", "department")
    search_fields = (
        "patient__name", "patient__email", "doctor__name",
        "hospital__name",
    )
    readonly_fields = ("status", "created_at", "updated_at")
    actions = ("accept_paid_requests",)

    @admin.action(description="Accept paid requests and issue queue tokens")
    def accept_paid_requests(self, request, queryset):
        accepted_count = 0
        for booking_id in queryset.filter(status="pending").values_list(
            "id",
            flat=True,
        ):
            if accept_booking_request(booking_id):
                accepted_count += 1

        self.message_user(
            request,
            f"Accepted {accepted_count} paid booking request(s).",
            messages.SUCCESS,
        )


@admin.register(BookingPayment)
class BookingPaymentAdmin(admin.ModelAdmin):
    list_display = (
        "receipt_number", "booking", "amount", "payment_method",
        "status", "gateway_order_id", "paid_at",
    )
    list_filter = ("status", "payment_method")
    search_fields = (
        "receipt_number", "transaction_reference",
        "booking__patient__name", "gateway_order_id",
    )
    readonly_fields = (
        "booking", "receipt_number", "amount", "payment_method",
        "status", "transaction_reference", "gateway_order_id",
        "created_at", "paid_at",
    )


@admin.register(HospitalStaffAccount)
class HospitalStaffAccountAdmin(admin.ModelAdmin):
    list_display = ("user", "hospital", "phone", "is_approved", "created_at")
    list_filter = ("hospital", "is_approved")
    search_fields = (
        "user__username",
        "user__email",
        "user__first_name",
        "hospital__name",
    )
    readonly_fields = ("user", "hospital", "phone", "created_at", "is_approved")
    actions = ("approve_staff_accounts",)

    @admin.action(description="Approve selected hospital staff accounts")
    def approve_staff_accounts(self, request, queryset):
        approved_count = 0
        for staff_account in queryset.select_related("user"):
            staff_account.is_approved = True
            staff_account.save(update_fields=["is_approved"])
            if not staff_account.user.is_active:
                staff_account.user.is_active = True
                staff_account.user.save(update_fields=["is_active"])
            approved_count += 1

        self.message_user(
            request,
            f"Approved {approved_count} hospital staff account(s).",
            messages.SUCCESS,
        )
