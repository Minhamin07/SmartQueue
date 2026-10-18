from django.db import transaction
from django.db.models import Max

from .models import BookingPayment, DoctorBooking, Queue


@transaction.atomic
def accept_booking_request(booking_id):
    booking = DoctorBooking.objects.select_for_update().select_related(
        "patient",
        "service",
        "department",
        "doctor",
    ).get(pk=booking_id)

    existing_queue = Queue.objects.filter(booking=booking).first()
    if existing_queue:
        return existing_queue

    if booking.status != "pending":
        return None

    has_paid_receipt = BookingPayment.objects.filter(
        booking=booking,
        status="paid",
        receipt_number__gt="",
    ).exists()
    if not has_paid_receipt:
        return None

    last_token = Queue.objects.select_for_update().aggregate(
        maximum=Max("token_number")
    )["maximum"]
    queue_entry = Queue.objects.create(
        booking=booking,
        token_number=(last_token or 0) + 1,
        customer=booking.patient,
        service=booking.service,
        department=booking.department,
        staff_member=booking.doctor,
        status="waiting",
    )

    booking.status = "accepted"
    booking.save(update_fields=["status", "updated_at"])
    return queue_entry
