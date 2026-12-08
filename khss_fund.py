# School Staff Fund - Management Software (Streamlit Edition v3.5)
import hmac
import io
import os
import shutil
import sqlite3
from datetime import date, datetime
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(
    page_title="KHSS Staff Fund",
    page_icon="🏫",
    layout="wide",
)

DB_NAME = "staff_family_fund.db"
BACKUP_DIR = "backups"
DAYS_PER_MONTH = 30.44


def get_admin_password() -> str:
    try:
        if "admin_password" in st.secrets:
            return str(st.secrets["admin_password"])
    except Exception:
        pass
    return "khss_admin_2026"


def get_db():
    conn = sqlite3.connect(DB_NAME, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def run_auto_monthly_backup(force_refresh: bool = False):
    """
    Automatically creates/updates a monthly SQLite snapshot in backups/
    (e.g., backups/staff_family_fund_2026_12.db) using SQLite's safe online backup API.
    """
    if not os.path.exists(DB_NAME):
        return None

    os.makedirs(BACKUP_DIR, exist_ok=True)
    month_tag = date.today().strftime("%Y_%m")
    monthly_backup_path = os.path.join(BACKUP_DIR, f"staff_family_fund_{month_tag}.db")
    latest_backup_path = os.path.join(BACKUP_DIR, "staff_family_fund_latest.db")

    # Always keep the latest rolling copy up to date; create/update monthly snapshot
    targets = [latest_backup_path]
    if force_refresh or not os.path.exists(monthly_backup_path):
        targets.append(monthly_backup_path)

    src_conn = sqlite3.connect(DB_NAME)
    try:
        for target_path in targets:
            dst_conn = sqlite3.connect(target_path)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
    finally:
        src_conn.close()

    return monthly_backup_path


def init_db():
    conn = get_db()
    cursor = conn.cursor()

    # 1. Members Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_code TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            phone TEXT,
            joining_date DATE DEFAULT CURRENT_DATE
        )
    """)

    # 2. Deposits Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS deposits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER NOT NULL,
            amount REAL NOT NULL,
            deposit_date DATE NOT NULL,
            note TEXT,
            FOREIGN KEY (member_id) REFERENCES members (id)
        )
    """)

    # 3. Loans Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS loans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER NOT NULL,
            principal_amount REAL NOT NULL,
            monthly_interest_rate REAL DEFAULT 1.0,
            disbursement_date DATE NOT NULL,
            status TEXT DEFAULT 'ACTIVE',
            FOREIGN KEY (member_id) REFERENCES members (id)
        )
    """)

    # 4. Loan Repayments / Recovery Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS loan_repayments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            loan_id INTEGER NOT NULL,
            amount_recovered REAL NOT NULL,
            recovery_date DATE NOT NULL,
            note TEXT,
            FOREIGN KEY (loan_id) REFERENCES loans (id)
        )
    """)

    # Safely upsert/update the 26 staff members without touching deposits or loans
    members_data = [
        ("182401093020047", "Bhabani Kalita", "9365581354"),
        ("182401093020048", "BARUN SWARGIARY", "6900265084"),
        ("182401093021024", "BILASHMANI DAS", "9678370221"),
        ("182401093021021", "BIMAL KUMAR SOREN", "9678140740"),
        ("182401093021017", "DHARANIDHAR SWARGIARY", "7896036714"),
        ("182401093021012", "DIPAK KR PATHAK", "9957246831"),
        ("182401093021014", "DUL KUMAR SARMA", "9957246728"),
        ("182401093021001", "HITESH BORO", "9954333943"),
        ("182401093021006", "KAMESWAR DAIMARY", "6003321933"),
        ("182401093020037", "KANTESWAR KHERKATARY", "6900785259"),
        ("182401093021013", "KRISHNA KANTA BRAHMA", "8011796198"),
        ("182401093020045", "MADAN BHOWMIK", "7896445592"),
        ("182401093020051", "MANESWAR BASUMATARY", "8812947686"),
        ("182401001041116", "Mathyas Narzary", "7896841815"),
        ("182401093021002", "MINTU BASUMATARY", "9678136373"),
        ("1824010930230033", "Mrinali Deka", "9957112749"),
        ("182401109011105", "NIZWRA BASUMATARY", "9854330568"),
        ("182401109011104", "PABIN BORO", "9531282312"),
        ("182401093021003", "PARAG KUMAR SARMA", "9435310709"),
        ("182401093020043", "PRAMILA BORO", "9854748500"),
        ("182401093020031", "PUNAM CHETRY", "9678835018"),
        ("182401093021004", "RABEN RABHA", "8134013637"),
        ("182401093021029", "RATNESWAR BARO", "9854628184"),
        ("182401093021015", "SONESWAR BASUMATARY", "8811896298"),
        ("182401093020046", "SURANJAN DAS", "8812948351"),
        ("182401093020034", "THANESWAR BORO", "8638801458"),
    ]

    for code, name, phone in members_data:
        cursor.execute("SELECT id FROM members WHERE member_code = ?", (code,))
        row = cursor.fetchone()
        if row:
            cursor.execute(
                "UPDATE members SET name = ?, phone = ? WHERE member_code = ?",
                (name, phone, code),
            )
        else:
            cursor.execute(
                "INSERT INTO members (member_code, name, phone) VALUES (?, ?, ?)",
                (code, name, phone),
            )

    conn.commit()
    conn.close()
    run_auto_monthly_backup(force_refresh=False)


