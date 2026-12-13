"""
Edge cases and bulk operations tests for the API.
"""
import pytest

API_KEY_HEADER = "X-API-KEY"


class TestBulkOperations:
    """Test bulk operations and batch processing."""

    def test_add_multiple_packages_at_once(self, api_key, resilient_client):
        """Test adding multiple packages."""
        # Clean up collector first to ensure test isolation
        response = resilient_client.get(
            "/api/get_collector",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_collector: {response.status_code} - {response.text}"
        existing_packages = response.json if response.json else []
        if existing_packages:
            existing_ids = [str(p["pid"]) for p in existing_packages]
            response = resilient_client.post(
                "/api/delete_packages",
                json={"package_ids": existing_ids},
                headers={API_KEY_HEADER: api_key}
            )
            assert response.status_code == 200, f"Failed to clean up existing packages: {response.status_code} - {response.text}"

        package_ids = []

        for i in range(5):
            response = resilient_client.post(
                "/api/add_package",
                json={
                    "name": f"Bulk Package {i+1}",
                    "links": [f"https://localhost/file{i+1}.zip"],
                    "dest": 0
                },
                headers={API_KEY_HEADER: api_key}
            )
            assert response.status_code == 200, f"Failed to add_package {i+1}: {response.status_code} - {response.text}"
            package_ids.append(response.text)

        # Verify all packages in collector
        response = resilient_client.get(
            "/api/get_collector",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_collector: {response.status_code} - {response.text}"
        assert len(response.json) >= 5

        # Delete all packages
        response = resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": package_ids},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to delete_packages: {response.status_code} - {response.text}"

        # Verify test packages were deleted
        response = resilient_client.get(
            "/api/get_collector",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_collector after deletion: {response.status_code} - {response.text}"
        remaining_packages = response.json if response.json else []
        remaining_ids = [str(p["pid"]) for p in remaining_packages]
        for pid in package_ids:
            assert pid not in remaining_ids, f"Package {pid} should have been deleted"

    def test_add_many_files_to_package(self, api_key, resilient_client):
        """Test adding many files to single package."""
        # Create initial package
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Many Files Test",
                "links": ["https://localhost/file1.zip"],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to add_package: {response.status_code} - {response.text}"
        package_id = response.text

        # Add many files
        many_links = [f"https://localhost/file{i}.zip" for i in range(2, 25)]
        response = resilient_client.post(
            "/api/add_files",
            json={"package_id": int(package_id), "links": many_links},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

        # Verify files were added
        response = resilient_client.get(
            "/api/get_package_data",
            query_string={"package_id": package_id},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_package_data: {response.status_code} - {response.text}"
        assert len(response.json["links"]) == len(many_links) + 1

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": [package_id]},
            headers={API_KEY_HEADER: api_key}
        )

    def test_move_multiple_files_between_packages(self, api_key, resilient_client):
        """Test moving files between packages."""
        # Create package 1
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Source Package",
                "links": [
                    "https://localhost/file1.zip",
                    "https://localhost/file2.zip"
                ],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to create source package: {response.status_code} - {response.text}"
        package1_id = response.text

        # Create package 2
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Destination Package",
                "links": ["https://localhost/file3.zip"],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to create destination package: {response.status_code} - {response.text}"
        package2_id = response.text

        # Get files from package 1
        response = resilient_client.get(
            "/api/get_package_data",
            query_string={"package_id": package1_id},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_package_data: {response.status_code} - {response.text}"
        file_ids = [f["fid"] for f in response.json["links"][:1]]

        # Move files to package 2
        response = resilient_client.post(
            "/api/move_files",
            json={"file_ids": file_ids, "package_id": int(package2_id)},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to move_files: {response.status_code} - {response.text}"

        # Verify files moved
        response = resilient_client.get(
            "/api/get_package_data",
            query_string={"package_id": package2_id},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_package_data: {response.status_code} - {response.text}"
        assert len(response.json["links"]) == 2

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": [package1_id, package2_id]},
            headers={API_KEY_HEADER: api_key}
        )


class TestOrderingOperations:
    """Test package and file ordering."""

    def test_reorder_packages(self, api_key, resilient_client):
        """Test changing package order."""
        # Create multiple packages
        package_ids = []
        for i in range(3):
            response = resilient_client.post(
                "/api/add_package",
                json={
                    "name": f"Package {i+1}",
                    "links": [f"https://localhost/file{i+1}.zip"],
                    "dest": 1  # Queue
                },
                headers={API_KEY_HEADER: api_key}
            )
            assert response.status_code == 200, f"Failed to create package {i+1}: {response.status_code} - {response.text}"
            package_ids.append(response.text)

        # Get initial order
        response = resilient_client.get(
            "/api/get_package_order",
            query_string={"destination": 1},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_package_order: {response.status_code} - {response.text}"
        initial_order = response.json

        # Move first package to different position
        response = resilient_client.post(
            "/api/order_package",
            query_string={
                "package_id": package_ids[0],
                "position": 2
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to order_package: {response.status_code} - {response.text}"

        # Get new order
        response = resilient_client.get(
            "/api/get_package_order",
            query_string={"destination": 1},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_package_order: {response.status_code} - {response.text}"
        new_order = response.json

        # The API exposes order as {position: package_id}; the moved package must
        # now live at the requested index.
        assert new_order[str(2)] == int(package_ids[0])

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": package_ids},
            headers={API_KEY_HEADER: api_key}
        )

    def test_reorder_files_in_package(self, api_key, resilient_client):
        """Test changing file order within package."""
        # Create package with multiple files
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "File Order Test",
                "links": [
                    "https://localhost/file1.zip",
                    "https://localhost/file2.zip",
                    "https://localhost/file3.zip"
                ],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to create package: {response.status_code} - {response.text}"
        package_id = response.text

        # Get files
        response = resilient_client.get(
            "/api/get_package_data",
            query_string={"package_id": package_id},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_package_data: {response.status_code} - {response.text}"
        files = response.json["links"]
        file_id = files[0]["fid"]

        # Reorder first file
        response = resilient_client.post(
            "/api/order_file",
            query_string={
                "file_id": file_id,
                "position": 1
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to order_file: {response.status_code} - {response.text}"

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": [package_id]},
            headers={API_KEY_HEADER: api_key}
        )


class TestConcurrentOperations:
    """Test handling of concurrent-like operations."""

    def test_move_package_while_modifying(self, api_key, resilient_client):
        """Test moving package while files are being added."""
        # Create package in collector
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Concurrent Test",
                "links": ["https://localhost/file1.zip"],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        # MUST check first call succeeds before using the response
        assert response.status_code == 200, f"Failed to add_package: {response.status_code} - {response.text}"
        package_id = response.text

        # Add files while preparing to move
        response = resilient_client.post(
            "/api/add_files",
            json={"package_id": int(package_id), "links": ["https://localhost/file2.zip"]},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to add_files: {response.status_code} - {response.text}"

        # Move package to queue
        response = resilient_client.post(
            "/api/move_package",
            query_string={"destination": 1, "package_id": package_id},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

        # Verify in queue
        response = resilient_client.get(
            "/api/get_queue",
            headers={API_KEY_HEADER: api_key}
        )
        assert any(p["pid"] == int(package_id) for p in response.json)

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": [package_id]},
            headers={API_KEY_HEADER: api_key}
        )

    def test_delete_package_with_ongoing_operations(self, api_key, resilient_client):
        """Test deleting package with pending operations."""
        # Create package
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Delete Test",
                "links": ["https://localhost/file1.zip"],
                "dest": 1
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to create package: {response.status_code} - {response.text}"
        package_id = response.text

        # Try to delete
        response = resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": [package_id]},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to delete_packages: {response.status_code} - {response.text}"

        # Verify deleted
        response = resilient_client.get(
            "/api/get_queue",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_queue: {response.status_code} - {response.text}"
        assert not any(p["pid"] == int(package_id) for p in response.json)


class TestPackageStateTransitions:
    """Test various package state transitions."""

    def test_restart_failed_packages(self, api_key, resilient_client):
        """Test restarting all failed packages."""
        # This would require packages to actually fail
        # For now, just verify the endpoint works
        response = resilient_client.post(
            "/api/restart_failed",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200

    def test_delete_finished_packages(self, api_key, resilient_client):
        """Test deleting finished packages."""
        response = resilient_client.post(
            "/api/delete_finished",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200
        # Should return list of deleted package IDs
        result = response.json
        assert isinstance(result, list)

    def test_package_data_persistence(self, api_key, resilient_client):
        """Test that package data persists across operations."""
        # Create package
        response = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Persistence Test",
                "links": ["https://localhost/file1.zip"],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to create package: {response.status_code} - {response.text}"
        package_id = response.text

        # Get initial data
        response = resilient_client.get(
            "/api/get_package_data",
            query_string={"package_id": package_id},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_package_data: {response.status_code} - {response.text}"
        initial_data = response.json

        # Move package
        response = resilient_client.post(
            "/api/move_package",
            query_string={"destination": 1, "package_id": package_id},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to move_package: {response.status_code} - {response.text}"

        # Get data after move
        response = resilient_client.get(
            "/api/get_package_data",
            query_string={"package_id": package_id},
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to get_package_data after move: {response.status_code} - {response.text}"
        moved_data = response.json

        # Verify key data persisted
        assert moved_data["name"] == initial_data["name"]
        assert moved_data["pid"] == initial_data["pid"]

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": [package_id]},
            headers={API_KEY_HEADER: api_key}
        )


class TestQueryAndRetrieval:
    """Test data retrieval and querying."""

    def test_get_queue_with_multiple_packages(self, api_key, resilient_client):
        """Test retrieving queue with multiple packages."""
        # Ensure queue is empty
        response = resilient_client.post(
            "/api/delete_finished",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200, f"Failed to delete_finished: {response.status_code} - {response.text}"

        # Add packages to queue
        for i in range(3):
            response = resilient_client.post(
                "/api/add_package",
                json={
                    "name": f"Queue Package {i+1}",
                    "links": [f"https://localhost/qfile{i+1}.zip"],
                    "dest": 1
                },
                headers={API_KEY_HEADER: api_key}
            )
            assert response.status_code == 200, f"Failed to add package {i+1}: {response.status_code} - {response.text}"

        # Get queue
        response = resilient_client.get(
            "/api/get_queue",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200
        queue = response.json
        assert len(queue) >= 3

    def test_get_queue_data_contains_all_fields(self, api_key, resilient_client):
        """Test that queue data contains all expected fields."""
        response = resilient_client.get(
            "/api/get_queue_data",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200
        if response.json:
            package = response.json[0]
            assert "pid" in package
            assert "name" in package
            assert "links" in package

    def test_get_collector_data_contains_all_fields(self, api_key, resilient_client):
        """Test that collector data contains all expected fields."""
        response = resilient_client.get(
            "/api/get_collector_data",
            headers={API_KEY_HEADER: api_key}
        )
        assert response.status_code == 200
        if response.json:
            package = response.json[0]
            assert "pid" in package
            assert "name" in package
            assert "links" in package


class TestNewPluralBulkEndpoints:
    """Test the new plural batch operations API endpoints."""

    def test_push_and_pull_packages_to_queue(self, api_key, resilient_client):
        """Test push_packages_to_queue and pull_packages_from_queue with list and single ID."""
        # Create two packages in collector (dest=0)
        p1 = resilient_client.post(
            "/api/add_package",
            json={"name": "Plural P1", "links": ["https://localhost/plural1.zip"], "dest": 0},
            headers={API_KEY_HEADER: api_key}
        ).json
        p2 = resilient_client.post(
            "/api/add_package",
            json={"name": "Plural P2", "links": ["https://localhost/plural2.zip"], "dest": 0},
            headers={API_KEY_HEADER: api_key}
        ).json

        # Push both packages to queue using a list
        res = resilient_client.post(
            "/api/push_packages_to_queue",
            json={"package_ids": [int(p1), int(p2)]},
            headers={API_KEY_HEADER: api_key}
        )
        assert res.status_code == 200

        # Verify they are now in queue (dest=1)
        res = resilient_client.get(
            "/api/get_packages_data",
            query_string={"package_ids": f"[{int(p1)}, {int(p2)}]"},
            headers={API_KEY_HEADER: api_key}
        )
        assert res.status_code == 200
        assert len(res.json) == 2
        assert res.json[0]["dest"] == 1
        assert res.json[1]["dest"] == 1

        # Pull one back using a single ID
        res = resilient_client.post(
            "/api/pull_packages_from_queue",
            json={"package_ids": int(p1)},
            headers={API_KEY_HEADER: api_key}
        )
        assert res.status_code == 200

        # Verify destination updated
        res = resilient_client.get(
            "/api/get_packages_info",
            query_string={"package_ids": int(p1)},
            headers={API_KEY_HEADER: api_key}
        )
        assert res.status_code == 200
        assert len(res.json) == 1
        assert res.json[0]["dest"] == 0

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": [int(p1), int(p2)]},
            headers={API_KEY_HEADER: api_key}
        )

    def test_restart_files_and_get_files_data(self, api_key, resilient_client):
        """Test restart_files and get_files_data with batch queries."""
        # Create package with two files
        p_res = resilient_client.post(
            "/api/add_package",
            json={
                "name": "Plural Files Pkg",
                "links": ["https://localhost/file_a.zip", "https://localhost/file_b.zip"],
                "dest": 0
            },
            headers={API_KEY_HEADER: api_key}
        )
        pid = int(p_res.json)

        # Get package data to find file IDs
        res = resilient_client.get(
            "/api/get_packages_data",
            query_string={"package_ids": pid},
            headers={API_KEY_HEADER: api_key}
        )
        assert res.status_code == 200
        file_ids = [f["fid"] for f in res.json[0]["links"]]
        assert len(file_ids) == 2

        # Query file data using get_files_data with list
        f_res = resilient_client.get(
            "/api/get_files_data",
            query_string={"file_ids": f"[{file_ids[0]}, {file_ids[1]}]"},
            headers={API_KEY_HEADER: api_key}
        )
        assert f_res.status_code == 200
        assert len(f_res.json) == 2
        assert f_res.json[0]["fid"] == file_ids[0]
        assert f_res.json[1]["fid"] == file_ids[1]

        # Restart both files
        restart_res = resilient_client.post(
            "/api/restart_files",
            json={"file_ids": file_ids},
            headers={API_KEY_HEADER: api_key}
        )
        assert restart_res.status_code == 200

        restarted_files_data = resilient_client.get(
            "/api/get_files_data",
            query_string={"file_ids": f"[{file_ids[0]}, {file_ids[1]}]"},
            headers={API_KEY_HEADER: api_key}
        )
        assert restarted_files_data.status_code == 200
        assert [file["name"] for file in restarted_files_data.json] == [
            "httpslocalhostfile_a.zip",
            "httpslocalhostfile_b.zip",
        ]

        # Restart packages using restart_packages
        restart_p_res = resilient_client.post(
            "/api/restart_packages",
            json={"package_ids": pid},
            headers={API_KEY_HEADER: api_key}
        )
        assert restart_p_res.status_code == 200

        restarted_data = resilient_client.get(
            "/api/get_files_data",
            query_string={"file_ids": f"[{file_ids[0]}, {file_ids[1]}]"},
            headers={API_KEY_HEADER: api_key}
        )
        assert restarted_data.status_code == 200
        assert [file["name"] for file in restarted_data.json] == [
            "httpslocalhostfile_a.zip",
            "httpslocalhostfile_b.zip",
        ]

        # Clean up
        resilient_client.post(
            "/api/delete_packages",
            json={"package_ids": pid},
            headers={API_KEY_HEADER: api_key}
        )


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
