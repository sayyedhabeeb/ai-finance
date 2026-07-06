import logging
from decimal import Decimal
from typing import List, Optional, Dict, Any
from datetime import datetime, date
import uuid
import re
import hashlib
from backend.models.portfolio import Holding, HoldingCreate, Transaction, TransactionCreate, PortfolioSummary, PortfolioAllocation, PortfolioRisk
from backend.services.analytics.portfolio_analytics import PortfolioAnalytics
from backend.services.risk.risk_analyzer import RiskAnalyzer
from backend.services.document_storage import DocumentStorageService

logger = logging.getLogger(__name__)

class PortfolioService:
    def __init__(self, db):
        self.db = db

    async def _ensure_user_exists(self, user_id: str) -> None:
        await self.db.execute(
            """
            INSERT INTO users (id, email, name, risk_profile)
            VALUES ($1, $2, $3, 'moderate')
            ON CONFLICT (id) DO NOTHING
            """,
            user_id,
            f"{user_id}@local.aifinbrain",
            "Local User",
        )

    async def add_holding(self, holding: HoldingCreate) -> Dict[str, Any]:
        """Add or update a holding in the database."""
        await self._ensure_user_exists(holding.user_id)
        # Check if holding exists
        existing = await self.db.fetch_one(
            "SELECT id, quantity, buy_price FROM holdings WHERE user_id = $1 AND symbol = $2",
            holding.user_id, holding.symbol
        )

        if existing:
            # Update existing holding (weighted average price)
            new_qty = Decimal(existing["quantity"]) + holding.quantity
            if new_qty > 0:
                new_avg_price = (Decimal(existing["quantity"]) * Decimal(existing["buy_price"]) + 
                                holding.quantity * holding.buy_price) / new_qty
            else:
                new_avg_price = Decimal("0.00")
            
            await self.db.execute(
                """
                UPDATE holdings 
                SET quantity = $1, buy_price = $2, asset_type = $3,
                    market_value = CASE
                        WHEN current_price IS NULL THEN NULL
                        ELSE $1 * current_price
                    END,
                    updated_at = NOW()
                WHERE id = $4
                """,
                new_qty, new_avg_price, holding.asset_type, existing["id"]
            )
            return {"status": "updated", "id": str(existing["id"])}
        else:
            # Insert new holding
            new_id = uuid.uuid4()
            await self.db.execute(
                """
                INSERT INTO holdings (id, user_id, symbol, asset_type, quantity, buy_price, created_at, updated_at)
                VALUES ($1, $2, $3, $4, $5, $6, NOW(), NOW())
                """,
                new_id, holding.user_id, holding.symbol, holding.asset_type, holding.quantity, holding.buy_price
            )
            return {"status": "created", "id": str(new_id)}

    async def update_holding(self, user_id: str, symbol: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Update an existing holding."""
        existing = await self.db.fetch_one(
            "SELECT id FROM holdings WHERE user_id = $1 AND symbol = $2",
            user_id,
            symbol.upper(),
        )
        if not existing:
            return {"status": "not_found"}

        allowed = ["quantity", "buy_price", "current_price", "asset_type", "sector", "industry", "exchange"]
        values = []
        assignments = []
        for column in allowed:
            if column in updates and updates[column] is not None:
                values.append(updates[column])
                assignments.append(f"{column} = ${len(values)}")

        if not assignments:
            return {"status": "unchanged", "id": str(existing["id"])}

        values.append(existing["id"])
        await self.db.execute(
            f"""
            UPDATE holdings
            SET {', '.join(assignments)}, updated_at = NOW()
            WHERE id = ${len(values)}
            """,
            *values,
        )
        if "quantity" in updates or "current_price" in updates:
            await self.db.execute(
                """
                UPDATE holdings
                SET market_value = CASE
                    WHEN current_price IS NULL THEN NULL
                    ELSE quantity * current_price
                END
                WHERE id = $1
                """,
                existing["id"],
            )
        return {"status": "updated", "id": str(existing["id"])}

    async def delete_holding(self, user_id: str, symbol: str) -> bool:
        result = await self.db.execute(
            "DELETE FROM holdings WHERE user_id = $1 AND symbol = $2",
            user_id,
            symbol.upper(),
        )
        return result != "DELETE 0"

    async def get_holdings(self, user_id: str) -> List[Dict[str, Any]]:
        """Fetch all holdings for a user."""
        rows = await self.db.fetch_all(
            "SELECT * FROM holdings WHERE user_id = $1 ORDER BY symbol",
            user_id
        )
        return [dict(row) for row in rows]

    async def add_transaction(self, tx: TransactionCreate) -> str:
        """Record a transaction and update holdings accordingly."""
        tx_id = uuid.uuid4()
        await self.db.execute(
            """
            INSERT INTO transactions (id, user_id, symbol, transaction_type, quantity, price, fees, timestamp)
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
            """,
            tx_id, tx.user_id, tx.symbol, tx.transaction_type, tx.quantity, tx.price, tx.fees, tx.timestamp
        )

        # Update holdings based on transaction
        if tx.transaction_type == "buy":
            await self.add_holding(HoldingCreate(
                user_id=tx.user_id,
                symbol=tx.symbol,
                quantity=tx.quantity,
                buy_price=tx.price,
                asset_type="equity" # Default
            ))
        elif tx.transaction_type == "sell":
            # For sell, we just reduce quantity
            existing = await self.db.fetch_one(
                "SELECT id, quantity FROM holdings WHERE user_id = $1 AND symbol = $2",
                tx.user_id, tx.symbol
            )
            if existing:
                new_qty = Decimal(existing["quantity"]) - tx.quantity
                if new_qty <= 0:
                    await self.db.execute("DELETE FROM holdings WHERE id = $1", existing["id"])
                else:
                    await self.db.execute(
                        "UPDATE holdings SET quantity = $1, updated_at = NOW() WHERE id = $2",
                        new_qty, existing["id"]
                    )
        
        return str(tx_id)

    async def get_summary(self, user_id: str) -> PortfolioSummary:
        """Calculate high-level portfolio summary."""
        holdings = await self.get_holdings(user_id)
        if not holdings:
            return PortfolioSummary(
                total_value=Decimal("0.00"),
                unrealized_gain_loss=Decimal("0.00"),
                daily_change=Decimal("0.00"),
                daily_change_pct=Decimal("0.00"),
                holdings_count=0
            )
        
        total_value = Decimal("0.00")
        total_cost = Decimal("0.00")
        
        for h in holdings:
            qty = Decimal(h["quantity"])
            buy_price = Decimal(h["buy_price"])
            if h.get("market_value") is not None:
                total_value += Decimal(h["market_value"])
                total_cost += qty * buy_price
            
        unrealized_pnl = total_value - total_cost
        
        # Daily movement is zero until market snapshots provide prior-close data.
        daily_change = Decimal("0.00")
        daily_change_pct = Decimal("0.00")
        
        return PortfolioSummary(
            total_value=total_value,
            unrealized_gain_loss=unrealized_pnl,
            daily_change=daily_change,
            daily_change_pct=daily_change_pct,
            holdings_count=len(holdings)
        )

    async def get_allocation(self, user_id: str) -> PortfolioAllocation:
        """Calculate asset and sector allocation."""
        holdings = await self.get_holdings(user_id)
        sector_exposure = {}
        asset_allocation = {}
        
        total_value = Decimal("0.00")
        temp_holdings = []
        
        for h in holdings:
            if h.get("market_value") is None:
                continue
            val = Decimal(h["market_value"])
            total_value += val
            temp_holdings.append((h, val))
            
        if total_value > 0:
            for h, val in temp_holdings:
                sector = h.get("sector") or "Unknown"
                asset_type = h.get("asset_type") or "Other"
                
                sector_exposure[sector] = sector_exposure.get(sector, Decimal("0.00")) + (val / total_value)
                asset_allocation[asset_type] = asset_allocation.get(asset_type, Decimal("0.00")) + (val / total_value)
                
        return PortfolioAllocation(
            sector_exposure=sector_exposure,
            asset_allocation=asset_allocation
        )

    async def refresh_market_prices(self, user_id: Optional[str] = None) -> Dict[str, Any]:
        """Update current_price and market_value for all holdings from live market data."""
        query = "SELECT id, symbol, quantity, buy_price FROM holdings"
        params = []
        if user_id:
            query += " WHERE user_id = $1"
            params.append(user_id)
        
        holdings = await self.db.fetch_all(query, *params)
        if not holdings:
            return {"status": "no_holdings", "updated": 0}

        symbols = list(set(h["symbol"] for h in holdings))
        prices = await self._fetch_live_prices(symbols)
        
        updated_count = 0
        for h in holdings:
            symbol = h["symbol"]
            if symbol in prices:
                curr_price = Decimal(str(prices[symbol]))
                qty = Decimal(h["quantity"])
                market_value = qty * curr_price
                
                await self.db.execute(
                    """
                    UPDATE holdings 
                    SET current_price = $1, market_value = $2, updated_at = NOW()
                    WHERE id = $3
                    """,
                    curr_price, market_value, h["id"]
                )
                updated_count += 1
                
        return {"status": "success", "updated": updated_count}

    async def _fetch_live_prices(self, symbols: List[str]) -> Dict[str, float]:
        """Fetch normalized live prices from the configured market data provider."""
        from backend.services.market_data_provider import get_market_data_provider

        provider = get_market_data_provider()
        prices: Dict[str, float] = {}
        for symbol in symbols:
            quote = provider.get_quote(symbol)
            if quote and quote.get("price") is not None:
                prices[symbol] = float(quote["price"])
        return prices

    async def get_analytics(self, user_id: str) -> Dict[str, Any]:
        """Get comprehensive portfolio analytics."""
        analytics_engine = PortfolioAnalytics(self.db)
        return await analytics_engine.calculate_comprehensive_analytics(user_id)

    async def get_risk_analysis(self, user_id: str) -> Dict[str, Any]:
        """Get comprehensive risk analysis."""
        risk_analyzer = RiskAnalyzer(self.db)
        return await risk_analyzer.analyze_portfolio_risk(user_id)

    async def create_snapshot(self, user_id: str) -> str:
        """Create a portfolio snapshot for historical tracking."""
        holdings = await self.get_holdings(user_id)
        summary = await self.get_summary(user_id)

        snapshot_id = uuid.uuid4()
        await self.db.execute(
            """
            INSERT INTO portfolio_snapshots (id, user_id, timestamp, total_value, holdings_count)
            VALUES ($1, $2, NOW(), $3, $4)
            """,
            snapshot_id, user_id, summary.total_value, summary.holdings_count
        )
        return str(snapshot_id)

    async def get_historical_snapshots(self, user_id: str, limit: int = 90) -> List[Dict[str, Any]]:
        """Get historical portfolio snapshots."""
        rows = await self.db.fetch_all(
            """
            SELECT timestamp, total_value, holdings_count
            FROM portfolio_snapshots
            WHERE user_id = $1
            ORDER BY timestamp DESC
            LIMIT $2
            """,
            user_id, limit
        )
        return [dict(r) for r in rows]

    async def parse_and_apply_weekly_report(self, user_id: str, report_text: str, weaviate_client: Any = None) -> Dict[str, Any]:
        """Persist a weekly financial report and import validated expense rows."""
        if not report_text.strip():
            return {"status": "error", "message": "The uploaded report is empty."}
        await self._ensure_user_exists(user_id)
        file_hash = hashlib.sha256(report_text.encode("utf-8")).hexdigest()
        existing_report = await self.db.fetch_one(
            """
            SELECT file_id, upload_timestamp
            FROM financial_documents
            WHERE user_id = $1 AND file_hash = $2
            LIMIT 1
            """,
            user_id,
            file_hash,
        )
        if existing_report:
            return {
                "status": "duplicate",
                "message": "This financial report has already been uploaded.",
                "file_id": existing_report["file_id"],
                "upload_timestamp": existing_report["upload_timestamp"].isoformat(),
            }
        
        # Helper to extract numbers
        def parse_amount(text_segment: str) -> Decimal:
            # removes currency symbols, commas, spaces and converts to Decimal
            cleaned = re.sub(r"[^\d\.]", "", text_segment)
            if not cleaned:
                return Decimal("0.00")
            try:
                return Decimal(cleaned)
            except Exception:
                return Decimal("0.00")

        # 1. Parse Executive Financial Summary
        income_match = re.search(r"Total\s+Income:\s*(?:₹|Rs\.?|INR|\$)?\s*([\d,]+\.?\d*)", report_text, re.IGNORECASE)
        expenses_match = re.search(r"Total\s+Expenses:\s*(?:₹|Rs\.?|INR|\$)?\s*([\d,]+\.?\d*)", report_text, re.IGNORECASE)
        net_profit_match = re.search(r"Net\s+Profit:\s*(?:₹|Rs\.?|INR|\$)?\s*([\d,]+\.?\d*)", report_text, re.IGNORECASE)
        assets_match = re.search(r"Current\s+Assets:\s*(?:₹|Rs\.?|INR|\$)?\s*([\d,]+\.?\d*)", report_text, re.IGNORECASE)
        
        total_income = parse_amount(income_match.group(1)) if income_match else Decimal("0.00")
        total_expenses = parse_amount(expenses_match.group(1)) if expenses_match else Decimal("0.00")
        net_profit = parse_amount(net_profit_match.group(1)) if net_profit_match else Decimal("0.00")
        current_assets_val = parse_amount(assets_match.group(1)) if assets_match else Decimal("0.00")

        # 2. Parse Business Profitability Breakdown
        biz_section = ""
        biz_match = re.search(r"Business\s+Profitability\s+Breakdown(.*?)(?=Itemised\s+Expense\s+Ledger|Current\s+Asset\s+Inventory|$)", report_text, re.DOTALL | re.IGNORECASE)
        if biz_match:
            biz_section = biz_match.group(1)
            
        businesses = []
        biz_blocks = re.findall(
            r"([A-Za-z0-9\s\-\.\'\’]+?)\n\s*Revenue:\s*(?:₹|Rs\.?|INR|\$)?\s*([\d,]+\.?\d*)\n\s*Direct\s+Costs:\s*(?:₹|Rs\.?|INR|\$)?\s*([\d,]+\.?\d*)\n\s*Net\s+Profit:\s*(?:₹|Rs\.?|INR|\$)?\s*([\d,]+\.?\d*)", 
            biz_section, 
            re.IGNORECASE
        )
        for block in biz_blocks:
            name = block[0].strip()
            if not name or len(name) < 3:
                continue
            rev = parse_amount(block[1])
            costs = parse_amount(block[2])
            prof = parse_amount(block[3])
            businesses.append({
                "name": name,
                "revenue": rev,
                "direct_costs": costs,
                "net_profit": prof
            })

        # 3. Parse Itemised Expense Ledger
        ledger_section = ""
        ledger_match = re.search(r"Itemised\s+Expense\s+Ledger[^\n]*\n(.*?)(?=💰|Current\s+Asset\s+Inventory|$)", report_text, re.DOTALL | re.IGNORECASE)
        if ledger_match:
            ledger_section = ledger_match.group(1)
            
        payment_modes_pattern = r"(Current A/C NetBanking|Corporate Credit Card|Business Credit Card|UPI \((?:GPay|PhonePe|Paytm|AmazonPay)\)|UPI|NetBanking|Cash|Credit Card|Debit Card)"
        
        expenses = []
        for line in ledger_section.strip().split("\n"):
            line = line.strip()
            if not line or "Date" in line or "Category" in line:
                continue
            
            date_match = re.match(r"^(\d{1,2}[-\s/](?:[A-Za-z]{3}|\d{1,2})[-\s/]\d{2,4})", line)
            if not date_match:
                continue
                
            date_str = date_match.group(1)
            rem = line[len(date_str):].strip()
            
            status_match = re.search(r"\s+([A-Za-z]+)$", rem)
            if status_match:
                status_str = status_match.group(1)
                rem = rem[:-len(status_str) - 1].strip()
            else:
                status_str = "pending"
                
            amount_match = re.search(r"\s+([\d,]+\.\d{2})\s*$", rem)
            if not amount_match:
                amount_match = re.search(r"\s+([\d,]+)\s*$", rem)
            
            if amount_match:
                amount_str = amount_match.group(1)
                rem = rem[:-len(amount_str) - 1].strip()
                expense_amount = parse_amount(amount_str)
            else:
                expense_amount = Decimal("0.00")
                
            cat_match = re.match(r"^([A-Za-z\-]+)\s+", rem)
            if cat_match:
                category_str = cat_match.group(1)
                rem = rem[len(category_str):].strip()
            else:
                category_str = "Other"
                
            pay_match = re.search(payment_modes_pattern, rem, re.IGNORECASE)
            if pay_match:
                payment_mode = pay_match.group(1)
                desc = rem[:pay_match.start()].strip()
            else:
                payment_mode = "unknown"
                desc = rem
                
            desc = desc.strip()
            
            parsed_date = None
            for fmt in ["%d-%b-%Y", "%d-%B-%Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"]:
                try:
                    parsed_date = datetime.strptime(date_str, fmt).date()
                    break
                except ValueError:
                    pass
                    
            if desc and parsed_date and expense_amount > 0:
                expenses.append({
                    "date": parsed_date,
                    "category": category_str,
                    "description": desc,
                    "payment_mode": payment_mode,
                    "amount": expense_amount,
                    "status": "paid" if status_str.lower() in ["settled", "paid"] else "pending"
                })

        # 4. Parse Current Asset Inventory
        asset_section = ""
        asset_match = re.search(r"Current\s+Asset\s+Inventory(.*?)(?=$)", report_text, re.DOTALL | re.IGNORECASE)
        if asset_match:
            asset_section = asset_match.group(1)
            
        assets = []
        for line in asset_section.strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            line = re.sub(r"^[^\w]+", "", line)
            m = re.match(r"([^:]+?):\s*(?:₹|Rs\.?|INR|\$)?\s*([\d,]+\.?\d*)(?:\s*\((.*?)\))?", line, re.IGNORECASE)
            if m:
                name = m.group(1).strip()
                amt = parse_amount(m.group(2))
                desc = m.group(3).strip() if m.group(3) else ""
                assets.append({
                    "name": name,
                    "amount": amt,
                    "description": desc
                })

        # DB updates in transaction
        async with self.db.transaction():
            # Insert expenses
            inserted_expenses_count = 0
            for exp in expenses:
                exists = await self.db.fetch_val(
                    """
                    SELECT EXISTS (
                        SELECT 1 FROM expenses 
                        WHERE user_id = $1 AND merchant = $2 AND amount = $3 AND due_date = $4
                    )
                    """,
                    user_id, exp["description"], exp["amount"], exp["date"]
                )
                if not exists:
                    await self.db.execute(
                        """
                        INSERT INTO expenses (id, user_id, merchant, amount, category, frequency, due_date, recurring_flag, status, raw_data, created_at, updated_at)
                        VALUES ($1, $2, $3, $4, $5, 'one-time', $6, FALSE, $7, $8, NOW(), NOW())
                        """,
                        uuid.uuid4(), user_id, exp["description"], exp["amount"], exp["category"], exp["date"], exp["status"], 
                        {"payment_mode": exp["payment_mode"], "weekly_report": True}
                    )
                    inserted_expenses_count += 1

            # Save document
            stored_report = DocumentStorageService().store_document(
                user_id=user_id,
                filename=f"weekly_report_{date.today().isoformat()}.txt",
                file_content=report_text.encode("utf-8"),
                document_type="expense_sheet",
            )
            file_id = stored_report["file_id"]
            doc_id = uuid.uuid4()
            
            document_row = await self.db.fetch_one(
                """
                INSERT INTO financial_documents (
                    id, user_id, file_id, original_filename, document_type, file_format, file_path, file_size_bytes, upload_timestamp, ocr_status, metadata, extracted_data, file_hash, created_at, updated_at
                )
                VALUES ($1, $2, $3, $4, 'expense_sheet', 'txt', $5, $6, NOW(), 'completed', $7, $8, $9, NOW(), NOW())
                ON CONFLICT (user_id, file_hash) WHERE file_hash IS NOT NULL DO NOTHING
                RETURNING id, file_id
                """,
                doc_id, user_id, file_id, f"weekly_report_{date.today().isoformat()}.txt", stored_report["file_path"], len(report_text.encode("utf-8")),
                {"source": "weekly_report_upload"},
                {
                    "total_income": float(total_income),
                    "total_expenses": float(total_expenses),
                    "net_profit": float(net_profit),
                    "current_assets": float(current_assets_val),
                },
                file_hash
            )
            if document_row is None:
                logger.info("Duplicate weekly report ignored during concurrent upload user_id=%s", user_id)
                return {
                    "status": "duplicate",
                    "message": "This financial report has already been uploaded.",
                }

        # 5. Index document chunk in DB and Weaviate
        try:
            chunk_id = uuid.uuid4()
            checksum = hashlib.sha256(report_text.encode("utf-8")).hexdigest()
            await self.db.execute(
                """
                INSERT INTO financial_document_chunks (
                    id, document_id, user_id, chunk_index, chunk_text, metadata, checksum
                )
                VALUES ($1, $2, $3, 0, $4, $5, $6)
                ON CONFLICT DO NOTHING
                """,
                chunk_id, doc_id, user_id, report_text, 
                {"source": "weekly_report_upload", "file_id": file_id, "checksum": checksum},
                checksum,
            )

            if weaviate_client is not None:
                from backend.rag.financial.weaviate_client import FinancialWeaviateClient
                financial_client = FinancialWeaviateClient()
                financial_client._client = weaviate_client
                financial_client.insert_chunk(
                    user_id=user_id,
                    document_id=str(doc_id),
                    chunk_id=str(chunk_id),
                    text=report_text[:3000],
                    vector=None,
                    metadata={
                        "merchant": "Weekly Financial Report",
                        "amount": float(net_profit),
                        "category": "Report",
                        "document_type": "expense_sheet",
                        "source_type": "upload",
                        "document_date": date.today().isoformat(),
                        "file_id": file_id,
                        "checksum": checksum,
                    }
                )
                await self.db.execute(
                    "UPDATE financial_document_chunks SET embedding_id = $1 WHERE id = $2",
                    str(chunk_id),
                    chunk_id,
                )
                logger.info("Indexed weekly report in Weaviate successfully.")
        except Exception as e:
            logger.warning("Weaviate indexing of weekly report failed: %s", e)

        return {
            "status": "success",
            "income": float(total_income),
            "expenses": float(total_expenses),
            "net_profit": float(net_profit),
            "assets_value": float(current_assets_val),
            "parsed_assets_count": len(assets),
            "expenses_inserted": inserted_expenses_count,
            "businesses_count": len(businesses)
        }