def parse_iso_date(date_val) -> date:
    if isinstance(date_val, date) and not isinstance(date_val, datetime):
        return date_val
    if isinstance(date_val, datetime):
        return date_val.date()
    return datetime.strptime(str(date_val)[:10], "%Y-%m-%d").date()


def calculate_loan_schedule_and_interest(
    principal_amount: float,
    disbursement_date_str: str,
    repayments: list[dict],
    interest_rate_monthly: float = 1.0,
    as_of_date: date | None = None,
):
    """
    Compounds monthly interest (r = interest_rate_monthly / 100) across exact
    intervals between disbursement, partial repayments, and as_of_date (default today).
    Applies each partial repayment to accrued interest first, then remaining principal.
    """
    eval_date = as_of_date or date.today()
    start_date = parse_iso_date(disbursement_date_str)
    rate = float(interest_rate_monthly or 0.0) / 100.0

    principal_bal = max(0.0, float(principal_amount))
    accrued_interest = 0.0
    total_principal_repaid = 0.0
    total_interest_repaid = 0.0
    total_recovered = 0.0

    sorted_repayments = sorted(
        repayments,
        key=lambda r: (parse_iso_date(r["recovery_date"]), r.get("id", 0)),
    )

    current_cursor_date = start_date
    total_months_elapsed = 0.0
    schedule_events = []

    for rep in sorted_repayments:
        rep_date = parse_iso_date(rep["recovery_date"])
        rep_amount = max(0.0, float(rep["amount_recovered"]))

        effective_rep_date = max(rep_date, start_date)
        if effective_rep_date > eval_date:
            continue

        if effective_rep_date > current_cursor_date:
            days = (effective_rep_date - current_cursor_date).days
            months = days / DAYS_PER_MONTH
            total_months_elapsed += months
            current_total = principal_bal + accrued_interest
            compounded_total = current_total * ((1.0 + rate) ** months)
            interval_interest = max(0.0, compounded_total - current_total)
            accrued_interest += interval_interest
            current_cursor_date = effective_rep_date

        interest_paid = min(accrued_interest, rep_amount)
        accrued_interest = max(0.0, accrued_interest - interest_paid)

        remaining_after_interest = rep_amount - interest_paid
        principal_paid = min(principal_bal, remaining_after_interest)
        principal_bal = max(0.0, principal_bal - principal_paid)

        total_interest_repaid += interest_paid
        total_principal_repaid += principal_paid
        total_recovered += rep_amount

        schedule_events.append({
            "date": str(rep_date),
            "note": rep.get("note") or "Loan Recovery",
            "amount_recovered": round(rep_amount, 2),
            "interest_paid": round(interest_paid, 2),
            "principal_paid": round(principal_paid, 2),
            "remaining_interest_after": round(accrued_interest, 2),
            "remaining_principal_after": round(principal_bal, 2),
        })

    if eval_date > current_cursor_date:
        days = (eval_date - current_cursor_date).days
        months = days / DAYS_PER_MONTH
        total_months_elapsed += months
        current_total = principal_bal + accrued_interest
        compounded_total = current_total * ((1.0 + rate) ** months)
        final_interest = max(0.0, compounded_total - current_total)
        accrued_interest += final_interest
    else:
        if not sorted_repayments and eval_date > start_date:
            total_months_elapsed = (eval_date - start_date).days / DAYS_PER_MONTH

    total_payable = round(principal_bal + accrued_interest, 2)

    return {
        "calculated_interest": round(accrued_interest, 2),
        "remaining_principal": round(principal_bal, 2),
        "total_recovered": round(total_recovered, 2),
        "principal_repaid": round(total_principal_repaid, 2),
        "interest_repaid": round(total_interest_repaid, 2),
        "total_payable": total_payable,
        "months_elapsed": round(max(0.0, total_months_elapsed), 2),
        "schedule_events": schedule_events,
    }


