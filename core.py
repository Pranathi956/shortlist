"""Business rules shared by the web app and the MCP server. No AI anywhere:
multiple choice is scored by plain code; written answers are graded by the
customer's own Claude, which sends the marks back through MCP."""
import hashlib
import hmac
import json
import os
import secrets
import time

import db

SECRET_KEY = os.environ.get("SECRET_KEY", "")
if not SECRET_KEY:
    if os.environ.get("RENDER"):
        raise RuntimeError("Set the SECRET_KEY environment variable.")
    SECRET_KEY = "local-dev-only-secret"

DEMO_EMAIL = os.environ.get("DEMO_EMAIL", "demo@shortlist.app")
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "demo1234")
MAX_QUESTIONS = 30


def base_url():
    url = os.environ.get("BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    return (url or f"http://localhost:{os.environ.get('PORT', '8000')}").rstrip("/")


def sign(value):
    return hmac.new(SECRET_KEY.encode(), value.encode(), hashlib.sha256).hexdigest()


def new_id():
    return secrets.token_urlsafe(9)


# ---------- users ----------
def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 200_000)
    return f"{salt}${digest.hex()}"


def check_password(password, stored):
    salt = stored.split("$", 1)[0]
    return hmac.compare_digest(hash_password(password, salt), stored)


def create_user(email, password, mcp_key=None):
    uid = new_id()
    db.run("INSERT INTO users (id, email, password_hash, mcp_key) VALUES (?,?,?,?)",
           uid, email, hash_password(password), mcp_key or secrets.token_urlsafe(24))
    return uid


def seed_demo():
    key = sign("demo-mcp-key")[:32]
    user = db.one("SELECT * FROM users WHERE email=?", DEMO_EMAIL)
    if not user:
        create_user(DEMO_EMAIL, DEMO_PASSWORD, key)
    else:  # keep demo login in step with the environment variables
        db.run("UPDATE users SET password_hash=?, mcp_key=? WHERE id=?",
               hash_password(DEMO_PASSWORD), key, user["id"])


# ---------- tests ----------
def clean_questions(raw):
    """Validate questions coming from Claude or from the edit form."""
    if not isinstance(raw, list) or not raw:
        raise ValueError("A test needs at least one question.")
    if len(raw) > MAX_QUESTIONS:
        raise ValueError(f"A test can have at most {MAX_QUESTIONS} questions.")
    out = []
    for n, q in enumerate(raw, 1):
        kind = q.get("type")
        prompt = str(q.get("prompt", "")).strip()
        if kind not in ("mcq", "written"):
            raise ValueError(f"Question {n}: type must be 'mcq' or 'written'.")
        if not prompt:
            raise ValueError(f"Question {n}: prompt is empty.")
        try:
            points = int(q.get("points") or 0)
        except (TypeError, ValueError):
            raise ValueError(f"Question {n}: points must be a whole number.")
        if not 1 <= points <= 100:
            raise ValueError(f"Question {n}: points must be between 1 and 100.")
        item = {"type": kind, "prompt": prompt, "points": points}
        if kind == "mcq":
            options = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
            correct = q.get("correct_option")
            if not 2 <= len(options) <= 8:
                raise ValueError(f"Question {n}: give 2 to 8 options.")
            if not isinstance(correct, int) or not 0 <= correct < len(options):
                raise ValueError(f"Question {n}: correct_option must be a valid option "
                                 "number (0 = first option).")
            item.update(options=options, correct_option=correct)
        else:
            item["rubric"] = str(q.get("rubric") or "").strip()
        out.append(item)
    return out


def clean_meta(title, role, intro, time_limit):
    title, role = str(title).strip()[:150], str(role).strip()[:150]
    if not title or not role:
        raise ValueError("Title and role are required.")
    try:
        time_limit = int(time_limit)
    except (TypeError, ValueError):
        raise ValueError("Time limit must be a number of minutes.")
    if not 1 <= time_limit <= 240:
        raise ValueError("Time limit must be 1 to 240 minutes.")
    return title, role, str(intro or "").strip()[:2000], time_limit


def create_test(user_id, title, role, intro, time_limit, questions):
    title, role, intro, time_limit = clean_meta(title, role, intro, time_limit)
    questions = clean_questions(questions)
    tid = new_id()
    db.run("INSERT INTO tests (id,user_id,title,role,intro,time_limit,status,slug,"
           "questions,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
           tid, user_id, title, role, intro, time_limit, "draft",
           secrets.token_urlsafe(6), json.dumps(questions), time.time())
    return get_test(user_id, tid)


def get_test(user_id, test_id):
    t = db.one("SELECT * FROM tests WHERE id=? AND user_id=?", test_id, user_id)
    if not t:
        raise ValueError("Test not found.")
    t["questions"] = json.loads(t["questions"])
    return t


