from flask import Flask, request, redirect, url_for, session
import scheduler
from datetime import datetime, date
import json
import os

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-change-in-production")


def compute_summary(schedule, original_people):
    """Return list of per-person summary rows."""
    guarded_names = {item["a"]["name"] for item in schedule} | {
        item["b"]["name"] for item in schedule
    }
    rows = []
    for name in sorted(guarded_names):
        before_min = original_people[name]["total_minutes"]
        before_ann = original_people[name]["annoyance_score"]
        # Find working entry for this person in tonight's schedule
        any_entry = next(
            p
            for item in schedule
            for p in (item["a"], item["b"])
            if p["name"] == name
        )
        after_min = any_entry["total_minutes"]
        after_ann = any_entry["annoyance_score"]
        rows.append(
            {
                "name": name,
                "delta_minutes": after_min - before_min,
                "delta_ann": after_ann - before_ann,
                "total_minutes": after_min,
                "total_ann": after_ann,
            }
        )
    return rows


def perform_swap(schedule, person1_name, person2_name, shift_minutes):
    """Swap two people in the schedule and recalculate their stats."""
    # Find which slots each person is in
    person1_slot_idx = None
    person1_position = None  # 'a' or 'b'
    person2_slot_idx = None
    person2_position = None
    
    for idx, item in enumerate(schedule):
        if item["a"]["name"] == person1_name:
            person1_slot_idx = idx
            person1_position = "a"
        elif item["b"]["name"] == person1_name:
            person1_slot_idx = idx
            person1_position = "b"
        
        if item["a"]["name"] == person2_name:
            person2_slot_idx = idx
            person2_position = "a"
        elif item["b"]["name"] == person2_name:
            person2_slot_idx = idx
            person2_position = "b"
    
    if person1_slot_idx is None or person2_slot_idx is None:
        return schedule, "Could not find one or both people in the schedule."
    
    if person1_slot_idx == person2_slot_idx:
        return schedule, "Cannot swap people in the same shift."
    
    # Get the slot annoyances
    slot1_annoyance = schedule[person1_slot_idx]["slot"]["annoyance"]
    slot2_annoyance = schedule[person2_slot_idx]["slot"]["annoyance"]
    
    # Swap the people
    person1_data = schedule[person1_slot_idx][person1_position].copy()
    person2_data = schedule[person2_slot_idx][person2_position].copy()
    
    # Adjust stats: remove old slot contribution, add new slot contribution
    # Person 1: was in slot1, moving to slot2
    person1_data["annoyance_score"] = person1_data["annoyance_score"] - slot1_annoyance + slot2_annoyance
    # Person 2: was in slot2, moving to slot1
    person2_data["annoyance_score"] = person2_data["annoyance_score"] - slot2_annoyance + slot1_annoyance
    
    # Perform the swap
    schedule[person1_slot_idx][person1_position] = person2_data
    schedule[person2_slot_idx][person2_position] = person1_data
    
    return schedule, None