def add_deposit(member_id, amount, deposit_date, note):
    conn = get_db()
    conn.execute(
        "INSERT INTO deposits (member_id, amount, deposit_date, note) VALUES (?, ?, ?, ?)",
        (member_id, float(amount), str(deposit_date), note.strip()),
    )
    conn.commit()
    conn.close()
    run_auto_monthly_backup(force_refresh=True)


def add_loan(member_id, amount, disbursement_date):
    conn = get_db()
    conn.execute(
        """
        INSERT INTO loans (member_id, principal_amount, monthly_interest_rate, disbursement_date, status)
        VALUES (?, ?, 1.0, ?, 'ACTIVE')
        """,
        (member_id, float(amount), str(disbursement_date)),
    )
    conn.commit()
    conn.close()
    run_auto_monthly_backup(force_refresh=True)


def recover_loan(loan_id, amount_recovered, recovery_date, note):
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute(
        "INSERT INTO loan_repayments (loan_id, amount_recovered, recovery_date, note) VALUES (?, ?, ?, ?)",
        (loan_id, float(amount_recovered), str(recovery_date), note.strip() or "Loan Recovery"),
    )

    cursor.execute(
        "SELECT principal_amount, monthly_interest_rate, disbursement_date FROM loans WHERE id = ?",
        (loan_id,),
    )
    loan = cursor.fetchone()
    if loan:
        cursor.execute(
            "SELECT id, amount_recovered, recovery_date, note FROM loan_repayments WHERE loan_id = ? ORDER BY recovery_date ASC, id ASC",
            (loan_id,),
        )
        repayments = [dict(r) for r in cursor.fetchall()]

        calc = calculate_loan_schedule_and_interest(
            principal_amount=loan["principal_amount"],
            disbursement_date_str=loan["disbursement_date"],
            repayments=repayments,
            interest_rate_monthly=loan["monthly_interest_rate"],
            as_of_date=parse_iso_date(recovery_date),
        )

        if calc["remaining_principal"] <= 0.01 and calc["calculated_interest"] <= 0.01:
            cursor.execute("UPDATE loans SET status = 'CLOSED' WHERE id = ?", (loan_id,))

    conn.commit()
    conn.close()
    run_auto_monthly_backup(force_refresh=True)


def reset_all_transactions():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM loan_repayments")
    cursor.execute("DELETE FROM loans")
    cursor.execute("DELETE FROM deposits")
    cursor.execute(
        "DELETE FROM sqlite_sequence WHERE name IN ('deposits', 'loans', 'loan_repayments')"
    )
    conn.commit()
    conn.close()
    run_auto_monthly_backup(force_refresh=True)


def build_master_excel_bytes(member_rows, active_loans_list) -> bytes:
    """Exports the complete fund ledger, all deposits, and all loans to an Excel workbook."""
    conn = get_db()
    df_all_deposits = pd.read_sql_query(
        """
        SELECT d.id AS "Deposit ID", m.member_code AS "Staff Code", m.name AS "Staff Name",
               d.deposit_date AS "Deposit Date", d.amount AS "Amount (Rs.)", COALESCE(d.note, '-') AS "Note"
        FROM deposits d
        JOIN members m ON m.id = d.member_id
        ORDER BY d.deposit_date DESC, d.id DESC
        """,
        conn,
    )
    df_all_repayments = pd.read_sql_query(
        """
        SELECT r.id AS "Recovery ID", ('#L-' || r.loan_id) AS "Loan #", m.member_code AS "Staff Code",
               m.name AS "Staff Name", r.recovery_date AS "Recovery Date",
               r.amount_recovered AS "Amount Recovered (Rs.)", COALESCE(r.note, '-') AS "Note"
        FROM loan_repayments r
        JOIN loans l ON l.id = r.loan_id
        JOIN members m ON m.id = l.member_id
        ORDER BY r.recovery_date DESC, r.id DESC
        """,
        conn,
    )
    conn.close()

    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        pd.DataFrame(member_rows).drop(columns=["id"], errors="ignore").to_excel(
            writer, sheet_name="Members Summary", index=False
        )
        if active_loans_list:
            pd.DataFrame(active_loans_list).drop(columns=["id"], errors="ignore").to_excel(
                writer, sheet_name="Active Loans", index=False
            )
        else:
            pd.DataFrame([{"Info": "No active loans"}]).to_excel(
                writer, sheet_name="Active Loans", index=False
            )
        df_all_deposits.to_excel(writer, sheet_name="All Deposits", index=False)
        df_all_repayments.to_excel(writer, sheet_name="All Loan Recoveries", index=False)

    return output.getvalue()


