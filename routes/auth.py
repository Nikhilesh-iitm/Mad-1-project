from flask import Blueprint, render_template, request, redirect, url_for, flash
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from models import db, User

auth_bp = Blueprint("auth", __name__)


def go_to_dashboard(user):
    return redirect(url_for(f"{user.role}.dashboard"))


@auth_bp.route("/")
def home():
    if current_user.is_authenticated:
        return go_to_dashboard(current_user)
    return redirect(url_for("auth.login"))


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        role = request.form["role"]

        if role not in ("student", "examiner"):          # nobody can register as admin
            flash("Invalid role.", "danger")
        elif not name or not email or len(password) < 6:
            flash("Fill all fields; password needs at least 6 characters.", "danger")
        elif User.query.filter_by(email=email).first():
            flash("Email already registered.", "danger")
        else:
            user = User(
                name=name, email=email, role=role,
                password_hash=generate_password_hash(password),
                contact=request.form.get("contact"),
                department=request.form.get("department"),
                is_approved=(role == "student"),          # examiners wait for admin
            )
            db.session.add(user)
            db.session.commit()
            if role == "examiner":
                flash("Registered. You can log in after the admin approves you.", "info")
            else:
                flash("Registered. Please log in.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/register.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        user = User.query.filter_by(email=email).first()

        if not user or not check_password_hash(user.password_hash, request.form["password"]):
            flash("Wrong email or password.", "danger")
        elif not user.active:
            flash("Your account is deactivated.", "danger")
        elif user.role == "examiner" and not user.is_approved:
            flash("Your account is waiting for admin approval.", "warning")
        else:
            login_user(user)
            return go_to_dashboard(user)
    return render_template("auth/login.html")


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.login"))
