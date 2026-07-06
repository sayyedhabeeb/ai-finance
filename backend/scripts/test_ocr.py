import os
import pytesseract
from PIL import Image
import io

tesseract_path = r"C:\Users\SAYYED HABEEB\Downloads\ai finance Z ai\ai-financial-brain\tesseract_local\tesseract.exe"
print(f"Checking if Tesseract exists at path: {tesseract_path}")
exists = os.path.exists(tesseract_path)
print(f"Exists: {exists}")

if exists:
    pytesseract.pytesseract.tesseract_cmd = tesseract_path
    
    # Create a simple image with text "TOTAL AMOUNT: Rs. 150.00"
    from PIL import ImageDraw, ImageFont
    img = Image.new('RGB', (300, 100), color = (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.text((10,10), "TOTAL AMOUNT: Rs. 150.00", fill=(0,0,0))
    
    try:
        text = pytesseract.image_to_string(img)
        print("OCR Succeeded!")
        print(f"Extracted Text:\n{text}")
    except Exception as e:
        print(f"OCR Failed with error: {e}")
else:
    print("Tesseract binary not found at the expected path!")
