import io

import requests
from PIL import Image, ImageDraw

url = "http://localhost:8000/api/v1/expenses/upload"

# Create a mock invoice image
img = Image.new('RGB', (400, 200), color = (255, 255, 255))
d = ImageDraw.Draw(img)
d.text((10,10), "INVOICE\n\nFrom: Swiggy Restaurant\nDate: 2026-05-18\nAmount: Rs. 450.00\nCategory: Food", fill=(0,0,0))

# Save image to bytes
buf = io.BytesIO()
img.save(buf, format='PNG')
buf.seek(0)

files = {
    'file': ('invoice.png', buf, 'image/png')
}

headers = {
    "Authorization": "Bearer demo-token"
}

try:
    response = requests.post(url, files=files, headers=headers)
    print(f"Status Code: {response.status_code}")
    print(f"Response: {response.text}")
except Exception as e:
    print(f"Error: {e}")
