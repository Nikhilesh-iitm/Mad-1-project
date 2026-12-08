from flask import Flask
from flask_login import LoginManager
from werkzeug.security import generate_password_hash
from models import db, User
from routes.auth import auth_bp
from routes.admin import admin_bp
from routes.examiner import examiner_bp
from routes.student import student_bp


def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = "change-this-secret"
    app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///emp.db"

    db.init_app(app)

    login_manager = LoginManager(app)
    login_manager.login_view = "auth.login"

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    for bp in (auth_bp, admin_bp, examiner_bp, student_bp):
        app.register_blueprint(bp)

    with app.app_context():
        db.create_all()          # creates the tables in code
        seed_admin()
    return app


def seed_admin():
    """The admin must already exist, so we create it at startup if missing."""
    if not User.query.filter_by(role="admin").first():
        admin = User(name="Administrator", email="admin@emp.com", role="admin",
                     password_hash=generate_password_hash("admin123"),
                     is_approved=True)
        db.session.add(admin)
        db.session.commit()


if __name__ == "__main__":
    create_app().run(debug=True)
