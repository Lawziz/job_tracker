import pytest
from app import create_app, db
from app.models import User, JobApplication

@pytest.fixture
def app():
    """Sets up an isolated, configuration-overridden test app instance."""
    app = create_app()
    app.config.update({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",  # In-memory DB so tests never pollute app.db
        "WTF_CSRF_ENABLED": False  # Disable CSRF tokens to make testing forms easy
    })

    with app.app_context():
        db.create_all()
        yield app
        db.session.remove()
        db.drop_all()

@pytest.fixture
def client(app):
    """Provides a simulated browser client to make testing requests."""
    return app.test_client()

@pytest.fixture
def test_user(app):
    """Helper fixture to quickly inject a standard user into the test database."""
    with app.app_context():
        # Password hashing matches what auth routes look for
        from app import bcrypt
        hashed_pw = bcrypt.generate_password_hash('password123').decode('utf-8')
        user = User(username='testcoder', email='test@example.com', password=hashed_pw)
        db.session.add(user)
        db.session.commit()
        return user.id

# ==============================================================================
# 🔐 AUTHENTICATION & VIEW TESTS
# ==============================================================================

def test_home_redirects_anonymous_user(client):
    """Ensure a logged-out guest trying to visit the homepage is redirected to login."""
    response = client.get('/', follow_redirects=False)
    assert response.status_code == 302
    assert '/login' in response.headers['Location']

def test_user_registration(client, app):
    """Verify that registering a new user creates a matching record in the database."""
    response = client.post('/register', data={
        'username': 'newdeveloper',
        'email': 'new@example.com',
        'password': 'securepassword123',
        'confirm_password': 'securepassword123'
    }, follow_redirects=True)
    
    assert response.status_code == 200
    assert b'Job applications' in response.data
    with app.app_context():
        user = User.query.filter_by(email='new@example.com').first()
        assert user is not None
        assert user.username == 'newdeveloper'

@pytest.mark.parametrize('identity', ['test@example.com', 'testcoder'])
def test_user_login_accepts_email_or_username(client, test_user, identity):
    response = client.post('/login', data={
        'identity': identity,
        'password': 'password123'
    }, follow_redirects=True)

    assert response.status_code == 200
    assert b'Job applications' in response.data

def test_user_login_shows_feedback_for_invalid_credentials(client, test_user):
    response = client.post('/login', data={
        'identity': 'testcoder',
        'password': 'incorrect-password'
    })

    assert response.status_code == 200
    assert b'Wrong credentials' in response.data