def render_page(
    people_names,
    form_data=None,
    selected_unavailable=None,
    schedule=None,
    summary=None,
    message="",
    saved=False,
):
    if form_data is None:
        today = date.today().isoformat()
        form_data = {
            "date": today,
            "start_time": "",
            "end_time": "",
            "shift_minutes": "30",
        }
    if selected_unavailable is None:
        selected_unavailable = []

    # Build checkboxes for unavailable people
    people_html = []
    for name in sorted(people_names):
        checked = "checked" if name in selected_unavailable else ""
        people_html.append(
            f'<label class="checkbox-item">'
            f'<input type="checkbox" name="unavailable" value="{name}" {checked}>'
            f'<span>{name}</span>'
            f'</label>'
        )
    people_html_str = "\n".join(people_html)

    schedule_html = ""
    summary_html = ""

    if schedule:
        # Schedule table
        rows_html = []
        for item in schedule:
            slot = item["slot"]
            a = item["a"]
            b = item["b"]
            time_range = f"{scheduler.format_dt(slot['start'])}–{scheduler.format_dt(slot['end'])}"
            pair_text = f"{a['name']} ({a['gender']}) + {b['name']} ({b['gender']})"
            rows_html.append(
                f"<tr><td>{time_range}</td><td>{pair_text}</td><td>{slot['annoyance']}</td></tr>"
            )
        
        # Get list of people in the schedule for swap dropdown
        scheduled_people = []
        for item in schedule:
            slot_time = scheduler.format_dt(item["slot"]["start"])
            scheduled_people.append((item["a"]["name"], f"{item['a']['name']} ({slot_time})"))
            scheduled_people.append((item["b"]["name"], f"{item['b']['name']} ({slot_time})"))
        
        # Swap form and Save form (only if not already saved)
        actions_html = ""
        if not saved:
            hidden_unavail = "".join(
                f'<input type="hidden" name="unavailable" value="{name}">'
                for name in selected_unavailable
            )
            
            # Build dropdown options for swap
            swap_options = "\n".join(
                f'<option value="{name}">{display}</option>'
                for name, display in scheduled_people
            )
            
            actions_html = f"""
                <div style="margin-top: 1.5rem; padding-top: 1rem; border-top: 1px solid var(--gray-200);">
                    <h3 style="margin: 0 0 1rem 0; font-size: 1rem; color: var(--gray-700);">Swap People</h3>
                    <form method="post" class="inline-form" style="margin-bottom: 1rem;">
                        <input type="hidden" name="date" value="{form_data['date']}">
                        <input type="hidden" name="start_time" value="{form_data['start_time']}">
                        <input type="hidden" name="end_time" value="{form_data['end_time']}">
                        <input type="hidden" name="shift_minutes" value="{form_data['shift_minutes']}">
                        {hidden_unavail}
                        <input type="hidden" name="action" value="swap">
                        <div class="form-group">
                            <label>Person 1</label>
                            <select name="swap_person1" required>
                                <option value="">Select...</option>
                                {swap_options}
                            </select>
                        </div>
                        <div class="form-group">
                            <label>Person 2</label>
                            <select name="swap_person2" required>
                                <option value="">Select...</option>
                                {swap_options}
                            </select>
                        </div>
                        <button type="submit" class="btn btn-secondary">Swap</button>
                    </form>
                </div>
                <form method="post" style="margin-top: 1rem;">
                    <input type="hidden" name="date" value="{form_data['date']}">
                    <input type="hidden" name="start_time" value="{form_data['start_time']}">
                    <input type="hidden" name="end_time" value="{form_data['end_time']}">
                    <input type="hidden" name="shift_minutes" value="{form_data['shift_minutes']}">
                    {hidden_unavail}
                    <input type="hidden" name="action" value="save">
                    <button type="submit" class="btn btn-success" style="width: 100%;">Save This Schedule</button>
                </form>
            """
        
        schedule_html = (
            '<div class="card">'
            "<h2>Generated Schedule</h2>"
            "<table>"
            "<tr><th>Time</th><th>Pair</th><th>Weight</th></tr>"
            + "".join(rows_html)
            + "</table>"
            + actions_html
            + "</div>"
        )

        # Tonight summary
        if summary:
            sum_rows = []
            for row in summary:
                sum_rows.append(
                    "<tr>"
                    f"<td>{row['name']}</td>"
                    f"<td>+{row['delta_minutes']}</td>"
                    f"<td>+{row['delta_ann']:.1f}</td>"
                    f"<td>{row['total_minutes']}</td>"
                    f"<td>{row['total_ann']:.1f}</td>"
                    "</tr>"
                )
            summary_html = (
                '<div class="card">'
                "<h2>Tonight's Summary</h2>"
                "<table>"
                "<tr><th>Name</th><th>+Min</th><th>+Ann</th>"
                "<th>Total Min</th><th>Total Ann</th></tr>"
                + "".join(sum_rows)
                + "</table>"
                + "</div>"
            )

    is_success = message and ("successfully" in message.lower() or "saved" in message.lower())
    msg_class = "message success" if is_success else "message error"
    msg_html = f'<div class="{msg_class}">{message}</div>' if message else ""

    html = f"""
    <!doctype html>
    <html lang="he" dir="rtl">
    <head>
        <meta charset="utf-8">
        <title>Night Shift Scheduler</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
        :root {{
            --primary: #4f46e5;
            --primary-hover: #4338ca;
            --success: #10b981;
            --success-bg: #d1fae5;
            --error: #ef4444;
            --error-bg: #fee2e2;
            --gray-50: #f9fafb;
            --gray-100: #f3f4f6;
            --gray-200: #e5e7eb;
            --gray-300: #d1d5db;
            --gray-600: #4b5563;
            --gray-700: #374151;
            --gray-800: #1f2937;
            --radius: 12px;
            --shadow: 0 1px 3px rgba(0,0,0,0.1), 0 1px 2px rgba(0,0,0,0.06);
            --shadow-lg: 0 10px 15px -3px rgba(0,0,0,0.1), 0 4px 6px -2px rgba(0,0,0,0.05);
        }}
        
        * {{
            box-sizing: border-box;
        }}
        
        body {{
            font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            min-height: 100vh;
            margin: 0;
            padding: 2rem 1rem;
        }}
        
        .container {{
            max-width: 700px;
            margin: 0 auto;
        }}
        
        .header {{
            text-align: center;
            margin-bottom: 2rem;
        }}
        
        .header h1 {{
            color: white;
            font-size: 2.5rem;
            font-weight: 700;
            margin: 0;
            text-shadow: 0 2px 4px rgba(0,0,0,0.1);
        }}
        
        .card {{
            background: white;
            border-radius: var(--radius);
            box-shadow: var(--shadow-lg);
            padding: 1.5rem;
            margin-bottom: 1.5rem;
        }}
        
        .card h2 {{
            color: var(--gray-800);
            font-size: 1.25rem;
            font-weight: 600;
            margin: 0 0 1rem 0;
            padding-bottom: 0.75rem;
            border-bottom: 2px solid var(--gray-100);
        }}
        
        .card h3 {{
            color: var(--gray-700);
            font-size: 1.1rem;
            font-weight: 600;
            margin: 1.5rem 0 1rem 0;
        }}
        
        .message {{
            padding: 1rem;
            border-radius: 8px;
            margin-bottom: 1rem;
            font-weight: 500;
        }}
        
        .message.success {{
            background: var(--success-bg);
            color: #065f46;
            border: 1px solid #a7f3d0;
        }}
        
        .message.error {{
            background: var(--error-bg);
            color: #991b1b;
            border: 1px solid #fecaca;
        }}
        
        .form-group {{
            margin-bottom: 1rem;
        }}
        
        .form-row {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(140px, 1fr));
            gap: 1rem;
        }}
        
        label {{
            display: block;
            color: var(--gray-700);
            font-weight: 500;
            font-size: 0.9rem;
            margin-bottom: 0.5rem;
        }}
        
        input[type="date"],
        input[type="time"],
        input[type="number"],
        input[type="text"],
        select {{
            width: 100%;
            padding: 0.75rem;
            font-size: 1rem;
            border: 2px solid var(--gray-200);
            border-radius: 8px;
            background: var(--gray-50);
            color: var(--gray-800);
            transition: border-color 0.2s, box-shadow 0.2s;
        }}
        
        input:focus,
        select:focus {{
            outline: none;
            border-color: var(--primary);
            box-shadow: 0 0 0 3px rgba(79, 70, 229, 0.1);
        }}
        
        .checkbox-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(120px, 1fr));
            gap: 0.5rem;
            max-height: 200px;
            overflow-y: auto;
            padding: 0.5rem;
            background: var(--gray-50);
            border-radius: 8px;
            border: 1px solid var(--gray-200);
        }}
        
        .checkbox-item {{
            display: flex;
            align-items: center;
            gap: 0.5rem;
            padding: 0.5rem;
            background: white;
            border-radius: 6px;
            cursor: pointer;
            transition: background 0.2s;
        }}
        
        .checkbox-item:hover {{
            background: var(--gray-100);
        }}
        
        .checkbox-item input[type="checkbox"] {{
            width: 18px;
            height: 18px;
            accent-color: var(--primary);
            cursor: pointer;
        }}
        
        .checkbox-item span {{
            font-size: 0.95rem;
            color: var(--gray-700);
        }}
        
        .btn {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            padding: 0.875rem 1.5rem;
            font-size: 1rem;
            font-weight: 600;
            border: none;
            border-radius: 8px;
            cursor: pointer;
            transition: all 0.2s;
        }}
        
        .btn-primary {{
            background: var(--primary);
            color: white;
            width: 100%;
        }}
        
        .btn-primary:hover {{
            background: var(--primary-hover);
            transform: translateY(-1px);
            box-shadow: var(--shadow);
        }}
        
        .btn-success {{
            background: var(--success);
            color: white;
        }}
        
        .btn-success:hover {{
            background: #059669;
        }}
        
        .btn-secondary {{
            background: var(--gray-100);
            color: var(--gray-700);
        }}
        
        .btn-secondary:hover {{
            background: var(--gray-200);
        }}
        
        table {{
            width: 100%;
            border-collapse: collapse;
            margin-top: 1rem;
        }}
        
        th {{
            background: var(--gray-100);
            color: var(--gray-700);
            font-weight: 600;
            font-size: 0.85rem;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            padding: 0.75rem;
            text-align: right;
        }}
        
        td {{
            padding: 0.875rem 0.75rem;
            color: var(--gray-800);
            border-bottom: 1px solid var(--gray-100);
        }}
        
        tr:last-child td {{
            border-bottom: none;
        }}
        
        tr:hover td {{
            background: var(--gray-50);
        }}
        
        .inline-form {{
            display: flex;
            gap: 0.75rem;
            align-items: flex-end;
        }}
        
        .inline-form .form-group {{
            margin-bottom: 0;
            flex: 1;
        }}
        
        .inline-form .btn {{
            flex-shrink: 0;
        }}
        
        @media (max-width: 500px) {{
            body {{
                padding: 1rem 0.5rem;
            }}
            
            .header h1 {{
                font-size: 1.75rem;
            }}
            
            .card {{
                padding: 1rem;
            }}
            
            .form-row {{
                grid-template-columns: 1fr;
            }}
            
            .inline-form {{
                flex-direction: column;
            }}
            
            .inline-form .btn {{
                width: 100%;
            }}
        }}
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <h1>Night Shift Scheduler</h1>
            </div>
            
            {msg_html}
            
            <div class="card">
                <h2>Schedule Settings</h2>
                <form method="post">
                    <input type="hidden" name="action" value="preview">
                    
                    <div class="form-row">
                        <div class="form-group">
                            <label>Date</label>
                            <input type="date" name="date" value="{form_data['date']}">
                        </div>
                        <div class="form-group">
                            <label>Shift Length (min)</label>
                            <input type="number" name="shift_minutes" value="{form_data['shift_minutes']}" min="1">
                        </div>
                    </div>
                    
                    <div class="form-row">
                        <div class="form-group">
                            <label>Start Time</label>
                            <input type="time" name="start_time" value="{form_data['start_time']}">
                        </div>
                        <div class="form-group">
                            <label>End Time</label>
                            <input type="time" name="end_time" value="{form_data['end_time']}">
                        </div>
                    </div>
                    
                    <div class="form-group">
                        <label>Unavailable People</label>
                        <div class="checkbox-grid">
                            {people_html_str}
                        </div>
                    </div>
                    
                    <button type="submit" class="btn btn-primary">Generate Schedule</button>
                </form>
            </div>

            {schedule_html}
            {summary_html}

            <div class="card">
                <h2>Add New Person</h2>
                <form method="post" action="/add-person" class="inline-form">
                    <div class="form-group">
                        <label>Name</label>
                        <input type="text" name="name" placeholder="Enter name" required>
                    </div>
                    <div class="form-group">
                        <label>Gender</label>
                        <select name="gender" required>
                            <option value="M">Male</option>
                            <option value="F">Female</option>
                        </select>
                    </div>
                    <button type="submit" class="btn btn-success">Add</button>
                </form>
            </div>
        </div>
    </body>
    </html>
    """
    return html


