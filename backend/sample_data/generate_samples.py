"""Generate representative sample datasets (sales, HR, marketing, inventory) for demos and tests.

Run:  python sample_data/generate_samples.py
"""

from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent


def sales(rng: np.random.Generator, n: int = 600) -> pd.DataFrame:
    dates = pd.to_datetime("2024-01-01") + pd.to_timedelta(rng.integers(0, 540, n), unit="D")
    regions = rng.choice(["North", "South", "East", "West"], n, p=[0.35, 0.25, 0.2, 0.2])
    products = rng.choice(["Laptop", "Monitor", "Keyboard", "Mouse", "Headset", "Dock"], n)
    base_price = {"Laptop": 1200, "Monitor": 300, "Keyboard": 80, "Mouse": 40, "Headset": 120, "Dock": 200}
    qty = rng.integers(1, 8, n)
    price = np.array([base_price[p] for p in products]) * rng.uniform(0.9, 1.1, n)
    revenue = (qty * price).round(2)
    revenue[5] = revenue[5] * 25  # an extreme value for anomaly detection
    cost = (revenue * rng.uniform(0.55, 0.75, n)).round(2)
    df = pd.DataFrame({
        "Order ID": [f"ORD-{10000 + i}" for i in range(n)],
        "Order Date": dates.strftime("%Y-%m-%d"),
        "Region": regions,
        "Product": products,
        "Customer ID": [f"C{rng.integers(1, 180):04d}" for _ in range(n)],
        "Units Sold": qty,
        "Unit Price": price.round(2),
        "Revenue": revenue,
        "Cost": cost,
        "Channel": rng.choice(["Online", "Retail", "Partner"], n),
    })
    df.loc[rng.choice(n, 12, replace=False), "Channel"] = np.nan
    df = pd.concat([df, df.iloc[:3]], ignore_index=True)  # duplicate rows
    return df


def employees(rng: np.random.Generator, n: int = 220) -> pd.DataFrame:
    depts = rng.choice(["Engineering", "Sales", "Marketing", "HR", "Finance"], n, p=[0.35, 0.25, 0.15, 0.1, 0.15])
    base = {"Engineering": 95000, "Sales": 70000, "Marketing": 72000, "HR": 60000, "Finance": 80000}
    salary = np.array([base[d] for d in depts]) * rng.uniform(0.8, 1.35, n)
    hire = pd.to_datetime("2016-01-01") + pd.to_timedelta(rng.integers(0, 3000, n), unit="D")
    return pd.DataFrame({
        "Employee ID": np.arange(1001, 1001 + n),
        "Department": depts,
        "Job Level": rng.choice(["Junior", "Mid", "Senior", "Lead"], n),
        "Hire Date": hire,
        "Salary": salary.round(0),
        "Performance Score": rng.integers(1, 6, n),
        "Attrition": rng.choice(["Yes", "No"], n, p=[0.16, 0.84]),
        "Location": rng.choice(["London", "Berlin", "Austin", "Bangalore"], n),
    })


def marketing(rng: np.random.Generator, n: int = 180) -> pd.DataFrame:
    dates = pd.date_range("2024-01-01", periods=n, freq="D")
    camp = rng.choice(["Spring Promo", "Brand Awareness", "Retargeting", "Newsletter"], n)
    impressions = rng.integers(5000, 50000, n)
    clicks = (impressions * rng.uniform(0.01, 0.05, n)).astype(int)
    conversions = (clicks * rng.uniform(0.02, 0.12, n)).astype(int)
    spend = (clicks * rng.uniform(0.4, 1.5, n)).round(2)
    return pd.DataFrame({
        "Date": dates.strftime("%d/%m/%Y"),
        "Campaign": camp,
        "Channel": rng.choice(["Search", "Social", "Email", "Display"], n),
        "Impressions": impressions,
        "Clicks": clicks,
        "Conversions": conversions,
        "Spend (€)": spend,
        "Région": rng.choice(["Île-de-France", "Bavière", "Andalousie"], n),
    })


def inventory(rng: np.random.Generator, n: int = 150) -> pd.DataFrame:
    stock = rng.integers(0, 500, n)
    reorder = rng.integers(20, 120, n)
    return pd.DataFrame({
        "SKU": [f"SKU-{i:05d}" for i in range(n)],
        "Category": rng.choice(["Electronics", "electronics ", "Furniture", "Office Supplies", "Kitchen"], n),
        "Warehouse": rng.choice(["WH-A", "WH-B", "WH-C"], n),
        "Stock On Hand": stock,
        "Reorder Level": reorder,
        "Unit Cost": [f"${v:,.2f}" for v in rng.uniform(2, 1500, n)],
        "Last Restocked": (pd.to_datetime("2024-06-01") + pd.to_timedelta(rng.integers(0, 200, n), unit="D")).strftime("%Y-%m-%d"),
    })


def main() -> None:
    rng = np.random.default_rng(42)
    sales(rng).to_csv(OUT / "sales.csv", index=False)
    emp = employees(rng)
    with pd.ExcelWriter(OUT / "employees.xlsx", engine="openpyxl") as xw:
        emp.to_excel(xw, sheet_name="Employees", index=False)
        emp.groupby("Department", as_index=False)["Salary"].mean().to_excel(xw, sheet_name="Summary", index=False)
    marketing(rng).to_csv(OUT / "marketing.csv", index=False, sep=";", encoding="cp1252")
    inventory(rng).to_csv(OUT / "inventory.csv", index=False)
    print("Sample datasets written to", OUT)


if __name__ == "__main__":
    main()
