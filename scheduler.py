import json
import os
from datetime import datetime, date, time, timedelta

PEOPLE_FILE = "people.json"
PAIRS_FILE = "pairs.json"


# ---------- Utility: loading & saving ----------

def load_people():
    if not os.path.exists(PEOPLE_FILE):
        print(f"ERROR: {PEOPLE_FILE} not found. Please create it first.")
        return None
    with open(PEOPLE_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    # index by name for convenience
    people_by_name = {}
    for p in data.get("people", []):
        # fill defaults if missing
        p.setdefault("total_minutes", 0)
        p.setdefault("annoyance_score", 0.0)
        people_by_name[p["name"]] = p
    return data, people_by_name


def save_people(people_data):
    with open(PEOPLE_FILE, "w", encoding="utf-8") as f:
        json.dump(people_data, f, ensure_ascii=False, indent=2)


def load_pairs():
    if not os.path.exists(PAIRS_FILE):
        # initialize empty file
        pairs_data = {"pairs": {}}
        save_pairs(pairs_data)
        return pairs_data
    with open(PAIRS_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_pairs(pairs_data):
    with open(PAIRS_FILE, "w", encoding="utf-8") as f:
        json.dump(pairs_data, f, ensure_ascii=False, indent=2)


# ---------- Time & slots ----------

def parse_time_str(s):
    """Parse 'HH:MM' to a datetime.time."""
    try:
        h, m = map(int, s.strip().split(":"))
        return time(hour=h, minute=m)
    except Exception:
        raise ValueError(f"Invalid time format: {s}. Use HH:MM (e.g. 23:00).")


def generate_slots(night_date, start_str, end_str, shift_minutes):
    """
    Return list of slots:
    [
      {"index": 0, "start": datetime, "end": datetime, "annoyance": float},
      ...
    ]
    """
    start_t = parse_time_str(start_str)
    end_t = parse_time_str(end_str)

    start_dt = datetime.combine(night_date, start_t)
    end_dt = datetime.combine(night_date, end_t)
    if end_dt <= start_dt:
        # crosses midnight
        end_dt += timedelta(days=1)

    total_minutes = int((end_dt - start_dt).total_seconds() // 60)
    if total_minutes % shift_minutes != 0:
        raise ValueError(
            f"Night duration ({total_minutes} minutes) is not divisible by "
            f"shift length ({shift_minutes} minutes)."
        )

    num_slots = total_minutes // shift_minutes
    delta = timedelta(minutes=shift_minutes)

    slots = []
    current = start_dt
    for idx in range(num_slots):
        slot_start = current
        slot_end = current + delta
        current = slot_end
        slots.append({
            "index": idx,
            "start": slot_start,
            "end": slot_end,
            "annoyance": 0.0  # fill later
        })

    # Assign annoyance based on relative position in the night
    # early = fun (1), middle = worst (3), late/dawn = 2
    if num_slots == 1:
        slots[0]["annoyance"] = 2.0
    else:
        for s in slots:
            pos = s["index"] / (num_slots - 1)  # 0..1
            if pos < 0.25:
                s["annoyance"] = 1.0
            elif pos <= 0.75:
                s["annoyance"] = 3.0
            else:
                s["annoyance"] = 2.0

    return slots


# ---------- Fairness & cost function ----------

def pair_key(name1, name2):
    """Canonical key for pairs (sorted by name)."""
    if name1 < name2:
        return f"{name1}|{name2}"
    else:
        return f"{name2}|{name1}"


def compute_pair_cost(person_a, person_b, slot, shift_minutes, pair_counts,
                      remaining_people, weight_minutes=1.0,
                      weight_annoy=1.0, weight_pair=2.0,
                      weight_same_gender=1.0):
    """
    Lower cost is better. We combine:
    - Future total minutes (squared)
    - Future annoyance score (squared)
    - Pair penalty (if they've guarded together a lot)
    - Soft penalty for same-gender pairs while both genders are still available
    """
    a_min_after = person_a["total_minutes"] + shift_minutes
    b_min_after = person_b["total_minutes"] + shift_minutes
    a_ann_after = person_a["annoyance_score"] + slot["annoyance"]
    b_ann_after = person_b["annoyance_score"] + slot["annoyance"]

    # Squared to penalize big imbalances
    cost = 0.0
    cost += weight_minutes * ((a_min_after / 60.0) ** 2 + (b_min_after / 60.0) ** 2)
    cost += weight_annoy * (a_ann_after ** 2 + b_ann_after ** 2)

    # Pair history penalty
    pk = pair_key(person_a["name"], person_b["name"])
    seen_together = pair_counts.get(pk, 0)
    cost += weight_pair * seen_together

    # Gender penalty: we prefer M+F when possible
    genders_remaining = {p["gender"] for p in remaining_people}
    if "M" in genders_remaining and "F" in genders_remaining:
        if person_a["gender"] == person_b["gender"]:
            cost += weight_same_gender

    return cost


# ---------- Scheduling ----------

def generate_schedule_for_night(
    night_date,
    start_str,
    end_str,
    shift_minutes,
    people_by_name,
    unavailable_names,
    pair_data
):
    # Filter available people
    unavailable_set = {name.strip() for name in unavailable_names if name.strip()}
    available_people = [
        p for p in people_by_name.values()
        if p["name"] not in unavailable_set
    ]

    if not available_people:
        raise ValueError("No available people for tonight.")

    # Generate time slots
    slots = generate_slots(night_date, start_str, end_str, shift_minutes)
    num_slots = len(slots)

    # Each shift is in pairs, and no person can guard twice in one night
    # → we need 2 * num_slots distinct people
    if 2 * num_slots > len(available_people):
        raise ValueError(
            f"Not enough available people for tonight. "
            f"Shifts needed: {num_slots} (pairs = {2 * num_slots} people), "
            f"available unique people: {len(available_people)}."
        )

    # Working copies so we don't touch original stats until confirmation
    working_people = {
        name: {
            "name": p["name"],
            "gender": p["gender"],
            "total_minutes": p["total_minutes"],
            "annoyance_score": p["annoyance_score"],
        }
        for name, p in people_by_name.items()
        if p["name"] not in unavailable_set
    }

    # Copy of pair counts
    pair_counts = dict(pair_data.get("pairs", {}))

    remaining_names = set(working_people.keys())
    schedule = []  # list of {"slot": slot, "a": personA, "b": personB}

    for slot in slots:
        # Build candidate pairs from remaining names
        remaining_list = [working_people[name] for name in remaining_names]
        best_pair = None
        best_cost = None

        for i in range(len(remaining_list)):
            for j in range(i + 1, len(remaining_list)):
                a = remaining_list[i]
                b = remaining_list[j]
                cost = compute_pair_cost(
                    a,
                    b,
                    slot,
                    shift_minutes,
                    pair_counts,
                    remaining_list,
                )
                if best_cost is None or cost < best_cost:
                    best_cost = cost
                    best_pair = (a, b)

        if best_pair is None:
            raise RuntimeError("Failed to find a pair for a slot (this should not happen).")

        a, b = best_pair

        # Apply this choice to working_people and remaining_names
        for person in (a, b):
            person["total_minutes"] += shift_minutes
            person["annoyance_score"] += slot["annoyance"]

        remaining_names.remove(a["name"])
        remaining_names.remove(b["name"])

        # Update pair count in working copy
        pk = pair_key(a["name"], b["name"])
        pair_counts[pk] = pair_counts.get(pk, 0) + 1

        schedule.append({
            "slot": slot,
            "a": a,
            "b": b,
        })

    # Return schedule and new stats (but don't save yet)
    return schedule, working_people, pair_counts


# ---------- Pretty printing ----------

def format_dt(dt_obj):
    return dt_obj.strftime("%H:%M")


def print_schedule(night_date, slots_schedule, shift_minutes, original_people):
    print()
    print(f"Night: {night_date.isoformat()} (shift length: {shift_minutes} minutes)")
    print("-" * 60)
    for item in slots_schedule:
        slot = item["slot"]
        a = item["a"]
        b = item["b"]
        print(
            f"{format_dt(slot['start'])}–{format_dt(slot['end'])}  |  "
            f"{a['name']} ({a['gender']})  +  {b['name']} ({b['gender']})  "
            f"[annoyance weight: {slot['annoyance']}]"
        )
    print("-" * 60)

    # Print per-person summary (only those who guarded tonight)
    print("Tonight summary (added minutes & annoyance):")
    guarded_names = {item["a"]["name"] for item in slots_schedule} | {
        item["b"]["name"] for item in slots_schedule
    }

    for name in sorted(guarded_names):
        before_min = original_people[name]["total_minutes"]
        before_ann = original_people[name]["annoyance_score"]
        # find current working stats from one of the entries
        any_entry = next(
            p for item in slots_schedule 
            for p in [item["a"], item["b"]]
            if p["name"] == name
        )

        after_min = any_entry["total_minutes"]
        after_ann = any_entry["annoyance_score"]

        print(
            f"- {name}: +{after_min - before_min} min, "
            f"+{after_ann - before_ann:.1f} annoyance "
            f"→ totals: {after_min} min, {after_ann:.1f}"
        )


# ---------- Main interaction ----------

def main():
    # Load data
    people_data, people_by_name = load_people() or (None, None)
    if people_data is None:
        return
    if people_by_name is None:
        return

    pairs_data = load_pairs()

    # Ask for date (optional)
    date_str = input("Night date (YYYY-MM-DD) [Enter for today]: ").strip()
    if date_str:
        try:
            night_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            print("Invalid date format, using today instead.")
            night_date = date.today()
    else:
        night_date = date.today()

    # Times & shift length
    start_str = input("Shift start time (HH:MM, e.g. 23:00): ").strip()
    end_str = input("Shift end time (HH:MM, e.g. 05:00): ").strip()
    shift_len_str = input("Shift length in minutes (e.g. 30, 45, 180): ").strip()
    try:
        shift_minutes = int(shift_len_str)
        if shift_minutes <= 0:
            raise ValueError
    except ValueError:
        print("Invalid shift length.")
        return

    # Unavailable people
    print("\nAll known people:", ", ".join(sorted(people_by_name.keys())))
    unavailable_str = input(
        "Unavailable people (comma-separated names, or empty if everyone is available): "
    ).strip()

    if unavailable_str:
        unavailable_names = [s.strip() for s in unavailable_str.split(",") if s.strip()]
    else:
        unavailable_names = []

    # Warn about unknown names
    unknown = [name for name in unavailable_names if name not in people_by_name]
    if unknown:
        print(f"Warning: unknown names in unavailable list: {', '.join(unknown)}")
        unavailable_names = [name for name in unavailable_names if name in people_by_name]

    # Generate schedule
    try:
        schedule, working_people, new_pair_counts = generate_schedule_for_night(
            night_date,
            start_str,
            end_str,
            shift_minutes,
            people_by_name,
            unavailable_names,
            pairs_data,
        )
    except Exception as e:
        print(f"\nERROR: {e}")
        return

    # Show schedule
    print_schedule(night_date, schedule, shift_minutes, people_by_name)

    # Confirm saving
    answer = input("\nSave this schedule and update people's stats? (y/n): ").strip().lower()
    if answer != "y":
        print("Not saving. Goodbye.")
        return

    # Commit working_people and pair counts back into main data
    for p in people_data["people"]:
        name = p["name"]
        if name in working_people:
            p["total_minutes"] = working_people[name]["total_minutes"]
            p["annoyance_score"] = working_people[name]["annoyance_score"]

    pairs_data["pairs"] = new_pair_counts

    save_people(people_data)
    save_pairs(pairs_data)

    print("Saved. Okay.")


if __name__ == "__main__":
    main()