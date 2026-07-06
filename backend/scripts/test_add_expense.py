import requests
import json

url = "http://localhost:8000/api/v1/expenses"
payload = {
    "user_id": "usr_demo_001",
    "merchant": "Test Merchant",
    "amount": 120.50,
    "category": "Food",
    "frequency": "one-time",
    "due_date": "2026-05-18",
    "status": "pending"
}

headers = {
    "Content-Type": "application/json",
    "Authorization": "Bearer demo-token"
}

try:
    response = requests.post(url, json=payload, headers=headers)
    print(f"Status Code: {response.status_code}")
    print(f"Response: {response.text}")
except Exception as e:
    print(f"Error: {e}")
