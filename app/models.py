from app import db, login_manager
from flask_login import UserMixin
from datetime import datetime
import hashlib
import hmac
from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer


def _password_reset_serializer():
    return URLSafeTimedSerializer(
        current_app.config['SECRET_KEY'],
        salt='jobwise-password-reset',
    )


def _password_fingerprint(password_hash):
    secret_key = current_app.config['SECRET_KEY']
    if isinstance(secret_key, str):
        secret_key = secret_key.encode('utf-8')
    return hmac.new(secret_key, password_hash.encode('utf-8'), hashlib.sha256).hexdigest()

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password = db.Column(db.String(60), nullable=False)
    # Relationship to link job applications
    jobs = db.relationship('JobApplication', backref='applicant', lazy=True)

    def get_reset_token(self):
        return _password_reset_serializer().dumps({
            'user_id': self.id,
            'password_fingerprint': _password_fingerprint(self.password),
        })

    @staticmethod
    def verify_reset_token(token):
        try:
            data = _password_reset_serializer().loads(
                token,
                max_age=current_app.config['PASSWORD_RESET_TOKEN_MAX_AGE'],
            )
        except BadSignature:
            return None

        if not isinstance(data, dict) or not isinstance(data.get('user_id'), int):
            return None

        user = db.session.get(User, data['user_id'])
        fingerprint = data.get('password_fingerprint')
        if (
            user is None
            or not isinstance(fingerprint, str)
            or not hmac.compare_digest(fingerprint, _password_fingerprint(user.password))
        ):
            return None
        return user

class JobApplication(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company = db.Column(db.String(100), nullable=False)
    role = db.Column(db.String(100), nullable=False)
    status = db.Column(db.String(50), default="Applied")
    date_applied = db.Column(db.DateTime, default=datetime.utcnow)
    # Foreign Key linking to User
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)

