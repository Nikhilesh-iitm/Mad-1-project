from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, abort
from decorators import role_required
from models import db, User, Course, Exam, ExamExaminer, Rubric, Slot, Booking

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")

EXAM_TYPES = ["Viva", "Practical", "Project Demo", "Assessment"]
EXAM_STATUSES = ["Draft", "Slot Creation", "Booking Open", "Closed", "Completed"]


def to_date(text):
    return datetime.strptime(text, "%Y-%m-%d").date()


# ---------------- Dashboard ----------------
@admin_bp.route("/dashboard")
@role_required("admin")
def dashboard():
    counts = {
        "Courses": Course.query.count(),
        "Examinations": Exam.query.count(),
        "Examiners": User.query.filter_by(role="examiner").count(),
        "Students": User.query.filter_by(role="student").count(),
        "Slots": Slot.query.count(),
        "Bookings": Booking.query.count(),
    }
    pending = User.query.filter_by(role="examiner", is_approved=False).count()
    return render_template("admin/dashboard.html", counts=counts, pending=pending)


# ---------------- Courses ----------------
@admin_bp.route("/courses")
@role_required("admin")
def courses():
    return render_template("admin/courses.html", courses=Course.query.order_by(Course.code).all())


@admin_bp.route("/courses/new", methods=["GET", "POST"])
@admin_bp.route("/courses/<int:course_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def course_form(course_id=None):
    course = db.session.get(Course, course_id) if course_id else None
    if course_id and not course:
        abort(404)

    if request.method == "POST":
        data = request.form
        code = data["code"].strip().upper()
        name = data["name"].strip()
        duplicate = Course.query.filter_by(code=code).first()

        if not code or not name:
            flash("Course code and name are required.", "danger")
        elif duplicate and (not course or duplicate.id != course.id):
            flash("That course code already exists.", "danger")
        else:
            if not course:
                course = Course()
                db.session.add(course)
            course.code = code
            course.name = name
            course.description = data.get("description", "").strip()
            course.status = data.get("status", "Active")
            db.session.commit()
            flash("Course saved.", "success")
            return redirect(url_for("admin.courses"))
    else:
        data = {"code": course.code, "name": course.name,
                "description": course.description, "status": course.status} if course else {}
    return render_template("admin/course_form.html", course=course, data=data)


@admin_bp.route("/courses/<int:course_id>/delete", methods=["POST"])
@role_required("admin")
def course_delete(course_id):
    course = db.session.get(Course, course_id) or abort(404)
    if course.exams:
        course.status = "Inactive"      # keep history, just hide it
        db.session.commit()
        flash("Course has examinations, so it was marked Inactive instead of deleted.", "warning")
    else:
        db.session.delete(course)
        db.session.commit()
        flash("Course deleted.", "success")
    return redirect(url_for("admin.courses"))


# ---------------- Exams ----------------
@admin_bp.route("/exams")
@role_required("admin")
def exams():
    return render_template("admin/exams.html", exams=Exam.query.order_by(Exam.id.desc()).all(),
                           statuses=EXAM_STATUSES)


@admin_bp.route("/exams/new", methods=["GET", "POST"])
@admin_bp.route("/exams/<int:exam_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def exam_form(exam_id=None):
    exam = db.session.get(Exam, exam_id) if exam_id else None
    if exam_id and not exam:
        abort(404)
    fields = ["name", "course_id", "exam_type", "duration", "max_marks",
              "slot_create_start", "slot_create_end", "booking_start", "booking_end"]

    if request.method == "POST":
        data = request.form
        try:
            name = data["name"].strip()
            duration = int(data["duration"])
            max_marks = int(data["max_marks"])
            sc_start, sc_end = to_date(data["slot_create_start"]), to_date(data["slot_create_end"])
            bk_start, bk_end = to_date(data["booking_start"]), to_date(data["booking_end"])
            course_id = int(data["course_id"])
        except (ValueError, KeyError):
            flash("Please fill every field with valid values.", "danger")
            return render_template("admin/exam_form.html", exam=exam, data=data,
                                   courses=Course.query.all(), types=EXAM_TYPES)

        if not name or duration <= 0 or max_marks <= 0:
            flash("Name is required; duration and marks must be positive.", "danger")
        elif data["exam_type"] not in EXAM_TYPES:
            flash("Invalid examination type.", "danger")
        elif sc_start > sc_end or bk_start > bk_end:
            flash("Each end date must be on or after its start date.", "danger")
        elif sc_end >= bk_start:
            flash("Slot creation must finish before booking starts.", "danger")
        else:
            if not exam:
                exam = Exam(status="Draft")
                db.session.add(exam)
            exam.name, exam.course_id, exam.exam_type = name, course_id, data["exam_type"]
            exam.duration, exam.max_marks = duration, max_marks
            exam.slot_create_start, exam.slot_create_end = sc_start, sc_end
            exam.booking_start, exam.booking_end = bk_start, bk_end
            db.session.commit()
            flash("Examination saved.", "success")
            return redirect(url_for("admin.exams"))
    else:
        data = {f: getattr(exam, f) for f in fields} if exam else {}
    return render_template("admin/exam_form.html", exam=exam, data=data,
                           courses=Course.query.all(), types=EXAM_TYPES)


@admin_bp.route("/exams/<int:exam_id>/status", methods=["POST"])
@role_required("admin")
def exam_status(exam_id):
    """Opening/closing slot creation and booking is done by changing the status."""
    exam = db.session.get(Exam, exam_id) or abort(404)
    new_status = request.form.get("status")
    if new_status in EXAM_STATUSES:
        exam.status = new_status
        db.session.commit()
        flash(f"Status of '{exam.name}' is now {new_status}.", "success")
    return redirect(url_for("admin.exams"))


@admin_bp.route("/exams/<int:exam_id>/delete", methods=["POST"])
@role_required("admin")
def exam_delete(exam_id):
    exam = db.session.get(Exam, exam_id) or abort(404)
    if Slot.query.filter_by(exam_id=exam.id).first():
        flash("This examination already has slots, so it cannot be deleted. Close it instead.", "danger")
    else:
        Rubric.query.filter_by(exam_id=exam.id).delete()
        ExamExaminer.query.filter_by(exam_id=exam.id).delete()
        db.session.delete(exam)
        db.session.commit()
        flash("Examination deleted.", "success")
    return redirect(url_for("admin.exams"))


@admin_bp.route("/exams/<int:exam_id>/examiners", methods=["GET", "POST"])
@role_required("admin")
def exam_examiners(exam_id):
    exam = db.session.get(Exam, exam_id) or abort(404)
    approved = User.query.filter_by(role="examiner", is_approved=True, active=True).all()
    current = {a.examiner_id: a for a in exam.assignments}

    if request.method == "POST":
        chosen = {int(x) for x in request.form.getlist("examiners")}
        for eid in chosen - set(current):
            db.session.add(ExamExaminer(exam_id=exam.id, examiner_id=eid))
        for eid in set(current) - chosen:
            if Slot.query.filter_by(exam_id=exam.id, examiner_id=eid).first():
                flash("An examiner who already has slots was kept assigned.", "warning")
            else:
                db.session.delete(current[eid])
        db.session.commit()
        flash("Examiners updated.", "success")
        return redirect(url_for("admin.exams"))
    return render_template("admin/exam_examiners.html", exam=exam, examiners=approved,
                           assigned=set(current))


# ---------------- Rubrics ----------------
def read_rubric_form(data):
    """Returns (criterion, max_marks, weightage, description) or None if invalid."""
    try:
        criterion = data["criterion"].strip()
        max_marks = int(data["max_marks"])
        weightage = float(data.get("weightage") or 1)
    except (ValueError, KeyError):
        return None
    if not criterion or max_marks <= 0 or weightage <= 0:
        return None
    return criterion, max_marks, weightage, data.get("description", "").strip()


@admin_bp.route("/exams/<int:exam_id>/rubrics", methods=["GET", "POST"])
@role_required("admin")
def rubrics(exam_id):
    exam = db.session.get(Exam, exam_id) or abort(404)
    if request.method == "POST":
        values = read_rubric_form(request.form)
        if not values:
            flash("Enter a criterion name and positive numbers for marks and weightage.", "danger")
        else:
            db.session.add(Rubric(exam_id=exam.id, criterion=values[0], max_marks=values[1],
                                  weightage=values[2], description=values[3]))
            db.session.commit()
            flash("Criterion added.", "success")
        return redirect(url_for("admin.rubrics", exam_id=exam.id))
    total = sum(r.max_marks for r in exam.rubrics)
    return render_template("admin/rubrics.html", exam=exam, total=total)


@admin_bp.route("/rubrics/<int:rubric_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def rubric_edit(rubric_id):
    rubric = db.session.get(Rubric, rubric_id) or abort(404)
    if request.method == "POST":
        values = read_rubric_form(request.form)
        if not values:
            flash("Invalid values.", "danger")
        else:
            rubric.criterion, rubric.max_marks, rubric.weightage, rubric.description = values
            db.session.commit()
            flash("Criterion updated.", "success")
            return redirect(url_for("admin.rubrics", exam_id=rubric.exam_id))
    return render_template("admin/rubric_edit.html", rubric=rubric)


@admin_bp.route("/rubrics/<int:rubric_id>/delete", methods=["POST"])
@role_required("admin")
def rubric_delete(rubric_id):
    rubric = db.session.get(Rubric, rubric_id) or abort(404)
    exam_id = rubric.exam_id
    db.session.delete(rubric)
    db.session.commit()
    flash("Criterion deleted.", "success")
    return redirect(url_for("admin.rubrics", exam_id=exam_id))


# ---------------- Examiners ----------------
@admin_bp.route("/examiners")
@role_required("admin")
def examiners():
    people = User.query.filter_by(role="examiner").order_by(User.is_approved, User.name).all()
    return render_template("admin/examiners.html", examiners=people)


@admin_bp.route("/examiners/<int:user_id>/approve", methods=["POST"])
@role_required("admin")
def examiner_approve(user_id):
    user = db.session.get(User, user_id)
    if not user or user.role != "examiner":
        abort(404)
    user.is_approved = True
    db.session.commit()
    flash(f"{user.name} approved.", "success")
    return redirect(url_for("admin.examiners"))


@admin_bp.route("/examiners/<int:user_id>/toggle", methods=["POST"])
@role_required("admin")
def examiner_toggle(user_id):
    user = db.session.get(User, user_id)
    if not user or user.role != "examiner":
        abort(404)
    user.active = not user.active
    db.session.commit()
    flash(f"{user.name} is now {'active' if user.active else 'deactivated'}.", "success")
    return redirect(url_for("admin.examiners"))


@admin_bp.route("/exams/<int:exam_id>/publish", methods=["POST"])
@role_required("admin")
def exam_publish(exam_id):
    exam = db.session.get(Exam, exam_id) or abort(404)
    count = 0
    for b in Booking.query.filter_by(exam_id=exam.id):
        if b.evaluation and not b.evaluation.published:
            b.evaluation.published = True
            count += 1
    db.session.commit()
    flash(f"Published {count} result(s) for '{exam.name}'.", "success")
    return redirect(url_for("admin.exams"))