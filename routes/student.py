from datetime import date
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import current_user
from sqlalchemy import or_
from werkzeug.security import generate_password_hash, check_password_hash
from decorators import role_required
from models import db, Course, Exam, Slot, Booking
from routes.admin import EXAM_TYPES

student_bp = Blueprint("student", __name__, url_prefix="/student")


# ---------------- helper rules ----------------
def booking_open(exam):
    """Booking is allowed only when admin opened it AND today is inside the booking window."""
    today = date.today()
    return exam.status == "Booking Open" and exam.booking_start <= today <= exam.booking_end


def can_cancel(booking):
    """A booking can be cancelled until the exam's booking deadline."""
    return booking.status == "Booked" and date.today() <= booking.exam.booking_end


def active_booking(exam_id):
    """The student's current booking for this exam (cancelled ones do not count)."""
    return Booking.query.filter(Booking.student_id == current_user.id,
                                Booking.exam_id == exam_id,
                                Booking.status.in_(["Booked", "Completed"])).first()


# ---------------- Dashboard ----------------
@student_bp.route("/dashboard")
@role_required("student")
def dashboard():
    today = date.today()
    open_exams = [e for e in Exam.query.filter_by(status="Booking Open") if booking_open(e)]
    open_ids = [e.id for e in open_exams]
    available_slots = Slot.query.filter(Slot.exam_id.in_(open_ids), Slot.status == "Available",
                                        Slot.available_seats > 0, Slot.date >= today).count() if open_ids else 0

    my_bookings = Booking.query.filter_by(student_id=current_user.id) \
                               .order_by(Booking.booking_date.desc()).all()
    upcoming = sorted([b for b in my_bookings if b.status == "Booked" and b.slot.date >= today],
                      key=lambda b: (b.slot.date, b.slot.start_time))
    results = [b for b in my_bookings if b.evaluation and b.evaluation.published]
    booked_ids = {b.exam_id for b in my_bookings if b.status in ("Booked", "Completed")}
    return render_template("student/dashboard.html", open_exams=open_exams,
                           available_slots=available_slots, upcoming=upcoming,
                           results=results, booked_ids=booked_ids)


# ---------------- Browse and search exams ----------------
@student_bp.route("/exams")
@role_required("student")
def exams():
    q = request.args.get("q", "").strip()
    exam_type = request.args.get("type", "")
    course_id = request.args.get("course", type=int)

    query = Exam.query.join(Course).filter(Exam.status != "Draft")
    if q:
        like = f"%{q}%"
        query = query.filter(or_(Exam.name.ilike(like), Course.code.ilike(like), Course.name.ilike(like)))
    if exam_type:
        query = query.filter(Exam.exam_type == exam_type)
    if course_id:
        query = query.filter(Exam.course_id == course_id)

    booked_ids = {b.exam_id for b in Booking.query.filter(
        Booking.student_id == current_user.id, Booking.status.in_(["Booked", "Completed"]))}
    return render_template("student/exams.html", exams=query.order_by(Exam.booking_start).all(),
                           courses=Course.query.order_by(Course.code).all(), types=EXAM_TYPES,
                           q=q, exam_type=exam_type, course_id=course_id,
                           booked_ids=booked_ids, booking_open=booking_open)


@student_bp.route("/exams/<int:exam_id>/slots")
@role_required("student")
def exam_slots(exam_id):
    exam = db.session.get(Exam, exam_id) or abort(404)
    if exam.status == "Draft":
        abort(404)
    slots = Slot.query.filter(Slot.exam_id == exam.id, Slot.status != "Cancelled",
                              Slot.date >= date.today()).order_by(Slot.date, Slot.start_time).all()
    return render_template("student/exam_slots.html", exam=exam, slots=slots,
                           can_book=booking_open(exam), my_booking=active_booking(exam.id))


# ---------------- Book and cancel ----------------
@student_bp.route("/slots/<int:slot_id>/book", methods=["POST"])
@role_required("student")
def book(slot_id):
    slot = db.session.get(Slot, slot_id) or abort(404)
    exam = slot.exam
    back = redirect(url_for("student.exam_slots", exam_id=exam.id))

    if not booking_open(exam):
        flash("Booking is not open for this examination.", "danger")
    elif slot.status != "Available" or slot.available_seats <= 0:
        flash("This slot is full.", "danger")
    elif slot.date < date.today():
        flash("This slot is in the past.", "danger")
    elif active_booking(exam.id):
        flash("You already have a booking for this examination.", "danger")
    else:
        db.session.add(Booking(student_id=current_user.id, slot_id=slot.id,
                               exam_id=exam.id, status="Booked"))
        slot.available_seats -= 1
        if slot.available_seats == 0:
            slot.status = "Full"                  # slot closes automatically at capacity
        db.session.commit()
        flash("Slot booked.", "success")
        return redirect(url_for("student.bookings"))
    return back


@student_bp.route("/bookings")
@role_required("student")
def bookings():
    mine = Booking.query.filter_by(student_id=current_user.id) \
                        .order_by(Booking.booking_date.desc()).all()
    return render_template("student/bookings.html", bookings=mine, can_cancel=can_cancel)


@student_bp.route("/bookings/<int:booking_id>/cancel", methods=["POST"])
@role_required("student")
def cancel(booking_id):
    booking = db.session.get(Booking, booking_id) or abort(404)
    if booking.student_id != current_user.id:     # only your own bookings
        abort(403)
    if not can_cancel(booking):
        flash("This booking can no longer be cancelled.", "danger")
    else:
        booking.status = "Cancelled"              # kept in history, never deleted
        slot = booking.slot
        slot.available_seats += 1
        if slot.status == "Full":
            slot.status = "Available"
        db.session.commit()
        flash("Booking cancelled.", "success")
    return redirect(url_for("student.bookings"))


# ---------------- Results ----------------
@student_bp.route("/results")
@role_required("student")
def results():
    mine = Booking.query.filter_by(student_id=current_user.id).order_by(Booking.booking_date.desc()).all()
    published = [b for b in mine if b.evaluation and b.evaluation.published]
    return render_template("student/results.html", bookings=published)


@student_bp.route("/results/<int:booking_id>")
@role_required("student")
def result_detail(booking_id):
    booking = db.session.get(Booking, booking_id) or abort(404)
    if booking.student_id != current_user.id:
        abort(403)
    if not (booking.evaluation and booking.evaluation.published):
        abort(404)
    return render_template("student/result_detail.html", booking=booking, evaluation=booking.evaluation)


# ---------------- Profile ----------------
@student_bp.route("/profile", methods=["GET", "POST"])
@role_required("student")
def profile():
    if request.method == "POST":
        name = request.form["name"].strip()
        new_password = request.form.get("new_password", "")
        if not name:
            flash("Name is required.", "danger")
        elif new_password and not check_password_hash(current_user.password_hash,
                                                      request.form.get("current_password", "")):
            flash("Current password is wrong.", "danger")
        elif new_password and len(new_password) < 6:
            flash("New password needs at least 6 characters.", "danger")
        else:
            current_user.name = name
            current_user.contact = request.form.get("contact", "").strip()
            current_user.department = request.form.get("department", "").strip()
            if new_password:
                current_user.password_hash = generate_password_hash(new_password)
            db.session.commit()
            flash("Profile updated.", "success")
            return redirect(url_for("student.profile"))
    return render_template("student/profile.html")
