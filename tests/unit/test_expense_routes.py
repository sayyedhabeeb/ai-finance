import unittest
from unittest.mock import AsyncMock, MagicMock
from fastapi.testclient import TestClient
from backend.api.app import app
from backend.api.middleware.auth import encode_jwt

class TestExpenseRoutes(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mock_db = MagicMock()
        mock_db.fetch_one = AsyncMock(return_value={"id": "12345678-1234-5678-1234-567812345678", "user_id": "test_user_123", "raw_data": {}})
        mock_db.execute = AsyncMock(return_value=None)
        app.state.db = mock_db

        self.client = TestClient(app, base_url="http://localhost")
        self.user_id = "test_user_123"
        self.token = encode_jwt({"sub": self.user_id})
        self.headers = {"Authorization": f"Bearer {self.token}"}

    def test_patch_status_validation_invalid_status(self):
        response = self.client.patch(
            "/api/v1/expenses/12345678-1234-5678-1234-567812345678",
            headers=self.headers,
            json={"status": "invalid_status"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("Invalid status", response.json()["detail"])

    def test_patch_status_validation_forbidden_fields(self):
        response = self.client.patch(
            "/api/v1/expenses/12345678-1234-5678-1234-567812345678",
            headers=self.headers,
            json={"user_id": "hacker_user"},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("cannot be updated", response.json()["detail"])

    def test_patch_validation_negative_amount(self):
        response = self.client.patch(
            "/api/v1/expenses/12345678-1234-5678-1234-567812345678",
            headers=self.headers,
            json={"amount": -50.0},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("Amount must be a positive number", response.json()["detail"])

    def test_patch_validation_empty_merchant(self):
        response = self.client.patch(
            "/api/v1/expenses/12345678-1234-5678-1234-567812345678",
            headers=self.headers,
            json={"merchant": "   "},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("Merchant name cannot be empty", response.json()["detail"])

    def test_patch_validation_empty_category(self):
        response = self.client.patch(
            "/api/v1/expenses/12345678-1234-5678-1234-567812345678",
            headers=self.headers,
            json={"category": ""},
        )
        self.assertEqual(response.status_code, 422)
        self.assertIn("Category cannot be empty", response.json()["detail"])

    def test_patch_status_success(self):
        response = self.client.patch(
            "/api/v1/expenses/12345678-1234-5678-1234-567812345678",
            headers=self.headers,
            json={"status": "paid", "merchant": "Corrected Merchant", "amount": 250.50},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"])
        self.assertEqual(response.json()["merchant"], "Corrected Merchant")
        self.assertEqual(response.json()["amount"], 250.50)

    def test_ownership_check_rejection(self):
        app.state.db.fetch_one = AsyncMock(return_value={"id": "12345678-1234-5678-1234-567812345678", "user_id": "other_user_456", "raw_data": {}})
        response = self.client.patch(
            "/api/v1/expenses/12345678-1234-5678-1234-567812345678",
            headers=self.headers,
            json={"status": "paid"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("You may only access your own resources", response.json()["detail"])

    def test_delete_ownership_check_rejection(self):
        app.state.db.fetch_one = AsyncMock(return_value={"id": "12345678-1234-5678-1234-567812345678", "user_id": "other_user_456"})
        response = self.client.delete(
            "/api/v1/expenses/12345678-1234-5678-1234-567812345678",
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 403)

    def test_file_download_ownership_check_rejection(self):
        app.state.db.fetch_one = AsyncMock(return_value={"id": "12345678-1234-5678-1234-567812345678", "user_id": "other_user_456", "original_filename": "secret.pdf", "file_format": "pdf"})
        response = self.client.get(
            "/api/v1/documents/12345678-1234-5678-1234-567812345678/file",
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("You may only access your own resources", response.json()["detail"])

    async def test_get_expenses_deduplication_service(self):
        from backend.services.expense_service import ExpenseService
        mock_db = MagicMock()
        # Simulate scalar subquery output: 1 expense row with doc_file_id
        mock_db.fetch_all = AsyncMock(return_value=[
            {
                "id": "12345678-1234-5678-1234-567812345678",
                "user_id": "test_user_123",
                "merchant": "AMRUT SAGAR",
                "amount": 150.0,
                "category": "Food",
                "due_date": "2026-07-29",
                "status": "paid",
                "raw_data": {"filename": "amrut.png", "file_format": "png"},
                "doc_file_id": "doc_file_999",
            }
        ])
        service = ExpenseService(mock_db)
        expenses = await service.get_expenses("test_user_123")
        self.assertEqual(len(expenses), 1)
        self.assertEqual(expenses[0]["raw_data"]["file_id"], "doc_file_999")