@app.route("/add-person", methods=["POST"])
def add_person():
    name = request.form.get("name", "").strip()
    gender = request.form.get("gender", "").upper()
    
    if not name:
        return redirect(url_for("index", msg="Please enter a name."))
    
    if gender not in ("M", "F"):
        return redirect(url_for("index", msg="Gender must be M or F."))
    
    res = scheduler.load_people()
    if res is None:
        return redirect(url_for("index", msg="people.json not found."))
    
    people_data, people_by_name = res
    
    if name in people_by_name:
        return redirect(url_for("index", msg=f"Person '{name}' already exists."))
    
    new_person = {
        "name": name,
        "gender": gender,
        "total_minutes": 0,
        "annoyance_score": 0.0
    }
    people_data["people"].append(new_person)
    scheduler.save_people(people_data)
    
    return redirect(url_for("index", msg=f"Added '{name}' successfully!"))


@app.route("/", methods=["GET", "POST"])
def index():
    # Load people & pairs from your existing engine
    res = scheduler.load_people()
    if res is None:
        people_names = []
        message = "people.json not found. Create it next to scheduler.py."
        return render_page(people_names, message=message)
    people_data, people_by_name = res
    people_names = list(people_by_name.keys())
    pairs_data = scheduler.load_pairs()

    if request.method == "GET":
        msg = request.args.get("msg", "")
        return render_page(people_names, message=msg)

    # POST: either preview or save
    form_data = {
        "date": request.form.get("date") or date.today().isoformat(),
        "start_time": request.form.get("start_time", ""),
        "end_time": request.form.get("end_time", ""),
        "shift_minutes": request.form.get("shift_minutes", "30"),
    }
    selected_unavailable = request.form.getlist("unavailable")
    action = request.form.get("action", "preview")

    message = ""
    schedule = None
    summary = None
    saved = False

    # Validate shift length
    try:
        shift_minutes = int(form_data["shift_minutes"])
        if shift_minutes <= 0:
            raise ValueError
    except ValueError:
        message = "Invalid shift length."
        return render_page(
            people_names,
            form_data=form_data,
            selected_unavailable=selected_unavailable,
            message=message,
        )

    # Parse date
    try:
        night_date = datetime.strptime(form_data["date"], "%Y-%m-%d").date()
    except Exception:
        night_date = date.today()
        form_data["date"] = night_date.isoformat()

    start_str = form_data["start_time"]
    end_str = form_data["end_time"]
    if not start_str or not end_str:
        message = "Please fill both start and end times."
        return render_page(
            people_names,
            form_data=form_data,
            selected_unavailable=selected_unavailable,
            message=message,
        )

    # Only keep unavailable names that actually exist
    selected_unavailable = [n for n in selected_unavailable if n in people_by_name]

    # Generate schedule using your existing engine
    try:
        schedule, working_people, new_pair_counts = scheduler.generate_schedule_for_night(
            night_date,
            start_str,
            end_str,
            shift_minutes,
            people_by_name,
            selected_unavailable,
            pairs_data,
        )
    except Exception as e:
        message = f"ERROR: {e}"
        return render_page(
            people_names,
            form_data=form_data,
            selected_unavailable=selected_unavailable,
            message=message,
        )

    summary = compute_summary(schedule, people_by_name)

    if action == "save":
        # Commit updated stats back to JSON, same logic as your CLI
        for p in people_data["people"]:
            name = p["name"]
            if name in working_people:
                p["total_minutes"] = working_people[name]["total_minutes"]
                p["annoyance_score"] = working_people[name]["annoyance_score"]

        pairs_data["pairs"] = new_pair_counts
        scheduler.save_people(people_data)
        scheduler.save_pairs(pairs_data)
        message = "Saved ✅"
        saved = True

    return render_page(
        people_names,
        form_data=form_data,
        selected_unavailable=selected_unavailable,
        schedule=schedule,
        summary=summary,
        message=message,
        saved=saved,
    )


if __name__ == "__main__":
    # For Replit / local
    app.run(host="0.0.0.0", port=5000, debug=True)