"""Web app + MCP endpoint in one process. Run: python app.py"""
import csv
import hmac
import io
import json
import os
import re
import time
from datetime import datetime, timezone, timedelta

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

import core
import db
from mcp_server import mcp

HERE = os.path.dirname(os.path.abspath(__file__))
pages = Jinja2Templates(directory=os.path.join(HERE, "templates"))
IST = timezone(timedelta(hours=5, minutes=30))
pages.env.filters["when"] = lambda ts: datetime.fromtimestamp(ts, IST).strftime("%d %b, %H:%M")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
SESSION_SECONDS = 7 * 24 * 3600


# ---------- session helpers ----------
def current_user(request):
    raw = request.cookies.get("session", "")
    try:
        uid, expires, mac = raw.split(".")
        if not hmac.compare_digest(mac, core.sign(f"{uid}.{expires}")) or int(expires) < time.time():
            return None
    except ValueError:
        return None
    return db.one("SELECT * FROM users WHERE id=?", uid)


def csrf_for(user):
    return core.sign("csrf:" + user["id"])


def page(request, name, status=200, **ctx):
    user = ctx.get("user") or current_user(request)
    ctx.update(user=user, csrf=csrf_for(user) if user else "")
    return pages.TemplateResponse(request, name, ctx, status_code=status)


def go(url):
    return RedirectResponse(url, status_code=303)


def log_in(uid):
    expires = int(time.time()) + SESSION_SECONDS
    res = go("/dashboard")
    res.set_cookie("session", f"{uid}.{expires}.{core.sign(f'{uid}.{expires}')}",
                   max_age=SESSION_SECONDS, httponly=True, samesite="lax",
                   secure=core.base_url().startswith("https"))
    return res


def private(handler):
    """Require a signed-in user; check the CSRF token on every POST."""
    async def wrapped(request: Request):
        user = current_user(request)
        if not user:
            return go("/login")
        form = None
        if request.method == "POST":
            form = await request.form()
            if not hmac.compare_digest(str(form.get("csrf", "")), csrf_for(user)):
                return PlainTextResponse("Form expired. Reload and try again.", 403)
        try:
            return await handler(request, user, form)
        except ValueError as e:
            return page(request, "message.html", 400, title="Could not do that",
                        text=str(e), user=user)
    return wrapped


# ---------- public pages ----------
async def home(request):
    return page(request, "home.html")


async def auth(request):
    mode = "signup" if request.url.path == "/signup" else "login"
    error = ""
    if request.method == "POST":
        form = await request.form()
        email = str(form.get("email", "")).strip().lower()
        password = str(form.get("password", ""))
        user = db.one("SELECT * FROM users WHERE email=?", email)
        if mode == "login":
            if user and core.check_password(password, user["password_hash"]):
                return log_in(user["id"])
            error = "Wrong email or password."
        elif not EMAIL.match(email) or len(password) < 8:
            error = "Use a real email and a password of at least 8 characters."
        elif user:
            error = "That email already has an account."
        else:
            return log_in(core.create_user(email, password))
    return page(request, "auth.html", mode=mode, error=error,
                demo_email=core.DEMO_EMAIL, demo_password=core.DEMO_PASSWORD)


async def logout(request):
    res = go("/")
    res.delete_cookie("session")
    return res


# ---------- recruiter pages ----------
@private
async def dashboard(request, user, form):
    tests = core.list_tests(user["id"])
    return page(request, "dashboard.html", user=user, tests=tests)


@private
async def connect(request, user, form):
    return page(request, "connect.html", user=user,
                mcp_url=f"{core.base_url()}/mcp/{user['mcp_key']}")


