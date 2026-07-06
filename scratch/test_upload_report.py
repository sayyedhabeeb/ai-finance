import json
import urllib.request

EXAMPLE_REPORT = """📈 Executive Financial Summary
Total Income: ₹8,50,000.00
Total Expenses: ₹4,88,250.00
Net Profit: ₹3,61,750.00 (Net Margin: 42.5%)
Current Assets: ₹54,50,000.00 (Cash, Inventory, Gold, Fixed Deposits)

🏦 Business Profitability Breakdown
Grocery Wholesale Business
Revenue: ₹5,50,000.00
Direct Costs: ₹3,10,000.00
Net Profit: ₹2,40,000.00 (43.6% Margin)

Retail Food Delivery App Franchise
Revenue: ₹3,00,000.00
Direct Costs: ₹1,78,250.00
Net Profit: ₹1,21,750.00 (40.5% Margin)

📑 Itemised Expense Ledger (May 2026)
Date Category Description / Vendor Payment Mode Amount (₹) Status
02-May-2026 Grocery Bulk Rice & Wheat Procurement (Wholesale Market) Current A/C NetBanking 1,80,000.00 Settled
04-May-2026 Fuel Diesel for Delivery Vans (HP CL Pump) Business Credit Card 12,50,000.00 Settled
05-May-2026 Subscriptions Zoho One CFO ERP & Accounting Suite (Annual) Corporate Credit Card 42,000.00 Settled
08-May-2026 Transportation Local Tempo Freight Charges (Mandi to Godown) Cash 8,50,000.00 Settled
10-May-2026 Medicine Employee Health Checkup & First Aid Restock UPI (GPay) 4,50,000.00 Settled
12-May-2026 Fashion Staff Uniforms with Embroidered Business Logo UPI (PhonePe) 18,000.00 Settled
14-May-2026 Food Catering for Monthly Business Stakeholders Meeting Business Credit Card 12,50,000.00 Settled
15-May-2026 Grocery Dairy & Packaged Snacks Inventory Refill Current A/C NetBanking 1,30,000.00 Settled
18-May-2026 Fuel Petrol for Delivery Bikes (Indian Oil) UPI (GPay) 8,250.00 Settled
19-May-2026 Transportation Commercial Vehicle Insurance Renewal (Digit) NetBanking 32,000.00 Settled
20-May-2026 Subscriptions Internet Leased Line & Cloud Telephony (Airtel) Corporate Credit Card 6,50,000.00 Settled
21-May-2026 Fashion Safety Boots for Warehouse Handling Labor Cash 9,50,000.00 Settled
22-May-2026 Medicine Personal Family Health Insurance Premium EMI NetBanking 14,000.00 Settled
22-May-2026 Food Refreshments & Tea Vendor Daily Tab for Workers Cash 4,50,000.00 Settled

💰 Current Asset Inventory
Business Liquid Cash: ₹6,50,000.00 (Current Bank Account)
Warehouse Stock Value: ₹28,00,000.00 (Wholesale Grocery Inventory)
Fixed Deposits (FD): ₹12,00,000.00 (SBI Business Security Collateral)
Physical Gold Reserves: ₹8,00,000.00 (Sovereign Gold Bars for Inflation Hedge)"""

def run_test():
    url = "http://127.0.0.1:8000/api/v1/portfolio/upload-report"
    payload = {
        "user_id": "usr_demo_001",
        "report_text": EXAMPLE_REPORT
    }
    
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer demo-token"},
        method="POST"
    )
    
    print("Sending POST request to upload-report...")
    try:
        with urllib.request.urlopen(req) as response:
            res_data = json.loads(response.read().decode("utf-8"))
            print("Response Code: 200")
            print("Response Body:")
            print(json.dumps(res_data, indent=2))
            
            # Fetch holdings
            holdings_url = "http://127.0.0.1:8000/api/v1/portfolio/holdings?user_id=usr_demo_001"
            h_req = urllib.request.Request(
                holdings_url,
                headers={"Authorization": "Bearer demo-token"}
            )
            with urllib.request.urlopen(h_req) as h_response:
                h_data = json.loads(h_response.read().decode("utf-8"))
                print("\nParsed holdings in portfolio after report upload:")
                for h in h_data:
                    print(f"- {h['symbol']} ({h['asset_type']}): Quantity={h['quantity']}, MarketValue={h['market_value']}, Sector={h['sector']}")
    except Exception as e:
        print("Error during test run:", e)
        if hasattr(e, "read"):
            print("Error details:", e.read().decode("utf-8"))

if __name__ == "__main__":
    run_test()
