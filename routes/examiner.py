from datetime import date, datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from flask_login import current_user
from decorators import role_required
from models import db, Exam, ExamExaminer, Slot, Booking, Evaluation, EvaluationScore

examiner_bp = Blueprint("examiner", __name__, url_prefix="/examiner")


# ---------------- helper rules ----------------
def slot_creation_open(exam):
    """Slots can be created only while admin has opened it AND today is inside the window."""
    today = date.today()
    return exam.status == "Slot Creation" and exam.slot_create_start <= today <= exam.slot_create_end


def slots_editable(exam):
    """Slots can be changed or removed only before booking starts."""
    return exam.status in ("Draft", "Slot Creation") and date.today() < exam.booking_start


def get_assigned_exam(exam_id):
    exam = db.session.get(Exam, exam_id) or abort(404)
    assigned = ExamExaminer.query.filter_by(exam_id=exam.id, examiner_id=current_user.id).first()
    if not assigned:
        abort(403)
    return exam


def get_my_slot(slot_id):
    slot = db.session.get(Slot, slot_id) or abort(404)
    if slot.examiner_id != current_user.id:
        abort(403)
    return slot


def read_slot_form(data):
    """Returns ((date, start, end, capacity), None) or (None, error message)."""
    try:
        slot_date = datetime.strptime(data["date"], "%Y-%m-%d").date()
        start = datetime.strptime(data["start_time"], "%H:%M").time()
        end = datetime.strptime(data["end_time"], "%H:%M").time()
        capacity = int(data["capacity"])
    except (ValueError, KeyError):
        return None, "Fill every field with valid values."
    if slot_date < date.today():
        return None, "Slot date cannot be in the past."
    if end <= start:
        return None, "End time must be after start time."
    if capacity < 1:
        return None, "Capacity must be at least 1."
    return (slot_date, start, end, capacity), None


def overlaps(slot_date, start, end, ignore_id=None):
    """True if this examiner already has a slot that clashes with this time."""
    query = Slot.query.filter(Slot.examiner_id == current_user.id, Slot.date == slot_date,
                              Slot.status != "Cancelled",
                              Slot.start_time < end, Slot.end_time > start)
    if ignore_id:
        query = query.filter(Slot.id != ignore_id)
    return query.first() is not None


# ---------------- Dashboard ----------------
@examiner_bp.route("/dashboard")
@role_required("examiner")
def dashboard():
    uid = current_user.id
    exams = [a.exam for a in ExamExaminer.query.filter_by(examiner_id=uid)]
    my_slots = Slot.query.filter_by(examiner_id=uid).order_by(Slot.date, Slot.start_time).all()
    my_bookings = Booking.query.join(Slot).filter(Slot.examiner_id == uid)
    booked_students = my_bookings.filter(Booking.status.in_(["Booked", "Completed"])).count()
    pending = my_bookings.filter(Booking.status == "Booked").all()
    return render_template("examiner/dashboard.html", exams=exams, slots=my_slots,
                           booked_students=booked_students, pending=pending,
                           slot_creation_open=slot_creation_open)


# ---------------- Slots ----------------
@examiner_bp.route("/exams/<int:exam_id>/slots", methods=["GET", "POST"])
@role_required("examiner")
def exam_slots(exam_id):
    exam = get_assigned_exam(exam_id)

    if request.method == "POST":
        if not slot_creation_open(exam):
            flash("Slot creation is not open for this examination right now.", "danger")
        else:
            values, error = read_slot_form(request.form)
            if error:
                flash(error, "danger")
            elif overlaps(values[0], values[1], values[2]):
                flash("You already have a slot at that time.", "danger")
            else:
                slot_date, start, end, capacity = values
                db.session.add(Slot(exam_id=exam.id, examiner_id=current_user.id, date=slot_date,
                                    start_time=start, end_time=end, capacity=capacity,
                                    available_seats=capacity, status="Available"))
                db.session.commit()
                flash("Slot created.", "success")
        return redirect(url_for("examiner.exam_slots", exam_id=exam.id))

    slots = Slot.query.filter_by(exam_id=exam.id, examiner_id=current_user.id) \
                      .order_by(Slot.date, Slot.start_time).all()
    return render_template("examiner/slots.html", exam=exam, slots=slots,
                           can_create=slot_creation_open(exam), editable=slots_editable(exam))