def test_forgot_password_sends_link_and_resets_password(client, app, test_user, monkeypatch):
    from app.auth import routes as auth_routes

    sent_emails = []
    monkeypatch.setattr(
        auth_routes,
        'send_password_reset_email',
        lambda user, token: sent_emails.append((user.email, token)),
    )

    response = client.post('/forgot-password', data={'email': 'TEST@example.com'})
    assert response.status_code == 302
    assert sent_emails and sent_emails[0][0] == 'test@example.com'

    email, token = sent_emails[0]
    with app.app_context():
        assert User.verify_reset_token(token) is not None

    response = client.post(
        f'/reset-password/{token}',
        data={'password': 'new-password-123', 'confirm_password': 'new-password-123'},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b'Your password has been reset' in response.data

    old_password_response = client.post('/login', data={
        'identity': email,
        'password': 'password123',
    })
    assert b'Wrong credentials' in old_password_response.data

    new_password_response = client.post('/login', data={
        'identity': email,
        'password': 'new-password-123',
    }, follow_redirects=True)
    assert new_password_response.status_code == 200
    assert b'Job applications' in new_password_response.data

    with app.app_context():
        assert User.verify_reset_token(token) is None

def test_password_reset_email_uses_configured_public_url_and_tls(app, test_user, monkeypatch):
    from app.auth import routes as auth_routes

    sent_messages = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ('smtp.example.com', 587, 10)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def ehlo(self):
            pass

        def starttls(self, context):
            assert context is not None

        def login(self, username, password):
            assert (username, password) == ('mailer@example.com', 'app-password')

        def send_message(self, message):
            sent_messages.append(message)

    monkeypatch.setattr(auth_routes.smtplib, 'SMTP', FakeSMTP)
    with app.app_context():
        app.config.update({
            'MAIL_SERVER': 'smtp.example.com',
            'MAIL_PORT': 587,
            'MAIL_USE_TLS': True,
            'MAIL_USERNAME': 'mailer@example.com',
            'MAIL_PASSWORD': 'app-password',
            'MAIL_DEFAULT_SENDER': 'mailer@example.com',
            'PUBLIC_BASE_URL': 'https://jobwise.example',
        })
        user = db.session.get(User, test_user)
        auth_routes.send_password_reset_email(user, 'sample-token')

    assert len(sent_messages) == 1
    assert sent_messages[0]['To'] == 'test@example.com'
    assert 'https://jobwise.example/reset-password/sample-token' in sent_messages[0].get_content()

def test_forgot_password_response_does_not_disclose_registered_email(client, test_user):
    registered = client.post(
        '/forgot-password',
        data={'email': 'test@example.com'},
        follow_redirects=True,
    )
    unknown = client.post(
        '/forgot-password',
        data={'email': 'nobody@example.com'},
        follow_redirects=True,
    )

    assert registered.status_code == unknown.status_code == 200
    assert registered.data == unknown.data

def test_expired_password_reset_token_is_rejected(client, app, test_user):
    with app.app_context():
        user = db.session.get(User, test_user)
        token = user.get_reset_token()
        app.config['PASSWORD_RESET_TOKEN_MAX_AGE'] = -1

    response = client.get(f'/reset-password/{token}', follow_redirects=True)
    assert response.status_code == 200
    assert b'invalid or has expired' in response.data

# ==============================================================================
# 📡 RESTful API ENDPOINT TESTS
# ==============================================================================

def test_api_get_jobs_empty(client):
    """Verify GET /api/jobs returns an empty list when no data exists."""
    response = client.get('/api/jobs')
    assert response.status_code == 200
    
    # parse the response data as a JSON dictionary
    data = response.get_json()
    assert "jobs" in data
    assert len(data["jobs"]) == 0

def test_api_create_job_success(client, test_user):
    """Verify POST /api/jobs successfully appends a job application record."""
    payload = {
        "company": "Stripe",
        "role": "Backend Engineer",
        "user_id": test_user
    }
    
    # We send real json headers and dump our payload dictionary
    response = client.post('/api/jobs', json=payload)
    assert response.status_code == 201
    
    data = response.get_json()
    assert data["message"] == "Job tracked successfully!"
    assert "job_id" in data

def test_api_create_job_missing_fields(client):
    """Verify POST /api/jobs rejects invalid data structures with a 400 error."""
    incomplete_payload = {
        "company": "Incomplete Inc"
        # Missing 'role' and 'user_id'
    }
    response = client.post('/api/jobs', json=incomplete_payload)
    assert response.status_code == 400
    
    data = response.get_json()
    assert "error" in data

def test_api_delete_job_success(client, app, test_user):
    """Verify DELETE /api/jobs/<id> successfully deletes a tracked record."""
    # 1. Manually add a job record to delete
    with app.app_context():
        job = JobApplication(company="Meta", role="Data Engineer", user_id=test_user)
        db.session.add(job)
        db.session.commit()
        target_id = job.id

    # 2. Issue the delete call via the API client wrapper
    response = client.delete(f'/api/jobs/{target_id}')
    assert response.status_code == 200
    
    data = response.get_json()
    assert "deleted successfully" in data["message"]

    # 3. Confirm it's gone from the database
    with app.app_context():
        deleted_job = JobApplication.query.get(target_id)
        assert deleted_job is None
