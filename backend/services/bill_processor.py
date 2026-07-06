"""
Bill Processor - handles OCR, PDF parsing, CSV parsing, and expense categorization.
This is a standalone service with no dependencies on other project services.
"""
import io
import logging
import os
import re
import uuid
from datetime import date, datetime

from backend.observability.metrics import OCR_FAILURES_TOTAL

logger = logging.getLogger(__name__)

# Category detection keywords
CATEGORY_KEYWORDS = {
    "healthcare": [
        "pharmacy",
        "medical",
        "hospital",
        "clinic",
        "doctor",
        "apollo",
        "medplus",
        "netmeds",
        "1mg",
        "medicine",
        "tablet",
        "capsule",
        "syrup",
        "health",
    ],
    "food": [
        "restaurant",
        "hotel",
        "cafe",
        "swiggy",
        "zomato",
        "dunzo",
        "dominos",
        "pizza",
        "burger",
        "biryani",
        "dhaba",
        "canteen",
        "bakery",
        "food",
    ],
    "transport": [
        "petrol",
        "fuel",
        "bpcl",
        "hpcl",
        "iocl",
        "uber",
        "ola",
        "rapido",
        "metro",
        "bus",
        "auto",
        "taxi",
        "toll",
        "parking",
        "irctc",
        "train",
    ],
    "utilities": [
        "electricity",
        "bescom",
        "mseb",
        "tneb",
        "tata power",
        "water",
        "wifi",
        "broadband",
        "jio",
        "airtel",
        "vodafone",
        "bsnl",
        "gas",
        "lpg",
    ],
    "shopping": [
        "amazon",
        "flipkart",
        "myntra",
        "ajio",
        "nykaa",
        "reliance",
        "dmart",
        "big bazaar",
        "shopping",
        "mall",
        "store",
        "mart",
        "supermarket",
    ],
    "entertainment": [
        "netflix",
        "prime",
        "hotstar",
        "spotify",
        "youtube",
        "cinema",
        "pvr",
        "inox",
        "movie",
        "game",
        "subscription",
    ],
    "education": [
        "school",
        "college",
        "university",
        "course",
        "tuition",
        "coaching",
        "udemy",
        "coursera",
        "book",
        "stationery",
    ],
    "banking": ["emi", "loan", "credit card", "insurance", "premium", "sip", "mutual fund"],
}

AMOUNT_PATTERNS = [
    (
        r"(?:grand\s*total|net\s*total|total\s*amount|amount\s*paid|total\s*due|total)"
        r"[:\s]*[₹Rs\.]*\s*(\d{1,6}[,.]?\d{0,3}[.]?\d{0,2})"
    ),
    r"[₹Rs]\s*(\d{1,6}[,.]?\d{0,3}[.]?\d{0,2})",
    r"(\d{1,6}[,.]?\d{0,3}[.]?\d{2})\s*(?:/-|only|rupees)",
]

DATE_PATTERNS = [
    r"(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4})",
    r"(\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*\s+\d{2,4})",
    r"(\d{4}[\/\-\.]\d{1,2}[\/\-\.]\d{1,2})",
]


def detect_category(text: str) -> str:
    """Detect an expense category from free-form bill or transaction text."""
    try:
        text_lower = text.lower()
        for category, keywords in CATEGORY_KEYWORDS.items():
            if any(kw in text_lower for kw in keywords):
                return category
        return "general"
    except Exception as exc:
        logger.exception("Category detection failed")
        return "general"


def extract_amount(text: str) -> float:
    """Extract the most likely bill amount from OCR or statement text."""
    try:
        for pattern in AMOUNT_PATTERNS:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                amount_str = matches[-1].replace(",", "").replace(" ", "")
                try:
                    amount = float(amount_str)
                    if 1 <= amount <= 999999:
                        return round(amount, 2)
                except ValueError:
                    continue
        return 0.0
    except Exception as exc:
        logger.exception("Amount extraction failed")
        return 0.0


def extract_date(text: str) -> str:
    """Extract the first recognizable transaction date from text."""
    try:
        for pattern in DATE_PATTERNS:
            matches = re.findall(pattern, text, re.IGNORECASE)
            if matches:
                return matches[0]
        return str(date.today())
    except Exception as exc:
        logger.exception("Date extraction failed")
        return str(date.today())


