import sys

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))

from core.auth_service import AuthService


class TestAuthService:
    def test_hash_password_consistency(self):
        h1 = AuthService.hash_password('test123')
        h2 = AuthService.hash_password('test123')
        assert h1 == h2

    def test_hash_not_plain_text(self):
        h = AuthService.hash_password('admin123')
        assert h != 'admin123'
        assert len(h) == 64

    def test_login_success(self):
        user = AuthService.login('admin', 'admin123')
        assert user is not None
        assert user['username'] == 'admin'

    def test_login_wrong_password(self):
        user = AuthService.login('admin', 'wrong')
        assert user is None

    def test_login_wrong_username(self):
        user = AuthService.login('nonexistent', 'admin123')
        assert user is None
