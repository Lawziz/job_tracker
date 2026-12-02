import smtplib
import ssl
from email.message import EmailMessage
from urllib.parse import urlsplit

from flask import current_app, redirect, render_template, url_for, Blueprint, flash
from flask_login import login_user, logout_user, current_user
from sqlalchemy import func, or_
from app import db, bcrypt
from app.models import User
from app.auth.forms import (
    LoginForm,
    RegistrationForm,
    RequestPasswordResetForm,
    ResetPasswordForm,
)

auth_bp = Blueprint('auth', __name__)


def send_password_reset_email(user, token):
    mail_server = current_app.config.get('MAIL_SERVER')
    mail_sender = current_app.config.get('MAIL_DEFAULT_SENDER') or current_app.config.get(
        'MAIL_USERNAME'
    )
    mail_username = current_app.config.get('MAIL_USERNAME')
    mail_password = current_app.config.get('MAIL_PASSWORD')
    if not mail_server or not mail_sender:
        raise RuntimeError('Password reset email is not configured.')
    if bool(mail_username) != bool(mail_password):
        raise RuntimeError('Both SMTP username and password must be configured together.')
    if not current_app.config['MAIL_USE_TLS']:
        raise RuntimeError('TLS must be enabled for password reset email delivery.')

    public_base_url = current_app.config.get('PUBLIC_BASE_URL')
    if not public_base_url:
        raise RuntimeError('PUBLIC_BASE_URL must be configured for password reset emails.')
    parsed_base_url = urlsplit(public_base_url)
    if (
        parsed_base_url.scheme not in {'http', 'https'}
        or not parsed_base_url.netloc
        or parsed_base_url.username
        or parsed_base_url.password
        or parsed_base_url.query
        or parsed_base_url.fragment
    ):
        raise RuntimeError('PUBLIC_BASE_URL must be a valid HTTP or HTTPS base URL.')
    url_adapter = current_app.url_map.bind(
        parsed_base_url.netloc,
        script_name=parsed_base_url.path.rstrip('/'),
        url_scheme=parsed_base_url.scheme,
    )
    reset_url = url_adapter.build(
        'auth.reset_password',
        {'token': token},
        force_external=True,
    )

    message = EmailMessage()
    message['Subject'] = 'Reset your Jobwise password'
    message['From'] = mail_sender
    message['To'] = user.email
    expiry_minutes = max(
        1,
        (current_app.config['PASSWORD_RESET_TOKEN_MAX_AGE'] + 59) // 60,
    )
    expiry_unit = 'minute' if expiry_minutes == 1 else 'minutes'
    message.set_content(
        f'Use the link below to choose a new password. This link expires in '
        f'{expiry_minutes} {expiry_unit}.\n\n'
        f'{reset_url}\n\n'
        'If you did not request this change, you can ignore this email.'
    )

    with smtplib.SMTP(
        mail_server,
        current_app.config['MAIL_PORT'],
        timeout=10,
    ) as smtp:
        smtp.ehlo()
        if current_app.config['MAIL_USE_TLS']:
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
        if mail_username:
            smtp.login(mail_username, mail_password)
        smtp.send_message(message)


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))
    form = RegistrationForm()
    if form.validate_on_submit():
        hashed_pw = bcrypt.generate_password_hash(form.password.data).decode('utf-8')
        user = User(
            username=form.username.data,
            email=form.email.data.strip().lower(),
            password=hashed_pw,
        )
        db.session.add(user)
        db.session.commit()
        login_user(user)
        return redirect(url_for('main.index'))
    return render_template('register.html', form=form)

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('main.index'))
    form = LoginForm()
    if form.validate_on_submit():
        identity = form.identity.data.strip().lower()
        user = User.query.filter(
            or_(
                func.lower(User.email) == identity,
                func.lower(User.username) == identity,
            )
        ).first()
        if user and bcrypt.check_password_hash(user.password, form.password.data):
            login_user(user)
            return redirect(url_for('main.index'))
        flash('Wrong credentials. Check them and try again.', 'error')
    return render_template('login.html', form=form)


@auth_bp.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    form = RequestPasswordResetForm()
    if form.validate_on_submit():
        email = form.email.data.strip().lower()
        user = User.query.filter(func.lower(User.email) == email).first()
        if user:
            try:
                send_password_reset_email(user, user.get_reset_token())
            except (OSError, RuntimeError, smtplib.SMTPException):
                current_app.logger.exception(
                    'Could not deliver password reset email for user id %s',
                    user.id,
                )
        flash(
            'If that email is registered, password reset instructions will be sent '
            'when email delivery is available.',
            'success',
        )
        return redirect(url_for('auth.forgot_password'))
    return render_template('forgot_password.html', form=form)


@auth_bp.route('/reset-password/<token>', methods=['GET', 'POST'])
def reset_password(token):
    user = User.verify_reset_token(token)
    if user is None:
        flash('That password reset link is invalid or has expired. Request a new one.', 'error')
        return redirect(url_for('auth.forgot_password'))

    form = ResetPasswordForm()
    if form.validate_on_submit():
        user.password = bcrypt.generate_password_hash(form.password.data).decode('utf-8')
        db.session.commit()
        logout_user()
        flash('Your password has been reset. You can now sign in.', 'success')
        return redirect(url_for('auth.login'))
    return render_template('reset_password.html', form=form)


@auth_bp.route('/logout')
def logout():
    logout_user()
    return redirect(url_for('auth.login'))