def extract_merchant(text: str) -> str:
    """Extract a likely merchant name from the first readable bill lines."""
    try:
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        for line in lines[:5]:
            if (
                3 < len(line) < 80
                and not re.match(r"^[\d\s\-\+\*\/₹Rs\.]+$", line)
                and not any(
                    kw in line.lower()
                    for kw in ["receipt", "bill", "invoice", "tax invoice"]
                )
            ):
                return line
        return "Unknown Merchant"
    except Exception as exc:
        logger.exception("Merchant extraction failed")
        return "Unknown Merchant"


def extract_items(text: str) -> list:
    """Extract likely line-item names from bill text."""
    try:
        items = []
        lines = text.split("\n")
        item_pattern = re.compile(r"^(.+?)\s+(?:₹|Rs\.?)?\s*(\d+[\.,]\d{2})", re.IGNORECASE)
        for line in lines:
            match = item_pattern.match(line.strip())
            if match:
                item_name = match.group(1).strip()
                if 2 < len(item_name) < 100:
                    items.append(item_name)
        return items[:20]
    except Exception as exc:
        logger.exception("Item extraction failed")
        return []


def parse_text_to_expense(raw_text: str, user_id: str) -> dict:
    """Parse extracted text into a structured expense dictionary."""
    try:
        merchant = extract_merchant(raw_text)
        amount = extract_amount(raw_text)
        expense_date = extract_date(raw_text)
        category = detect_category(raw_text + " " + merchant)
        items = extract_items(raw_text)

        payment_method = "unknown"
        for method in ["upi", "cash", "card", "credit", "debit", "net banking", "paytm", "phonepe", "gpay"]:
            if method in raw_text.lower():
                payment_method = method.upper()
                break

        return {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "merchant": merchant,
            "amount": amount,
            "income": 0.0,
            "category": category,
            "date": expense_date or str(date.today()),
            "items": items,
            "payment_method": payment_method,
            "raw_text": raw_text[:2000],
            "confidence": 0.8 if amount > 0 else 0.4,
            "source": "bill_upload",
            "uploaded_at": datetime.now().isoformat(),
        }
    except Exception as exc:
        logger.exception("Text parsing failed")
        return {
            "id": str(uuid.uuid4()),
            "user_id": user_id,
            "merchant": "Unknown Merchant",
            "amount": 0.0,
            "income": 0.0,
            "category": "general",
            "date": str(date.today()),
            "items": [],
            "payment_method": "unknown",
            "raw_text": raw_text[:2000],
            "confidence": 0.0,
            "source": "bill_upload",
            "uploaded_at": datetime.now().isoformat(),
            "error": str(exc),
        }


async def parse_image_bill(image_bytes: bytes, user_id: str) -> dict:
    """OCR a bill image using pytesseract and return structured expense."""
    try:
        import pytesseract
        from PIL import Image, ImageEnhance, ImageFilter

        tesseract_path = os.getenv(
            "TESSERACT_PATH",
            r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        )
        if os.path.exists(tesseract_path):
            pytesseract.pytesseract.tesseract_cmd = tesseract_path

        image = Image.open(io.BytesIO(image_bytes))
        if image.mode != "RGB":
            image = image.convert("RGB")

        image = ImageEnhance.Contrast(image).enhance(2.0)
        image = ImageEnhance.Sharpness(image).enhance(2.0)
        image = image.filter(ImageFilter.SHARPEN)

        raw_text = pytesseract.image_to_string(image, config="--psm 6")
        if not raw_text.strip():
            raw_text = pytesseract.image_to_string(image)

        result = parse_text_to_expense(raw_text, user_id)
        result["source"] = "image_ocr"
        return result
    except ImportError:
        OCR_FAILURES_TOTAL.labels(source="bill_processor_image", reason="missing_ocr_dependency").inc()
        logger.error("pytesseract not installed. Run: pip install pytesseract Pillow")
        return {
            "user_id": user_id,
            "error": "OCR not available - pytesseract not installed",
            "amount": 0.0,
            "merchant": "Unknown",
            "category": "general",
            "date": str(date.today()),
            "items": [],
            "source": "error",
        }
    except Exception as exc:
        OCR_FAILURES_TOTAL.labels(source="bill_processor_image", reason=type(exc).__name__).inc()
        logger.exception("Image OCR failed")
        return {
            "user_id": user_id,
            "error": str(exc),
            "amount": 0.0,
            "merchant": "Unknown",
            "category": "general",
            "date": str(date.today()),
            "items": [],
            "source": "error",
        }