def parse_editor(form):
    """Turn the flat edit form back into a list of questions."""
    questions = []
    for i in range(int(form.get("count", 0))):
        if form.get(f"remove_{i}"):
            continue
        q = {"type": form.get(f"type_{i}"), "prompt": form.get(f"prompt_{i}", ""),
             "points": form.get(f"points_{i}", "")}
        if q["type"] == "mcq":
            options = [o.strip() for o in str(form.get(f"options_{i}", "")).splitlines() if o.strip()]
            correct = str(form.get(f"correct_{i}", "")).strip()
            q["options"] = options
            q["correct_option"] = int(correct) - 1 if correct.isdigit() else None
        else:
            q["rubric"] = form.get(f"rubric_{i}", "")
        questions.append(q)
    add = form.get("action")
    if add == "add_mcq":
        questions.append({"type": "mcq", "prompt": "New question", "points": 5,
                          "options": ["Option A", "Option B"], "correct_option": 0})
    if add == "add_written":
        questions.append({"type": "written", "prompt": "New question", "points": 10,
                          "rubric": "Describe what a good answer contains."})
    return questions


@private
async def edit_test(request, user, form):
    tid = request.path_params["tid"]
    test = core.get_test(user["id"], tid)
    locked = core.has_attempts(tid)
    saved = "saved" in request.query_params
    if form is not None:
        core.update_test(
            user["id"], tid, form.get("title"), form.get("role"), form.get("intro"),
            None if locked else form.get("time_limit"),
            None if locked else parse_editor(form))
        return go(f"/tests/{tid}?saved=1")
    return page(request, "edit.html", user=user, test=test, locked=locked,
                saved=saved, link=core.test_link(test))


@private
async def test_action(request, user, form):
    tid, action = request.path_params["tid"], request.path_params["action"]
    test = core.get_test(user["id"], tid)
    if action in ("publish", "close"):
        core.set_status(user["id"], tid, "live" if action == "publish" else "closed")
    elif action == "duplicate":
        copy = core.create_test(user["id"], test["title"][:140] + " (copy)", test["role"],
                                test["intro"], test["time_limit"], test["questions"])
        return go(f"/tests/{copy['id']}")
    elif action == "delete":
        db.run("DELETE FROM submissions WHERE test_id=?", tid)
        db.run("DELETE FROM tests WHERE id=?", tid)
        return go("/dashboard")
    return go(f"/tests/{tid}")


@private
async def results(request, user, form):
    test = core.get_test(user["id"], request.path_params["tid"])
    return page(request, "results.html", user=user, test=test,
                subs=core.submissions(test), link=core.test_link(test))


@private
async def review(request, user, form):
    sid = request.path_params["sid"]
    test, sub = core.get_submission(user["id"], sid)
    if form is not None:
        grades = []
        for row in sub["score"]["rows"]:
            value = str(form.get(f"points_{row['number']}", "")).strip()
            if value and value != str(row["points"]):
                grades.append({"question_number": row["number"],
                               "points": int(value) if value.isdigit() else -1,
                               "feedback": row["feedback"]})
        core.save_grades(user["id"], sid, grades, by="You")
        return go(f"/submissions/{sid}")
    return page(request, "review.html", user=user, test=test, sub=sub)


def csv_safe(value):
    """Stop spreadsheet formulas hidden in candidate names."""
    text = str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


