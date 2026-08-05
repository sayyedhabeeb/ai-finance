"""Unit tests for _parse_bill_text amount extraction in ExpenseService.

Tests cover:
  a) Multi-line Apollo Hospitals case (TOTAL / Rs. / amount on separate lines)
  b) SUBTOTAL vs TOTAL disambiguation (compound word on same line)
  c) Single-line total regression (no change from existing behavior)
  d) SUBTOTAL-only guard (no real total present)
  e) AMRUT SAGAR real OCR — only "Sub Total" present (two words), no final Total
  f) Donne Biryani real OCR — Grand Total with garbled ₹ (‰) symbol
  g) "Sub Total" two-word form must NOT match bare TOTAL on same line
"""

import unittest
from unittest.mock import MagicMock

from backend.services.expense_service import ExpenseService


class TestParseBillTextAmountExtraction(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        mock_db = MagicMock()
        self.service = ExpenseService(mock_db)

    async def test_multiline_total_apollo_hospitals(self):
        """Case (a): TOTAL, Rs., and amount each on their own line.

        This is the exact OCR output from the Apollo Hospitals estimate.
        The parser must extract 2290000.0 (Indian lakh-style: 22,90,000.00).
        """
        ocr_text = (
            "#1, Health City, Arilova, Visakhapatnam - 530 040, Andhra Pradesh, India\n"
            "T: +91 891 2868 000 F: +91 891 2668 222\n"
            "\n"
            "22.05.2021\n"
            "\n"
            "ESTIMATE\n"
            "\n"
            "PATIENT NAME : MR. KHAJA HASANUDDIN\n"
            "AGE/SEX : 41 YEARS /MALE\n"
            "CONSULTANT : DR. RAJIB PAUL\n"
            "DIAGNOSIS/TREATMENT : SEVERE COVID-19,ARDS\n"
            "CATEGORY : ICU/SEMI PRIVAE WARD\n"
            "\n"
            "Particulars\n"
            "Amount (Rs)\n"
            "\n"
            "1. ACCOMMODATION\n"
            "2. INVESTIGATIONS\n"
            "3. MEDICINES&CONSUMABLES\n"
            "4. EQUIPMENTS\n"
            "5. PROFESSIONAL CHARGES\n"
            "\n"
            "4,20,000.00\n"
            "4,90,000.00\n"
            "11,50,000.00\n"
            "1,40,000.00\n"
            "90,000.00\n"
            "\n"
            "TOTAL\n"
            "\n"
            "Rs.\n"
            "\n"
            "22,90,000.00\n"
            "\n"
            "Note: Please note that the above mentioned amount is only estimate figure.\n"
        )
        result = await self.service._parse_bill_text(ocr_text)
        self.assertIsNotNone(result, "Parser returned None for valid OCR text")
        expected = 2290000.0
        actual = result["amount"]
        print(f"  [Apollo Hospitals] Expected: {expected}, Got: {actual}")
        self.assertEqual(actual, expected,
                         f"Multi-line TOTAL extraction failed: expected {expected}, got {actual}")

    async def test_subtotal_vs_total_disambiguation(self):
        """Case (b): SUBTOTAL followed by TOTAL on separate lines.

        Must pick TOTAL (1200.0), NOT SUBTOTAL (1000.0).
        'SUBTOTAL' must NOT match the bare TOTAL pattern.
        """
        ocr_text = (
            "Some Restaurant\n"
            "Date: 01/01/2025\n"
            "\n"
            "Item 1    500.00\n"
            "Item 2    500.00\n"
            "\n"
            "SUBTOTAL: 1,000.00\n"
            "Tax (20%): 200.00\n"
            "TOTAL: 1,200.00\n"
            "\n"
            "Thank you!\n"
        )
        result = await self.service._parse_bill_text(ocr_text)
        self.assertIsNotNone(result, "Parser returned None for valid OCR text")
        expected = 1200.0
        actual = result["amount"]
        print(f"  [SUBTOTAL vs TOTAL] Expected: {expected}, Got: {actual}")
        self.assertEqual(actual, expected,
                         f"SUBTOTAL/TOTAL disambiguation failed: expected {expected}, got {actual}")

    async def test_single_line_total_regression(self):
        """Case (c): Single-line 'Total Amount: Rs. 500.00' — existing behavior.

        Must continue to extract 500.0 correctly (regression guard).
        """
        ocr_text = (
            "AMRUT SAGAR\n"
            "Fast Food & Restaurant\n"
            "Date: 16/09/23\n"
            "\n"
            "ONION UTTAPAM    130.00\n"
            "COLD COFFEE      185.00\n"
            "\n"
            "Total Amount: Rs. 500.00\n"
            "\n"
            "Thank you!\n"
        )
        result = await self.service._parse_bill_text(ocr_text)
        self.assertIsNotNone(result, "Parser returned None for valid OCR text")
        expected = 500.0
        actual = result["amount"]
        print(f"  [Single-line Total] Expected: {expected}, Got: {actual}")
        self.assertEqual(actual, expected,
                         f"Single-line total regression: expected {expected}, got {actual}")

    async def test_bare_total_does_not_match_subtotal(self):
        """Case (d): Only SUBTOTAL present, no TOTAL — should NOT use subtotal."""
        ocr_text = (
            "Some Shop\n"
            "Item A    Rs. 300.00\n"
            "Item B    Rs. 400.00\n"
            "\n"
            "SUBTOTAL\n"
            "\n"
            "700.00\n"
            "\n"
            "Discount: 50.00\n"
        )
        result = await self.service._parse_bill_text(ocr_text)
        self.assertIsNotNone(result, "Parser returned None for valid OCR text")
        actual = result["amount"]
        print(f"  [SUBTOTAL-only guard] Got: {actual} (should NOT be 700.0 from SUBTOTAL look-ahead)")
        self.assertNotEqual(actual, 700.0,
                            "SUBTOTAL was incorrectly treated as TOTAL via look-ahead")

    async def test_amrut_sagar_real_ocr_sub_total_only(self):
        """Case (e): AMRUT SAGAR real OCR text — only 'Sub Total : 315.00' present.

        The OCR text is truncated; there is no final Total line. The parser
        must NOT extract the Sub Total (315.00) as the final amount. Since
        no valid total exists in the data, it should fall back to 0.0.
        """
        ocr_text = (
            "AMRUT SAGAR\n"
            "rast Food & Restaurant\n"
            "Shop No.2&3,Rizvi Palace\n"
            "Hill Road ,Bandra(W) Mumbai 50\n"
            "ph; 26406669 , 26407665\n"
            "ph;26515700, 26495655\n"
            "Mob :9224292412, 9769174272\n"
            "saces077 400-308 CASH MENO =---=-\n"
            "Date; 16/09/23 B111 No. :\n"
            "Pboy: ABDUL SALAM\n"
            "\n"
            "ONION UTTAPAM | ey 130\n"
            "COLD COFFEE SHAKE 4 185) 185\n"
            "Sub Total : 315.00\n"
            "\n"
            "CGST @2.5% : 7.88\n"
            "\n"
            "SGST @2.5% : 7.88\n"
            "\n"
            "San\n"
            "\n"
        )
        result = await self.service._parse_bill_text(ocr_text)
        self.assertIsNotNone(result, "Parser returned None for valid OCR text")
        actual = result["amount"]
        print(f"  [AMRUT SAGAR real OCR] Got: {actual} (must NOT be 315.0 from Sub Total)")
        self.assertNotEqual(actual, 315.0,
                            "'Sub Total : 315.00' was incorrectly treated as the final total")

    async def test_donne_biryani_real_ocr_grand_total_garbled_rupee(self):
        """Case (f): Donne Biryani real OCR — 'Grand Total ‰517.00'.

        Tesseract garbled ₹ as ‰ (per-mille sign). The parser must recognise
        ‰ as a garbled ₹ in total-line context and extract 517.0.
        """
        ocr_text = (
            "Donne Biryani Palace\n"
            "\n"
            "301/A, 5th Main Rd, opposite State\n"
            "bank of India, 3rd Stage 4th Block,\n"
            "West of Chord Road 1st Stage,\n"
            "Basaveshwar Nagar, Bengaluru,\n"
            "\n"
            "560079\n"
            "\n"
            "Name:\n"
            "\n"
            "Date: 14/07/23 Dine In: 11\n"
            "iR 12\n"
            "Cashier: biller Bill No.: 13937\n"
            "\n"
            "Item Qty. Price Amount\n"
            "\n"
            "Chicken Biryani 1 99,00 99.00\n"
            "| Mutton Biryani 1 229.00 229.00\n"
            "Chicken Lolipop 1 169.00 169.00\n"
            "\x89Mineral Water 1 20.00 20.00\n"
            "\n"
            "Total Qty: 4 Sub Total 517.00\n"
            "\n"
            "Grand Total \x89517.00\n"
            "\n"
            "Thank You Visit Again\n"
            "\n"
        )
        result = await self.service._parse_bill_text(ocr_text)
        self.assertIsNotNone(result, "Parser returned None for valid OCR text")
        expected = 517.0
        actual = result["amount"]
        print(f"  [Donne Biryani] Expected: {expected}, Got: {actual}")
        self.assertEqual(actual, expected,
                         f"Grand Total with garbled ₹ failed: expected {expected}, got {actual}")

    async def test_sub_total_two_word_variants_all_rejected(self):
        """Case (g): Verify all two-word Sub Total variants are rejected.

        'Sub Total', 'Sub  Total' (double space), 'Sub-Total' must all be
        rejected by _has_sub_prefix, not just compound 'SUBTOTAL'.
        """
        for variant, label in [
            ("Sub Total: 500.00\nTOTAL: 600.00", "Sub Total (space)"),
            ("Sub  Total: 500.00\nTOTAL: 600.00", "Sub  Total (double space)"),
            ("Sub-Total: 500.00\nTOTAL: 600.00", "Sub-Total (hyphen)"),
            ("sub.total: 500.00\nTOTAL: 600.00", "sub.total (dot)"),
        ]:
            ocr_text = f"Some Shop\n{variant}\nThank you\n"
            result = await self.service._parse_bill_text(ocr_text)
            self.assertIsNotNone(result)
            actual = result["amount"]
            print(f"  [{label}] Expected: 600.0, Got: {actual}")
            self.assertEqual(actual, 600.0,
                             f"{label}: expected 600.0 (TOTAL), got {actual} (probably Sub Total)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