async def parse_pdf_bill(pdf_bytes: bytes, user_id: str) -> dict:
    """Extract text from PDF bill using pdfplumber and return structured expense."""
    try:
        import pdfplumber

        full_text = ""
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    full_text += text + "\n"

        if not full_text.strip():
            return {
                "user_id": user_id,
                "error": "PDF has no readable text (may be scanned)",
                "amount": 0.0,
                "merchant": "Unknown",
                "category": "general",
                "date": str(date.today()),
                "items": [],
                "source": "error",
            }

        result = parse_text_to_expense(full_text, user_id)
        result["source"] = "pdf_parse"
        return result
    except ImportError:
        OCR_FAILURES_TOTAL.labels(source="bill_processor_pdf", reason="missing_pdfplumber").inc()
        logger.error("pdfplumber not installed. Run: pip install pdfplumber")
        return {
            "user_id": user_id,
            "error": "PDF parsing not available",
            "amount": 0.0,
            "merchant": "Unknown",
            "category": "general",
            "date": str(date.today()),
            "items": [],
            "source": "error",
        }
    except Exception as exc:
        OCR_FAILURES_TOTAL.labels(source="bill_processor_pdf", reason=type(exc).__name__).inc()
        logger.exception("PDF parsing failed")
        return {
            "user_id": user_id,
            "error": str(exc),
            "amount": 0.0,
            "merchant": "Unknown",
            "category": "general",
            "date": str(date.today()),
            "items": [],
            "source": "error",
        }


async def parse_csv_statement(file_bytes: bytes, filename: str, user_id: str) -> list:
    """Parse a CSV or Excel bank statement into a list of expense dictionaries."""
    try:
        import pandas as pd

        if filename.lower().endswith((".xlsx", ".xls")):
            df = pd.read_excel(io.BytesIO(file_bytes))
        else:
            try:
                df = pd.read_csv(io.BytesIO(file_bytes), encoding="utf-8")
            except UnicodeDecodeError:
                df = pd.read_csv(io.BytesIO(file_bytes), encoding="latin-1")

        df.columns = [str(column).strip() for column in df.columns]

        date_col = next(
            (
                column
                for column in df.columns
                if any(keyword in column.lower() for keyword in ["date", "txn", "transaction", "posting"])
            ),
            None,
        )
        desc_col = next(
            (
                column
                for column in df.columns
                if any(
                    keyword in column.lower()
                    for keyword in ["description", "narration", "details", "particular", "merchant", "remarks"]
                )
            ),
            None,
        )
        debit_col = next(
            (
                column
                for column in df.columns
                if any(keyword in column.lower() for keyword in ["debit", "withdrawal", "dr", "amount"])
            ),
            None,
        )
        credit_col = next(
            (
                column
                for column in df.columns
                if any(keyword in column.lower() for keyword in ["credit", "deposit", "cr", "income"])
            ),
            None,
        )

        expenses = []
        for _, row in df.iterrows():
            try:
                description = str(row.get(desc_col, "")) if desc_col else ""
                if not description or description == "nan":
                    continue

                debit_val = row.get(debit_col, 0) if debit_col else 0
                credit_val = row.get(credit_col, 0) if credit_col else 0

                try:
                    debit = float(str(debit_val).replace(",", "").replace("₹", "").strip() or 0)
                except (ValueError, TypeError):
                    debit = 0.0
                try:
                    credit = float(str(credit_val).replace(",", "").replace("₹", "").strip() or 0)
                except (ValueError, TypeError):
                    credit = 0.0

                if debit == 0 and credit == 0:
                    continue

                row_date = str(row.get(date_col, date.today())) if date_col else str(date.today())

                expense = {
                    "id": str(uuid.uuid4()),
                    "user_id": user_id,
                    "merchant": description[:200],
                    "amount": debit,
                    "income": credit,
                    "category": detect_category(description),
                    "date": row_date,
                    "items": [],
                    "payment_method": "bank_transfer",
                    "raw_text": description,
                    "confidence": 0.9,
                    "source": "csv_import",
                    "uploaded_at": datetime.now().isoformat(),
                }
                expenses.append(expense)
            except Exception as row_err:
                logger.warning("Skipping row due to error: %s", row_err)
                continue

        return expenses
    except ImportError:
        OCR_FAILURES_TOTAL.labels(source="bill_processor_csv", reason="missing_pandas").inc()
        logger.error("pandas not installed. Run: pip install pandas openpyxl")
        return []
    except Exception as exc:
        OCR_FAILURES_TOTAL.labels(source="bill_processor_csv", reason=type(exc).__name__).inc()
        logger.exception("CSV parsing failed")
        return []