def build_member_excel_bytes(
    member: dict,
    total_deposit: float,
    total_remaining_principal: float,
    total_interest_due: float,
    deposits: list[dict],
    loans_view: list[dict],
    repayments_view: list[dict],
) -> bytes:
    """Creates a multi-tab Excel statement for an individual staff member."""
    output = io.BytesIO()

    summary_df = pd.DataFrame([
        {"Field": "Institution", "Value": "Khatarbari Higher Secondary School (KHSS Staff Fund)"},
        {"Field": "Staff Name", "Value": member["name"]},
        {"Field": "Staff Code", "Value": member["member_code"]},
        {"Field": "Phone", "Value": member.get("phone") or "-"},
        {"Field": "Joining Date", "Value": str(member.get("joining_date") or "-")},
        {"Field": "Statement Generated On", "Value": date.today().strftime("%Y-%m-%d")},
        {"Field": "Total Deposited (Rs.)", "Value": round(total_deposit, 2)},
        {"Field": "Active Principal Outstanding (Rs.)", "Value": round(total_remaining_principal, 2)},
        {"Field": "Compounded Interest Due (Rs.)", "Value": round(total_interest_due, 2)},
        {"Field": "Total Loan Payoff Due (Rs.)", "Value": round(total_remaining_principal + total_interest_due, 2)},
    ])

    dep_df = (
        pd.DataFrame([
            {
                "Date": d["deposit_date"],
                "Note": d["note"] or "-",
                "Amount (Rs.)": round(d["amount"], 2),
            }
            for d in deposits
        ])
        if deposits
        else pd.DataFrame([{"Date": "-", "Note": "No deposits recorded", "Amount (Rs.)": 0.0}])
    )

    loans_df = (
        pd.DataFrame(loans_view)
        if loans_view
        else pd.DataFrame([{"Info": "No loans recorded"}])
    )

    rep_df = (
        pd.DataFrame(repayments_view)
        if repayments_view
        else pd.DataFrame([{"Info": "No recovery transactions recorded"}])
    )

    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        summary_df.to_excel(writer, sheet_name="Statement Summary", index=False)
        dep_df.to_excel(writer, sheet_name="Deposit History", index=False)
        loans_df.to_excel(writer, sheet_name="Loan Summary", index=False)
        rep_df.to_excel(writer, sheet_name="Recovery & Interest Log", index=False)

        # Auto-fit column widths for readability
        for sheet_name in writer.sheets:
            ws = writer.sheets[sheet_name]
            for col in ws.columns:
                max_len = max((len(str(cell.value or "")) for cell in col), default=12)
                ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 42)

    return output.getvalue()


def trigger_browser_print():
    """Injects a lightweight script to print the parent Streamlit window cleanly."""
    components.html(
        """
        <script>
            window.parent.focus();
            window.parent.print();
        </script>
        """,
        height=0,
        width=0,
    )


