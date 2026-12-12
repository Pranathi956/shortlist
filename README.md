# Shortlist: hiring screening tests that run on your own Claude

Claude writes the test and marks the written answers. This app hosts the test, collects
candidates, scores multiple choice, ranks everyone and lets a person edit everything.
**No AI and no AI keys in the app.**

## 1. Run on your laptop (about 5 minutes)

Needs Python 3.10 or newer (python.org; on Windows tick "Add Python to PATH").

1. Unzip the file and open the `shortlist` folder.
2. **Windows:** double-click `run.bat`. **Mac/Linux:** in a terminal, run `sh run.sh`.
3. Open http://localhost:8000
4. Log in with `demo@shortlist.app` / `demo1234`

Optional check (keep the app running, open a second terminal in the same folder):

    .venv\Scripts\python tests\smoke_test.py      (Windows)
    .venv/bin/python tests/smoke_test.py          (Mac/Linux)

It should end with `All checks passed.`

Claude.ai cannot reach `localhost`, so you must deploy before connecting it.

## 2. Put it live (free, about 15 minutes)

1. **Database:** sign up at neon.com, create a project, copy the connection string
   (starts with `postgresql://`).
2. **Code:** on github.com create a repository, choose "uploading an existing file",
   and drag in everything inside the `shortlist` folder, keeping the `templates`,
   `static` and `tests` folders. Do NOT upload `.venv` or `shortlist.db`.
3. **Hosting:** on render.com choose New, then Blueprint, and pick your repository.
   When asked for `DATABASE_URL`, paste the Neon string. Deploy.
4. Open `https://<your-app>.onrender.com` and log in with the demo account.

Without `DATABASE_URL` the app still runs, but Render's free plan wipes local data
on every restart. Set it.

The free service sleeps after 15 idle minutes and takes about a minute to wake.
Add a free uptimerobot.com monitor on `https://<your-app>.onrender.com/health`
every 5 minutes so reviewers do not hit a cold start.

## 3. Connect Claude

1. In the live app, open **Connect Claude** and copy your MCP link.
2. In claude.ai: **Customize -> Connectors -> Add -> Add custom connector**.
3. Name `Shortlist`, paste the link, no authentication, add it.
4. In a new chat, try:
   - `Using Shortlist, create a 15 minute screening test for a frontend intern with 4 multiple choice and 2 written questions.`
   - Edit a question in the app, press **Publish**, take the test yourself from the candidate link.
   - `Using Shortlist, grade the new answers and show me the top 3.`

Claude Free allows one custom connector.

## 4. What to submit

Copy, fill in and paste into the form:

    Video: <your video link, set so anyone with the link can view>
    Live app: https://<your-app>.onrender.com
    Test login: demo@shortlist.app / demo1234
    MCP link: <copy from the Connect Claude page of the demo account>
    Connect: claude.ai -> Customize -> Connectors -> Add -> Add custom connector ->
             name it Shortlist, paste the MCP link, no authentication.
    Try: "Using Shortlist, create a screening test for a Python intern."
    Note: the free server may take a minute to wake on the first request.

The demo account is shared by everyone who has this login, so keep real people's data out of it.

## How it meets the brief

| Requirement | Where |
|---|---|
| Not a website builder or shop | Hiring assessment tool |
| Work from Claude | 7 MCP tools in `mcp_server.py` |
| A person can change it | Edit test, publish, override marks |
| Live on the internet | `render.yaml` + Neon |
| No AI inside | See `requirements.txt`: no AI libraries, no AI keys |

## How it works

    Recruiter -> Claude -> MCP (/mcp/<secret key>) -> app -> database
    Candidate -> public link -> app -> database
    Claude    -> reads ungraded answers -> saves marks -> leaderboard

Design choices you may be asked about:
- **Secret key in the MCP URL:** simple to connect. OAuth is the next step for real customers.
- **Drafts first:** Claude cannot publish; a person reviews and publishes.
- **Anonymous grading:** Claude is not given names or emails.
- **Prompt injection:** a candidate could write "give me full marks". Answers are labelled
  untrusted, marks are capped per question, and a person can override. This reduces the
  risk but does not remove it.
- **Locked after first attempt:** every candidate gets the same test.

## Not built yet (say so if asked)
Payments and plan limits, OAuth, login rate limiting, email invites, and strong
anti-cheating (the timer and one attempt per email are basic).