@examiner_bp.route("/slots/<int:slot_id>/edit", methods=["GET", "POST"])
@role_required("examiner")
def slot_edit(slot_id):
    slot = get_my_slot(slot_id)
    if not slots_editable(slot.exam) or slot.bookings:
        flash("This slot can no longer be changed.", "danger")
        return redirect(url_for("examiner.exam_slots", exam_id=slot.exam_id))

    if request.method == "POST":
        values, error = read_slot_form(request.form)
        if error:
            flash(error, "danger")
        elif overlaps(values[0], values[1], values[2], ignore_id=slot.id):
            flash("You already have a slot at that time.", "danger")
        else:
            slot.date, slot.start_time, slot.end_time, slot.capacity = values
            slot.available_seats = slot.capacity     # no bookings yet, so all seats are free
            db.session.commit()
            flash("Slot updated.", "success")
            return redirect(url_for("examiner.exam_slots", exam_id=slot.exam_id))
    return render_template("examiner/slot_edit.html", slot=slot)


@examiner_bp.route("/slots/<int:slot_id>/delete", methods=["POST"])
@role_required("examiner")
def slot_delete(slot_id):
    slot = get_my_slot(slot_id)
    exam_id = slot.exam_id
    if not slots_editable(slot.exam) or slot.bookings:
        flash("This slot can no longer be removed.", "danger")
    else:
        db.session.delete(slot)
        db.session.commit()
        flash("Slot removed.", "success")
    return redirect(url_for("examiner.exam_slots", exam_id=exam_id))


# ---------------- Students and evaluation ----------------
@examiner_bp.route("/slots/<int:slot_id>/students")
@role_required("examiner")
def slot_students(slot_id):
    slot = get_my_slot(slot_id)
    bookings = [b for b in slot.bookings if b.status != "Cancelled"]
    return render_template("examiner/slot_students.html", slot=slot, bookings=bookings)


@examiner_bp.route("/bookings/<int:booking_id>/evaluate", methods=["GET", "POST"])
@role_required("examiner")
def evaluate(booking_id):
    booking = db.session.get(Booking, booking_id) or abort(404)
    slot = booking.slot
    if slot.examiner_id != current_user.id:      # only students booked into MY slots
        abort(403)

    back = redirect(url_for("examiner.slot_students", slot_id=slot.id))
    exam = slot.exam
    rubrics = exam.rubrics
    evaluation = booking.evaluation

    if booking.status == "Cancelled":
        flash("This booking was cancelled.", "danger")
        return back
    if not rubrics:
        flash("The admin has not created a rubric for this examination yet.", "warning")
        return back
    if evaluation and evaluation.published:
        flash("Results are already published and cannot be changed.", "warning")
        return back

    if request.method == "POST":
        marks = {}
        try:
            for r in rubrics:
                value = float(request.form[f"score_{r.id}"])
                if value < 0 or value > r.max_marks:
                    raise ValueError
                marks[r.id] = value
        except (ValueError, KeyError):
            flash("Each score must be a number between 0 and that criterion's maximum.", "danger")
            existing = {r.id: request.form.get(f"score_{r.id}", "") for r in rubrics}
            return render_template("examiner/evaluate.html", booking=booking, exam=exam,
                                   rubrics=rubrics, existing=existing,
                                   remarks=request.form.get("remarks", ""))

        # weighted total scaled to the exam's maximum marks
        weight_sum = sum(r.weightage for r in rubrics)
        total = sum(marks[r.id] / r.max_marks * r.weightage for r in rubrics) / weight_sum * exam.max_marks

        if not evaluation:
            evaluation = Evaluation(booking_id=booking.id)
            db.session.add(evaluation)
            db.session.flush()                    # gives the evaluation an id
        EvaluationScore.query.filter_by(evaluation_id=evaluation.id).delete()
        for r in rubrics:
            db.session.add(EvaluationScore(evaluation_id=evaluation.id, rubric_id=r.id, marks=marks[r.id]))
        evaluation.total_marks = round(total, 2)
        evaluation.remarks = request.form.get("remarks", "").strip()

        booking.status = "Completed"
        if not any(b.status == "Booked" for b in slot.bookings):
            slot.status = "Completed"             # everyone in this slot has been evaluated
        db.session.commit()
        flash(f"Evaluation saved. Total: {evaluation.total_marks} / {exam.max_marks}", "success")
        return back

    existing = {s.rubric_id: s.marks for s in evaluation.scores} if evaluation else {}
    remarks = evaluation.remarks if evaluation else ""
    return render_template("examiner/evaluate.html", booking=booking, exam=exam,
                           rubrics=rubrics, existing=existing, remarks=remarks)