def load_dashboard_data():
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM members ORDER BY id ASC")
    members = [dict(row) for row in cursor.fetchall()]

    cursor.execute("SELECT SUM(amount) FROM deposits")
    total_deposits = cursor.fetchone()[0] or 0.0

    cursor.execute("SELECT * FROM loans WHERE status = 'ACTIVE' ORDER BY id DESC")
    loans = [dict(row) for row in cursor.fetchall()]

    active_loans_list = []
    total_remaining_principal = 0.0
    total_accrued_interest = 0.0

    for l in loans:
        cursor.execute(
            "SELECT name, member_code FROM members WHERE id = ?", (l["member_id"],)
        )
        mem = cursor.fetchone()

        cursor.execute(
            "SELECT id, amount_recovered, recovery_date, note FROM loan_repayments WHERE loan_id = ? ORDER BY recovery_date ASC, id ASC",
            (l["id"],),
        )
        repayments = [dict(r) for r in cursor.fetchall()]

        calc = calculate_loan_schedule_and_interest(
            principal_amount=l["principal_amount"],
            disbursement_date_str=l["disbursement_date"],
            repayments=repayments,
            interest_rate_monthly=l["monthly_interest_rate"],
        )

        total_remaining_principal += calc["remaining_principal"]
        total_accrued_interest += calc["calculated_interest"]

        active_loans_list.append({
            "id": l["id"],
            "loan_label": f"#L-{l['id']}",
            "member_name": mem["name"] if mem else "Unknown",
            "member_code": mem["member_code"] if mem else "",
            "disbursement_date": l["disbursement_date"],
            "principal_amount": round(l["principal_amount"], 2),
            "total_recovered": calc["total_recovered"],
            "principal_repaid": calc["principal_repaid"],
            "interest_repaid": calc["interest_repaid"],
            "remaining_principal": calc["remaining_principal"],
            "months_elapsed": calc["months_elapsed"],
            "calculated_interest": calc["calculated_interest"],
            "total_payable": calc["total_payable"],
        })

    total_assets = total_deposits + total_accrued_interest

    member_rows = []
    for m in members:
        cursor.execute(
            "SELECT SUM(amount) FROM deposits WHERE member_id = ?", (m["id"],)
        )
        m_dep = cursor.fetchone()[0] or 0.0

        cursor.execute(
            "SELECT * FROM loans WHERE member_id = ? AND status = 'ACTIVE'",
            (m["id"],),
        )
        m_loans = [dict(r) for r in cursor.fetchall()]

        m_total_loan_bal = 0.0
        m_total_interest_due = 0.0
        for ml in m_loans:
            cursor.execute(
                "SELECT id, amount_recovered, recovery_date, note FROM loan_repayments WHERE loan_id = ? ORDER BY recovery_date ASC, id ASC",
                (ml["id"],),
            )
            m_reps = [dict(r) for r in cursor.fetchall()]
            m_calc = calculate_loan_schedule_and_interest(
                principal_amount=ml["principal_amount"],
                disbursement_date_str=ml["disbursement_date"],
                repayments=m_reps,
                interest_rate_monthly=ml["monthly_interest_rate"],
            )
            m_total_loan_bal += m_calc["remaining_principal"]
            m_total_interest_due += m_calc["calculated_interest"]

        member_rows.append({
            "id": m["id"],
            "Staff Code": m["member_code"],
            "Staff Name": m["name"],
            "Mobile Number": m["phone"] or "-",
            "Total Deposited (Rs.)": round(m_dep, 2),
            "Remaining Principal (Rs.)": round(m_total_loan_bal, 2),
            "Interest Due (Rs.)": round(m_total_interest_due, 2),
        })

    conn.close()

    stats = {
        "total_members": len(members),
        "total_deposits": total_deposits,
        "total_assets": total_assets,
        "total_loans_disbursed": total_remaining_principal,
        "total_accrued_interest": total_accrued_interest,
    }
    return members, stats, member_rows, active_loans_list


