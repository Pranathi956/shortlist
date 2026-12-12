"""End-to-end check. Start the app first (python app.py), then run:
   python tests/smoke_test.py"""
import asyncio
import json
import re
import sys

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://localhost:8000"


def check(ok, label):
    print(("PASS " if ok else "FAIL ") + label)
    if not ok:
        sys.exit(1)


def token(html):
    return re.search(r'name="csrf" value="([0-9a-f]+)"', html).group(1)


async def call(session, name, args):
    r = await session.call_tool(name, args)
    if r.isError:
        return None, r.content[0].text
    if r.structuredContent is not None:
        return r.structuredContent.get("result", r.structuredContent), ""
    return json.loads(r.content[0].text), ""


async def main():
    web = httpx.Client(base_url=BASE, timeout=90)
    r = web.post("/login", data={"email": "demo@shortlist.app", "password": "demo1234"})
    check(r.status_code == 303, "demo login")
    url = re.search(r'<pre id="url">(.*?)</pre>', web.get("/connect").text).group(1)
    url = BASE + "/mcp/" + url.rsplit("/", 1)[1]
    check(web.post(BASE + "/mcp/wrong-key", json={}).status_code == 404, "bad MCP key rejected")

    async with streamablehttp_client(url) as (read, write, _):
        async with ClientSession(read, write) as s:
            await s.initialize()
            names = [t.name for t in (await s.list_tools()).tools]
            check(len(names) == 7, f"MCP tools listed: {', '.join(names)}")
            made, err = await call(s, "create_test", {
                "title": "Smoke test", "role": "Intern", "intro": "Hello",
                "time_limit_minutes": 10, "questions": [
                    {"type": "mcq", "prompt": "2+2?", "points": 5,
                     "options": ["3", "4"], "correct_option": 1},
                    {"type": "written", "prompt": "Why us?", "points": 10,
                     "rubric": "Specific reason"}]})
            check(made is not None, "Claude creates a draft " + err)
            tid = made["test_id"]

            edit = web.get(f"/tests/{tid}").text
            check("2+2?" in edit, "draft appears in the app")
            csrf = token(edit)
            r = web.post(f"/tests/{tid}", data={
                "csrf": csrf, "title": "Edited title", "role": "Intern", "intro": "Hi",
                "time_limit": "15", "count": "2", "action": "save",
                "type_0": "mcq", "prompt_0": "2+2?", "points_0": "5",
                "options_0": "3\n4", "correct_0": "2",
                "type_1": "written", "prompt_1": "Why this company?", "points_1": "10",
                "rubric_1": "Specific reason"})
            check(r.status_code == 303 and "Why this company?" in web.get(f"/tests/{tid}").text,
                  "person edits it")
            slug = (await call(s, "get_test", {"test_id": tid}))[0]["candidate_link"].rsplit("/", 1)[1]
            candidate = httpx.Client(base_url=BASE, timeout=90)
            check(candidate.get(f"/t/{slug}").status_code == 404, "draft hidden from candidates")
            web.post(f"/tests/{tid}/publish", data={"csrf": csrf})

            r = candidate.post(f"/t/{slug}", data={"name": "Asha <b>", "email": "asha@example.com"})
            take = r.headers["location"]
            html = candidate.get(take).text
            check("Specific reason" not in html and "correct" not in html.lower(),
                  "answer key not sent to candidate")
            candidate.post(take, data={"q1": "1", "q2": "I used your product."})
            candidate.post(take, data={"q1": "0", "q2": "changed"})
            r = candidate.post(f"/t/{slug}", data={"name": "A", "email": "asha@example.com"})
            check("already started" in r.text, "one attempt per email")

            waiting, _ = await call(s, "get_ungraded_submissions", {"test_id": tid})
            sub = waiting["submissions"][0]
            check(waiting["waiting_total"] == 1 and "Asha" not in json.dumps(waiting),
                  "Claude gets anonymous answers")
            bad, _ = await call(s, "save_grades", {"submission_id": sub["submission_id"],
                "summary": "x", "grades": [{"question_number": 2, "points": 99, "feedback": "x"}]})
            check(bad is None, "over-maximum marks rejected")
            done, err = await call(s, "save_grades", {"submission_id": sub["submission_id"],
                "summary": "Clear and specific.",
                "grades": [{"question_number": 2, "points": 8, "feedback": "Good"}]})
            check(done["score"] == "13/15", "Claude saves grades " + err)
            board, _ = await call(s, "get_leaderboard", {"test_id": tid})
            check(board[0]["percent"] == 87, "leaderboard")

            results = web.get(f"/tests/{tid}/results").text
            check("Asha &lt;b&gt;" in results, "candidate input is escaped")
            review = web.get(f"/submissions/{sub['submission_id']}").text
            web.post(f"/submissions/{sub['submission_id']}",
                     data={"csrf": csrf, "points_1": "5", "points_2": "10"})
            check("15/15" in web.get(f"/submissions/{sub['submission_id']}").text, "human override")
            check(web.get(f"/tests/{tid}/export.csv").text.startswith("rank,"), "CSV export")
            locked, _ = await call(s, "update_test", {"test_id": tid, "time_limit_minutes": 5})
            check(locked is None, "test locked after attempts")
            other = httpx.Client(base_url=BASE, timeout=90)
            other.post("/signup", data={"email": f"other-{tid}@example.com", "password": "password123"})
            check(other.get(f"/tests/{tid}").status_code == 400, "other accounts cannot read it")
            check(web.post(f"/tests/{tid}/delete", data={}).status_code == 403, "CSRF protected")
            web.post(f"/tests/{tid}/delete", data={"csrf": csrf})
    print("\nAll checks passed.")


asyncio.run(main())