def list_tests(user_id):
    return db.many(
        "SELECT t.id, t.title, t.role, t.status, t.slug, t.created_at, "
        "COUNT(s.submitted_at) AS candidates FROM tests t "
        "LEFT JOIN submissions s ON s.test_id = t.id WHERE t.user_id=? "
        "GROUP BY t.id, t.title, t.role, t.status, t.slug, t.created_at "
        "ORDER BY t.created_at DESC", user_id)


def has_attempts(test_id):
    return bool(db.one("SELECT id FROM submissions WHERE test_id=? LIMIT 1", test_id))


def update_test(user_id, test_id, title=None, role=None, intro=None,
                time_limit=None, questions=None):
    t = get_test(user_id, test_id)
    title, role, intro, limit = clean_meta(
        t["title"] if title is None else title,
        t["role"] if role is None else role,
        t["intro"] if intro is None else intro,
        t["time_limit"] if time_limit is None else time_limit)
    new_q = t["questions"] if questions is None else clean_questions(questions)
    if has_attempts(test_id) and (new_q != t["questions"] or limit != t["time_limit"]):
        raise ValueError("Candidates have already started, so questions and time "
                         "limit are locked. Duplicate the test to change them.")
    db.run("UPDATE tests SET title=?, role=?, intro=?, time_limit=?, questions=? WHERE id=?",
           title, role, intro, limit, json.dumps(new_q), test_id)
    return get_test(user_id, test_id)


def set_status(user_id, test_id, status):
    get_test(user_id, test_id)
    db.run("UPDATE tests SET status=? WHERE id=?", status, test_id)


def test_link(t):
    return f"{base_url()}/t/{t['slug']}"


# ---------- submissions & scoring ----------
def _load(s):
    s["answers"] = json.loads(s["answers"])
    s["grades"] = json.loads(s["grades"])
    return s


def score(test, sub):
    """Return totals for one submission. Grades are keyed by question number."""
    earned, total, pending, rows = 0, 0, 0, []
    for i, q in enumerate(test["questions"]):
        key, answer = str(i + 1), sub["answers"].get(str(i + 1), "")
        total += q["points"]
        grade = sub["grades"].get(key)
        if grade is not None:  # Claude's grade or a human override wins
            points = grade["points"]
        elif q["type"] == "mcq":
            points = q["points"] if answer == str(q["correct_option"]) else 0
        elif not answer.strip():
            points = 0
        else:
            points, pending = None, pending + 1
        earned += points or 0
        rows.append({"number": i + 1, "question": q, "answer": answer,
                     "points": points, "feedback": (grade or {}).get("feedback", ""),
                     "graded_by": (grade or {}).get("by", "")})
    return {"earned": earned, "total": total, "pending": pending, "rows": rows,
            "percent": round(100 * earned / total) if total else 0}


def submissions(test):
    subs = db.many("SELECT * FROM submissions WHERE test_id=? AND submitted_at IS NOT NULL",
                   test["id"])
    for s in subs:
        _load(s)
        s["score"] = score(test, s)
        s["minutes"] = round((s["submitted_at"] - s["started_at"]) / 60, 1)
        s["late"] = s["submitted_at"] - s["started_at"] > test["time_limit"] * 60 + 30
    subs.sort(key=lambda s: (s["score"]["pending"] > 0, -s["score"]["earned"], s["minutes"]))
    return subs


def get_submission(user_id, submission_id):
    s = db.one("SELECT * FROM submissions WHERE id=? AND submitted_at IS NOT NULL",
               submission_id)
    if not s:
        raise ValueError("Submission not found.")
    test = get_test(user_id, s["test_id"])
    _load(s)
    s["score"] = score(test, s)
    return test, s


def save_grades(user_id, submission_id, grades, summary=None, by="Claude"):
    test, s = get_submission(user_id, submission_id)
    stored = s["grades"]
    for g in grades:
        number = g.get("question_number")
        if not isinstance(number, int) or not 1 <= number <= len(test["questions"]):
            raise ValueError(f"Unknown question_number: {number}")
        limit = test["questions"][number - 1]["points"]
        points = g.get("points")
        if not isinstance(points, int) or not 0 <= points <= limit:
            raise ValueError(f"Question {number}: points must be 0 to {limit}.")
        stored[str(number)] = {"points": points, "by": by,
                               "feedback": str(g.get("feedback", ""))[:1000]}
    db.run("UPDATE submissions SET grades=?, summary=? WHERE id=?",
           json.dumps(stored), s["summary"] if summary is None else summary[:2000],
           submission_id)
    return get_submission(user_id, submission_id)