def render_member_details(member):
    conn = get_db()
    cursor = conn.cursor()
    member_id = member["id"]

    cursor.execute(
        "SELECT deposit_date, note, amount FROM deposits WHERE member_id = ? ORDER BY deposit_date DESC",
        (member_id,),
    )
    deposits = [dict(r) for r in cursor.fetchall()]

    cursor.execute(
        "SELECT * FROM loans WHERE member_id = ? ORDER BY disbursement_date DESC",
        (member_id,),
    )
    raw_loans = [dict(r) for r in cursor.fetchall()]

    loans_view = []
    total_remaining_principal = 0.0
    total_interest_due = 0.0
    all_repayment_breakdown = []

    for l in raw_loans:
        cursor.execute(
            "SELECT id, amount_recovered, recovery_date, note FROM loan_repayments WHERE loan_id = ? ORDER BY recovery_date ASC, id ASC",
            (l["id"],),
        )
        reps = [dict(r) for r in cursor.fetchall()]
        calc = calculate_loan_schedule_and_interest(
            principal_amount=l["principal_amount"],
            disbursement_date_str=l["disbursement_date"],
            repayments=reps,
            interest_rate_monthly=l["monthly_interest_rate"],
        )

        if l["status"] == "ACTIVE":
            total_remaining_principal += calc["remaining_principal"]
            total_interest_due += calc["calculated_interest"]

        loans_view.append({
            "Loan #": f"#L-{l['id']}",
            "Disbursed": l["disbursement_date"],
            "Principal (Rs.)": round(l["principal_amount"], 2),
            "Recovered (Rs.)": calc["total_recovered"],
            "Remaining Principal (Rs.)": calc["remaining_principal"],
            "Interest Due (Rs.)": calc["calculated_interest"],
            "Status": l["status"],
        })

        for ev in calc["schedule_events"]:
            all_repayment_breakdown.append({
                "Recovery Date": ev["date"],
                "Loan #": f"#L-{l['id']}",
                "Note": ev["note"],
                "Recovered (Rs.)": ev["amount_recovered"],
                "Applied to Interest (Rs.)": ev["interest_paid"],
                "Applied to Principal (Rs.)": ev["principal_paid"],
                "Principal After (Rs.)": ev["remaining_principal_after"],
            })

    conn.close()
    total_deposit = sum(d["amount"] for d in deposits)

    st.divider()

    # Statement Header + Print & Excel Export Action Bar
    hdr_col, btn_print_col, btn_excel_col = st.columns([4, 1.3, 1.7])
    with hdr_col:
        st.subheader(f"📄 Member Statement: {member['name']} ({member['member_code']})")
        st.caption(
            f"Phone: {member['phone'] or '-'}  |  Joining Date: {member['joining_date']}  |  "
            f"Statement Date: {date.today().strftime('%Y-%m-%d')}"
        )

    with btn_print_col:
        if st.button("🖨️ Print Statement", key=f"print_stmt_{member_id}", use_container_width=True):
            trigger_browser_print()

    with btn_excel_col:
        excel_bytes = build_member_excel_bytes(
            member=member,
            total_deposit=total_deposit,
            total_remaining_principal=total_remaining_principal,
            total_interest_due=total_interest_due,
            deposits=deposits,
            loans_view=loans_view,
            repayments_view=all_repayment_breakdown,
        )
        safe_name = "".join(c if c.isalnum() else "_" for c in member["name"]).strip("_")
        st.download_button(
            label="📊 Export Excel (.xlsx)",
            data=excel_bytes,
            file_name=f"Statement_{safe_name}_{member['member_code']}_{date.today().strftime('%Y%m%d')}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            key=f"dl_excel_{member_id}",
            use_container_width=True,
        )

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Deposited", f"Rs. {total_deposit:,.2f}")
    m2.metric("Active Principal Outstanding", f"Rs. {total_remaining_principal:,.2f}")
    m3.metric("Compounded Interest Due", f"Rs. {total_interest_due:,.2f}")
    m4.metric("Total Loan Payoff Due", f"Rs. {(total_remaining_principal + total_interest_due):,.2f}")

    # Clean Printable Tables
    col_left, col_right = st.columns(2)

    with col_left:
        st.markdown("#### 📥 Deposit History")
        if deposits:
            df_dep = pd.DataFrame([
                {
                    "Date": d["deposit_date"],
                    "Note": d["note"] or "-",
                    "Amount (Rs.)": f"{d['amount']:,.2f}",
                }
                for d in deposits
            ])
            st.table(df_dep)
        else:
            st.info("No deposits recorded.")

    with col_right:
        st.markdown("#### 💸 Loan & Recovery History")
        if loans_view:
            st.table(pd.DataFrame(loans_view))
        else:
            st.info("No loans recorded.")

        st.markdown("##### 📋 Detailed Loan Recovery & Interest Allocation")
        if all_repayment_breakdown:
            st.table(pd.DataFrame(all_repayment_breakdown))
        else:
            st.info("No recovery transactions recorded.")


# Initialize database and session state once on load
init_db()
if "is_admin" not in st.session_state:
    st.session_state["is_admin"] = False