@private
async def export_csv(request, user, form):
    test = core.get_test(user["id"], request.path_params["tid"])
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["rank", "name", "email", "score", "total", "percent", "minutes", "summary"])
    for i, s in enumerate(core.submissions(test), 1):
        sc = s["score"]
        writer.writerow([i, csv_safe(s["name"]), csv_safe(s["email"]), sc["earned"],
                         sc["total"], sc["percent"], s["minutes"], csv_safe(s["summary"])])
    return Response(out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=shortlist.csv"})


# ---------- candidate pages ----------
def public_test(slug):
    t = db.one("SELECT * FROM tests WHERE slug=?", slug)
    if t:
        t["questions"] = json.loads(t["questions"])
    return t


async def start(request):
    test = public_test(request.path_params["slug"])
    if not test or test["status"] != "live":
        return page(request, "message.html", 404, title="Test not available",
                    text="This link is not accepting candidates.")
    error = ""
    if request.method == "POST":
        form = await request.form()
        name = str(form.get("name", "")).strip()[:100]
        email = str(form.get("email", "")).strip().lower()[:200]
        if not name or not EMAIL.match(email):
            error = "Enter your name and a valid email."
        elif db.one("SELECT id FROM submissions WHERE test_id=? AND email=?", test["id"], email):
            error = ("This email has already started the test. Continue in the same "
                     "browser tab, or contact the recruiter.")
        else:
            sid = core.new_id() + core.new_id()
            db.run("INSERT INTO submissions (id,test_id,name,email,started_at,answers,grades,summary)"
                   " VALUES (?,?,?,?,?,?,?,?)",
                   sid, test["id"], name, email, time.time(), "{}", "{}", "")
            return go(f"/t/{test['slug']}/{sid}")
    return page(request, "start.html", test=test, error=error)


async def take(request):
    test = public_test(request.path_params["slug"])
    sub = test and db.one("SELECT * FROM submissions WHERE id=? AND test_id=?",
                          request.path_params["sid"], test["id"])
    if not sub:
        return page(request, "message.html", 404, title="Not found", text="Check your link.")
    done = page(request, "message.html", title="Answers submitted",
                text="Thank you. The hiring team will contact you.")
    if sub["submitted_at"]:
        return done
    if request.method == "POST":
        form = await request.form()
        answers = {str(i): str(form.get(f"q{i}", ""))[:5000]
                   for i in range(1, len(test["questions"]) + 1)}
        db.run("UPDATE submissions SET answers=?, submitted_at=? WHERE id=?",
               json.dumps(answers), time.time(), sub["id"])
        return done
    left = max(0, int(sub["started_at"] + test["time_limit"] * 60 - time.time()))
    return page(request, "take.html", test=test, seconds_left=left)


async def health(request):
    return PlainTextResponse("ok")


# ---------- app assembly ----------
mcp_app = mcp.streamable_http_app()


class McpKeyAuth:
    """/mcp/<secret key>  ->  the user who owns that key."""
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            key = scope["path"][len("/mcp"):].strip("/")
            user = key and db.one("SELECT id FROM users WHERE mcp_key=?", key)
            if not user:
                return await PlainTextResponse("Unknown MCP link", 404)(scope, receive, send)
            scope = dict(scope, path="/mcp", raw_path=b"/mcp", shortlist_user=user["id"])
        await self.inner(scope, receive, send)


db.init()
core.seed_demo()

web = Starlette(
    routes=[
        Route("/", home), Route("/health", health),
        Route("/login", auth, methods=["GET", "POST"]),
        Route("/signup", auth, methods=["GET", "POST"]),
        Route("/logout", logout),
        Route("/dashboard", dashboard), Route("/connect", connect),
        Route("/tests/{tid}", edit_test, methods=["GET", "POST"]),
        Route("/tests/{tid}/results", results),
        Route("/tests/{tid}/export.csv", export_csv),
        Route("/tests/{tid}/{action}", test_action, methods=["POST"]),
        Route("/submissions/{sid}", review, methods=["GET", "POST"]),
        Route("/t/{slug}", start, methods=["GET", "POST"]),
        Route("/t/{slug}/{sid}", take, methods=["GET", "POST"]),
        Mount("/static", StaticFiles(directory=os.path.join(HERE, "static"))),
        *mcp_app.routes,
    ],
    lifespan=lambda app: mcp.session_manager.run(),
)
app = McpKeyAuth(web)

if __name__ == "__main__":
    print(f"\n  Shortlist is running at {core.base_url()}"
          f"\n  Demo login: {core.DEMO_EMAIL} / {core.DEMO_PASSWORD}\n")
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")),
                access_log=False)  # access logs would record the secret MCP key
