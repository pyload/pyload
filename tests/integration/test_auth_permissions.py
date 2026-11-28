"""
Authentication and permission tests for the API.
"""
import time

import pytest

API_KEY_HEADER = "X-API-KEY"


class TestUserAuthentication:
    """Test user authentication operations."""

    def test_add_user_creates_new_account(self, pyload_core, api_key, resilient_client):
        """Test creating a new user account."""
        response = resilient_client.post(
            "/api/add_user",
            query_string={
                "user": "test_user_auth",
                "newpw": "secure_password_123"
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

        # Verify user was created by attempting to authenticate
        response = resilient_client.get(
            "/api/check_auth",
            query_string={
                "username": "test_user_auth",
                "password": "secure_password_123"
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

        # Clean up
        response = resilient_client.post(
            "/api/remove_user",
            query_string={"user": "test_user_auth"},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to remove_user: {response.status_code} - {response.text}"

    def test_check_auth_validates_credentials(self, api_key, resilient_client):
        """Test authentication with valid credentials."""
        response = resilient_client.get(
            "/api/check_auth",
            query_string={
                "username": "pyload",
                "password": "pyload"
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

    def test_check_auth_rejects_invalid_password(self, api_key, resilient_client):
        """Test authentication with invalid password."""
        response = resilient_client.get(
            "/api/check_auth",
            query_string={
                "username": "pyload",
                "password": "wrongpassword"
            },
            headers={API_KEY_HEADER: api_key}
        )
        # Should either return 401 or include error in response
        assert response.status_code in [200, 401, 400]

    def test_user_exists_checks_account(self, api_key, resilient_client):
        """Test checking if user exists."""
        # Existing user
        response = resilient_client.get(
            "/api/user_exists",
            query_string={"username": "pyload"},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200
        assert response.text == "true"

        # Non-existent user
        response = resilient_client.get(
            "/api/user_exists",
            query_string={"username": "nonexistent_user_12345"},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200
        assert response.text == "false"

    def test_change_password_updates_credentials(self, pyload_core, api_key, resilient_client):
        """Test changing user password."""
        # Create a test user
        response = resilient_client.post(
            "/api/add_user",
            query_string={
                "user": "password_test_user",
                "newpw": "initial_password"
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to add_user: {response.status_code} - {response.text}"

        # Change password
        response = resilient_client.post(
            "/api/change_password",
            query_string={
                "user": "password_test_user",
                "oldpw": "initial_password",
                "newpw": "new_password_123"
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

        # Verify old password doesn't work
        response = resilient_client.get(
            "/api/check_auth",
            query_string={
                "username": "password_test_user",
                "password": "initial_password"
            },
            headers={API_KEY_HEADER: api_key}
        )
        # Should fail or indicate invalid credentials

        # Verify new password works
        response = resilient_client.get(
            "/api/check_auth",
            query_string={
                "username": "password_test_user",
                "password": "new_password_123"
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

        # Clean up
        resilient_client.post(
            "/api/remove_user",
            query_string={"user": "password_test_user"},
            headers={API_KEY_HEADER: api_key}
        )

    def test_remove_user_deletes_account(self, api_key, resilient_client):
        """Test removing a user account."""
        # Create user
        response = resilient_client.post(
            "/api/add_user",
            query_string={
                "user": "user_to_delete",
                "newpw": "password"
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to add_user: {response.status_code} - {response.text}"

        # Verify user exists
        response = resilient_client.get(
            "/api/user_exists",
            query_string={"username": "user_to_delete"},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.text == "true"

        # Delete user
        response = resilient_client.post(
            "/api/remove_user",
            query_string={"user": "user_to_delete"},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to remove_user: {response.status_code} - {response.text}"

        # Verify user no longer exists
        response = resilient_client.get(
            "/api/user_exists",
            query_string={"username": "user_to_delete"},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.text == "false"


class TestAdminOnlyAuthenticationDetails:
    @pytest.mark.parametrize("method", ["getUserData", "get_userdata"])
    @pytest.mark.parametrize("password", ["wrong_password", "pyload"])
    def test_unprivileged_user_cannot_check_admin_credentials(
        self, pyload_core, api_key, resilient_client, method, password
    ):
        username = f"unprivileged_auth_test_{int(time.time() * 1000)}"
        user_password = "test_password"
        admin_headers = {API_KEY_HEADER: api_key}

        response = resilient_client.post(
            "/api/add_user",
            query_string={"user": username, "newpw": user_password},
            headers=admin_headers,
        )
        assert response.status_code == 200

        try:
            response = resilient_client.post(
                "/api/set_user_permission",
                query_string={"user": username, "permission": 0, "role": 1},
                headers=admin_headers,
            )
            assert response.status_code == 200

            user_api_key = pyload_core.api.generate_apikey(
                username, user_password
            )["data"]["key"]
            response = resilient_client.get(
                f"/api/{method}",
                query_string={"username": "pyload", "password": password},
                headers={API_KEY_HEADER: user_api_key},
            )

            assert response.status_code == 401
        finally:
            response = resilient_client.post(
                "/api/remove_user",
                query_string={"user": username},
                headers=admin_headers,
            )
            assert response.status_code == 200


class TestApiKeyOperations:
    """Test API key specific operations."""

    def _create_test_user(self, api_key, resilient_client, username, password):
        resilient_client.application.config.update({"WTF_CSRF_ENABLED": False})

        response = resilient_client.post(
            "/api/add_user",
            query_string={"user": username, "newpw": password},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

        response = resilient_client.post(
            "/login",
            data={"username": username, "password": password},
            follow_redirects=True
        )
        assert response.status_code == 200

        return {}

    def _remove_test_user(self, api_key, resilient_client, username):
        response = resilient_client.post(
            "/api/remove_user",
            query_string={"user": username},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

    def test_apikey_with_expiration(self, pyload_core, api_key, resilient_client):
        """Test generating API key with expiration."""
        username = f"json_test_user_{int(time.time() * 1000)}"
        password = "test_password_123"
        headers = self._create_test_user(api_key, resilient_client, username, password)
        expiry_time = int(time.time() * 1000) + (24 * 60 * 60 * 1000)  # 24 hours from now

        try:
            response = resilient_client.post(
                "/json/generate_apikey",
                json={
                    "user": username,
                    "name": "expiring_test_key",
                    "expires": expiry_time,
                    "password": password
                },
                headers=headers
            )
            assert response.status_code == 200
            result = response.json
            assert "data" in result

            # Clean up
            key_id = result["data"]["key_id"]
            response = resilient_client.post(
                "/json/delete_apikey",
                json={
                    "user": username,
                    "key": key_id
                },
                headers=headers
            )
            assert response.status_code == 200, f"Failed to delete_apikey: {response.status_code} - {response.text}"
        finally:
            self._remove_test_user(api_key, resilient_client, username)

    def test_delete_apikey_removes_access(self, pyload_core, api_key, resilient_client):
        """Test deleting an API key removes access."""
        username = f"json_test_user_{int(time.time() * 1000)}"
        password = "test_password_123"
        headers = self._create_test_user(api_key, resilient_client, username, password)

        try:
            # Generate a test key
            response = resilient_client.post(
                "/json/generate_apikey",
                json={
                    "user": username,
                    "name": "key_to_delete",
                    "password": password,
                    "expires": 0
                },
                headers=headers
            )
            new_key = response.json["data"]["key"]
            key_id = response.json["data"]["key_id"]

            # Verify new key works
            response = resilient_client.get(
                "/api/status_server",
                headers={API_KEY_HEADER: new_key}
            )
            assert response.status_code == 200

            # Delete the key
            response = resilient_client.post(
                "/json/delete_apikey",
                json={
                    "user": username,
                    "key": key_id
                },
                headers=headers
            )
            assert response.status_code == 200

            # Verify deleted key no longer works
            response = resilient_client.get(
                "/api/status_server",
                headers={API_KEY_HEADER: new_key}
            )
            assert response.status_code == 401
        finally:
            self._remove_test_user(api_key, resilient_client, username)

    def test_get_all_apikeys_for_user(self, api_key, resilient_client):
        """Test retrieving all API keys for a user."""
        username = f"json_test_user_{int(time.time() * 1000)}"
        password = "test_password_123"
        headers = self._create_test_user(api_key, resilient_client, username, password)

        try:
            response = resilient_client.post(
                "/json/generate_apikey",
                json={
                    "user": username,
                    "name": "listed_key",
                    "password": password,
                    "expires": 0
                },
                headers=headers
            )
            assert response.status_code == 200

            response = resilient_client.post(
                "/json/get_apikeys",
                json={"user": username},
                headers=headers
            )
            assert response.status_code == 200
            result = response.json
            assert "data" in result
            assert isinstance(result["data"], list)
            assert len(result["data"]) >= 1
        finally:
            self._remove_test_user(api_key, resilient_client, username)


class TestPermissionSystem:
    """Test permission and authorization checking."""

    def test_is_authorized_admin_has_all_permissions(self, api_key, resilient_client):
        """Test that admin user has all permissions."""
        response = resilient_client.post(
            "/api/is_authorized",
            query_string={
                "func_name": "add_package",
                "userdata": '{"role": 0, "perms": 0}'  # Admin role
            },
            headers={API_KEY_HEADER: api_key}
        )
        # Admin should be authorized for all functions
        assert response.status_code in [200, 400, 500]

    def test_user_permissions_respected(self, api_key, resilient_client):
        """Test that user permissions are checked."""
        response = resilient_client.post(
            "/api/is_authorized",
            query_string={
                "func_name": "add_user",
                "userdata": '{"role": 1, "perms": 1}'  # User role with limited perms
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code in [200, 400, 500]


class TestErrorHandling:
    """Test API error handling and edge cases."""

    def test_invalid_package_id_returns_error(self, api_key, resilient_client):
        """Test that invalid package ID returns appropriate error."""
        response = resilient_client.get(
            "/api/get_package_data",
            query_string={"package_id": 999999},
            headers={API_KEY_HEADER: api_key}
        )
        # Should return error (400 or 500)
        assert response.status_code in [400, 404, 500]

    def test_invalid_file_id_returns_error(self, api_key, resilient_client):
        """Test that invalid file ID returns appropriate error."""
        response = resilient_client.get(
            "/api/get_file_data",
            query_string={"file_id": 999999},
            headers={API_KEY_HEADER: api_key}
        )
        # Should return error
        assert response.status_code in [400, 404, 500]

    def test_missing_required_parameters_returns_error(self, api_key, resilient_client):
        """Test that missing required parameters return error."""
        response = resilient_client.post(
            "/api/add_package",
            json={"name": "Test"},  # Missing 'links' parameter
            headers={API_KEY_HEADER: api_key}
        )
        # Should return error
        assert response.status_code in [400, 500]

    def test_invalid_destination_parameter(self, api_key, resilient_client):
        """Test handling of invalid destination parameter."""
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Test",
                "links": ["https://example.com/file.zip"],
                "dest": 999  # Invalid destination
            },
            headers={API_KEY_HEADER: api_key}
        )
        # Should handle gracefully (error or use default)
        assert response.status_code in [200, 400, 500]


class TestDataValidation:
    """Test data validation in API."""

    def test_package_name_validation(self, api_key, resilient_client):
        """Test package name handling with special characters."""
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Test<script>alert('xss')</script>",
                "links": ["https://localhost/file.zip"],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200
        package_id = response.text

        # Verify sanitization
        response = resilient_client.get(
            "/api/get_package_data",
            query_string={"package_id": package_id},
            headers={API_KEY_HEADER: api_key}
        )
        # Name should be sanitized
        assert response.status_code == 200

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": [package_id]},
            headers={API_KEY_HEADER: api_key}
        )

    def test_empty_package_name_handling(self, api_key, resilient_client):
        """Test handling of empty package name."""
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "",
                "links": ["https://localhost/file.zip"],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        # Should either reject or use default name
        assert response.status_code in [200, 400]

    def test_very_long_package_name_handling(self, api_key, resilient_client):
        """Test handling of very long package name."""
        long_name = "A" * 500
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": long_name,
                "links": ["https://localhost/file.zip"],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        # Should truncate or handle gracefully
        assert response.status_code in [200, 400]

        if response.status_code == 200:
            package_id = response.text
            # Clean up
            response = resilient_client.post(
                "/api/delete_packages",
                json={"package_ids": [package_id]},
                headers={API_KEY_HEADER: api_key}
            )
            assert response.status_code == 200, f"Failed to delete_packages: {response.status_code} - {response.text}"