# Print-friendly CSS (hides Streamlit chrome & buttons when printing)
st.markdown(
    """
    <style>
    @media print {
        header[data-testid="stHeader"],
        div[data-testid="stToolbar"],
        div[data-testid="stDecoration"],
        div[data-testid="stStatusWidget"],
        section[data-testid="stSidebar"],
        button,
        div[data-testid="stDownloadButton"],
        div[data-testid="stExpander"] {
            display: none !important;
        }
        .block-container {
            padding-top: 0.5rem !important;
            max-width: 100% !important;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# Header
st.title("🏫 KHSS Teachers' Fund System (2-Year Scheme)")
st.caption(
    "Family Fund Master Dashboard — Khatarbari Higher Secondary School | "
    "Compounded Interest Rate: 1%/month (Exact Partial Repayment Timeline)"
)

members, stats, member_rows, active_loans_list = load_dashboard_data()
today_val = date.today()

# 5 Summary KPI Cards
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Total Members", f"{stats['total_members']} Staff")
c2.metric("Total Assets (Deposits + Int.)", f"Rs. {stats['total_assets']:,.2f}")
c3.metric("Total Deposits", f"Rs. {stats['total_deposits']:,.2f}")
c4.metric("Active Loans Out.", f"Rs. {stats['total_loans_disbursed']:,.2f}")
c5.metric("Compounded Interest", f"Rs. {stats['total_accrued_interest']:,.2f}")

st.divider()

# Password-Protected Admin Action Forms
if not st.session_state["is_admin"]:
    with st.expander("🔒 Admin Authorization Required to Record Deposits, Loans & Recoveries", expanded=False):
        with st.form("admin_login_form", clear_on_submit=True):
            entered_pwd = st.text_input("Enter Admin Password", type="password")
            unlock_clicked = st.form_submit_button("Unlock Admin Controls", type="primary")
            if unlock_clicked:
                expected_pwd = get_admin_password()
                if hmac.compare_digest(entered_pwd, expected_pwd):
                    st.session_state["is_admin"] = True
                    st.success("Admin access unlocked.")
                    st.rerun()
                else:
                    st.error("Incorrect password.")
else:
    top_bar_left, top_bar_right = st.columns([6, 1])
    with top_bar_left:
        st.success("🔓 Admin Mode Active — Transaction forms unlocked.")
    with top_bar_right:
        if st.button("🔒 Lock", use_container_width=True):
            st.session_state["is_admin"] = False
            st.rerun()

    f1, f2, f3 = st.columns(3)
    member_options = {f"{m['member_code']} - {m['name']}": m["id"] for m in members}

    with f1:
        st.subheader("📥 Record Deposit")
        with st.form("deposit_form", clear_on_submit=True):
            dep_member_label = st.selectbox("Member", list(member_options.keys()), key="dep_mem")
            dep_amount = st.number_input("Amount (Rs.)", min_value=100.00, step=100.0, format="%.2f")
            dep_date = st.date_input("Deposit Date", value=today_val)
            dep_note = st.text_input("Note", placeholder="e.g., Monthly Contribution")
            if st.form_submit_button("Save Deposit", type="primary", use_container_width=True):
                add_deposit(member_options[dep_member_label], dep_amount, dep_date, dep_note)
                st.success("Deposit recorded & monthly backup updated.")
                st.rerun()

    with f2:
        st.subheader("💸 Disburse Loan")
        with st.form("loan_form", clear_on_submit=True):
            loan_member_label = st.selectbox("Borrower", list(member_options.keys()), key="loan_mem")
            loan_amount = st.number_input("Exact Loan Amount (Rs.)", min_value=100.00, step=100.0, format="%.2f")
            loan_date = st.date_input("Disbursement Date", value=today_val)
            if st.form_submit_button("Issue Loan", use_container_width=True):
                add_loan(member_options[loan_member_label], loan_amount, loan_date)
                st.success("Loan issued & monthly backup updated.")
                st.rerun()

    with f3:
        st.subheader("💰 Recover / Repay Loan")
        loan_options = {
            (
                f"#L-{l['id']} - {l['member_name']} "
                f"(Payable: Rs. {l['total_payable']:.2f} | Prin: Rs. {l['remaining_principal']:.2f})"
            ): l["id"]
            for l in active_loans_list
        }
        with st.form("recovery_form", clear_on_submit=True):
            if loan_options:
                selected_loan_label = st.selectbox("Active Loan", list(loan_options.keys()))
                rec_amount = st.number_input("Recovery Amount (Rs.)", min_value=100.00, step=100.0, format="%.2f")
                rec_date = st.date_input("Recovery Date", value=today_val)
                rec_note = st.text_input("Note", placeholder="e.g., Partial Principal + Interest")
                submitted_rec = st.form_submit_button("Record Recovery", use_container_width=True)
            else:
                st.info("No active loans available for recovery.")
                submitted_rec = st.form_submit_button("Record Recovery", disabled=True, use_container_width=True)

            if submitted_rec and loan_options:
                recover_loan(loan_options[selected_loan_label], rec_amount, rec_date, rec_note)
                st.success("Loan recovery recorded & monthly backup updated.")
                st.rerun()

    # Automatic Monthly Database Backup & Restore Panel
    with st.expander("💾 Automatic Monthly Database Backup & Restore", expanded=False):
        month_tag = today_val.strftime("%Y_%m")
        monthly_file_path = os.path.join(BACKUP_DIR, f"staff_family_fund_{month_tag}.db")
        st.caption(
            f"Automatic monthly snapshot is active (`{monthly_file_path}`). "
            "It updates automatically on every transaction and at the start of each month."
        )

        b1, b2, b3 = st.columns(3)
        with b1:
            if os.path.exists(monthly_file_path):
                with open(monthly_file_path, "rb") as f_db:
                    st.download_button(
                        label=f"⬇️ Download {today_val.strftime('%B %Y')} Backup (.db)",
                        data=f_db.read(),
                        file_name=f"KHSS_Fund_Backup_{month_tag}.db",
                        mime="application/octet-stream",
                        use_container_width=True,
                    )
        with b2:
            master_excel_bytes = build_master_excel_bytes(member_rows, active_loans_list)
            st.download_button(
                label="📊 Download Full Master Ledger (.xlsx)",
                data=master_excel_bytes,
                file_name=f"KHSS_Master_Ledger_{today_val.strftime('%Y_%m_%d')}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
            )
        with b3:
            if st.button("🔄 Force Snapshot Now", use_container_width=True):
                saved_path = run_auto_monthly_backup(force_refresh=True)
                st.success(f"Snapshot saved: {saved_path}")

        st.markdown("---")
        uploaded_db = st.file_uploader(
            "Restore Database from a Saved .db Backup File",
            type=["db", "sqlite", "sqlite3"],
            key="restore_db_uploader",
        )
        if uploaded_db is not None:
            if st.button("⚠️ Replace Current Database with Uploaded Backup", type="primary"):
                with open(DB_NAME, "wb") as out_db:
                    out_db.write(uploaded_db.getbuffer())
                run_auto_monthly_backup(force_refresh=True)
                st.success("Database restored successfully!")
                st.rerun()

    with st.expander("⚠️ Danger Zone: Reset All Funds, Loans & Recoveries to Zero", expanded=False):
        st.warning(
            "This will permanently delete ALL deposits, active/closed loans, and loan recoveries. "
            "The 26 staff members list will remain untouched."
        )
        confirm_reset = st.checkbox("I understand this will erase all financial records to 0.00")
        if st.button("🗑️ Reset All Data to Zero", type="secondary", disabled=not confirm_reset):
            reset_all_transactions()
            st.success("All deposits, loans, and recoveries have been reset to zero.")
            st.rerun()

member_options = {f"{m['member_code']} - {m['name']}": m["id"] for m in members}

st.divider()

# Members Ledger & Summary Table
st.subheader("👥 Members Ledger & Summary")
if member_rows:
    df_members = pd.DataFrame(member_rows).drop(columns=["id"])
    st.dataframe(df_members, use_container_width=True, hide_index=True)

# Member History Lookup (with Print & Excel Export)
selected_detail_label = st.selectbox(
    "Inspect Individual Member Statement",
    ["-- Select a member to view history --"] + list(member_options.keys()),
)
if selected_detail_label != "-- Select a member to view history --":
    chosen_id = member_options[selected_detail_label]
    chosen_member = next((m for m in members if m["id"] == chosen_id), None)
    if chosen_member:
        render_member_details(chosen_member)

st.divider()

# Active Loans Overview
st.subheader("📋 Active Loans & Compounded Interest (1%/month)")
if active_loans_list:
    df_loans = pd.DataFrame([
        {
            "Loan ID": l["loan_label"],
            "Borrower": f"{l['member_name']} ({l['member_code']})",
            "Disbursement Date": l["disbursement_date"],
            "Original Principal (Rs.)": l["principal_amount"],
            "Recovered So Far (Rs.)": l["total_recovered"],
            "Remaining Principal (Rs.)": l["remaining_principal"],
            "Months Elapsed": l["months_elapsed"],
            "Compounded Interest Due (Rs.)": l["calculated_interest"],
            "Total Payoff (Rs.)": l["total_payable"],
        }
        for l in active_loans_list
    ])
    st.dataframe(df_loans, use_container_width=True, hide_index=True)
else:
    st.info("No active loans found.")
